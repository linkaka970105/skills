#!/usr/bin/env python3
"""只读查询 YINNET 流量，或从标准输入生成同样的报告。"""

import calendar
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import getpass
import http.client
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import subprocess
import sys
import time
import warnings


HOST = "www.yin-net.com"
PRODUCT = "/clientarea.php?action=productdetails&id="
SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")
COOKIE, UA = "YINNET_COOKIE", "YINNET_USER_AGENT"
REQUIRED = {"WHMCSs3HoYIfY0yiV", "WHMCSlogin_auth_tk",
            "server_session_56f68899", "cf_clearance"}
CREDS = "credentials.json"
NODES = ("/usr/local/bin/node", "/opt/homebrew/bin/node")
PROFILE = "~/.config/yinnet/chrome-profile"
BROWSER_ERRORS = {
    20: f"专用 Chrome 正在使用 {PROFILE}。请只关闭该专用实例，保留日常浏览器。",
    21: (f"登录已失效、需要验证或接口异常，未重试。请在使用 {PROFILE} 的专用 Chrome "
         "中登录 YINNET 并完成验证，然后只关闭该专用实例，保留日常浏览器。"),
}
RESIDENT_FAILURE = ("本机常驻服务不可用或响应异常，未重试。请检查 macOS 上的常驻服务是否已启动、"
                    "目录权限 0700 和套接字权限 0600。请勿退出专用 Chrome。")
RESIDENT_ERRORS = {
    "LOGIN": ("登录已失效、需要验证或接口异常，未重试。请向本机常驻服务发送 login 命令，"
              "在专用 Chrome 中手动登录并完成验证。请勿退出专用 Chrome。"),
    "CONFIG": ("请检查本机 config.json 中的 YINNET_SERVICE_ID，确保与查询的服务 ID 一致。"
               "请勿退出专用 Chrome。"),
    "BUSY": "本机常驻服务繁忙，未重试。请勿退出专用 Chrome。",
}
HELP = """用法：python3 scripts/traffic.py [--stdin] [--json] 或 --configure
默认查询 YINNET 流量。服务 ID 取自 YINNET_SERVICE_ID 或 ~/.config/yinnet/config.json。
macOS 可在环境或同一配置文件中设 YINNET_RESIDENT=1（默认 0）仅使用本机常驻服务，忽略凭据。
常驻查询超时 YINNET_RESIDENT_TIMEOUT 为 1–60 秒的整数（默认 30）。
macOS 可在环境或同一配置文件中设 YINNET_USE_BROWSER=1（默认 0）使用专用 Chrome。
浏览器模式下，显式设置 YINNET_COOKIE 或 YINNET_USER_AGENT时优先使用环境凭据。
  --stdin      从管道读取流量 JSON，不读取凭据、不联网
  --json       输出 JSON 报告
  --configure  在终端中安全保存同一浏览器的 User-Agent 和 Cookie，不联网"""


def private(info, mode):
    kind = stat.S_ISDIR if mode == 0o700 else stat.S_ISREG
    if (not kind(info.st_mode) or info.st_uid != os.getuid()
            or (mode == 0o600 and info.st_nlink != 1)
            or stat.S_IMODE(info.st_mode) != mode):
        raise PermissionError


@contextmanager
def directory(secure=False, create=False):
    # 逐级打开目录，后续操作固定在已检查的目录内。
    base = Path.home() / ".config"
    if create:
        base.mkdir(mode=0o700, exist_ok=True)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        parent = os.open(base, flags)
        stack.callback(os.close, parent)
        if create:
            try:
                os.mkdir("yinnet", 0o700, dir_fd=parent)
            except FileExistsError:
                pass
        folder = os.open("yinnet", flags, dir_fd=parent)
        stack.callback(os.close, folder)
        if secure:
            private(os.fstat(folder), 0o700)
        yield folder


