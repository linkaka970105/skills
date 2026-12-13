# 按日期取消喂食器单餐

喂食日志按 Asia/Shanghai 自然日分开，单餐状态写入使用日志 `logId` 加餐次 `time`，不是修改每天重复的喂食计划。以下流程已验证可取消已生成日志的次日餐次，不代表任意远期日期都有日志。

1. 用 `TZ=Asia/Shanghai date '+%Y%m%d %H:%M'` 确认设备日历口径，解析用户指定的日期。运行 `python3 "$SKILL/scripts/ft.py" snapshot` 检查设备在线及当前服务日；用 `python3 "$SKILL/scripts/ft.py" meals --day YYYYMMDD` 读取目标日。不要在目标日期没有日志或没有唯一待执行匹配时写入。
2. 通过 `PYTHONPATH="$SKILL/scripts" python3` 使用 `from ft import FeederAPI` 和 `api = FeederAPI()`。`before = api.meals(day)` 后，核对 `str(before['day']) == day`、`before['log_id']` 非空，且未来日期的 `log_id` 与 `api.meals()['log_id']` 不同。按餐名、预定时间和未执行状态唯一匹配目标；先保存整天餐次作为回读对照。`time` 是当天的秒数（18:00 为 `64800`）。
3. 若目标已经 `cancelled`，不要重复写入。否则执行 `api._data('PUT', '/provider-feeder-v2/feed/log/item/status', {'status': '1', 'deviceId': api.device_id, 'logId': before['log_id'], 'time': str(target['time'])})`。不要把该调用换成 `ft.py cancel --day …`，后者只会操作今天。若写入返回异常，先回读，不盲重发。
4. `after = api.meals(day)`，核对日期和日志 ID 均一致，目标餐 `cancelled == True`、尚未执行，并确认当天其他餐次未变。只在读回确认后汇报取消成功，明确日期、时间和仅影响该餐；否则说明未能验证，不声称成功。
