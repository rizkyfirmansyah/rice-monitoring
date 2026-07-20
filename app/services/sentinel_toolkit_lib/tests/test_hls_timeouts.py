import time

import pytest

from app.services.hls_download import _call_with_timeout, _split_iso_date_range


def test_split_iso_date_range_weekly_chunks():
    windows = _split_iso_date_range("2023-01-01", "2023-06-30", 7)
    assert len(windows) == 26
    assert windows[0] == ("2023-01-01", "2023-01-07")
    assert windows[8] == ("2023-02-26", "2023-03-04")


def test_call_with_timeout_returns_value():
    assert _call_with_timeout(lambda: 42, timeout_sec=5, label="fast") == 42


def test_call_with_timeout_raises_on_slow_call():
    def slow():
        time.sleep(2)
        return 1

    with pytest.raises(TimeoutError, match="slow op"):
        _call_with_timeout(slow, timeout_sec=1, label="slow op")