def reject_constant(_):
    # 标准库默认接受 JSON 规范以外的 NaN、Infinity 和 -Infinity。
    raise ValueError


def json_object(raw):
    values = json.loads(raw, parse_float=Decimal, parse_constant=reject_constant)
    if not isinstance(values, dict):
        raise ValueError
    return values


def read_settings(name):
    if os.name != 'posix':
        # Non-POSIX hosts use environment-only configuration.
        raise FileNotFoundError
    with directory(secure=name == CREDS) as folder:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(fd, encoding="utf-8") as stream:
            info = os.fstat(fd)
            if name == CREDS:
                private(info, 0o600)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError
            return json_object(stream.read())


def headers(values):
    cookie, agent = values[COOKIE], values[UA]
    for value in (cookie, agent):
        if not re.fullmatch(r"[ -~]+", value) or not value.strip():
            raise ValueError
    found = set()
    for field in cookie.split(";"):
        key, sep, value = field.strip().partition("=")
        if key in REQUIRED:
            if key in found or not sep or not value.strip(' "'):
                raise ValueError
            found.add(key)
    if found != REQUIRED:
        raise ValueError
    return {"Cookie": cookie.strip(), "User-Agent": agent.strip()}


def login():
    if COOKIE in os.environ or UA in os.environ:
        return headers(os.environ)
    values = read_settings(CREDS)
    if set(values) != {COOKIE, UA}:
        raise ValueError
    return headers(values)


