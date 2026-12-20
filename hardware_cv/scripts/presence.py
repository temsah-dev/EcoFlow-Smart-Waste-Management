"""Robust empty-plate baseline presence detection inside a circular plate ROI.

Designed specifically to eliminate EcoFlow's empty-plate false triggers caused by:
1. Strong LED specular white glare in the center of the glossy red plate.
2. Red-plate chroma bias + webcam auto-white-balance (AWB) / auto-exposure drift.
3. Exposed background wires, servo body, and box walls outside the plate circle.
4. Hands/arms briefly entering or leaving the plate area (C11 motion gate).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - allows non-CV tests to import PresenceResult
    cv2 = None  # type: ignore[assignment]

from cv_config import PresenceConfig


@dataclass
class PresenceResult:
    is_present: bool
    is_empty: bool
    diff_ratio: float
    max_contour_ratio: float
    motion_ratio: float
    bbox_xyxy: tuple[int, int, int, int] | None
    glare_ratio: float
    roi_center_xy: tuple[int, int]
    roi_radius_px: int
    debug_mask: np.ndarray | None = None
    debug_glare_mask: np.ndarray | None = None


def build_circle_roi_mask(
    height: int,
    width: int,
    cx_norm: float,
    cy_norm: float,
    radius_norm: float,
) -> tuple[np.ndarray, tuple[int, int], int]:
    """Return a uint8 mask (255 inside circle, 0 outside), center (x, y), and radius_px."""
    cx = int(round(np.clip(cx_norm, 0.05, 0.95) * width))
    cy = int(round(np.clip(cy_norm, 0.05, 0.95) * height))
    radius = max(10, int(round(np.clip(radius_norm, 0.08, 0.70) * min(width, height))))
    mask = np.zeros((height, width), dtype=np.uint8)
    cv2.circle(mask, (cx, cy), radius, 255, thickness=-1)
    return mask, (cx, cy), radius


def build_glare_mask(
    bgr: np.ndarray,
    v_threshold: int = 245,
    s_max: int = 40,
    dilate_px: int = 5,
) -> np.ndarray:
    """Detect specular blown-out white LED glare pixels (high V, low S)."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    glare = ((hsv[:, :, 2] >= v_threshold) & (hsv[:, :, 1] <= s_max)).astype(np.uint8) * 255
    if dilate_px > 0:
        k = max(1, int(dilate_px) | 1)
        glare = cv2.dilate(glare, np.ones((k, k), dtype=np.uint8))
    return glare


def crop_detected_object(
    frame_bgr: np.ndarray,
    bbox_xyxy: tuple[int, int, int, int] | None,
    roi_center_xy: tuple[int, int] | None = None,
    roi_radius_px: int | None = None,
    margin_scale: float = 1.08,
    min_side: int = 32,
    pad_color: tuple[int, int, int] = (235, 235, 235),
) -> np.ndarray:
    """Return a clean square crop tightly centered on the detected object itself.

    Unlike full-plate crops, this keeps ONLY the object bounding box (with minimal margin)
    and letterbox-pads to a square with neutral light-gray instead of pulling surrounding
    red plate pixels into the classifier input.
    """
    h, w = frame_bgr.shape[:2]
    if bbox_xyxy is None:
        if roi_center_xy is not None and roi_radius_px is not None:
            cx, cy = roi_center_xy
            r = int(round(roi_radius_px * 0.85))
            x1 = max(0, cx - r)
            y1 = max(0, cy - r)
            x2 = min(w, cx + r)
            y2 = min(h, cy + r)
            if x2 > x1 + 10 and y2 > y1 + 10:
                return frame_bgr[y1:y2, x1:x2]
        return frame_bgr

    x1, y1, x2, y2 = bbox_xyxy
    x1 = max(0, min(w - 1, int(x1)))
    y1 = max(0, min(h - 1, int(y1)))
    x2 = max(x1 + 1, min(w, int(x2)))
    y2 = max(y1 + 1, min(h, int(y2)))

    bw = x2 - x1
    bh = y2 - y1
    if (bw * bh) >= 0.85 * (w * h):
        return frame_bgr

    # Tight margin around the object itself (no huge min_side forcing red plate into crop)
    pad_frac = max(0.0, (margin_scale - 1.0) * 0.5)
    mx = int(round(bw * pad_frac))
    my = int(round(bh * pad_frac))

    nx1 = max(0, x1 - mx)
    ny1 = max(0, y1 - my)
    nx2 = min(w, x2 + mx)
    ny2 = min(h, y2 + my)
    patch = frame_bgr[ny1:ny2, nx1:nx2]
    ph, pw = patch.shape[:2]
    if ph < 4 or pw < 4:
        return frame_bgr

    # Letterbox to square using neutral background so aspect ratio is preserved
    # without pulling extra red plate pixels around the object.
    side = max(ph, pw, int(min_side))
    sq = np.full((side, side, 3), pad_color, dtype=np.uint8)
    oy = (side - ph) // 2
    ox = (side - pw) // 2
    sq[oy : oy + ph, ox : ox + pw] = patch
    return sq


