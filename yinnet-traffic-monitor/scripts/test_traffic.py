import io
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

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
        self.node = self.replace(subprocess, "run")
        self.access = self.replace(os, "access", return_value=True)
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

    def test_browser_precedence(self):
        self.assertFalse(traffic.settings()["use_browser"])
        self.env["YINNET_USE_BROWSER"] = "1"
        self.cli("--stdin", raw=payload(SAMPLE))
        self.save()
        self.node.assert_not_called()
        self.https.assert_not_called()
        config = self.folder / "config.json"
        config.write_text('{"YINNET_USE_BROWSER":1}')
        self.env["YINNET_USE_BROWSER"] = "0"
        self.cli()
        self.https.assert_called_once()
        self.https.reset_mock()
        del self.env["YINNET_USE_BROWSER"]
        self.assertTrue(traffic.settings()["use_browser"])
        for key in self.auth:
            self.env[key] = ""
            self.cli(ok=False)
            del self.env[key]
        self.https.assert_not_called()
        self.env.update(self.auth)
        self.cli()
        self.https.assert_called_once()
        self.assertEqual(self.conn.request.call_args.kwargs["headers"]["User-Agent"], self.agent)
        self.env.update(YINNET_USER_AGENT=self.agent, USER_AGENT="")
        self.cli()
        self.assertEqual(self.https.call_count, 2)
        self.node.assert_not_called()
        self.access.assert_not_called()

    def enable_browser(self):
        self.replace(sys, "platform", "darwin")
        self.env.update(YINNET_USE_BROWSER="1", NODE_OPTIONS=self.agent, DEBUG=self.cookie)
        return self.replace(traffic, "login")

    def test_private_browser_query(self):
        login = self.enable_browser()
        read = self.replace(traffic, "read_settings", return_value={})
        self.access.side_effect = [False, True]

        def reply(cmd, *, pass_fds, env, stdin, stdout, stderr, timeout, check):
            self.assertEqual(cmd, ["/opt/homebrew/bin/node", str(Path(traffic.__file__).with_name("browser.cjs"))])
            self.assertEqual((stdin, stdout, stderr), (subprocess.DEVNULL,) * 3)
            self.assertTrue(check and timeout > 0)
            writer, = pass_fds
            self.assertEqual(env, {"YINNET_SERVICE_ID": self.sid, "YINNET_RESULT_FD": str(writer)})
            os.write(writer, b'{"bwlimit":2048,"bwusage":512}')

        self.node.side_effect = reply
        result = json.loads(self.cli("--json", raw=self.cookie))
        self.assertEqual((result["total_gb"], result["percent"]), (2, 25))
        self.assertEqual([call.args for call in self.access.call_args_list],
                         [("/usr/local/bin/node", os.X_OK), ("/opt/homebrew/bin/node", os.X_OK)])
        read.assert_called_once_with("config.json")
        login.assert_not_called()
        self.node.assert_called_once()
        self.https.assert_not_called()

    def test_browser_failure_never_falls_back(self):
        login = self.enable_browser()
        for code, hint in [(20, "正在使用"), (21, "登录"), (1, "0700")]:
            self.node.reset_mock()
            self.node.side_effect = subprocess.CalledProcessError(code, self.cookie, stderr=self.agent)
            error = self.cli("--json", ok=False)
            self.assertIn(hint, error)
            self.assertIn("~/.config/yinnet/chrome-profile", error)
            if code in (20, 21):
                self.assertIn("只关闭该专用实例", error)
            self.assertNotIn("YINNET_COOKIE", error)
            self.node.assert_called_once()
        self.node.reset_mock()
        self.node.side_effect = subprocess.TimeoutExpired(self.agent, 60)
        self.cli(ok=False)
        self.node.assert_called_once()
        self.node.reset_mock()
        self.access.return_value = False
        self.cli(ok=False)
        self.access.return_value = True
        with patch.object(sys, "platform", "linux"):
            self.cli(ok=False)
        self.node.assert_not_called()
        login.assert_not_called()
        self.https.assert_not_called()

    def test_browser_pipe_rejects_invalid_or_extra_data(self):
        self.enable_browser()
        for data in ({}, dict(SAMPLE, extra=self.cookie), dict(SAMPLE, bwusage="0"),
                     dict(SAMPLE, bwlimit=0), dict(SAMPLE, percent=False),
                     dict(SAMPLE, percent=-1), dict(SAMPLE, percent=float("inf"))):
            self.node.side_effect = lambda *args, **kw: os.write(
                kw["pass_fds"][0], json.dumps(data).encode())
            self.cli("--json", ok=False)
        self.https.assert_not_called()

    def enable_resident(self):
        self.replace(sys, "platform", "darwin")
        self.folder.mkdir(mode=0o700, parents=True)
        self.env.update(self.auth, YINNET_USE_BROWSER="1")
        self.login = self.replace(traffic, "login")
        self.socket = self.replace(traffic.socket, "socket")
        self.client = self.socket.return_value.__enter__.return_value
        self.endpoint = Mock(st_mode=stat.S_IFSOCK | 0o600, st_uid=os.getuid(), st_nlink=1)
        real_stat = os.stat

        def fixture(name, *args, **kwargs):
            if name == "resident.sock":
                self.assertIn("dir_fd", kwargs)
                self.assertFalse(kwargs["follow_symlinks"])
                return self.endpoint
            return real_stat(name, *args, **kwargs)

        self.replace(os, "stat", side_effect=fixture)
        self.addCleanup(self.login.assert_not_called)
        self.addCleanup(self.https.assert_not_called)
        self.addCleanup(self.node.assert_not_called)

    def test_resident_mode_precedence_and_timeout(self):
        self.assertFalse(traffic.settings()["use_resident"])
        self.enable_resident()
        config = self.folder / "config.json"
        config.write_text(json.dumps(dict(YINNET_RESIDENT=1, YINNET_RESIDENT_TIMEOUT=12,
                                          YINNET_SERVICE_ID=int(self.sid))))
        self.env["YINNET_RESIDENT"] = "0"
        self.assertFalse(traffic.settings()["use_resident"])
        del self.env["YINNET_RESIDENT"]
        del self.env["YINNET_SERVICE_ID"]
        self.client.recv.side_effect = [b'{"bwlimit":2048,', b'"bwusage":512}\n']
        result = json.loads(self.cli("--json"))
        self.assertEqual((result["total_gb"], result["percent"]), (2, 25))
        self.socket.assert_called_once_with(traffic.socket.AF_UNIX, traffic.socket.SOCK_STREAM)
        self.client.connect.assert_called_once_with(str(self.folder / "resident.sock"))
        self.client.sendall.assert_called_once_with(f"query {self.sid}\n".encode())
        self.assertEqual(self.client.settimeout.call_args_list[0].args, (12,))
        self.assertTrue(all(0 < c.args[0] <= 12 for c in self.client.settimeout.call_args_list))
        self.socket.reset_mock()
        for timeout in ("0", "-1", "1.5", "61", "5\n", "NaN"):
            self.env.update(YINNET_RESIDENT="1", YINNET_RESIDENT_TIMEOUT=timeout)
            self.cli(ok=False)
        self.cli("--stdin", raw=payload(SAMPLE))
        self.socket.assert_not_called()

    def test_resident_offline_and_login_guidance(self):
        self.enable_resident()
        self.env["YINNET_RESIDENT"] = "1"
        self.client.connect.side_effect = FileNotFoundError(self.cookie)
        offline = self.cli("--json", ok=False)
        self.assertIn("常驻服务", offline)
        self.client.sendall.assert_not_called()
        self.client.connect.side_effect = None
        self.client.recv.return_value = b'{"error":"LOGIN"}\n'
        login = self.cli(ok=False)
        self.assertIn("手动登录", login)
        self.assertIn("login", login)
        self.client.sendall.assert_called_once()
        for error in (offline, login):
            self.assertIn("请勿退出专用 Chrome", error)
            self.assertNotIn(self.url, error)
            self.assertNotIn("COOKIE", error)

    def test_resident_rejects_unsafe_endpoint(self):
        self.enable_resident()
        self.env["YINNET_RESIDENT"] = "1"
        for key, value in [("st_uid", os.getuid() + 1), ("st_nlink", 2),
                           ("st_mode", stat.S_IFSOCK | 0o660), ("st_mode", stat.S_IFREG | 0o600),
                           ("st_mode", stat.S_IFLNK | 0o600)]:
            with patch.object(self.endpoint, key, value):
                self.cli(ok=False)
        with patch.object(sys, "platform", "linux"):
            self.cli(ok=False)
        self.folder.chmod(0o755)
        self.cli(ok=False)
        self.folder.chmod(0o700)
        moved = self.folder.rename(self.folder.with_name("moved"))
        self.folder.symlink_to(moved, target_is_directory=True)
        self.cli(ok=False)
        self.socket.assert_not_called()

    def test_resident_failures_are_bounded_and_private(self):
        self.enable_resident()
        self.env["YINNET_RESIDENT"] = "1"
        for raw in [b"", b"x" * 257, b"{}\n{}\n", b'{"bwusage":1, "bwlimit":2}\nextra',
                    b'{"status":"LOGIN"}\n', b'{"bwusage":1, "bwlimit":0}\n',
                    b'{"bwusage":true, "bwlimit":2}\n', b'{"bwusage":"1", "bwlimit":2}\n',
                    b'{"bwusage":NaN, "bwlimit":2}\n', b'{"bwusage":-1, "bwlimit":2}\n',
                    (json.dumps(dict(SAMPLE, extra=self.cookie)) + "\n").encode(),
                    (json.dumps({"error": self.agent}) + "\n").encode(), TimeoutError(self.agent)]:
            self.socket.reset_mock()
            self.client.recv.side_effect = [raw]
            self.cli("--json", ok=False)
            self.client.sendall.assert_called_once()
            self.client.recv.assert_called_once_with(257)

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


