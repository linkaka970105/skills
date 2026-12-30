---
name: yinnet-traffic-monitor
description: Use when checking YINNET VPS 流量、余量、重置日期或每日预警。只读查询。
---

# YINNET 代理服务器流量查询与每日提醒

## When to Use

仅处理 YINNET 流量查询、剩余日均预算与每日提醒。配置说明不等于授权排程。

## 查询

用 `skill_view` 的 `skill_dir` 作为 `$SKILL`。例如「代理还剩多少流量」「到重置前每天能用多少」直接执行一次，不从旧消息推测。

```sh
python3 -B "$SKILL/scripts/traffic.py"        # 可直接投递的摘要
python3 -B "$SKILL/scripts/traffic.py" --json # 机器读取，二选一
```

只允许 HTTPS GET `www.yin-net.com/clientarea.php?action=productdetails&id={SERVICE_ID}&ac=traffictotal&request_time={UNIX_MS}`。不需要 CSRF，不跟随跳转、不重试、不绕过 Cloudflare。即使声明 `text/html` 也直接解析正文 JSON。只认 `status=success`。本实现不请求可选的 `ac=product`，它的用量字段为零，不得用来计算。不要执行电源、重启、重装、重置密码、购买、续费等操作。

- 按北京时间显示查询时间；本地 `~/.config/yinnet/config.json` 存储服务 ID、名称、主机名及阈值，不要把客户配置同步到仓库。新机器需先提供 `YINNET_SERVICE_ID`（正整数）；可选 `YINNET_SERVICE_NAME`、`YINNET_HOSTNAME`。环境变量优先于本机配置。
- `YINNET_RESET_DAY=10`，按北京时间日历估算，重置日视为新周期起点，短月取当月末日；不代表站点已在零点完成重置。日均预算是剩余 GB 除以到下个重置日的自然日差，不是历史消耗速度。MB 除以 1024，保留两位小数；优先使用接口的 `data.percent`，缺失才由用量计算。
- 已用百分比 ≥ `YINNET_WARN_PERCENT`（默认 85）**或**剩余 GB ≤ `YINNET_WARN_REMAINING_GB`（默认 150）时，保留第一行 `[流量预警]` 和建议。超额保留负差值，不将负值解释为可用额度。
- 若出现登录页、验证页、重定向、403、无效 JSON 或非成功状态，本轮停止，转告脚本的安全提示。不要自动切换其他模式再次查询。无数据不代表流量为零。

## 先确认查询模式

用户希望自己在专用窗口登录，其余配置由助手处理。先核对有效的 `YINNET_RESIDENT`、`YINNET_USE_BROWSER` 和目标服务，不打印配置全文。`--stdin` 只做离线计算；在线时 `YINNET_RESIDENT=1` 优先，直接按常驻流程操作，不再要求复制 Cookie，也不要套用一次性模式的退出步骤。日报固定使用纯脚本，不调用大模型；对话查询和开发调试不在此承诺内。

## 私有凭据模式（仅在明确选用时）

此模式只需 Python 3.9+ 标准库；浏览器模式还需要下文所列依赖。macOS/Linux 可使用密钥文件；非 POSIX 系统用环境变量。查询失败时 CLI 非零退出，`--json` 输出 `error` 字段，摘要模式输出 `[YINNET 查询失败]`。定时入口将该提示作为消息交付，不把登录失效误报为零流量。

请用户在自己的浏览器登录对应的 YINNET 产品详情页。仅在本机终端执行 `python3 -B "$SKILL/scripts/traffic.py" --configure`，按隐藏提示粘贴同一浏览器会话的 User-Agent 与 Cookie 请求头值（不带字段名前缀）。仅使用该站点所需字段：`WHMCSs3HoYIfY0yiV`、`WHMCSlogin_auth_tk`、`server_session_56f68899`、`cf_clearance`。密钥保存在 `~/.config/yinnet/credentials.json`，目录 0700，文件 0600。更新时重复配置并手动查询一次。

也可成对设置 `YINNET_USER_AGENT` 与 `YINNET_COOKIE`，覆盖密钥文件。只在本机交互式终端使用以下 Bash 方式，不把值写成命令行参数：

```bash
set +x
read -rs -p 'User-Agent: ' YINNET_USER_AGENT; printf '\n'
read -rs -p 'Cookie: ' YINNET_COOKIE; printf '\n'
export YINNET_USER_AGENT YINNET_COOKIE
```

