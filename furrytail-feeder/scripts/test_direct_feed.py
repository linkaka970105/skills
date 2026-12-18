#!/usr/bin/env python3
"""Focused offline tests for supervised direct feeding."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ft  # noqa: E402


class CliTests(unittest.TestCase):
    def run_cli(self, *argv: str):
        api = mock.Mock()
        api.feed.return_value = {"ok": True, "copies": 1, "before_g": 10}
        api.weigh.return_value = 23
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(ft, "FeederAPI", return_value=api), \
             mock.patch.object(ft.time, "sleep"), \
             contextlib.redirect_stdout(stdout), \
             contextlib.redirect_stderr(stderr):
            rc = ft.main(list(argv))
        return rc, api, stdout.getvalue(), stderr.getvalue()

    def test_direct_feed_requires_count_and_yes_and_keeps_normal_limit(self):
        for argv in (("direct-feed", "--yes"), ("direct-feed", "0", "--yes"),
                     ("direct-feed", "4", "--yes"), ("direct-feed", "3"),
                     ("feed", "3", "--yes"), ("direct-feed", "1")):
            with self.subTest(argv=argv):
                rc, api, _out, _err = self.run_cli(*argv)
                self.assertEqual(2, rc)
                api.feed.assert_not_called()

    def test_direct_feed_reuses_feed_once_without_force(self):
        rc, api, out, _err = self.run_cli("direct-feed", "1", "--yes")
        self.assertEqual(0, rc)
        api.feed.assert_called_once_with(1, direct=True)
        self.assertEqual(13, json.loads(out)["delta_g"])

    def test_feed_dry_run_previews_even_with_yes(self):
        for command, n in (("feed", 1), ("feed", 2), ("direct-feed", 1),
                           ("direct-feed", 2), ("direct-feed", 3)):
            with self.subTest(command=command, n=n):
                rc, api, out, _err = self.run_cli(command, str(n), "--dry-run", "--yes")
                self.assertEqual(0, rc)
                api.feed.assert_not_called()
                preview = json.loads(out)
                self.assertTrue(preview["dry_run"])
                self.assertEqual(n, preview["copies"])
                self.assertEqual(13 * n, preview["estimated_g"])
                self.assertFalse(preview["write"])


class SafetyTests(unittest.TestCase):
    def api(self):
        return ft.FeederAPI(token="offline-test-token", device_id="test-device")

    def test_projected_weight_message_and_limit(self):
        api = self.api()
        with mock.patch.object(api, "state", return_value={
            "online": 1, "fix": 0, "work": 0, "food": 1,
        }), mock.patch.object(api, "weigh", return_value=70):
            blockers = api.blockers(1)
        self.assertEqual(1, len(blockers))
        self.assertIn("预计出粮后", blockers[0])
        self.assertIn("83", blockers[0])
        self.assertIn("80", blockers[0])

    def test_weight_check_fails_closed(self):
        api = self.api()
        with mock.patch.object(api, "state", return_value={
            "online": 1, "fix": 0, "work": 0, "food": 1,
        }), mock.patch.object(api, "weigh", side_effect=ft.ApiError(None, {"message": "no weight"})):
            with self.assertRaises(ft.ApiError):
                api.blockers(1)

    def test_count_and_full_bowl_checked_before_post(self):
        api = self.api()
        healthy = {"online": 1, "food": 1, "fix": 0, "work": 0}
        with mock.patch.object(api, "_acquire", return_value=True), \
             mock.patch.object(api, "_release"), mock.patch.object(api, "_data") as post, \
             mock.patch.object(api, "state", return_value=healthy), \
             mock.patch.object(api, "weigh", return_value=42):
            self.assertIn("REFUSED", api.feed(3)["error"])
            self.assertIn("REFUSED", api.feed(4, direct=True)["error"])
            self.assertIn("BOWL_FULL", api.feed(3, direct=True)["error"])
            post.assert_not_called()

    def test_manual_three_single_write_then_cooldown(self):
        api = self.api()
        healthy = {"online": 1, "food": 1, "fix": 0, "work": 0}
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(ft, "FeederAPI", return_value=api))
            stack.enter_context(mock.patch.object(ft.time, "sleep"))
            stack.enter_context(mock.patch.object(api, "_acquire", return_value=True))
            release = stack.enter_context(mock.patch.object(api, "_release"))
            stack.enter_context(mock.patch.object(ft, "LAST_FEED_PATH"))
            stack.enter_context(mock.patch.object(api, "_last_feed_age", side_effect=[None, 1]))
            stack.enter_context(mock.patch.object(api, "state", return_value=healthy))
            stack.enter_context(mock.patch.object(api, "weigh", side_effect=[-5, 34, 34]))
            post = stack.enter_context(mock.patch.object(api, "_data", return_value=True))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(0, ft.main(["direct-feed", "3", "--yes"]))
                self.assertEqual(1, ft.main(["direct-feed", "3", "--yes"]))
            self.assertIn("COOLDOWN", out.getvalue())
            self.assertEqual(2, release.call_count)
            post.assert_called_once_with("POST", "/provider-feeder-v2/feed/log/item/manual",
                                         {"copies": "3", "deviceId": "test-device"})

    def test_unknown_health_fields_fail_closed(self):
        api = self.api()
        with mock.patch.object(api, "state", return_value={}), \
             mock.patch.object(api, "weigh", return_value=0):
            blockers = api.blockers(1)
        self.assertEqual(4, len(blockers))


if __name__ == "__main__":
    unittest.main()
