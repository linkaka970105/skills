#!/usr/bin/env python3
"""Hermes --no-agent entry point. Copy into the active profile's scripts/ directory."""
from pathlib import Path
import subprocess
import sys


def main():
    base = Path(__file__).resolve().parents[1]
    script = base / 'skills/yinnet-traffic-monitor/scripts/traffic.py'
    if base.name == 'yinnet-traffic-monitor':
        script = base / 'scripts/traffic.py'
    try:
        result = subprocess.run([sys.executable, '-B', str(script)], capture_output=True,
                                timeout=35, encoding='utf-8', errors='replace')
        # Only the CLI's explicitly sanitized stdout is suitable for delivery.
        message = result.stdout.strip()
        if message:
            print(message)
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    print('[YINNET 查询失败] 请检查本地脚本和网络；本次未重试。')


if __name__ == '__main__':
    main()
