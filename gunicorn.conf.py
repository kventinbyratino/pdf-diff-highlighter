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


def post_worker_init(worker):
    from app import app

    app.config['SERIALIZE_JOB_QUEUE'] = True


def worker_exit(server, worker):
    import time

    if worker.pid != os.getpid():
        return
    from app import _job_managers

    deadline = time.monotonic() + 24
    for manager in list(_job_managers.values()):
        if not manager.wait_until_idle(max(0, deadline - time.monotonic())):
            manager.shutdown()
