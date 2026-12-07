import json

import pytest
from flask import Flask

import usage_metrics


def test_failed_replace_preserves_previous_metrics(tmp_path, monkeypatch):
    app = Flask(__name__)
    path = tmp_path / 'metrics.json'
    app.config['USAGE_METRICS_PATH'] = str(path)
    usage_metrics.record_comparison(app, 'one')
    before = path.read_bytes()

    def fail(_source, _target):
        raise OSError('simulated replace failure')

    with monkeypatch.context() as m:
        m.setattr(usage_metrics.os, 'replace', fail)
        with pytest.raises(OSError, match='simulated'):
            usage_metrics.record_comparison(app, 'two')
    assert path.read_bytes() == before
    assert set(tmp_path.iterdir()) <= {path, tmp_path / '.metrics.json.lock'}
    assert usage_metrics.record_comparison(app, 'two')['comparisons'] == 2


def test_corrupt_metrics_are_not_overwritten(tmp_path):
    app = Flask(__name__)
    path = tmp_path / 'metrics.json'
    app.config['USAGE_METRICS_PATH'] = str(path)
    path.write_bytes(b'{broken')
    with pytest.raises(json.JSONDecodeError):
        usage_metrics.record_comparison(app, 'one')
    assert path.read_bytes() == b'{broken'
