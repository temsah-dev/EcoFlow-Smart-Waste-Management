import sys
from django.apps import AppConfig
from django.db.backends.signals import connection_created


def _configure_sqlite(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        try:
            with connection.cursor() as cur:
                cur.execute("PRAGMA journal_mode=WAL;")
                cur.execute("PRAGMA busy_timeout=5000;")
                cur.execute("PRAGMA synchronous=NORMAL;")
        except Exception:
            pass


class HardwareConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "hardware"

    def ready(self):
        connection_created.connect(_configure_sqlite, dispatch_uid="ecoflow_sqlite_wal")
        if "runserver" in sys.argv:
            from django.conf import settings

            if getattr(settings, "ECOFLOW_SIMULATOR_ENABLED", False):
                try:
                    from hardware.models import SystemSettings
                    from hardware.sim_runner import start_simulator

                    cfg = SystemSettings.load()
                    if not cfg.simulator_enabled:
                        cfg.simulator_enabled = True
                        cfg.save(update_fields=["simulator_enabled"])
                    start_simulator()
                except Exception:
                    pass
