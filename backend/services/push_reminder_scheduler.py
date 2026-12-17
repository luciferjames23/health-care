"""
push_reminder_scheduler.py
==========================
Mobile app appointment reminders (24 hours and 2 hours before), as a background task.

Same pattern as queue_scheduler.py: FastAPI startup -> start_push_reminder_scheduler() ->
asyncio loop -> one run every PUSH_REMINDER_INTERVAL seconds (default 300) in a worker thread.

Each run is idempotent: mobile_api.services.push_notifications claims every reminder in
notification_log before sending it, so a restart or a second backend process never sends
the same reminder twice. Never logs tokens, phone numbers, names or message text.
"""

import asyncio
import logging
import os
import sys

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.append(backend_dir)

logger = logging.getLogger("mobile_api")

INTERVAL_SECONDS = int(os.getenv("PUSH_REMINDER_INTERVAL", "300"))

_scheduler_running = False


def _run_cycle():
    from mobile_api.services import push_notifications
    return push_notifications.run_job()


async def _push_reminder_loop(interval_seconds: int = INTERVAL_SECONDS):
    global _scheduler_running
    _scheduler_running = True
    print(f"[PUSH_SCHEDULER] Appointment reminder job started. Interval: {interval_seconds}s.")
    while _scheduler_running:
        try:
            await asyncio.to_thread(_run_cycle)
        except Exception as e:
            # The type only: a database error can quote row values.
            logger.warning("[PUSH_SCHEDULER] Reminder run failed (%s)", type(e).__name__)
        await asyncio.sleep(interval_seconds)


def start_push_reminder_scheduler(app=None):
    """Called from main.py on startup."""
    try:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_push_reminder_loop())
        except RuntimeError:
            import threading

            def run_async_loop():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(_push_reminder_loop())

            threading.Thread(target=run_async_loop, daemon=True).start()
        print("[PUSH_SCHEDULER] Registered appointment reminder background worker.")
    except Exception as e:
        print(f"[PUSH_SCHEDULER_INIT_WARN] Could not start the reminder job: {type(e).__name__}")


def stop_push_reminder_scheduler():
    global _scheduler_running
    _scheduler_running = False
