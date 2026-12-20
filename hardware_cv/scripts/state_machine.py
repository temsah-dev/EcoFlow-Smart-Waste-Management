"""Explicit, deterministic, logged state machine for EcoFlow waste sorting.

States:
  IDLE            - Plate empty; ML model is NOT run.
  OBJECT_DETECTED - Presence detected; waiting for N consecutive stable low-motion frames (C11).
  CLASSIFY        - Running K-frame burst classification + confidence/vote check.
  SORT            - Serial command sent to Arduino; waiting for AI_DONE (with timeout).
  WAIT_CLEAR      - Post-throw cooldown + waiting for M consecutive empty frames (no double-sort).
  ITEM_STUCK      - Plate did not clear after throw timeout (C10: NO auto re-sort; operator keys apply).
  WAIT_REMOVE     - Operator pressed H while item still on plate (A5: show 'REMOVE ITEM', no new sort until empty).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np

from cv_config import StateMachineConfig
from cv_mapping import CLASS_TO_COMMAND, MANUAL_HOTKEY_TO_CLASS
from presence import PresenceResult

logger = logging.getLogger("ecoflow.state_machine")


class CVState(str, Enum):
    IDLE = "IDLE"
    OBJECT_DETECTED = "OBJECT_DETECTED"
    CLASSIFY = "CLASSIFY"
    SORT = "SORT"
    WAIT_CLEAR = "WAIT_CLEAR"
    ITEM_STUCK = "ITEM_STUCK"
    WAIT_REMOVE = "WAIT_REMOVE"


@dataclass
class BurstDecision:
    predicted_class: str
    routed_class: str
    confidence: float
    vote_agreement: float
    is_uncertain: bool
    prob_map: dict[str, float]
    frames_sampled: int


@dataclass
class SortDirective:
    """Command emitted by the state machine for the bridge to execute."""

    kind: str  # "none" | "run_classify" | "send_command" | "log_rejected_hold"
    cv_class: str | None = None
    serial_command: str | None = None
    confidence: float = 0.0
    source: str = "model"  # "model" | "manual_override"
    override_key: str | None = None
    is_rejected: bool = False
    prob_map: dict[str, float] = field(default_factory=dict)
    reason: str = ""


def aggregate_burst_predictions(
    probability_rows: list[np.ndarray],
    class_names: list[str],
    confidence_threshold: float,
    min_vote_agreement: float,
    uncertain_policy: str = "route_other",
    force_best: bool = False,
) -> BurstDecision:
    """Aggregate K-frame softmax probabilities with mean confidence + vote agreement."""
    if not probability_rows:
        raise ValueError("Cannot aggregate empty probability_rows")

    stacked = np.stack(probability_rows, axis=0)
    mean_probs = np.mean(stacked, axis=0)
    best_idx = int(np.argmax(mean_probs))
    predicted_class = str(class_names[best_idx]).lower()
    confidence = float(mean_probs[best_idx])

    frame_votes = np.argmax(stacked, axis=1)
    vote_agreement = float(np.mean(frame_votes == best_idx))

    prob_map = {str(class_names[i]).lower(): float(mean_probs[i]) for i in range(len(class_names))}
    is_uncertain = (not force_best) and (
        confidence < confidence_threshold or vote_agreement < min_vote_agreement
    )

    if is_uncertain and uncertain_policy == "route_other":
        routed_class = "other"
    else:
        routed_class = predicted_class

    return BurstDecision(
        predicted_class=predicted_class,
        routed_class=routed_class,
        confidence=confidence,
        vote_agreement=vote_agreement,
        is_uncertain=is_uncertain,
        prob_map=prob_map,
        frames_sampled=len(probability_rows),
    )


class SorterStateMachine:
    """Deterministic state machine governing presence -> settle -> classify -> sort -> clear."""

    def __init__(self, cfg: StateMachineConfig, motion_max_ratio: float = 0.015) -> None:
        self.cfg = cfg
        self.motion_max_ratio = float(motion_max_ratio)

        self.state: CVState = CVState.IDLE
        self.state_entered_at: float = time.monotonic()

        self.stable_frames: int = 0
        self.empty_frames: int = 0
        self.sort_finished_at: float | None = None
        self.active_sort_source: str = "model"
        self.active_override_key: str | None = None
        self.last_status_message: str = "IDLE - PLATE EMPTY"
        self.transitions_log: list[dict[str, Any]] = []

        # Metrics counters
        self.model_invocations: int = 0
        self.serial_commands_sent: int = 0
        self.uncertain_count: int = 0
        self.override_count: int = 0
        self.stuck_count: int = 0

    def _transition(self, new_state: CVState, reason: str, now: float) -> None:
        old_state = self.state
        if old_state == new_state:
            return
        self.state = new_state
        self.state_entered_at = now
        entry = {
            "ts": round(now, 3),
            "from": old_state.value,
            "to": new_state.value,
            "reason": reason,
        }
        self.transitions_log.append(entry)
        if len(self.transitions_log) > 200:
            self.transitions_log.pop(0)
        logger.info("CVState %s -> %s (%s)", old_state.value, new_state.value, reason)

    @property
    def is_idle(self) -> bool:
        return self.state == CVState.IDLE

    @property
    def is_stuck(self) -> bool:
        return self.state == CVState.ITEM_STUCK

    def step(
        self,
        presence: PresenceResult,
        *,
        user_ready: bool,
        now: float | None = None,
    ) -> SortDirective:
        """Advance state machine by one camera frame."""
        t = time.monotonic() if now is None else now

        # Gate automatic transitions when waiting for student ID (unless already sorting/clearing/stuck/remove)
        if not user_ready and self.state in (CVState.IDLE, CVState.OBJECT_DETECTED):
            self.stable_frames = 0
            if self.state != CVState.IDLE:
                self._transition(CVState.IDLE, "waiting_for_user_id", t)
            self.last_status_message = "WAITING FOR USER ID ON KEYPAD (ENTER ID THEN #)"
            return SortDirective(kind="none")

        if self.state == CVState.IDLE:
            self.empty_frames = 0
            if presence.is_present:
                self.stable_frames = 0
                self._transition(CVState.OBJECT_DETECTED, f"presence_diff={presence.diff_ratio:.3f}", t)
                self.last_status_message = (
                    f"OBJECT DETECTED (diff={presence.diff_ratio * 100:.1f}%) - WAITING TO SETTLE"
                )
            else:
                self.last_status_message = (
                    f"IDLE (EMPTY | diff={presence.diff_ratio * 100:.1f}%)"
                )
            return SortDirective(kind="none")

        if self.state == CVState.OBJECT_DETECTED:
            if presence.is_empty:
                self.stable_frames = 0
                self._transition(CVState.IDLE, "plate_cleared_before_settle", t)
                self.last_status_message = "IDLE (OBJECT REMOVED BEFORE SETTLE)"
                return SortDirective(kind="none")

            if (t - self.state_entered_at) >= float(self.cfg.object_detected_timeout_s):
                self.stable_frames = 0
                self._transition(CVState.IDLE, "object_detected_timeout_watchdog", t)
                self.last_status_message = "WATCHDOG RESET - UNSTABLE OBJECT/MOTION"
                return SortDirective(kind="none")

            # C11: Require BOTH presence AND low frame-to-frame motion (blocks hands/arms!)
            if presence.is_present and presence.motion_ratio <= self.motion_max_ratio:
                self.stable_frames += 1
                self.last_status_message = (
                    f"OBJECT SETTLING {self.stable_frames}/{self.cfg.settle_frames} "
                    f"(motion={presence.motion_ratio * 100:.1f}%)"
                )
            else:
                self.stable_frames = 0
                self.last_status_message = (
                    f"MOTION DETECTED (hand/moving: {presence.motion_ratio * 100:.1f}%) - HOLDING"
                )

            if self.stable_frames >= int(self.cfg.settle_frames):
                self.stable_frames = 0
                self._transition(CVState.CLASSIFY, "object_settled", t)
                self.model_invocations += 1
                self.last_status_message = f"CLASSIFYING ({self.cfg.burst_frames} frames)..."
                return SortDirective(kind="run_classify", source="model")

            return SortDirective(kind="none")

        if self.state == CVState.CLASSIFY:
            if (t - self.state_entered_at) >= 10.0:
                self._transition(CVState.IDLE, "classify_timeout_watchdog", t)
                self.last_status_message = "CLASSIFY WATCHDOG RESET -> IDLE"
            return SortDirective(kind="none")

        if self.state == CVState.SORT:
            elapsed = t - self.state_entered_at
            if elapsed >= float(self.cfg.sort_timeout_s):
                self.sort_finished_at = t
                self.empty_frames = 0
                self._transition(CVState.WAIT_CLEAR, "sort_timeout_waiting_clear", t)
                self.last_status_message = "SORT TIMEOUT - CHECKING IF PLATE CLEARED..."
            else:
                self.last_status_message = (
                    f"SORTING ({self.active_sort_source})... {elapsed:.1f}s"
                )
            return SortDirective(kind="none")

        if self.state == CVState.WAIT_CLEAR:
            settled_since = self.sort_finished_at if self.sort_finished_at is not None else self.state_entered_at
            since_finish = t - settled_since

            if since_finish < float(self.cfg.post_throw_settle_s):
                self.last_status_message = "WAITING FOR SERVO/BOWL TO SETTLE..."
                return SortDirective(kind="none")

            if presence.is_empty and presence.motion_ratio <= self.motion_max_ratio:
                self.empty_frames += 1
                self.last_status_message = (
                    f"CONFIRMING PLATE EMPTY {self.empty_frames}/{self.cfg.wait_clear_frames}"
                )
                if self.empty_frames >= int(self.cfg.wait_clear_frames):
                    self.empty_frames = 0
                    self.sort_finished_at = None
                    self._transition(CVState.IDLE, "plate_confirmed_empty", t)
                    self.last_status_message = "IDLE - READY FOR NEXT ITEM"
                return SortDirective(kind="none")

            self.empty_frames = 0
            wait_after_settle = since_finish - float(self.cfg.post_throw_settle_s)
            if wait_after_settle >= float(self.cfg.stuck_timeout_s):
                self.stuck_count += 1
                self._transition(CVState.ITEM_STUCK, "plate_not_empty_after_throw", t)
                self.last_status_message = (
                    "ITEM STUCK ON PLATE! Clear item or press [P/M/L/O] manual sort / [H] reset"
                )
            else:
                self.last_status_message = (
                    f"WAITING FOR PLATE TO CLEAR (diff={presence.diff_ratio * 100:.1f}%)"
                )
            return SortDirective(kind="none")

        if self.state == CVState.ITEM_STUCK:
            if presence.is_empty and presence.motion_ratio <= self.motion_max_ratio:
                self.empty_frames += 1
                if self.empty_frames >= int(self.cfg.wait_clear_frames):
                    self.empty_frames = 0
                    self._transition(CVState.IDLE, "stuck_item_physically_cleared", t)
                    self.last_status_message = "STUCK ITEM CLEARED - IDLE"
            else:
                self.empty_frames = 0
                self.last_status_message = (
                    "ITEM STUCK! Remove item or use [S]Force [P/M/L/O]Manual [H]Reset"
                )
            return SortDirective(kind="none")

        if self.state == CVState.WAIT_REMOVE:
            # A5: H pressed with an item still on the plate -> NEVER start a new sort.
            # Hold "REMOVE ITEM" until plate is confirmed empty, then resume IDLE.
            if presence.is_empty and presence.motion_ratio <= self.motion_max_ratio:
                self.empty_frames += 1
                self.last_status_message = (
                    f"REMOVE ITEM - CONFIRMING EMPTY {self.empty_frames}/{self.cfg.wait_clear_frames}"
                )
                if self.empty_frames >= int(self.cfg.wait_clear_frames):
                    self.empty_frames = 0
                    self._transition(CVState.IDLE, "removed_after_operator_reset", t)
                    self.last_status_message = "IDLE - READY FOR NEXT ITEM"
            else:
                self.empty_frames = 0
                self.last_status_message = "REMOVE ITEM FROM PLATE (reset active - sorting paused)"
            return SortDirective(kind="none")

        return SortDirective(kind="none")

    def on_classification_complete(
        self,
        decision: BurstDecision | None,
        *,
        source: str = "model",
        override_key: str | None = None,
        now: float | None = None,
    ) -> SortDirective:
        """Handle result of K-frame burst classification."""
        t = time.monotonic() if now is None else now

        if decision is None:
            self.stable_frames = 0
            self._transition(CVState.IDLE, "item_removed_mid_burst", t)
            self.last_status_message = "ITEM MOVED/LEFT DURING CLASSIFY - IDLE"
            return SortDirective(kind="none")

        if decision.is_uncertain:
            self.uncertain_count += 1
            if self.cfg.uncertain_policy == "hold":
                self.sort_finished_at = t
                self.empty_frames = 0
                self._transition(CVState.WAIT_CLEAR, "uncertain_hold", t)
                self.last_status_message = (
                    f"UNCERTAIN ({decision.predicted_class.upper()} {decision.confidence * 100:.0f}%) - HELD"
                )
                return SortDirective(
                    kind="log_rejected_hold",
                    cv_class="other",
                    confidence=decision.confidence,
                    source=source,
                    override_key=override_key,
                    is_rejected=True,
                    prob_map=decision.prob_map,
                    reason=(
                        f"confidence={decision.confidence:.2f} (<{self.cfg.confidence_threshold:.2f}) "
                        f"or vote={decision.vote_agreement:.2f} (<{self.cfg.min_vote_agreement:.2f})"
                    ),
                )

            cmd = CLASS_TO_COMMAND["other"]
            self.active_sort_source = source
            self.active_override_key = override_key
            self.sort_finished_at = None
            self.serial_commands_sent += 1
            self._transition(CVState.SORT, f"uncertain_routed_other_conf={decision.confidence:.2f}", t)
            self.last_status_message = (
                f"UNCERTAIN ({decision.predicted_class.upper()} {decision.confidence * 100:.0f}%) -> OTHER ('{cmd}')"
            )
            return SortDirective(
                kind="send_command",
                cv_class="other",
                serial_command=cmd,
                confidence=decision.confidence,
                source=source,
                override_key=override_key,
                is_rejected=True,
                prob_map=decision.prob_map,
                reason="uncertain_routed_to_other",
            )

        routed = decision.routed_class
        cmd = CLASS_TO_COMMAND[routed]
        self.active_sort_source = source
        self.active_override_key = override_key
        self.sort_finished_at = None
        self.serial_commands_sent += 1
        self._transition(CVState.SORT, f"sort_{routed}_via_{source}", t)
        self.last_status_message = (
            f"SORTING {routed.upper()} ({decision.confidence * 100:.1f}%) ['{cmd}']"
        )
        return SortDirective(
            kind="send_command",
            cv_class=routed,
            serial_command=cmd,
            confidence=decision.confidence,
            source=source,
            override_key=override_key,
            is_rejected=False,
            prob_map=decision.prob_map,
            reason=f"classified_{routed}",
        )

    def on_arduino_sort_done(self, now: float | None = None) -> None:
        """Called when Arduino emits AI_DONE,<key> (or DIST right after AI_DONE)."""
        t = time.monotonic() if now is None else now
        if self.state == CVState.SORT:
            self.sort_finished_at = t
            self.empty_frames = 0
            self._transition(CVState.WAIT_CLEAR, "arduino_ai_done", t)
            self.last_status_message = "THROW COMPLETE - WAITING FOR PLATE CLEAR"
        elif self.state == CVState.WAIT_CLEAR and self.sort_finished_at is not None:
            self.sort_finished_at = t

    # ---------- Operator Safety Net Actions (D + C9 + A5) ----------

    def request_force_sort(self, now: float | None = None) -> SortDirective:
        t = time.monotonic() if now is None else now
        self.stable_frames = 0
        self.empty_frames = 0
        self.override_count += 1
        self.model_invocations += 1
        self._transition(CVState.CLASSIFY, "operator_force_sort_S", t)
        self.last_status_message = "OPERATOR FORCE SORT [S] - CLASSIFYING NOW..."
        return SortDirective(
            kind="run_classify",
            source="manual_override",
            override_key="S",
            reason="operator_force_sort",
        )

    def request_manual_sort(self, key_char: str, now: float | None = None) -> SortDirective:
        t = time.monotonic() if now is None else now
        key_u = key_char.strip().upper()
        if key_u not in MANUAL_HOTKEY_TO_CLASS:
            raise ValueError(f"Unsupported manual sort key: {key_char!r}")
        cv_class = MANUAL_HOTKEY_TO_CLASS[key_u]
        cmd = CLASS_TO_COMMAND[cv_class]
        self.stable_frames = 0
        self.empty_frames = 0
        self.sort_finished_at = None
        self.active_sort_source = "manual_override"
        self.active_override_key = key_u
        self.override_count += 1
        self.serial_commands_sent += 1
        self._transition(CVState.SORT, f"operator_manual_{key_u}_{cv_class}", t)
        self.last_status_message = f"MANUAL OVERRIDE [{key_u}] -> {cv_class.upper()} ('{cmd}')"
        return SortDirective(
            kind="send_command",
            cv_class=cv_class,
            serial_command=cmd,
            confidence=1.0,
            source="manual_override",
            override_key=key_u,
            is_rejected=False,
            reason=f"operator_manual_{cv_class}",
        )

    def request_home_reset(self, *, plate_is_empty: bool = True, now: float | None = None) -> None:
        """Key H: reset state machine cleanly.

        Safety rule A5: if an item is still on the plate when H is pressed, enter WAIT_REMOVE
        showing 'REMOVE ITEM' and do NOT start a new sort until the plate clears, then resume IDLE.
        """
        t = time.monotonic() if now is None else now
        self.stable_frames = 0
        self.empty_frames = 0
        self.sort_finished_at = None
        self.override_count += 1
        if plate_is_empty:
            self._transition(CVState.IDLE, "operator_reset_H_empty", t)
            self.last_status_message = "OPERATOR RESET [H] -> IDLE"
        else:
            self._transition(CVState.WAIT_REMOVE, "operator_reset_H_item_present", t)
            self.last_status_message = "REMOVE ITEM FROM PLATE (reset active - sorting paused)"

    def on_baseline_recaptured(self, now: float | None = None) -> None:
        t = time.monotonic() if now is None else now
        self.stable_frames = 0
        self.empty_frames = 0
        self.sort_finished_at = None
        self._transition(CVState.IDLE, "baseline_recaptured_B", t)
        self.last_status_message = "BASELINE RE-CAPTURED [B] -> IDLE"
