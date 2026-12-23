"""Daily housekeeping in the API (decision 022): audit entries past AUDIT_RETENTION_DAYS are deleted.

Runs once at startup, then every 24 hours, in a background thread. Conversations (#116) join it later.
"""

import logging
import threading

from . import audit
from .config import settings

log = logging.getLogger(__name__)

EVERY_SECONDS = 24 * 60 * 60


def run_once(conn):
    """One round of housekeeping. Returns how many audit entries were deleted."""
    if settings.audit_retention_days <= 0:
        return 0
    deleted = audit.purge(conn, settings.audit_retention_days)
    if deleted:
        log.warning("Deleted %s audit entries older than %s days (AUDIT_RETENTION_DAYS)", deleted,
                    settings.audit_retention_days)
    return deleted


class Maintenance(threading.Thread):
    def __init__(self, pool, every=EVERY_SECONDS):
        super().__init__(name="maintenance", daemon=True)
        self.pool, self.every = pool, every
        self._stopping = threading.Event()

    def stop(self):
        self._stopping.set()

    def run(self):
        while not self._stopping.is_set():
            try:
                with self.pool.connection() as conn:
                    run_once(conn)
            except Exception:
                log.exception("Daily housekeeping failed; it runs again in 24 hours")
            self._stopping.wait(self.every)