class PresenceDetector:
    """Empty-plate baseline comparator with circular ROI, AWB/AE drift immunity, and glare suppression."""

    def __init__(self, cfg: PresenceConfig) -> None:
        self.cfg = cfg
        self._ref_bgr_f32: np.ndarray | None = None
        self._ref_small_bgr: np.ndarray | None = None
        self._ref_small_lab: np.ndarray | None = None
        self._ref_small_glare: np.ndarray | None = None
        self._plate_median_ab: tuple[float, float] | None = None
        self._plate_ab_spread: float = 22.0
        self._ref_foreign_ratio: float = 0.0
        self._prev_small_lab: np.ndarray | None = None
        self._proc_size: tuple[int, int] | None = None  # (w, h)
        self._roi_mask_small: np.ndarray | None = None
        self._roi_pixels_small: int = 0

        self._empty_since: float | None = None
        self._last_drift_update: float = 0.0
        self.drift_updates_count: int = 0

    @property
    def has_baseline(self) -> bool:
        return self._ref_bgr_f32 is not None

    @property
    def baseline_bgr(self) -> np.ndarray | None:
        if self._ref_bgr_f32 is None:
            return None
        return np.clip(self._ref_bgr_f32, 0, 255).astype(np.uint8)

    def _preprocess_small(self, frame_bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        h_orig, w_orig = frame_bgr.shape[:2]
        target_w = min(320, w_orig)
        target_h = max(1, int(round(h_orig * target_w / float(w_orig))))
        small = cv2.resize(frame_bgr, (target_w, target_h), interpolation=cv2.INTER_AREA)

        k = max(3, int(self.cfg.blur_kernel) | 1)
        blurred = cv2.GaussianBlur(small, (k, k), 0)
        lab = cv2.cvtColor(blurred, cv2.COLOR_BGR2LAB).astype(np.float32)
        glare = build_glare_mask(
            small,
            v_threshold=self.cfg.glare_v_threshold,
            s_max=self.cfg.glare_s_max,
            dilate_px=max(1, int(round(self.cfg.glare_dilate_px * target_w / float(w_orig)))),
        )
        return small, lab, glare

    def _ensure_roi_small(self, target_w: int, target_h: int) -> None:
        if self._proc_size != (target_w, target_h) or self._roi_mask_small is None:
            mask, _, _ = build_circle_roi_mask(
                target_h,
                target_w,
                self.cfg.roi_cx_norm,
                self.cfg.roi_cy_norm,
                self.cfg.roi_radius_norm,
            )
            self._roi_mask_small = mask
            self._roi_pixels_small = max(1, int(np.count_nonzero(mask)))
            self._proc_size = (target_w, target_h)

    def set_baseline(self, frame_bgr: np.ndarray) -> None:
        """Set empty-plate baseline from a single BGR image."""
        self._ref_bgr_f32 = frame_bgr.astype(np.float32).copy()
        self._rebuild_ref_cache()
        self._prev_small_lab = None
        self._empty_since = None

    def set_baseline_from_frames(self, frames: list[np.ndarray]) -> np.ndarray:
        """Build a noise-reduced empty-plate baseline using the pixelwise median of frames."""
        if not frames:
            raise ValueError("Cannot build baseline from empty frame list")
        if len(frames) == 1:
            median_img = frames[0].copy()
        else:
            stacked = np.stack([f.astype(np.uint8) for f in frames], axis=0)
            median_img = np.median(stacked, axis=0).astype(np.uint8)
        self.set_baseline(median_img)
        return median_img

    def _rebuild_ref_cache(self) -> None:
        assert self._ref_bgr_f32 is not None
        ref_u8 = np.clip(self._ref_bgr_f32, 0, 255).astype(np.uint8)
        small, lab, glare = self._preprocess_small(ref_u8)
        self._ref_small_bgr = small
        self._ref_small_lab = lab
        self._ref_small_glare = glare
        self._ensure_roi_small(small.shape[1], small.shape[0])
        assert self._roi_mask_small is not None
        plate_pixels = (self._roi_mask_small > 0) & (glare == 0)
        if np.any(plate_pixels):
            med_a = float(np.median(lab[:, :, 1][plate_pixels]))
            med_b = float(np.median(lab[:, :, 2][plate_pixels]))
            self._plate_median_ab = (med_a, med_b)
            ab_dist = np.hypot(lab[:, :, 1][plate_pixels] - med_a, lab[:, :, 2][plate_pixels] - med_b)
            # 85th percentile chromaticity spread of the empty plate + safety margin
            # (robust even if a small wooden edge or wire intrudes at the ROI border)
            self._plate_ab_spread = float(np.clip(np.percentile(ab_dist, 85) + 14.0, 20.0, 38.0))
            self._ref_foreign_ratio = self._compute_foreign_ratio(lab, glare)
        else:
            self._plate_median_ab = None
            self._plate_ab_spread = 24.0
            self._ref_foreign_ratio = 0.0

    def _compute_foreign_ratio(self, lab: np.ndarray, glare: np.ndarray) -> float:
        if self._plate_median_ab is None or self._roi_mask_small is None:
            return 0.0
        med_a, med_b = self._plate_median_ab
        roi_bool = self._roi_mask_small > 0
        non_glare_roi = roi_bool & (glare == 0)
        total_roi = max(1, int(np.count_nonzero(roi_bool)))
        if not np.any(non_glare_roi):
            return 0.0
        ab_dist = np.hypot(lab[:, :, 1] - med_a, lab[:, :, 2] - med_b)
        is_glare_halo = (lab[:, :, 0] >= 185.0) & (lab[:, :, 1] >= 134.0)
        is_plate_like = (ab_dist <= self._plate_ab_spread) | is_glare_halo
        foreign = non_glare_roi & (~is_plate_like)
        foreign_mask = cv2.morphologyEx(
            (foreign.astype(np.uint8)) * 255, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)
        )
        return float(np.count_nonzero(foreign_mask) / total_roi)

    def is_plate_only_red_or_glare(self, frame_bgr: np.ndarray, max_added_foreign_ratio: float = 0.035) -> bool:
        """Return True if the circular plate ROI has NO significant new non-plate object compared to baseline.

        Used after a servo throw (when mechanical play shifts the bowl slightly relative to
        the old baseline) or ambient lighting shifts so an empty red plate auto-rebaselines
        cleanly instead of falsely triggering ITEM_STUCK.
        """
        if self._plate_median_ab is None or self._roi_mask_small is None:
            return False
        med_a, med_b = self._plate_median_ab
        if abs(med_a - 128.0) < 12.0 and abs(med_b - 128.0) < 12.0:
            return False

        cur_small, cur_lab, cur_glare = self._preprocess_small(frame_bgr)
        th, tw = cur_small.shape[:2]
        self._ensure_roi_small(tw, th)
        cur_foreign = self._compute_foreign_ratio(cur_lab, cur_glare)
        added_foreign = max(0.0, cur_foreign - self._ref_foreign_ratio)
        return added_foreign <= float(max_added_foreign_ratio)

    def reset_motion_history(self) -> None:
        self._prev_small_lab = None

    def analyze(self, frame_bgr: np.ndarray, include_debug: bool = False) -> PresenceResult:
        """Compare current frame against the empty baseline inside the circular plate ROI."""
        h_orig, w_orig = frame_bgr.shape[:2]
        _, roi_center_orig, roi_radius_orig = build_circle_roi_mask(
            h_orig,
            w_orig,
            self.cfg.roi_cx_norm,
            self.cfg.roi_cy_norm,
            self.cfg.roi_radius_norm,
        )

        if self._ref_bgr_f32 is None or self._ref_small_lab is None:
            return PresenceResult(
                is_present=False,
                is_empty=False,
                diff_ratio=0.0,
                max_contour_ratio=0.0,
                motion_ratio=1.0,
                bbox_xyxy=None,
                glare_ratio=0.0,
                roi_center_xy=roi_center_orig,
                roi_radius_px=roi_radius_orig,
            )

        if self._ref_bgr_f32.shape[:2] != (h_orig, w_orig):
            resized_ref = cv2.resize(
                self._ref_bgr_f32.astype(np.uint8), (w_orig, h_orig), interpolation=cv2.INTER_AREA
            )
            self._ref_bgr_f32 = resized_ref.astype(np.float32)
            self._rebuild_ref_cache()

        cur_small, cur_lab, cur_glare = self._preprocess_small(frame_bgr)
        th, tw = cur_small.shape[:2]
        self._ensure_roi_small(tw, th)
        assert self._roi_mask_small is not None
        assert self._ref_small_lab is not None
        assert self._ref_small_glare is not None

        roi_bool = self._roi_mask_small > 0

        # Per-channel median drift subtraction inside ROI kills global AE AND AWB drift on red plate.
        dl_raw = cur_lab[:, :, 0] - self._ref_small_lab[:, :, 0]
        da_raw = cur_lab[:, :, 1] - self._ref_small_lab[:, :, 1]
        db_raw = cur_lab[:, :, 2] - self._ref_small_lab[:, :, 2]

        dl_signed = dl_raw - float(np.median(dl_raw[roi_bool]))
        dl = np.abs(dl_signed)
        da = np.abs(da_raw - float(np.median(da_raw[roi_bool])))
        db = np.abs(db_raw - float(np.median(db_raw[roi_bool])))
        chroma = np.hypot(da, db)

        # Suppress pixels that are blown-out white specular glare in BOTH ref and live frame.
        # (If an object covers the glare hotspot, cur_glare becomes False -> object IS detected!)
        persistent_glare = (self._ref_small_glare > 0) & (cur_glare > 0)
        effective_roi = roi_bool & (~persistent_glare)
        effective_roi_count = max(1, int(np.count_nonzero(effective_roi)))
        glare_ratio = float(np.count_nonzero((cur_glare > 0) & roi_bool) / self._roi_pixels_small)

        score = np.maximum(dl, chroma * float(self.cfg.ab_weight))
        fg_bool = (
            (score >= float(self.cfg.score_threshold))
            | (dl >= float(self.cfg.l_threshold) * 1.25)
            | (chroma >= float(self.cfg.ab_threshold) * 1.25)
        ) & effective_roi

        # Suppress smooth shadows cast onto the red plate itself (darker L* only, same red-plate
        # chromaticity and low local edge gradient) so shadows never inflate the object box.
        if self._plate_median_ab is not None:
            med_a, med_b = self._plate_median_ab
            # Only apply red-plate shadow filter when baseline plate actually has strong chroma
            if abs(med_a - 128.0) >= 12.0 or abs(med_b - 128.0) >= 12.0:
                cur_a_shift = cur_lab[:, :, 1] - float(np.median(da_raw[roi_bool]))
                cur_b_shift = cur_lab[:, :, 2] - float(np.median(db_raw[roi_bool]))
                plate_chroma_dist = np.hypot(cur_a_shift - med_a, cur_b_shift - med_b)
                gx = cv2.Sobel(cur_lab[:, :, 0], cv2.CV_32F, 1, 0, ksize=3)
                gy = cv2.Sobel(cur_lab[:, :, 0], cv2.CV_32F, 0, 1, ksize=3)
                grad_mag = np.hypot(gx, gy)
                is_smooth_plate_shadow = (
                    (dl_signed < 0.0)
                    & (dl_signed > -44.0)
                    & (chroma < 16.0)
                    & (plate_chroma_dist < self._plate_ab_spread)
                    & (grad_mag < 32.0)
                )
                fg_bool = fg_bool & (~is_smooth_plate_shadow)

        mask = (fg_bool.astype(np.uint8)) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), dtype=np.uint8))
        mask = cv2.bitwise_and(mask, self._roi_mask_small)

        diff_ratio = float(np.count_nonzero(mask) / effective_roi_count)

        # Contour area check filters scattered speckle/edge noise
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        max_contour_area = max((cv2.contourArea(c) for c in contours), default=0.0)
        max_contour_ratio = float(max_contour_area / effective_roi_count)

        # Tight single-object localization: pick the dominant foreground object contour and
        # merge ONLY nearby fragments of the same object (never distant rim/shadow noise across the plate).
        bbox_xyxy: tuple[int, int, int, int] | None = None
        min_blob_px = max(12.0, self.cfg.min_contour_area_ratio * 0.35 * effective_roi_count)
        valid_contours = sorted(
            (c for c in contours if cv2.contourArea(c) >= min_blob_px),
            key=cv2.contourArea,
            reverse=True,
        )
        if valid_contours:
            px, py, pw, ph = cv2.boundingRect(valid_contours[0])
            mx1, my1, mx2, my2 = px, py, px + pw, py + ph
            proximity = max(10, int(round(0.07 * min(tw, th))))

            # Iteratively merge only fragments physically adjacent to the primary object
            merged_any = True
            remaining = valid_contours[1:]
            while merged_any and remaining:
                merged_any = False
                still_left = []
                for c in remaining:
                    cx1, cy1, cw, ch = cv2.boundingRect(c)
                    cx2, cy2 = cx1 + cw, cy1 + ch
                    near = not (
                        cx2 < mx1 - proximity
                        or cx1 > mx2 + proximity
                        or cy2 < my1 - proximity
                        or cy1 > my2 + proximity
                    )
                    if near:
                        mx1 = min(mx1, cx1)
                        my1 = min(my1, cy1)
                        mx2 = max(mx2, cx2)
                        my2 = max(my2, cy2)
                        merged_any = True
                    else:
                        still_left.append(c)
                remaining = still_left

            # Guard against full-plate takeover (e.g. slight bowl shift after servo throw):
            # if the merged box spans > 72% of the plate ROI bounding area, tighten using stronger chroma core.
            roi_ys, roi_xs = np.where(roi_bool)
            if roi_xs.size > 0:
                roi_box_area = max(
                    1,
                    (int(roi_xs.max()) - int(roi_xs.min()) + 1)
                    * (int(roi_ys.max()) - int(roi_ys.min()) + 1),
                )
                cur_box_area = (mx2 - mx1) * (my2 - my1)
                if (cur_box_area / float(roi_box_area)) > 0.72:
                    strict_mask = (
                        ((chroma >= max(18.0, float(self.cfg.ab_threshold) * 1.15)) | (dl >= 38.0))
                        & effective_roi
                    ).astype(np.uint8) * 255
                    strict_mask = cv2.morphologyEx(strict_mask, cv2.MORPH_OPEN, np.ones((5, 5), dtype=np.uint8))
                    strict_mask = cv2.morphologyEx(strict_mask, cv2.MORPH_CLOSE, np.ones((9, 9), dtype=np.uint8))
                    s_cnts, _ = cv2.findContours(strict_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    s_valid = [c for c in s_cnts if cv2.contourArea(c) >= min_blob_px]
                    if s_valid:
                        best_c = max(s_valid, key=cv2.contourArea)
                        sx1, sy1, sw, sh = cv2.boundingRect(best_c)
                        if (sw * sh) < cur_box_area * 0.85:
                            mx1, my1, mx2, my2 = sx1, sy1, sx1 + sw, sy1 + sh

            sx = w_orig / float(tw)
            sy = h_orig / float(th)
            bx1 = max(0, int(round(mx1 * sx)))
            by1 = max(0, int(round(my1 * sy)))
            bx2 = min(w_orig, int(round(mx2 * sx)))
            by2 = min(h_orig, int(round(my2 * sy)))
            if bx2 > bx1 + 4 and by2 > by1 + 4:
                bbox_xyxy = (bx1, by1, bx2, by2)

        # Frame-to-frame motion inside ROI (C11: blocks hands/arms entering or leaving)
        if self._prev_small_lab is None or self._prev_small_lab.shape != cur_lab.shape:
            motion_ratio = 1.0
        else:
            mdl = np.abs(cur_lab[:, :, 0] - self._prev_small_lab[:, :, 0])
            mda = np.abs(cur_lab[:, :, 1] - self._prev_small_lab[:, :, 1])
            mdb = np.abs(cur_lab[:, :, 2] - self._prev_small_lab[:, :, 2])
            m_score = np.maximum(mdl, np.hypot(mda, mdb))
            motion_mask = (m_score >= float(self.cfg.motion_pixel_threshold)) & effective_roi
            motion_ratio = float(np.count_nonzero(motion_mask) / effective_roi_count)
        self._prev_small_lab = cur_lab.copy()

        # Hysteresis decision
        is_present = (
            diff_ratio >= float(self.cfg.enter_ratio)
            and max_contour_ratio >= float(self.cfg.min_contour_area_ratio)
        )
        is_empty = (
            diff_ratio <= float(self.cfg.exit_ratio)
            and max_contour_ratio < float(self.cfg.min_contour_area_ratio)
        )

        debug_mask: np.ndarray | None = None
        debug_glare: np.ndarray | None = None
        if include_debug:
            debug_mask = cv2.resize(mask, (w_orig, h_orig), interpolation=cv2.INTER_NEAREST)
            debug_glare = cv2.resize(cur_glare, (w_orig, h_orig), interpolation=cv2.INTER_NEAREST)

        return PresenceResult(
            is_present=is_present,
            is_empty=is_empty,
            diff_ratio=diff_ratio,
            max_contour_ratio=max_contour_ratio,
            motion_ratio=motion_ratio,
            bbox_xyxy=bbox_xyxy,
            glare_ratio=glare_ratio,
            roi_center_xy=roi_center_orig,
            roi_radius_px=roi_radius_orig,
            debug_mask=debug_mask,
            debug_glare_mask=debug_glare,
        )

    def maybe_adapt_baseline(
        self,
        frame_bgr: np.ndarray,
        result: PresenceResult,
        *,
        state_is_idle: bool,
        now: float | None = None,
    ) -> bool:
        """Safely adapt empty baseline ONLY during sustained confirmed-empty IDLE periods.

        Guarantees real objects or stuck items are NEVER absorbed into the background (C10).
        """
        if not self.cfg.drift_enabled or self._ref_bgr_f32 is None:
            return False

        t = time.monotonic() if now is None else now

        # Strict guard: any sign of non-idle state, presence, excess diff, or motion resets timer
        strictly_empty = (
            state_is_idle
            and result.is_empty
            and not result.is_present
            and result.diff_ratio <= float(self.cfg.drift_max_diff_ratio)
            and result.motion_ratio <= float(self.cfg.drift_max_motion_ratio)
        )
        if not strictly_empty:
            self._empty_since = None
            return False

        if self._empty_since is None:
            self._empty_since = t
            return False

        if (t - self._empty_since) < float(self.cfg.drift_empty_seconds):
            return False

        if (t - self._last_drift_update) < float(self.cfg.drift_interval_seconds):
            return False

        if frame_bgr.shape[:2] != self._ref_bgr_f32.shape[:2]:
            return False

        alpha = float(np.clip(self.cfg.drift_alpha, 0.001, 0.1))
        self._ref_bgr_f32 = (1.0 - alpha) * self._ref_bgr_f32 + alpha * frame_bgr.astype(np.float32)
        self._rebuild_ref_cache()
        self._last_drift_update = t
        self.drift_updates_count += 1
        return True
