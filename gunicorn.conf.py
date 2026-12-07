from __future__ import annotations

import os

bind = f"127.0.0.1:{os.environ.get('PORT', '8000')}"
workers = 1
threads = 2
worker_class = 'gthread'
timeout = 180
graceful_timeout = 30
max_requests = 100
max_requests_jitter = 20
accesslog = '-'
errorlog = '-'
capture_output = True
loglevel = 'info'


# A replacement worker must not recover the queue until its predecessor exits.
def post_worker_init(worker):
    import fcntl
    from pathlib import Path
    from app import app

    root = Path(app.config['COMPARISON_JOB_ROOT'])
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = (root / '.queue-owner.lock').open('ab')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
    except BaseException:
        handle.close()
        raise
    # Retain through process exit, including cleanup of children.
    worker.pdf_queue_lock = handle


def worker_exit(server, worker):
    import time

    if getattr(worker, 'pdf_queue_lock', None) is None or worker.pid != os.getpid():
        return
    from app import _job_managers

    deadline = time.monotonic() + 24
    for manager in list(_job_managers.values()):
        if not manager.wait_until_idle(max(0, deadline - time.monotonic())):
            manager.shutdown()
