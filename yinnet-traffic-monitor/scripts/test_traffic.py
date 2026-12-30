import io
import json
import os
import secrets
import stat
import sys
import tempfile
import time
import unittest
import warnings
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import traffic


SAMPLE = {"bwlimit": 1024000, "bwusage": 920294, "percent": 89.87}


def payload(data):
    return json.dumps({"status": "success", "data": data})


class TrafficTests(unittest.TestCase):
    def replace(self, obj, name, *args, **kwargs):
        change = patch.object(obj, name, *args, **kwargs)
        self.addCleanup(change.stop)
        return change.start()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).absolute()
        self.replace(Path, "home", return_value=home)
        self.folder = home / ".config" / "yinnet"
        self.file = self.folder / "credentials.json"
        self.sid = str(secrets.randbelow(999999) + 1)
        self.env = {"YINNET_SERVICE_ID": self.sid}
        self.replace(os, "environ", self.env)
        self.https = self.replace(traffic.http.client, "HTTPSConnection")
        self.tls = self.replace(traffic.ssl, "create_default_context")
        self.prompt = self.replace(traffic.getpass, "getpass")
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.headers = {"Content-Type": "text/html"}
        self.response.read.return_value = payload(SAMPLE).encode()
        self.agent = secrets.token_hex()
        self.fields = {key: secrets.token_hex() for key in traffic.REQUIRED}
        self.cookie = "; ".join(f"{k}={v}" for k, v in self.fields.items())
        self.auth = {"YINNET_COOKIE": self.cookie, "YINNET_USER_AGENT": self.agent}
        self.url = "https://www.yin-net.com/clientarea.php?action=productdetails&id=" + self.sid

    def cli(self, *args, raw="", tty=False, ok=True):
        stdin, out, err = io.StringIO(raw), io.StringIO(), io.StringIO()
        stdin.isatty = err.isatty = lambda: tty
        with patch.multiple(sys, stdin=stdin, stdout=out, stderr=err):
            code = traffic.main(list(args))
        output, errors = out.getvalue(), err.getvalue()
        for private in [self.agent, *self.fields.values()]:
            self.assertNotIn(private, output + errors)
        self.assertEqual(code == 0, ok, errors)
        if ok:
            self.assertEqual(errors, "")
            return output
        if "--configure" in args:
            self.assertEqual(output, "")
            self.assertTrue(errors)
            return errors
        self.assertEqual(errors, "")
        if "--json" in args:
            return json.loads(output)["error"]
        self.assertTrue(output.startswith("[YINNET 查询失败]"))
        return output

    def test_offline_fixture(self):
        login = self.replace(traffic, "login")
        raw = payload(SAMPLE)
        result = json.loads(self.cli("--stdin", "--json", raw=raw))
        self.assertEqual(result["service_id"], self.sid)
        self.assertEqual(result["total_gb"], 1000)
        self.assertEqual(result["used_gb"], 898.72)
        self.assertEqual(result["percent"], 89.87)
        self.assertEqual(result["remaining_gb"], 101.28)
        self.assertTrue(result["alert"])
        text = self.cli("--stdin", raw=raw)
        self.assertTrue(text.startswith("[流量预警]"))
        for part in ("限速", "流量包", "898.72 / 1000.00 GB", "89.87%", "101.28 GB", "+08:00"):
            self.assertIn(part, text)
        self.cli("--stdin", raw=raw, tty=True, ok=False)
        login.assert_not_called()
        self.https.assert_not_called()

    def test_reset_boundaries(self):
        for today, day, expected in [
            ("2024-02-09", 10, "2024-02-10"), ("2024-02-10", 10, "2024-03-10"),
            ("2024-01-31", 31, "2024-02-29"), ("2024-02-29", 31, "2024-03-31"),
            ("2025-02-27", 31, "2025-02-28"), ("2025-02-28", 31, "2025-03-31"),
            ("2025-12-31", 1, "2026-01-01"),
        ]:
            self.assertEqual(traffic.next_reset(date.fromisoformat(today), day).isoformat(), expected)
        now = datetime(2024, 2, 9, 16, tzinfo=timezone.utc)
        result = traffic.report(payload(SAMPLE), traffic.settings(), now)
        self.assertEqual(result["timestamp"], "2024-02-10T00:00:00+08:00")
        self.assertEqual(result["days_left"], 29)
        self.assertEqual(result["daily_available_gb"], 3.49)

    def test_raw_alert_thresholds_and_overage(self):
        def check(**values):
            raw = payload(dict(SAMPLE, **values))
            return json.loads(self.cli("--json", "--stdin", raw=raw))

        self.assertTrue(check(bwusage=0, percent=85)["alert"])
        self.assertTrue(check(bwusage=850 * 1024, percent=0)["alert"])
        result = check(bwusage=850 * 1024 - 1, percent=84.9999)
        self.assertEqual((result["percent"], result["remaining_gb"]), (85, 150))
        self.assertFalse(result["alert"])
        raw = payload({"bwlimit": 102400, "bwusage": 153600})
        over = json.loads(self.cli("--stdin", "--json", raw=raw))
        self.assertEqual((over["percent"], over["remaining_gb"]), (150, -50))
        self.assertEqual(over["daily_available_gb"], round(-50 / over["days_left"], 2))

    def test_invalid_data(self):
        for key in SAMPLE:
            for bad in (None, False, "", "bad", [], -1, float("nan"), float("inf")):
                self.cli("--stdin", raw=payload(dict(SAMPLE, **{key: bad})), ok=False)
        for raw in ("", "{}", "null", "[]", payload({}), payload(None),
                    payload(dict(SAMPLE, bwlimit=0)), payload({"bwlimit": 1}),
                    payload(dict(SAMPLE, extra=float("nan")))):
            self.cli("--stdin", raw=raw, ok=False)
        self.https.assert_not_called()

    def test_config_precedence_and_labels(self):
        self.folder.mkdir(parents=True)
        name, host = secrets.token_hex(), secrets.token_hex()
        local = dict(YINNET_SERVICE_ID=int(self.sid), YINNET_SERVICE_NAME=name,
                     YINNET_HOSTNAME=host, YINNET_RESET_DAY=31,
                     YINNET_WARN_PERCENT=95, YINNET_WARN_REMAINING_GB=10)
        config = self.folder / "config.json"
        config.write_text(json.dumps(local))
        self.env.clear()
        settings = traffic.settings()
        self.assertEqual((settings["service_id"], settings["reset_day"]), (self.sid, 31))
        self.assertIn(host, self.cli("--stdin", raw=payload(SAMPLE)))
        self.env["YINNET_SERVICE_ID"] = self.sid
        self.assertEqual(traffic.settings()["service_name"], name)
        self.env.update(YINNET_SERVICE_ID=str(int(self.sid) + 1), YINNET_RESET_DAY="5",
                        YINNET_WARN_PERCENT="90.5", YINNET_WARN_REMAINING_GB="0")
        settings = traffic.settings()
        self.assertEqual((settings["service_name"], settings["hostname"]), ("", ""))
        self.assertEqual((settings["reset_day"], settings["warn_percent"], settings["warn_gb"]),
                         (5, 90.5, 0))
        self.env.update(YINNET_SERVICE_NAME=host, YINNET_HOSTNAME=name)
        self.assertEqual(traffic.settings()["hostname"], name)
        self.assertFalse(json.loads(self.cli("--stdin", "--json", raw=payload(SAMPLE)))["alert"])
        config.write_text("[]")
        self.cli("--stdin", raw=payload(SAMPLE), ok=False)

    def test_invalid_options(self):
        self.env.clear()
        self.cli("--stdin", raw=payload(SAMPLE), ok=False)
        for key, invalid in [
            ("YINNET_SERVICE_ID", ["", "0", "-1", "1.2", "2&x", "３", "1\n"]),
            ("YINNET_RESET_DAY", ["0", "32", "1.1"]),
            ("YINNET_WARN_PERCENT", ["NaN", "-1", "inf"]),
            ("YINNET_WARN_REMAINING_GB", ["", "-1", "Infinity"]),
        ]:
            for value in invalid:
                self.env.clear()
                self.env.update(self.auth, YINNET_SERVICE_ID=self.sid)
                self.env[key] = value
                self.cli(ok=False)
        self.https.assert_not_called()

    def test_exact_https_request(self):
        self.env.update(self.auth)
        ns = time.time_ns()
        self.replace(time, "time_ns", return_value=ns)
        self.cli("--json")
        self.tls.assert_called_once_with()
        self.https.assert_called_once_with("www.yin-net.com", timeout=15, context=self.tls.return_value)
        path = self.url.split(".com")[1] + "&ac=traffictotal&request_time=" + str(ns // 1000000)
        self.assertRegex(path, r"request_time=[0-9]{13}$")
        self.conn.request.assert_called_once_with("GET", path, headers={
            "Accept": "application/json, text/plain, */*", "Referer": self.url + "&tpl=index",
            "User-Agent": self.agent, "Cookie": self.cookie})
        self.conn.close.assert_called_once_with()

    def test_fail_once_without_disclosing_response_or_exception(self):
        self.env.update(self.auth)
        for status, body in [(302, ""), (403, ""), (500, ""), (200, "<html>登录</html>"),
                             (200, "Cloudflare"), (200, self.cookie),
                             (200, json.dumps({"status": "error", "message": self.agent})),
                             (200, None)]:
            self.https.reset_mock()
            self.response.status = status
            if body is None:
                self.conn.getresponse.side_effect = OSError(self.cookie)
            else:
                self.response.read.return_value = (body or self.cookie).encode()
            error = self.cli("--json", ok=False)
            for hint in (self.url, "重新登录", "YINNET_COOKIE", "YINNET_USER_AGENT"):
                self.assertIn(hint, error)
            self.https.assert_called_once()
            self.conn.request.assert_called_once()
            self.conn.close.assert_called_once()

    def save(self):
        self.prompt.side_effect = [self.agent, self.cookie]
        self.cli("--configure", tty=True)

    def test_configure_and_login_sources(self):
        self.save()
        self.assertEqual(self.prompt.call_count, 2)
        self.https.assert_not_called()
        self.assertEqual(stat.S_IMODE(self.folder.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(json.loads(self.file.read_text()), self.auth)
        self.cli()
        self.https.reset_mock()
        for key, value in self.auth.items():
            self.env[key] = value
            self.cli(ok=False)
            del self.env[key]
        self.file.write_text(json.dumps({k.lower(): v for k, v in self.auth.items()}))
        self.cli(ok=False)
        self.https.assert_not_called()
        self.env.update(self.auth)
        self.cli()

    def test_reject_invalid_headers(self):
        self.env.update(self.auth)
        for key, value in self.auth.items():
            for bad in ("", "  ", value + "\r\n", value + "\x00", value + "\n" + self.agent):
                self.env[key] = bad
                self.cli(ok=False)
            self.env[key] = value
        for key, value in self.fields.items():
            for bad in (self.cookie.replace(value, ""), self.cookie.replace(key, key.lower() + "_")):
                self.env["YINNET_COOKIE"] = bad
                self.cli(ok=False)
        self.https.assert_not_called()

    def test_configure_no_echo_fallback_and_atomic_failure(self):
        self.cli("--configure", ok=False)
        self.cli("--configure", "--stdin", tty=True, ok=False)
        self.prompt.assert_not_called()

        def fallback(prompt):
            warnings.warn(self.agent, traffic.getpass.GetPassWarning)
            self.fail("不应回退到回显输入")

        self.prompt.side_effect = fallback
        self.cli("--configure", tty=True, ok=False)
        self.assertEqual(self.prompt.call_count, 1)
        self.prompt.side_effect = [self.agent, ""]
        self.cli("--configure", tty=True, ok=False)
        self.assertFalse(self.file.exists())
        self.save()
        self.replace(os, "replace", side_effect=OSError(self.agent))
        self.prompt.side_effect = [secrets.token_hex(), self.cookie]
        self.cli("--configure", tty=True, ok=False)
        self.assertEqual(json.loads(self.file.read_text()), self.auth)
        self.assertEqual(list(self.folder.iterdir()), [self.file])
        self.https.assert_not_called()

    def test_reject_unsafe_credentials_on_read_and_write(self):
        def reject():
            self.cli(ok=False)
            self.prompt.side_effect = [self.agent, self.cookie]
            self.cli("--configure", tty=True, ok=False)
            self.https.assert_not_called()

        self.save()
        with patch.object(os, "getuid", return_value=os.getuid() + 1):
            reject()
        self.file.chmod(0o640)
        reject()
        self.file.chmod(0o600)
        self.folder.chmod(0o755)
        reject()
        self.folder.chmod(0o700)
        moved = self.file.rename(self.folder / "moved")
        self.file.symlink_to(moved)
        reject()
        self.file.unlink()
        moved.rename(self.file)
        moved = self.folder.rename(self.folder.with_name("moved"))
        self.folder.symlink_to(moved, target_is_directory=True)
        reject()


if __name__ == "__main__":
    unittest.main()
