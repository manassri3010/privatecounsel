"""Daily housekeeping in the API: audit entries past AUDIT_RETENTION_DAYS (decision 022) and conversations idle for
CONVERSATION_RETENTION_DAYS (decision 025) are deleted.

Runs once at startup, then every 24 hours, in a background thread.
"""

import logging
import threading

from . import audit, conversations
from .config import settings

log = logging.getLogger(__name__)

EVERY_SECONDS = 24 * 60 * 60


def run_once(conn):
    """One round of housekeeping. Returns (audit entries deleted, conversations deleted)."""
    entries = chats = 0
    if settings.audit_retention_days > 0:
        entries = audit.purge(conn, settings.audit_retention_days)
        if entries:
            log.warning("Deleted %s audit entries older than %s days (AUDIT_RETENTION_DAYS)", entries,
                        settings.audit_retention_days)
    if settings.conversation_retention_days > 0:
        chats = conversations.purge(conn, settings.conversation_retention_days)
        if chats:
            log.warning("Deleted %s conversations idle for over %s days (CONVERSATION_RETENTION_DAYS)", chats,
                        settings.conversation_retention_days)
    return entries, chats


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
