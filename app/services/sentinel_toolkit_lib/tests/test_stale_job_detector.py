from datetime import datetime, timedelta
from types import SimpleNamespace

from app.config import settings
from app.database import JobStatus
from app.stale_job_detector import _job_last_activity, _no_log_threshold_minutes, scan_and_fail_stale_jobs


def test_no_log_threshold_sentinel_download():
    assert _no_log_threshold_minutes("sentinel_download") == int(
        settings.STALE_JOB_NO_LOG_MINUTES_SENTINEL_DOWNLOAD
    )


def test_job_last_activity_prefers_latest_log():
    started = datetime(2026, 1, 1, 10, 0, 0)
    logged = datetime(2026, 1, 1, 10, 30, 0)
    job = SimpleNamespace(started_at=started, created_at=started)
    assert _job_last_activity(job, logged) == logged


def test_job_last_activity_falls_back_to_started_at():
    started = datetime(2026, 1, 1, 10, 0, 0)
    job = SimpleNamespace(started_at=started, created_at=started)
    assert _job_last_activity(job, None) == started


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._rows)

    def count(self):
        return len(self._rows)

    def scalar(self):
        return None


class _FakeSession:
    def __init__(self, jobs):
        self._jobs = jobs
        self.committed = False

    def query(self, model):
        if getattr(model, "__name__", "") == "Job":
            return _FakeQuery(self._jobs)
        if getattr(model, "__name__", "") == "PipelineExecution":
            return _FakeQuery([])
        return _FakeQuery([])

    def add(self, obj):
        return None

    def commit(self):
        self.committed = True


def test_scan_dry_run_flags_idle_running_job(monkeypatch):
    monkeypatch.setattr(settings, "STALE_JOB_START_GRACE_MINUTES", 0)
    monkeypatch.setattr(settings, "STALE_JOB_NO_LOG_MINUTES_SENTINEL_DOWNLOAD", 15)
    monkeypatch.setattr(settings, "STALE_JOB_PENDING_MINUTES", 0)

    old = datetime.utcnow() - timedelta(minutes=60)
    job = SimpleNamespace(
        id=99,
        job_type="sentinel_download",
        status=JobStatus.RUNNING,
        started_at=old,
        created_at=old,
        pipeline_id=None,
        error_message=None,
        completed_at=None,
    )
    db = _FakeSession([job])

    def _no_log(db_, job_id):
        return None

    monkeypatch.setattr("app.stale_job_detector._last_log_timestamp", _no_log)

    result = scan_and_fail_stale_jobs(db, dry_run=True)
    assert result.scanned_running == 1
    assert len(result.failed) == 1
    assert result.failed[0].job_id == 99
    assert job.status == JobStatus.RUNNING