不索取聊天里的密钥，不读取或输出浏览器 Cookie，不展示配置文件、响应原文、请求头、抓包或堆栈。定时任务不一定继承交互式 shell 的环境变量，推荐私有文件。凭据与服务标识均不进公开包。

## 常驻专用 Chrome（macOS，适合重启后丢失会话的网站）

在本机 `~/.config/yinnet/config.json` 设置 `YINNET_RESIDENT` 为 `1` 时，日常 CLI 和日报都只走常驻进程，`--stdin` 仍离线。**不要关闭、重启或另开专用实例。** 不读出 Cookie，不监听 TCP，不接管日常 Chrome。只有本人登录、手动验证时才打开产品页；不做保活请求。专用窗口可最小化。

- 准备下节的 Node、playwright-core、私有目录和匹配的服务 ID。用当前用户的 GUI LaunchAgent `local.yinnet.resident` 运行绝对路径 `node` 与 `$SKILL/scripts/resident.cjs`（RunAtLoad，工作目录为 `~/.config/yinnet`，日志不含凭据）。检查 `launchctl print "gui/$(id -u)/local.yinnet.resident"` 的运行状态及 `~/.config/yinnet/resident.sock` 的归属和权限（目录 0700、套接字 0600）。不要删除占用锁。首次启用、重新登录前，先用本地 `status` 检查专用标签，不把服务在线、标签标题或网址当成鉴权成功。
- 按本地 `status` 分流：`IDLE` 只表示没有识别到目标页，成功登录后的「客戶中心」也会返回 `IDLE`，不能因此重开登录页；用户已确认登录时保留原窗口，先按下文执行一次日报验收。确认确实需要登录后才把下例 `status` 换成 `login`；`LOGIN` 表示已在登录页，保留用户输入，不刷新或重复打开；`PRODUCT` 只表示目标网址匹配，不证明流量接口可用。本人在专用窗口完成登录和人机验证，助手不代填。若套接字不可用，先查本地服务，不要让用户反复登录。

```sh
python3 -c 'import socket,os; s=socket.socket(socket.AF_UNIX); s.settimeout(30); s.connect(os.path.expanduser("~/.config/yinnet/resident.sock")); s.sendall(b"status\n"); print(s.recv(128).decode())'
```

- 首次启用前，用户确认登录后执行一次 `python3 -B "$HERMES_HOME/scripts/yinnet_daily.py"`（先确认 `$HERMES_HOME` 指向当前 profile）。这一次就用于验收，不再并行调用 CLI 或手动触发 Cron。核对服务 ID、北京时间、已用和总量、剩余、重置日、日均预算及按阈值应有的预警行，再核对同一浏览器进程和专用标签仍在。**退出码 0 也可能是成功生成了失败通知。** 若正文为 `[YINNET 查询失败]`，保持待验收任务暂停，转告脱敏提示，不重试或断言原因。网页读数、离线样例和本地服务在线均不能替代这次实查。
- 暂停推送不影响浏览器进程。明确要求停用常驻时，先暂停对应日报，再用 `launchctl bootout "gui/$(id -u)/local.yinnet.resident"` 停止当前登录会话的服务；继续运行使用 `launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/local.yinnet.resident.plist"`。要永久停用自动启动，另行禁用该服务。切换至下节模式前须设置 `YINNET_RESIDENT=0`，不能把新的登录环境当成已验证会话。

## 一次性专用 Chrome 查询（仅在未启用常驻模式时使用）

用 `YINNET_USE_BROWSER=1` 或本机 `config.json` 的同名字段启用，默认关闭。若显式设置 Cookie 或 UA 环境变量，优先走成对环境凭据模式，不混合。`--stdin` 始终离线。在启用浏览器模式的机器上，日常查询和定时入口均直接走原命令，不要求用户再复制 Cookie。登录态由 Chrome 维护，不导出，不用个人默认配置，不改浏览器安全设置。不在无界面或用户未登录的 Mac 会话中承诺可用。

