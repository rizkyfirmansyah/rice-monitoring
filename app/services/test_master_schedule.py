"""Unit tests for master pipeline sync checkpoint helpers."""

import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.services.master_schedule import (
    advance_year_month_window,
    compute_next_run_after_success,
    build_sync_scope_from_request,
    build_checkpoint,
    request_kwargs_from_checkpoint,
)


class _FakeReq:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class TestAdvanceYearMonthWindow(unittest.TestCase):
    def test_advance_may_june_to_july(self):
        years, months = advance_year_month_window([2026], [5, 6])
        self.assertEqual(years, [2026])
        self.assertEqual(months, [7])

    def test_advance_december_rolls_year(self):
        years, months = advance_year_month_window([2026], [12])
        self.assertEqual(years, [2027])
        self.assertEqual(months, [1])

    def test_advance_single_july(self):
        years, months = advance_year_month_window([2026], [7])
        self.assertEqual(years, [2026])
        self.assertEqual(months, [8])


class TestComputeNextRun(unittest.TestCase):
    def test_adds_interval_at_wall_clock(self):
        tz = ZoneInfo("Asia/Jakarta")
        last = datetime(2026, 7, 30, 15, 0, 0, tzinfo=tz)
        nxt = compute_next_run_after_success(
            last_successful_sync_at=last,
            interval_days=30,
            hour=1,
            minute=0,
            tz_name="Asia/Jakarta",
            now=last,
        )
        self.assertIsNotNone(nxt.tzinfo)
        local = nxt.astimezone(tz)
        self.assertEqual(local.hour, 1)
        self.assertEqual(local.minute, 0)
        self.assertEqual(local.date(), last.date() + timedelta(days=30))

    def test_bumps_when_already_past(self):
        tz = ZoneInfo("UTC")
        last = datetime(2026, 1, 1, 0, 0, 0, tzinfo=tz)
        now = datetime(2026, 3, 1, 12, 0, 0, tzinfo=tz)
        nxt = compute_next_run_after_success(
            last_successful_sync_at=last,
            interval_days=30,
            hour=1,
            minute=0,
            tz_name="UTC",
            now=now,
        )
        self.assertGreater(nxt, now)
        self.assertEqual(nxt.hour, 1)
        self.assertEqual(nxt.minute, 0)


class TestCheckpointPayload(unittest.TestCase):
    def test_request_kwargs_advances_window_and_keeps_aoi(self):
        cp = {
            "aoi": ["Kota Denpasar"],
            "years": [2026],
            "months": [7],
            "collection": ["s1", "HLSS30", "HLSL30", "s2"],
            "s2_l2a_ndvi_enabled": True,
            "include_training": True,
            "frequency": 30,
        }
        kwargs = request_kwargs_from_checkpoint(cp, advance_window=True)
        self.assertEqual(kwargs["aoi"], ["Kota Denpasar"])
        self.assertEqual(kwargs["years"], [2026])
        self.assertEqual(kwargs["months"], [8])
        self.assertEqual(kwargs["collection"], ["s1", "HLSS30", "HLSL30", "s2"])
        self.assertTrue(kwargs["s2_l2a_ndvi_enabled"])
        self.assertTrue(kwargs["include_training"])

    def test_build_checkpoint_includes_timestamp_and_source(self):
        req = _FakeReq(
            aoi=["Tabanan"],
            years=[2026],
            months=[6],
            collection=["s1"],
            frequency=15,
            include_training=False,
            phenology_processing_enabled=False,
            hls_preprocessing_enabled=True,
            s2_l2a_ndvi_enabled=False,
        )
        scope = build_sync_scope_from_request(req)
        cp = build_checkpoint(
            sync_scope=scope,
            pipeline_id=42,
            source="manual",
            last_successful_sync_at=datetime(2026, 7, 30, 10, 0, 0),
        )
        self.assertEqual(cp["pipeline_id"], 42)
        self.assertEqual(cp["source"], "manual")
        self.assertEqual(cp["aoi"], ["Tabanan"])
        self.assertEqual(cp["months"], [6])
        self.assertIn("last_successful_sync_at", cp)


if __name__ == "__main__":
    unittest.main()
