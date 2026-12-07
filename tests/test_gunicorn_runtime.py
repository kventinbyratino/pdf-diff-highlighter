from __future__ import annotations

import http.client
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import fitz
import pytest


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


def _wait_for_health(url: str, timeout: float = 15) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    import json

                    return json.load(response)
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    raise AssertionError(f'Gunicorn did not become healthy at {url}')


def _worker_pids(master_pid: int) -> set[int]:
    children = Path(f'/proc/{master_pid}/task/{master_pid}/children')
    if not children.exists():
        return set()
    return {int(value) for value in children.read_text(encoding='utf-8').split()}


def _make_pdf(path: Path, text: str) -> None:
    document = fitz.open()
    page = document.new_page(width=420, height=300)
    page.insert_text((72, 72), text, fontsize=18)
    page.draw_rect(fitz.Rect(72, 120, 220, 200), color=(0, 0, 0), width=2)
    document.save(path)
    document.close()


def _multipart_compare(port: int, left: Path, right: Path, *, route="/compare", timeout=180) -> tuple[int, bytes]:
    boundary = '----pdf-diff-phase3-boundary'
    body = bytearray()
    for name, value in (('precision', '50'),):
        body.extend(f'--{boundary}\r\n'.encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, path in (('pdf1', left), ('pdf2', right)):
        body.extend(f'--{boundary}\r\n'.encode())
        body.extend(
            f'Content-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'.encode()
        )
        body.extend(b'Content-Type: application/pdf\r\n\r\n')
        body.extend(path.read_bytes())
        body.extend(b'\r\n')
    body.extend(f'--{boundary}--\r\n'.encode())

    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    connection.request(
        'POST',
        route,
        body=bytes(body),
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
    )
    response = connection.getresponse()
    payload = response.read()
    status = response.status
    connection.close()
    return status, payload


def test_gunicorn_serves_reload_and_survives_requests(tmp_path):
    port = _free_port()
    metrics_path = tmp_path / 'usage_metrics.json'
    gunicorn = Path(sys.executable).with_name('gunicorn')
    environment = os.environ.copy()
    environment.update(
        {
            'PORT': str(port),
            'APP_ENVIRONMENT': 'phase3-test',
            'RELEASE_COMMIT': 'phase3-local',
            'BUILD_TIME': '2026-07-16T09:00:00Z',
            'USAGE_METRICS_PATH': str(metrics_path),
        }
    )
    process = subprocess.Popen(
        [str(gunicorn), '--config', 'gunicorn.conf.py', 'app:app'],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    try:
        health_url = f'http://127.0.0.1:{port}/health'
        health = _wait_for_health(health_url)
        assert health == {
            'status': 'ok',
            'environment': 'phase3-test',
            'commit': 'phase3-local',
            'build_time': '2026-07-16T09:00:00Z',
        }

        initial_workers = _worker_pids(process.pid)
        assert len(initial_workers) == 1
        process.send_signal(signal.SIGHUP)

        deadline = time.monotonic() + 15
        reloaded_workers: set[int] = set()
        while time.monotonic() < deadline:
            reloaded_workers = _worker_pids(process.pid)
            if len(reloaded_workers) == 1 and reloaded_workers != initial_workers:
                break
            time.sleep(0.1)
        assert len(reloaded_workers) == 1
        assert reloaded_workers != initial_workers
        assert _wait_for_health(health_url)['status'] == 'ok'

        try:
            urllib.request.urlopen(f'http://127.0.0.1:{port}/area-preview', timeout=5)
        except urllib.error.HTTPError as error:
            assert error.code == 405
        else:
            raise AssertionError('GET /area-preview must return 405')
        assert _wait_for_health(health_url)['status'] == 'ok'

        left = tmp_path / 'left.pdf'
        right = tmp_path / 'right.pdf'
        _make_pdf(left, 'Drawing A')
        _make_pdf(right, 'Drawing B')
        started = time.monotonic()
        status, payload = _multipart_compare(port, left, right)
        elapsed = time.monotonic() - started
        assert status == 200
        assert b'data-compare-slider' in payload
        assert elapsed < 180
        assert process.poll() is None
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        if process.returncode not in (0, -signal.SIGTERM):
            output = process.stdout.read() if process.stdout else ''
            raise AssertionError(f'Gunicorn exited with {process.returncode}:\n{output}')



def test_reload_preserves_running_comparison(tmp_path):
    import json

    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    started = tmp_path / 'started'
    release = tmp_path / 'release'
    stub = tmp_path / 'hold_worker.py'
    stub.write_text(
        'import os, sys, time\nfrom pathlib import Path\n'
        f'Path({str(started)!r}).touch()\n'
        f'while not Path({str(release)!r}).exists(): time.sleep(0.02)\n'
        'os.execv(sys.executable, [sys.executable, "comparison_job_worker.py", *sys.argv[1:]])\n'
    )
    (tmp_path / 'test_app.py').write_text(
        'from app import app\n'
        f'app.config["COMPARISON_JOB_WORKER_COMMAND"] = [{sys.executable!r}, {str(stub)!r}]\n'
    )
    repo = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PORT=str(port), PYTHONPATH=os.pathsep.join(map(str, (tmp_path, repo))),
               COMPARISON_JOB_ROOT=str(tmp_path / 'jobs'), RESULT_ARTIFACT_ROOT=str(tmp_path / 'artifacts'),
               USAGE_METRICS_PATH=str(tmp_path / 'metrics.json'))

    def until(check):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(.025)
        raise AssertionError('Expected job or worker state was not reached')

    config = 'guni' + 'corn.conf.py'
    program = Path(sys.executable).with_name('guni' + 'corn')
    with (tmp_path / 'server.log').open('w') as log:
        process = subprocess.Popen([str(program), '-c', config, 'test_app:app'],
                                   cwd=repo, env=env, stdout=log, stderr=log)
        try:
            _wait_for_health(base + '/health')
            old = _worker_pids(process.pid)
            assert len(old) == 1
            left, right = tmp_path / 'left.pdf', tmp_path / 'right.pdf'
            _make_pdf(left, 'Before')
            _make_pdf(right, 'After')
            release.touch()
            status, body = _multipart_compare(port, left, right, route='/api/jobs')
            assert status == 202
            prior = json.loads(body)
            prior_path = base + '/api/jobs/' + prior['job']['job_id']
            prior_headers = {'X-Job-Token': prior['job_token']}
            prior_state = tmp_path / 'jobs' / prior['job']['job_id'] / 'state.json'
            until(lambda: json.loads(prior_state.read_text())['status'] == 'completed')
            release.unlink()
            started.unlink()
            status, body = _multipart_compare(port, left, right, route='/api/jobs')
            assert status == 202
            accepted = json.loads(body)
            job_id = accepted['job']['job_id']
            until(started.exists)
            state = tmp_path / 'jobs' / job_id / 'state.json'
            assert json.loads(state.read_text())['status'] == 'running'
            process.send_signal(signal.SIGHUP)
            until(lambda: bool(_worker_pids(process.pid) - old))
            old_pid = next(iter(old))
            until(lambda: f'Worker exiting (pid: {old_pid})' in (tmp_path / 'server.log').read_text())
            path = base + '/api/jobs/' + job_id
            headers = {'X-Job-Token': accepted['job_token']}
            assert _wait_for_health(base + '/health', timeout=2)['status'] == 'ok'
            with urllib.request.urlopen(urllib.request.Request(path, headers=headers), timeout=2) as response:
                assert json.load(response)['job']['status'] == 'running'
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(path, timeout=2)
            assert exc.value.code == 403
            with urllib.request.urlopen(urllib.request.Request(prior_path + '/result', headers=prior_headers), timeout=2) as response:
                assert b'data-compare-slider' in response.read()
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(prior_path + '/result', timeout=2)
            assert exc.value.code == 403
            denied, _ = _multipart_compare(port, left, right, route='/api/jobs', timeout=2)
            assert denied == 503
            assert old_pid in _worker_pids(process.pid) and not release.exists()
            release.touch()
            until(lambda: not (_worker_pids(process.pid) & old))
            _wait_for_health(base + '/health')
            with urllib.request.urlopen(urllib.request.Request(path, headers=headers), timeout=5) as response:
                assert json.load(response)['job']['status'] == 'completed'
            with urllib.request.urlopen(urllib.request.Request(path + '/result', headers=headers), timeout=5) as response:
                assert b'data-compare-slider' in response.read()
        finally:
            release.touch()
            process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def test_corrupt_metrics_do_not_break_home_or_job_lifecycle(tmp_path, monkeypatch, caplog):
    import io

    from app import _job_manager, app

    metrics = tmp_path / 'metrics.json'
    metrics.write_bytes(b'{broken')
    for key, path in {
        'USAGE_METRICS_PATH': metrics,
        'RESULT_ARTIFACT_ROOT': tmp_path / 'artifacts',
        'COMPARISON_JOB_ROOT': tmp_path / 'jobs',
    }.items():
        monkeypatch.setitem(app.config, key, str(path))
    left, right = tmp_path / 'left.pdf', tmp_path / 'right.pdf'
    _make_pdf(left, 'Before')
    _make_pdf(right, 'After')
    manager = _job_manager()
    try:
        client = app.test_client()
        home = client.get('/')
        posted = client.post('/api/jobs', data={
            'pdf1': (io.BytesIO(left.read_bytes()), left.name),
            'pdf2': (io.BytesIO(right.read_bytes()), right.name),
        })
        assert home.status_code == 200 and b'data-usage-comparisons' in home.data
        assert posted.status_code == 202
        accepted = posted.get_json()
        path = '/api/jobs/' + accepted['job']['job_id']
        headers = {'X-Job-Token': accepted['job_token']}
        assert manager.wait_until_idle(8)
        result = client.get(path + '/result', headers=headers)
        assert result.status_code == 200 and b'data-compare-slider' in result.data
        assert client.get('/not-a-route').status_code == 404
        assert metrics.read_bytes() == b'{broken'
        assert 'usage_metrics_failed' in caplog.text
    finally:
        manager.shutdown()