- 需要 macOS 的 Google Chrome、`/usr/local/bin/node` 或 `/opt/homebrew/bin/node`，以及本地 `~/.config/yinnet/runtime` 中的 `playwright-core`。首次安装依赖可用 `npm install --prefix "$HOME/.config/yinnet/runtime" --ignore-scripts --no-audit --no-fund --save-exact playwright-core@1.66.1`。运行时不下载浏览器。
- 只使用当前用户私有的 `~/.config/yinnet/chrome-profile`（0700）。首次登录或收到会话失效提示时，将 `$YINNET_SERVICE_ID` 设为已核对的服务 ID，执行 `open -na 'Google Chrome' --args --user-data-dir="$HOME/.config/yinnet/chrome-profile" --no-first-run --no-default-browser-check --new-window "https://www.yin-net.com/clientarea.php?action=productdetails&id=$YINNET_SERVICE_ID"`。让本人在此窗口登录并完成人机验证，不代填密码或验证码。
- 一次性模式只适用于已确认可跨进程复用的登录环境。若专用配置被占用，保留已有会话并确认运行模式；不要为测试持久性而退出刚登录的窗口，浏览器配置目录存在不代表会话会保留。不得删除锁、强制退出或操作日常 Chrome。
- 查询时 `scripts/browser.cjs` 使用该独立登录态，只传递流量数字给 Python。登录态过期或验证失败时本轮立即结束，不回传页面原文或登录信息。手动设置 `YINNET_USE_BROWSER=0` 可切回私有凭据方式。

## 其他已登录浏览器复用（手动）

仅在**已经登录**的 `https://www.yin-net.com/clientarea.php?action=productdetails&id=…` 同源详情页核对服务 ID，再执行下列页面函数。浏览器自动附带登录态和 UA，不读 `document.cookie`。只取有限数字，不回传原文。失败只提示用户在原详情页重新登录；如改用命令行，更新 `YINNET_COOKIE` 和匹配 UA。

```js
(async () => {
  const page = new URL(location.href), id = page.searchParams.get('id');
  const fail = {error:'请在 YINNET 产品详情页重新登录或完成验证，停止本次查询。'};
  if (page.origin !== 'https://www.yin-net.com' || page.pathname !== '/clientarea.php' ||
      page.searchParams.get('action') !== 'productdetails' || !/^[1-9][0-9]*$/.test(id || '')) return fail;
  const base = page.origin + '/clientarea.php?action=productdetails&id=' + id;
  try {
    const r = await fetch(base + '&ac=traffictotal&request_time=' + Date.now(), {
      method:'GET', credentials:'same-origin', mode:'same-origin', redirect:'error',
      referrer:base + '&tpl=index', headers:{Accept:'application/json, text/plain, */*'}
    });
    if (!r.ok) return fail;
    const j = JSON.parse(await r.text());
    if (j.status !== 'success' || !j.data) return fail;
    const data = {};
    for (const key of ['bwlimit','bwusage','percent']) {
      const v = j.data[key];
      if (key === 'percent' && v == null) continue;
      if (typeof v !== 'number' && !(typeof v === 'string' && /^\d+(\.\d+)?$/.test(v))) return fail;
      if (!Number.isFinite(+v) || +v < 0 || (key === 'bwlimit' && +v === 0)) return fail;
      data[key] = +v;
    }
    return {status:'success',data};
  } catch { return fail; }
})()
```

将成功返回的精简 JSON 通过标准输入交给 `traffic.py --stdin`（可加 `--json`），保持 `YINNET_SERVICE_ID` 与页面一致。不拼接网页内容执行 shell。此模式不联网，不当作命令行登录已验证。

## Hermes 定时推送

只在用户明确开启时排程。先用 `hermes cron status` 和 `hermes cron list --all` 核对网关及同目的任务（含暂停项）。确保当前 profile 的 `scripts/yinnet_daily.py` 与技能入口一致，再按所选模式完成一次真实验收。已有暂停项时，核对脚本、`no_agent=true`、时区及目标聊天，必要时更正，再用 `hermes cron resume JOB_ID` 恢复。只有没有匹配任务且飞书 Home 为指定目标时才用下例：

```sh
hermes cron create '0 9 * * *' --timezone Asia/Shanghai --name 'YINNET 每日流量' --script yinnet_daily.py --no-agent --no-wrap-response --deliver feishu
hermes cron list --all
```

每日北京时间 09:00 投递摘要，未超阈值也发送。脚本模式不调用大模型，查询失败只发脱敏提示。要投递当前聊天而非 Home，可在该会话中用 `cronjob_manage` 设置 `deliver=origin`、`timezone=Asia/Shanghai`、`no_agent=true`、`script=yinnet_daily.py`。回读时区、目标及下次执行时间；登记不等于送达。用 `hermes cron pause JOB_ID` 暂停、`hermes cron resume JOB_ID` 恢复。不要自动创建定时任务或试发消息。