def configure():
    if os.name != 'posix' or not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError
    with warnings.catch_warnings():
        # 如果无法关闭回显，在 getpass 回退到普通读取之前中止。
        warnings.simplefilter("error", getpass.GetPassWarning)
        agent = getpass.getpass("浏览器 User-Agent（不回显）：")
        cookie = getpass.getpass("同一浏览器的 Cookie（不回显）：")
    values = {UA: agent, COOKIE: cookie}
    headers(values)
    with directory(secure=True, create=True) as folder:
        try:
            info = os.stat(CREDS, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            private(info, 0o600)
        tmp = ".credentials-" + secrets.token_hex(16)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                os.fchmod(fd, 0o600)
                json.dump(values, stream)
                stream.flush()
                os.fsync(fd)
            os.replace(tmp, CREDS, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            os.unlink(tmp, dir_fd=folder)
            raise


def positive_digits(value):
    if type(value) not in (str, int) or not re.fullmatch(r"0*[1-9][0-9]*", str(value)):
        raise ValueError
    return str(value)


def number(value):
    if type(value) not in (int, float, Decimal) or not math.isfinite(value) or value < 0:
        raise ValueError
    return Decimal(str(value))


def threshold(value):
    if isinstance(value, str):
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
            raise ValueError
        value = Decimal(value)
    return number(value)


def settings():
    try:
        local = read_settings("config.json")
    except FileNotFoundError:
        local = {}

    def option(key, default):
        return os.environ.get(key, local.get(key, default))

    sid = positive_digits(option("YINNET_SERVICE_ID", ""))
    matching = str(local.get("YINNET_SERVICE_ID", "")) == sid

    def label(key):
        value = os.environ.get(key, local.get(key, "") if matching else "")
        if not isinstance(value, str) or not value.isprintable():
            raise ValueError
        return value.strip()

    day = int(positive_digits(option("YINNET_RESET_DAY", 10)))
    if day > 31:
        raise ValueError
    return dict(service_id=sid, service_name=label("YINNET_SERVICE_NAME"),
                hostname=label("YINNET_HOSTNAME"), reset_day=day,
                use_resident=str(option("YINNET_RESIDENT", 0)) == "1",
                resident_timeout=option("YINNET_RESIDENT_TIMEOUT", 30),
                use_browser=str(option("YINNET_USE_BROWSER", 0)) == "1",
                warn_percent=threshold(option("YINNET_WARN_PERCENT", 85)),
                warn_gb=threshold(option("YINNET_WARN_REMAINING_GB", 150)))


def fetch(sid, auth):
    product = PRODUCT + positive_digits(sid)
    millis = time.time_ns() // 1_000_000
    if not 10**12 <= millis < 10**13:
        raise ValueError
    path = f"{product}&ac=traffictotal&request_time={millis}"
    request_headers = {
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://" + HOST + product + "&tpl=index",
        **auth,
    }
    conn = http.client.HTTPSConnection(HOST, timeout=15, context=ssl.create_default_context())
    try:
        conn.request("GET", path, headers=request_headers)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError
        raw = response.read(1048577)
        if len(raw) > 1048576:
            raise ValueError
        return raw
    finally:
        conn.close()


def browser_usage(sid):
    if sys.platform != "darwin":
        raise OSError
    node = next(path for path in NODES if os.access(path, os.X_OK))
    helper = Path(__file__).with_name("browser.cjs")
    # 仅通过独立管道接收三个数值。子进程不继承环境、终端或调试输出。
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as stream:
        try:
            subprocess.run(
                [node, str(helper)], pass_fds=(writer,), timeout=60, check=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={"YINNET_SERVICE_ID": positive_digits(sid), "YINNET_RESULT_FD": str(writer)})
        finally:
            os.close(writer)
        raw = stream.read(257)
    if len(raw) > 256:
        raise ValueError
    return checked_usage(json_object(raw))


def checked_usage(data):
    if set(data) not in ({"bwlimit", "bwusage"}, {"bwlimit", "bwusage", "percent"}):
        raise ValueError
    for value in data.values():
        number(value)
    if not data["bwlimit"]:
        raise ValueError
    return data


class ResidentError(Exception):
    pass


def resident_usage(sid, timeout):
    if sys.platform != "darwin":
        raise OSError
    timeout = int(positive_digits(timeout))
    command = ("query " + positive_digits(sid) + "\n").encode("ascii")
    if timeout > 60 or len(command) > 128:
        raise ValueError
    root = Path.home() / ".config" / "yinnet"
    with directory(secure=True) as folder:
        info = os.stat("resident.sock", dir_fd=folder, follow_symlinks=False)
        if (root.resolve(strict=True) != root or not stat.S_ISSOCK(info.st_mode)
                or info.st_uid != os.getuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise PermissionError
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            deadline = time.monotonic() + timeout
            client.settimeout(timeout)
            client.connect(str(root / "resident.sock"))
            client.settimeout(deadline - time.monotonic())
            client.sendall(command)
            raw = b""
            while b"\n" not in raw:
                client.settimeout(deadline - time.monotonic())
                chunk = client.recv(257 - len(raw))
                if not chunk or len(raw) + len(chunk) > 256:
                    raise ValueError
                raw += chunk
    if raw.count(b"\n") != 1 or not raw.endswith(b"\n"):
        raise ValueError
    data = json_object(raw.decode("ascii"))
    if set(data) == {"error"} and data["error"] in RESIDENT_ERRORS:
        raise ResidentError(data["error"])
    return checked_usage(data)


def next_reset(today, day):
    year, month = today.year, today.month
    if today.day >= min(day, calendar.monthrange(year, month)[1]):
        year, month = year + month // 12, month % 12 + 1
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def report(raw, config, now):
    payload = json_object(raw)
    if payload.get("status") != "success" or not isinstance(payload.get("data"), dict):
        raise ValueError
    return usage_report(payload["data"], config, now)


def usage_report(data, config, now):
    limit, used = threshold(data["bwlimit"]), threshold(data["bwusage"])
    if not limit:
        raise ValueError
    percent = threshold(data["percent"]) if "percent" in data else used * 100 / limit
    remaining = (limit - used) / 1024
    now = now.astimezone(SHANGHAI)
    today = now.date()
    reset = next_reset(today, config["reset_day"])
    days = (reset - today).days
    alert = percent >= config["warn_percent"] or remaining <= config["warn_gb"]
    amounts = dict(used_gb=used / 1024, total_gb=limit / 1024, percent=percent,
                   remaining_gb=remaining, daily_available_gb=remaining / days)
    return dict(timestamp=now.isoformat(timespec="seconds"),
                service_id=config["service_id"], service_name=config["service_name"],
                hostname=config["hostname"], reset_date=reset.isoformat(), days_left=days,
                alert=alert, advice="建议限速或考虑购买流量包。" if alert else "",
                **{key: float(val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
                   for key, val in amounts.items()})


def summary(result):
    name = result["service_name"] or "YINNET"
    host = " " + result["hostname"] if result["hostname"] else ""
    first = "[流量预警] " + result["advice"] + "\n" if result["alert"] else ""
    return first + (
        "{timestamp}  {name}（服务 ID {service_id}）{host}\n"
        "已用 / 总量：{used_gb:.2f} / {total_gb:.2f} GB（{percent:.2f}%）\n"
        "剩余：{remaining_gb:.2f} GB\n"
        "重置日期：{reset_date}，还剩 {days_left} 天，日均可用 {daily_available_gb:.2f} GB"
    ).format(name=name, host=host, **result)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args in (["-h"], ["--help"]):
        print(HELP)
        return 0
    if args != ["--configure"] and set(args) - {"--json", "--stdin"}:
        print(HELP, file=sys.stderr)
        return 2
    error = ("配置失败。请在交互终端输入完整凭据，并检查目录 0700、文件 0600、"
             "归属当前用户且无符号链接。")
    try:
        if args == ["--configure"]:
            configure()
            print("凭据已安全保存。")
            return 0
        error = "配置无效。请检查 YINNET_SERVICE_ID（必填正整数）、重置日（1–31）和预警阈值。"
        config = settings()
        sid = config["service_id"]
        guidance = (f"请重新打开 https://{HOST}{PRODUCT}{sid} 重新登录，更新 YINNET_COOKIE "
                    "和同一浏览器的 YINNET_USER_AGENT，或使用 --configure。")
        if "--stdin" in args:
            error = "请通过管道输入有效的流量 JSON。" + guidance
            if sys.stdin.isatty():
                raise ValueError
            result = report(sys.stdin.read(), config, datetime.now(SHANGHAI))
        elif config["use_resident"]:
            error = RESIDENT_FAILURE
            try:
                data = resident_usage(sid, config["resident_timeout"])
            except ResidentError as exc:
                error = RESIDENT_ERRORS[exc.args[0]]
                raise
            result = usage_report(data, config, datetime.now(SHANGHAI))
        elif config["use_browser"] and not any(k in os.environ for k in (COOKIE, UA)):
            error = ("专用 Chrome 查询失败，未重试。请检查 macOS、Node、playwright-core "
                     f"及 {PROFILE}（须为当前用户所有的真实目录，权限 0700）。")
            try:
                data = browser_usage(sid)
            except subprocess.CalledProcessError as exc:
                error = BROWSER_ERRORS.get(exc.returncode, error)
                if exc.returncode == 21:
                    error += f" https://{HOST}{PRODUCT}{sid}"
                raise
            result = usage_report(data, config, datetime.now(SHANGHAI))
        else:
            error = "凭据缺失、无效或权限不安全。" + guidance
            auth = login()
            error = "会话可能过期、Cloudflare 需要验证或接口异常；未重试。" + guidance
            result = report(fetch(sid, auth), config, datetime.now(SHANGHAI))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False)
              if "--json" in args else summary(result))
        return 0
    except (Exception, KeyboardInterrupt):
        if "--json" in args:
            print(json.dumps({"error": error}, ensure_ascii=False))
        elif "--configure" in args:
            print(error, file=sys.stderr)
        else:
            print("[YINNET 查询失败] " + error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