class BrowserHelperTests(unittest.TestCase):
    def test_resident_helper(self):
        result = subprocess.run(["node", "test_resident.cjs"], cwd=Path(__file__).parent,
                                env={"PATH": os.environ["PATH"]}, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(result.stdout + result.stderr, b"")

    def test_isolated_helper(self):
        # Only built-ins run in Node. The helper sees a mock filesystem and mock Chrome.
        script = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const source = require('node:fs').readFileSync('browser.cjs', 'utf8');
const home = '/mock', root = home + '/.config/yinnet', profile = root + '/chrome-profile';
const product = 'https://www.yin-net.com/clientarea.php?action=productdetails&id=007';
const url = product + '&ac=traffictotal&request_time=1700000000000';
const good = {status: 'success', data: {bwlimit: '2048', bwusage: 512, other: 'private'}};

async function run(opts = {}) {
  const seen = {launch: 0, close: 0, closedPages: 0, fetch: 0, abort: 0, read: 0, writes: []};
  const process = {platform: opts.platform || 'darwin', getuid: () => 42,
                   env: {YINNET_SERVICE_ID: opts.id ?? '007', YINNET_RESULT_FD: '9'}};
  const fs = {
    fstatSync: fd => ({isFIFO: () => fd === 9}),
    lstatSync(p) {
      if (p === profile + '/SingletonLock') return opts.lock ? {isSymbolicLink: () => true} : undefined;
      assert.equal(p, profile);
      return {isDirectory: () => !opts.link, mode: opts.mode ?? 0o40700, uid: opts.uid ?? 42};
    },
    realpathSync: p => opts.alias || p,
    writeSync: (fd, data) => seen.writes.push([fd, JSON.parse(data)]),
  };
  const frame = {};
  let handler;
  const page = {
    route: async (pattern, fn) => { seen.pattern = pattern; handler = fn; },
    close: async () => { seen.closedPages++; },
    mainFrame: () => frame,
    async goto(target) {
      seen.goto = target;
      const request = {method: () => 'GET', url: () => target, frame: () => frame,
                       isNavigationRequest: () => true, redirectedFrom: () => null};
      const quota = {url: () => url, isNavigationRequest: () => false, resourceType: () => 'fetch'};
      for (const changes of [{method: () => 'POST'}, {url: () => url + '&x=1'},
                             {frame: () => ({})}, {redirectedFrom: () => request}, {}, {},
                             {...quota,method: () => 'POST'}, {...quota,resourceType: () => 'script'}, quota, quota]) {
        await handler({request: () => ({...request, ...changes}),
          abort: async () => { seen.abort++; },
          fulfill: async () => { seen.local = true; },
          continue: async () => { seen.allowed = changes === quota; },
        });
      }
    },
    async evaluate(fn, arg) { return await fn(arg); },
  };
  const fetch = async (target, options) => {
    assert.equal(target, url); seen.fetch++; seen.options = options;
    if (opts.fail) throw Error('private');
    return {status: opts.status ?? 200, text: async () => {
      seen.read++; return opts.raw ?? JSON.stringify(good);
    }};
  };
  const chromium = {async launchPersistentContext(p, options) {
    seen.launch++;
    seen.profile = p;
    seen.launchOptions = options;
    return {
      newPage: async () => { if (opts.pageError) throw Error(); return page; },
      close: async () => { seen.close++; },
    };
  }};
  const modules = {'node:fs': fs, 'node:path': require('node:path').posix,
                   'node:os': {userInfo: () => ({homedir: home})},
                   [root + '/runtime/node_modules/playwright-core']: {chromium}};
  const module = {};
  await vm.runInNewContext(source, {process, Buffer, module, require: Object.assign(key => modules[key], {main: module}),
                                   fetch, location: {href:product+'&tpl=index'}, AbortSignal: {timeout:x=>x},
                                   Date: {now: () => opts.now ?? 1700000000000}});
  return JSON.parse(JSON.stringify({...seen, code: process.exitCode}));
}

(async () => {
  const s = await run();
  assert.deepEqual([s.code, s.launch, s.close, s.closedPages, s.fetch, s.abort, s.read], [0, 1, 1, 1, 1, 8, 1]);
  assert.equal(s.profile, profile);
  assert.equal(s.pattern, '**/*');
  assert.equal(s.allowed, true);
  assert.deepEqual(s.launchOptions, {channel: 'chrome', headless: false, args: ['--start-minimized'], chromiumSandbox: true,
    ignoreDefaultArgs: ['--use-mock-keychain', '--password-store=basic'],
    env: {HOME: home}, serviceWorkers: 'block',
    acceptDownloads: false, timeout: 15000});
  assert.equal(s.goto, product + '&tpl=index');
  assert.equal(s.local, true);
  assert.deepEqual(s.options, {method:'GET',credentials:'same-origin',mode:'same-origin',redirect:'error',
    referrer:product+'&tpl=index',headers:{Accept:'application/json, text/plain, */*'},signal:15000});
  assert.deepEqual(s.writes, [[9, {bwlimit: 2048, bwusage: 512}]]);
  const withPercent = percent => JSON.stringify({...good, data: {...good.data, percent}});
  assert.deepEqual((await run({raw: withPercent('25.5')})).writes,
                   [[9, {bwlimit: 2048, bwusage: 512, percent: 25.5}]]);
  for (const opts of [{platform: 'linux'}, {id: '0'}, {id: '1&x'}, {id: '1\n'},
                      {link: true}, {uid: 43}, {mode: 0o40750}, {alias: '/other'}, {lock: true}]) {
    const r = await run(opts);
    assert.deepEqual([r.code, r.launch, r.writes], [opts.lock ? 20 : 1, 0, []]);
  }
  for (const opts of [{now: 99}, {pageError: true}]) {
    const r = await run(opts);
    assert.deepEqual([r.code, r.close, r.fetch, r.writes], [1, 1, 0, []]);
  }
  for (const opts of [{status: 302}, {status: 403}, {status: 500}, {fail: true},
                      {raw: '<html>login</html>'}, {raw: JSON.stringify({...good, status: true})},
                      ...[null, true, -1, '', 'private', '1e9', {}].map(v => ({raw: withPercent(v)}))]) {
    const r = await run(opts);
    assert.deepEqual([r.code, r.close, r.closedPages, r.fetch, r.abort, r.writes], [21, 1, 1, 1, 8, []]);
    assert.equal(r.read, opts.raw ? 1 : 0);
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        result = subprocess.run(["node", "-e", script], cwd=Path(__file__).parent,
                                env={"PATH": os.environ["PATH"]}, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(result.stdout + result.stderr, b"")


if __name__ == "__main__":
    unittest.main()
