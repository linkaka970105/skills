# 本地凭据轮换

适用于用户已授权替换本机喂食器凭据。以下操作放在同一个本地 Python 进程内完成，避免把凭据带进命令行、工具输出或磁盘备份。

1. **确认生效位置。** 用 `skill_view` 返回的 `skill_dir` 定位 `scripts/ft.py`。加载顺序为 `FT_TOKEN` → `FT_TOKEN_FILE` → 技能根目录 `token.txt` → `scripts/token.txt` → `~/.config/furrytail/token`。只检查环境变量是否非空，不打印值。若有环境覆盖，先确认实际配置来源，不能改低优先级文件后宣称已生效。以下步骤用于没有环境覆盖、目标为技能根目录 `token.txt` 的情形。
2. **检查交接。** `~/.config/furrytail` 由当前用户持有、权限 `0700`；新建时用 `Path.mkdir(mode=0o700, parents=True, exist_ok=True)`。令 `candidate` 为该目录的 `new-token.txt`，`target` 为生效文件。用 `lstat()` 核对目录非链接、文件为本人持有的普通文件、无组或其他用户权限、单一硬链接。候选须为非空单行纯值，拒绝抓包、JSON、请求头或混入空白的内容。仅在进程内保留候选和旧值，禁止用文件阅读工具展示内容。目标不存在时记录这一状态，不把权限错误当作不存在。
3. **只读验证候选。** 用 `sys.path.insert(0, str(skill_dir / 'scripts')); import ft` 加载本技能客户端，在进程内调用 `ft.FeederAPI(token=validated_value).snapshot()`，显式传入已检查的非空字符串。若用 CLI，则仅在子进程环境副本中设 `FT_TOKEN_FILE=str(candidate)`，并在发请求前确认候选可读、非空且没有 `FT_TOKEN` 覆盖，否则客户端可能退回旧凭据。两次验证都要检查 `bowl_g` 为数值、`state.online` 为 0 或 1。只输出状态字段和错误类别，不透传原始异常、响应、设备标识或环境。验证失败不写入。
4. **原子替换。** 写前确认源、目标和权限未变。候选与现值相同时仅验证默认配置，不重复写。否则在 `target.parent` 下用 `tempfile.NamedTemporaryFile(delete=False)`，以 `0600` 写入去除首尾空白的候选加换行，`flush()`、`os.fsync()`、关闭，再 `os.replace(tmp, target)`。异常时清理本次创建且未提交的临时文件，不删除用户交接文件。
5. **验证真实使用路径。** 用 `subprocess.run([sys.executable, str(skill_dir / 'scripts/ft.py'), 'snapshot'], capture_output=True, timeout=45)` 按默认配置复验，要求返回码为零、JSON 通过上述检查，回读核对目标内容和 `0600` 权限。两次碗重可能不同，以最后一次为准，不要求数值相等。复验失败时，仅在目标仍为本次写入版本时原子恢复旧值并核对；原先不存在则撤销本次新建。检测到并发变化时停止覆盖并说明未能确认。回滚只代表恢复原配置，不代表旧凭据可用。
