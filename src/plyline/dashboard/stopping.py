"""Leaves the dashboard the usual way when a signal ends it, so that the terminal and git are as they were before"""
import contextlib
import os
import signal
import threading

# SIGHUP comes when the terminal is closed. Windows has none, and there closing the window kills the command
SIGNALS = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGINT", "SIGBREAK") if hasattr(signal, name)]
# A terminal that is gone, or that shows nothing any more, may never take what restores it
PATIENCE = 3


@contextlib.contextmanager
def ended_by_signals(app):
    """Tells the app to leave by its stopped_by, and ends the process once what runs in here did"""
    over = threading.Event()

    def insist(number):
        if not over.wait(PATIENCE):
            app.feed.stop()
            os._exit(128 + number)

    def end(number, _frame):
        if app.stopped_by is None:
            app.stopped_by = number
            # Another thread, as the signal may have come while this one held a lock that stopping takes
            threading.Thread(target=insist, args=(number,), daemon=True).start()

    before = {number: signal.signal(number, end) for number in SIGNALS}
    try:
        yield
    finally:
        over.set()
        if app.stopped_by is not None:
            # Ending as usual, Python would try to write to a terminal that may be gone, and exit with 120 instead
            os._exit(128 + app.stopped_by)
        for number, handler in before.items():
            signal.signal(number, handler)
