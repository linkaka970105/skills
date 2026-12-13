#!/usr/bin/env python3
"""尾巴生活喂食器闭环控制器（Hermes skill 版）。

原则：
- 一次只出 1 份（≈13 g），出完必须等设备上报新重量再判断，绝不在缓存未刷新时追加。
- 目标、单次上限、碗内硬上限、日预算四重约束。
- 真实出粮必须带 --yes；--dry-run 不写任何状态、不调任何写接口。

命令：
    python3 brain.py status
    python3 brain.py topup --target 30 [--dry-run] [--yes]
    python3 brain.py guard --lead 900 --target-min 25 [--dry-run] [--yes]
    python3 brain.py loop --interval 60 --lead 900 --target-min 25 [--yes]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ft import FeederAPI, ApiError, server_seconds, G_PER_COPY  # noqa: E402

STATE_PATH = Path(__file__).resolve().parent.parent / "state.json"

DEFAULTS = {
    "g_per_copy": G_PER_COPY,
    "safe_bowl_max": 80.0,
    "daily_budget_g": 86.0,
    "max_steps": 3,
    "observations": [],
}


def load_state() -> dict:
    data = {}
    if STATE_PATH.is_file():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
    merged = dict(DEFAULTS)
    merged.update(data)
    return merged


def save_state(state: dict) -> None:
    state["observations"] = state.get("observations", [])[-500:]
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


class Brain:
    def __init__(self, dry_run: bool = False, api: FeederAPI | None = None):
        self.dry_run = dry_run
        self.api = api or FeederAPI()
        self.state = load_state()

    # ---- 读数 -------------------------------------------------------
    def weigh(self) -> int:
        return self.api.weigh()

    def wait_for_change(self, before: int, timeout: int = 75, interval: int = 5, min_delta: int = 3):
        """等设备上报新重量（缓存值是异步刷新的）。返回 (最后读数, 是否变化)。"""
        deadline = time.monotonic() + timeout
        last = before
        while time.monotonic() < deadline:
            time.sleep(interval)
            try:
                last = self.weigh()
            except ApiError:
                continue
            if abs(last - before) >= min_delta:
                return last, True
        return last, False

    def fed_today_g(self) -> float:
        m = self.api.meals()
        done = [i for i in m["items"] if i["executed"]]
        return sum(int(i.get("real_copies") or 0) for i in done) * self.state["g_per_copy"]

    # ---- 补粮 -------------------------------------------------------
    def topup(self, target: float, cap: float | None = None, force: bool = False) -> dict:
        target = min(float(target), self.state["safe_bowl_max"])
        cap = float(cap) if cap is not None else target
        bad = self.api.blockers(1)
        if bad:
            return {"result": "BLOCKED", "blockers": bad}

        budget_left = self.state["daily_budget_g"] - self.fed_today_g()
        if budget_left <= 0 and not force:
            return {"result": "BUDGET_EXHAUSTED", "fed_today_g": round(self.fed_today_g(), 1)}

        dispensed = 0.0
        steps = []
        for _ in range(self.state["max_steps"]):
            before = self.weigh()
            need = min(target - before, cap - dispensed, budget_left - dispensed)
            if need < 0.5 * self.state["g_per_copy"]:
                return {"result": "DONE", "bowl_g": before, "dispensed_g": round(dispensed, 1),
                        "budget_left_g": round(budget_left - dispensed, 1), "steps": steps}

            if self.dry_run:
                steps.append({"would_feed": 1, "bowl_g": before, "need_g": round(need, 1)})
                dispensed += self.state["g_per_copy"]
                continue

            out = self.api.feed(1, force=True)
            steps.append({"feed": out, "bowl_before": before})
            if not out.get("ok"):
                return {"result": "FEED_REFUSED", "detail": out, "steps": steps}

            after, changed = self.wait_for_change(before)
            if not changed:
                steps[-1]["after_g"] = after
                return {"result": "UNVERIFIED", "detail": "75 秒内重量未变化，先查 feed log 再决定",
                        "bowl_g": after, "steps": steps}

            delta = after - before
            steps[-1].update({"after_g": after, "delta_g": delta})

            if delta > 3.0 * self.state["g_per_copy"]:
                return {"result": "OVER_DISPENSE", "detail": "单份增量异常偏大，疑似塌方/漏粮",
                        "delta_g": delta, "steps": steps}

            dispensed += delta
            if 6 <= delta <= 20:
                state_upd = 0.85 * self.state["g_per_copy"] + 0.15 * delta
                if not self.dry_run:
                    self.state["g_per_copy"] = round(max(2.0, min(25.0, state_upd)), 2)
                    self.state.setdefault("observations", []).append(
                        {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "delta_g": delta,
                         "g_per_copy": self.state["g_per_copy"]})

        return {"result": "MAX_STEPS", "dispensed_g": round(dispensed, 1), "steps": steps}

    # ---- 餐前拦截 ---------------------------------------------------
    def pending_meals(self, lead: int) -> list[dict]:
        now = server_seconds()
        out = []
        for i in self.api.meals()["items"]:
            if i["executed"]:
                continue
            delta = i["time"] - now
            if -120 <= delta <= lead:
                out.append({**i, "in_s": delta})
        return out

    def guard(self, lead: int = 900, target_min: float = 25.0, mode: str = "skip",
              target: float = 30.0) -> list[dict]:
        results = []
        for meal in self.pending_meals(lead):
            if meal["cancelled"]:
                continue
            bowl = self.weigh()
            entry = {"at": meal["at"], "name": meal["name"], "copies": meal["copies"],
                     "in_s": meal["in_s"], "bowl_g": bowl}
            if mode == "skip":
                if bowl < target_min:
                    entry["action"] = "allow"
                else:
                    entry["action"] = "cancel"
                    if not self.dry_run:
                        entry["api"] = self.api.cancel_meal(time_of_day=meal["time"], cancel=True)
                results.append(entry)
                continue

            # replace: 先取消，再由我们补到目标；只有确定没出粮的失败才恢复原餐
            entry["action"] = "replace"
            if self.dry_run:
                results.append(entry)
                continue
            entry["cancel"] = self.api.cancel_meal(time_of_day=meal["time"], cancel=True)
            outcome = self.topup(target)
            entry["topup"] = {k: outcome.get(k) for k in ("result", "bowl_g", "dispensed_g")}
            if outcome.get("result") in ("BLOCKED", "FEED_REFUSED"):
                entry["restore"] = self.api.cancel_meal(time_of_day=meal["time"], cancel=False)
                entry["action"] = "restored"
            results.append(entry)
        return results

    def status(self) -> dict:
        return self.api.snapshot()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["status", "topup", "guard", "loop"])
    ap.add_argument("--target", type=float, default=30.0)
    ap.add_argument("--cap", type=float)
    ap.add_argument("--target-min", type=float, default=25.0)
    ap.add_argument("--lead", type=int, default=900)
    ap.add_argument("--mode", choices=["skip", "replace"], default="skip")
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)

    brain = Brain(dry_run=args.dry_run)

    try:
        if args.cmd == "status":
            print(json.dumps(brain.status(), ensure_ascii=False, indent=1))
            return 0

        if args.cmd in ("topup", "guard", "loop") and not args.dry_run and not args.yes:
            print("REFUSED: 真实出粮/取消餐次需要 --yes（先加 --dry-run 看计划）", file=sys.stderr)
            return 2

        if args.cmd == "topup":
            print(json.dumps(brain.topup(args.target, args.cap), ensure_ascii=False, indent=1))
        elif args.cmd == "guard":
            print(json.dumps(brain.guard(args.lead, args.target_min, args.mode, args.target),
                             ensure_ascii=False, indent=1))
        else:
            while True:
                print(json.dumps({"ts": time.strftime("%H:%M:%S"),
                                  "guard": brain.guard(args.lead, args.target_min, args.mode, args.target)},
                                 ensure_ascii=False), flush=True)
                time.sleep(args.interval)
    except ApiError as exc:
        print(json.dumps({"error": str(exc), "http_status": exc.http_status}, ensure_ascii=False))
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
