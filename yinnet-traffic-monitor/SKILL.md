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

## 登录与更新

运行时只需 Python 3.9+ 标准库。macOS/Linux 可使用密钥文件；非 POSIX 系统用环境变量。查询失败时 CLI 非零退出，`--json` 输出 `error` 字段，摘要模式输出 `[YINNET 查询失败]`。定时入口将该提示作为消息交付，不把登录失效误报为零流量。

请用户在自己的浏览器登录对应的 YINNET 产品详情页。仅在本机终端执行 `python3 -B "$SKILL/scripts/traffic.py" --configure`，按隐藏提示粘贴同一浏览器会话的 User-Agent 与 Cookie 请求头值（不带字段名前缀）。仅使用该站点所需字段：`WHMCSs3HoYIfY0yiV`、`WHMCSlogin_auth_tk`、`server_session_56f68899`、`cf_clearance`。密钥保存在 `~/.config/yinnet/credentials.json`，目录 0700，文件 0600。更新时重复配置并手动查询一次。

也可成对设置 `YINNET_USER_AGENT` 与 `YINNET_COOKIE`，覆盖密钥文件。只在本机交互式终端使用以下 Bash 方式，不把值写成命令行参数：

```bash
set +x
read -rs -p 'User-Agent: ' YINNET_USER_AGENT; printf '\n'
read -rs -p 'Cookie: ' YINNET_COOKIE; printf '\n'
export YINNET_USER_AGENT YINNET_COOKIE
```

不索取聊天里的密钥，不读取或输出浏览器 Cookie，不展示配置文件、响应原文、请求头、抓包或堆栈。定时任务不一定继承交互式 shell 的环境变量，推荐私有文件。凭据与服务标识均不进公开包。

## 已登录浏览器复用（与命令行二选一）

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

只在用户明确开启时排程。确认网关在线，先手动实查，`hermes cron list --all` 核对是否已有同目的任务，已有则调整而非重复创建。将 `scripts/yinnet_daily.py` 放在当前 profile 的 `scripts/` 下；此入口按相对路径定位同一 profile 的 `skills/yinnet-traffic-monitor/scripts/traffic.py`。例如已配置飞书 Home 时：

```sh
hermes cron create '0 9 * * *' --timezone Asia/Shanghai --name 'YINNET 每日流量' --script yinnet_daily.py --no-agent --no-wrap-response --deliver feishu
hermes cron list --all
```

每日北京时间 09:00 投递摘要，未超阈值也发送。脚本模式不调用大模型，查询失败只发脱敏提示。要投递当前聊天而非 Home，可在该会话中用 `cronjob_manage` 设置 `deliver=origin`、`timezone=Asia/Shanghai`、`no_agent=true`、`script=yinnet_daily.py`。回读时区、目标及下次执行时间；登记不等于送达。用 `hermes cron pause JOB_ID` 暂停、`hermes cron resume JOB_ID` 恢复。不要自动创建定时任务或试发消息。
