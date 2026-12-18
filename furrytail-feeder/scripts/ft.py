#!/usr/bin/env python3
"""尾巴生活 / Furrytail 喂食器云端客户端（Hermes skill 版）。

只依赖标准库。所有写操作都带前置体检、上限和幂等保护。
Token: 环境变量 FT_TOKEN > 本 skill 目录 token.txt > ~/.config/furrytail/token
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://api.furrytail-pet.com"
DEVICE_ID = os.environ.get("FT_DEVICE", "")
SERVER_TZ_OFFSET = 8

SKILL_DIR = Path(__file__).resolve().parent.parent
_SCRIPT_DIR = Path(__file__).resolve().parent
TOKEN_PATHS = [Path(os.environ.get("FT_TOKEN_FILE", "")), SKILL_DIR / "token.txt",
               _SCRIPT_DIR / "token.txt", Path.home() / ".config" / "furrytail" / "token"]
LOCK_PATH = SKILL_DIR / ".feeding.lock"
LAST_FEED_PATH = SKILL_DIR / "last_feed.json"

# 实测：出 1 份，碗重 155 -> 168 g（2026-12-08）
G_PER_COPY = 13.0
BOWL_HARD_MAX = 80.0
MAX_COPIES_PER_CALL = 2
MAX_DIRECT_COPIES = 3
FEED_COOLDOWN_S = 60


def server_day(ts: float | None = None) -> str:
    return time.strftime("%Y%m%d", time.gmtime((ts or time.time()) + SERVER_TZ_OFFSET * 3600))


def server_seconds(ts: float | None = None) -> int:
    t = time.gmtime((ts or time.time()) + SERVER_TZ_OFFSET * 3600)
    return t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec


def fmt_time(sec: int) -> str:
    return f"{int(sec) // 3600:02d}:{(int(sec) % 3600) // 60:02d}"


def load_token() -> str:
    env = os.environ.get("FT_TOKEN")
    if env:
        return env.strip()
    for p in TOKEN_PATHS:
        try:
            if p and p.is_file():
                t = p.read_text(encoding="utf-8").strip()
                if t:
                    return t
        except OSError:
            continue
    raise SystemExit("NO_TOKEN: 没有找到 token（token.txt 为空或不存在）")


class ApiError(RuntimeError):
    def __init__(self, http_status: int | None, payload):
        self.http_status = http_status
        self.payload = payload
        msg = payload.get("message") if isinstance(payload, dict) else None
        if http_status == 403:
            msg = "TOKEN_EXPIRED: 403（token 已失效，请在 App 重新登录后更新 token.txt）"
        elif http_status == 401:
            msg = "NO_TOKEN: 401（请求未带有效 token）"
        elif http_status and http_status >= 500:
            msg = f"SERVER_ERROR: {http_status} {msg or ''}".strip()
        super().__init__(msg or f"API_ERROR: {http_status} {payload}")


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class FeederAPI:
    def __init__(self, token: str | None = None, device_id: str = DEVICE_ID, timeout: float = 20.0):
        self.token = token or load_token()
        if not device_id:
            raise SystemExit("Set FT_DEVICE to your own feeder ID")
        self.device_id = device_id
        self.timeout = timeout
        self.http_status: int | None = None

    def _headers(self, json_body: bool = False) -> dict:
        h = {
            "Authorization": self.token,
            "AppVersion": "1.2.5",
            "PlatformType": "3",
            "Client": "ios",
            "DeviceBrand": "Apple",
            "DeviceModel": "iPhone15,2",
            "SystemVersion": "17.0",
            "Language": "zh_CN",
            "TimeZone": "8.00",
            "User-Agent": "FurrytailFeed/1.2.5 (iPhone; iOS 17.0; Scale/3.00)",
            "Accept": "*/*",
        }
        if json_body:
            h["Content-Type"] = "application/json"
        return h

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method,
                                     headers=self._headers(json_body=body is not None))
        try:
            with _OPENER.open(req, timeout=self.timeout) as resp:
                self.http_status = resp.status
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            self.http_status = exc.code
            raw = exc.read()
        except Exception as exc:
            raise ApiError(None, {"message": f"transport error: {exc}"}) from exc
        text = raw.decode("utf-8", "replace").strip()
        if not text:
            raise ApiError(self.http_status, {})
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            raise ApiError(self.http_status, {"message": text[:200]})

    def _data(self, method: str, path: str, body: dict | None = None):
        out = self.call(method, path, body)
        if out.get("status") is True and out.get("code") == 200:
            return out.get("data")
        raise ApiError(self.http_status, out)

    # ---- reads -----------------------------------------------------
    def state(self, device_id: str | None = None) -> dict:
        return self._data("GET", f"/provider-feeder-v2/feeder/state/{device_id or self.device_id}")

    def weigh(self, device_id: str | None = None) -> int:
        """碗内克数（秤域；设备最近一次上报的缓存值）。"""
        return int(self._data("GET", f"/provider-feeder-v2/feeder/weigh/{device_id or self.device_id}"))

    def feed_log(self, day: str | None = None, device_id: str | None = None) -> dict:
        day = day or server_day()
        return self._data("GET", f"/provider-feeder-v2/date/feed/log?day={day}&deviceId={device_id or self.device_id}")

    def info(self, device_id: str | None = None) -> dict:
        return self._data("GET", f"/provider-feeder-v2/feeder/info/{device_id or self.device_id}")

    # ---- derived ---------------------------------------------------
    def meals(self, day: str | None = None) -> dict:
        lg = self.feed_log(day)
        return {
            "day": lg.get("day"),
            "log_id": lg.get("id"),
            "items": [
                {
                    "time": i["time"], "at": fmt_time(i["time"]), "name": i.get("name"),
                    "copies": int(i.get("copies") or 0),
                    "real_copies": i.get("realCopies"),
                    "executed": i.get("executedStatus") == 2,
                    "cancelled": i.get("status") == 1,
                    "src": i.get("src"), "err_code": i.get("errCode"),
                    "completed_at": i.get("completedTime"),
                }
                for i in lg.get("items", [])
            ],
        }

    def blockers(self, copies: int = 1, *, before_g: int | None = None) -> list[str]:
        st = self.state()
        out = []
        if st.get("online") != 1:
            out.append("OFFLINE: 设备离线")
        if st.get("fix") != 0:
            out.append("DOOR_FAULT: 出粮门/转轴异常")
        if st.get("work") != 0:
            out.append("BUSY: 设备正在出粮")
        if st.get("food") != 1:
            out.append("LOW_FOOD: 粮桶缺粮")
        projected = (self.weigh() if before_g is None else before_g) + copies * G_PER_COPY
        if projected > BOWL_HARD_MAX:
            out.append(
                f"BOWL_FULL: 预计出粮后 {projected:.0f} g，超过 {BOWL_HARD_MAX:.0f} g 上限"
            )
        return out

    def snapshot(self) -> dict:
        m = self.meals()
        done = [i for i in m["items"] if i["executed"]]
        pending = [i for i in m["items"] if not i["executed"]]
        last = max((i["completed_at"] for i in done if i.get("completed_at")), default=None)
        return {
            "device_id": self.device_id,
            "server_day": m["day"],
            "server_time": fmt_time(server_seconds()),
            "bowl_g": self.weigh(),
            "state": self.state(),
            "portions_today": sum(int(i.get("real_copies") or 0) for i in done),
            "fed_g_today": round(sum(int(i.get("real_copies") or 0) for i in done) * G_PER_COPY, 1),
            "last_completed_feed": last,
            "pending_meals": [
                {"at": i["at"], "time": i["time"], "name": i["name"], "copies": i["copies"],
                 "cancelled": i["cancelled"]}
                for i in pending
            ],
            "blockers": self.blockers(1),
        }

    def keepalive(self) -> bool:
        """续期当前 token（不换 token，只延长有效期）。"""
        return self._data("PUT", "/provider-user-v2/user/token/refresh") is True

    # ---- writes ----------------------------------------------------
    def _acquire(self) -> bool:
        try:
            fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {int(time.time())}".encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                pid, ts = LOCK_PATH.read_text().split()
                stale = time.time() - int(ts) > 180
            except Exception:
                stale = True
            if stale:
                LOCK_PATH.unlink(missing_ok=True)
                return self._acquire()
            return False

    def _release(self) -> None:
        LOCK_PATH.unlink(missing_ok=True)

    def _last_feed_age(self) -> float | None:
        try:
            return time.time() - json.loads(LAST_FEED_PATH.read_text())["ts"]
        except Exception:
            return None

    def feed(self, copies: int = 1, force: bool = False, *, direct: bool = False) -> dict:
        """明确指定份数时按整单出粮；与普通加餐共用设备检查和防重复锁。"""
        limit = MAX_DIRECT_COPIES if direct else MAX_COPIES_PER_CALL
        if type(copies) is not int or not 1 <= copies <= limit:
            return {"ok": False, "error": f"REFUSED: copies 必须在 1..{limit}"}
        if not self._acquire():
            return {"ok": False, "error": "BUSY: 另一个喂食任务正在执行"}
        try:
            before = self.weigh()
            bad = self.blockers(copies, before_g=before)
            if bad:
                return {"ok": False, "error": "; ".join(bad)}
            age = self._last_feed_age()
            if age is not None and age < FEED_COOLDOWN_S and (direct or not force):
                return {"ok": False, "error": f"COOLDOWN: {int(FEED_COOLDOWN_S - age)}s 内刚出过粮，先 weigh 确认"}
            data = self._data("POST", "/provider-feeder-v2/feed/log/item/manual",
                              {"copies": str(copies), "deviceId": self.device_id})
            LAST_FEED_PATH.write_text(json.dumps({"ts": time.time(), "copies": copies, "before_g": before}))
            return {"ok": bool(data), "copies": copies, "before_g": before}
        finally:
            self._release()

    def cancel_meal(self, *, time_of_day: int | None = None, name: str | None = None,
                    next_meal: bool = False, cancel: bool = True, dry_run: bool = False) -> dict:
        m = self.meals()
        pending = [i for i in m["items"] if not i["executed"]]
        target = None
        if time_of_day is not None:
            target = next((i for i in pending if i["time"] == time_of_day), None)
        elif name:
            target = next((i for i in pending if i["name"] == name), None)
        elif next_meal:
            now = server_seconds()
            future = [i for i in pending if i["time"] >= now]
            target = min(future, key=lambda i: i["time"]) if future else (pending[0] if pending else None)
        if target is None:
            return {"ok": False, "error": "NOT_FOUND: 今天没有匹配的待执行餐次", "pending": pending}
        if target["cancelled"] == cancel:
            return {"ok": True, "no_change": True, "meal": target}
        if dry_run:
            return {"ok": True, "dry_run": True, "meal": target,
                    "would": "cancel" if cancel else "restore"}
        self._data("PUT", "/provider-feeder-v2/feed/log/item/status",
                   {"status": "1" if cancel else "0", "deviceId": self.device_id,
                    "logId": m["log_id"], "time": str(target["time"])})
        return {"ok": True, "meal": target, "action": "cancel" if cancel else "restore"}


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="尾巴生活喂食器客户端",
        epilog="direct-feed N --yes：按指定份数手动出粮（1–3 份）。--dry-run 仅预览参数，不连接设备。",
        allow_abbrev=False)
    ap.add_argument("cmd", choices=["snapshot", "weigh", "state", "meals", "log", "feed",
                                    "direct-feed", "cancel", "restore", "diagnose", "keepalive",
                                    "set-token"])
    ap.add_argument("arg", nargs="?", type=int)
    ap.add_argument("--day")
    ap.add_argument("--time", type=int)
    ap.add_argument("--name")
    ap.add_argument("--next", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)

    feed_copies = None
    direct = args.cmd == "direct-feed"
    if direct or args.cmd == "feed":
        limit = MAX_DIRECT_COPIES if direct else MAX_COPIES_PER_CALL
        feed_copies = args.arg if direct or args.arg is not None else 1
        if feed_copies is None or not 1 <= feed_copies <= limit:
            print(f"REFUSED: {args.cmd} 需要 1..{limit} 的整数份数", file=sys.stderr)
            return 2
        if args.dry_run:
            _print({"ok": True, "dry_run": True, "would": args.cmd, "copies": feed_copies,
                    "estimated_g": feed_copies * G_PER_COPY, "write": False})
            return 0
        if not args.yes:
            print(f"REFUSED: 需要 --yes 确认（将出 {feed_copies} 份 ≈ "
                  f"{feed_copies * G_PER_COPY:.0f} g）", file=sys.stderr)
            return 2

    api = FeederAPI()
    try:
        if args.cmd == "snapshot":
            _print(api.snapshot())
        elif args.cmd == "weigh":
            print(api.weigh())
        elif args.cmd == "state":
            _print(api.state())
        elif args.cmd == "meals":
            _print(api.meals(args.day))
        elif args.cmd == "log":
            _print(api.feed_log(args.day))
        elif args.cmd == "set-token":
            import getpass
            tok = (getpass.getpass("新 token: ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
            if not tok:
                _print({"ok": False, "error": "EMPTY: 没读到 token"})
                return 2
            probe = FeederAPI(token=tok)
            try:
                grams = probe.weigh()
            except ApiError as exc:
                _print({"ok": False, "error": f"INVALID: {exc}", "written": False})
                return 1
            (SKILL_DIR / "token.txt").write_text(tok + "\n", encoding="utf-8")
            (SKILL_DIR / "token.txt").chmod(0o600)
            probe.keepalive()
            _print({"ok": True, "written": True, "token_head": tok[:8], "bowl_g": grams})
        elif args.cmd == "keepalive":
            _print({"ok": api.keepalive(), "token_head": api.token[:8]})
        elif args.cmd == "diagnose":
            st = api.state()
            code = "OK"
            if st.get("online") != 1:
                code = "OFFLINE"
            elif st.get("fix") == 1:
                code = "DOOR_FAULT"
            elif st.get("food") == 0:
                code = "LOW_FOOD"
            _print({"code": code, "state": st, "bowl_g": api.weigh(), "blockers": api.blockers(1)})
        elif feed_copies is not None:
            out = api.feed(feed_copies, direct=direct)
            if out.get("ok"):
                time.sleep(8)
                try:
                    out["after_g"] = api.weigh()
                    out["delta_g"] = out["after_g"] - out["before_g"]
                except ApiError as exc:
                    out["after_error"] = str(exc)
            _print(out)
            return 0 if out.get("ok") else 1
        elif args.cmd in ("cancel", "restore"):
            out = api.cancel_meal(time_of_day=args.time, name=args.name, next_meal=args.next,
                                  cancel=args.cmd == "cancel", dry_run=args.dry_run)
            _print(out)
            return 0 if out.get("ok") else 1
    except ApiError as exc:
        _print({"ok": False, "error": str(exc), "http_status": exc.http_status})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
