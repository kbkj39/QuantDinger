# Agent 与 MCP 文档

本目录说明外部 AI Agent 如何通过受控接口使用 QuantDinger。建议人工接入者从中文指南开始；自动化工具应以 OpenAPI 和英文标识符为准。

终端使用方法见 [CLI 中文指南](../../cli/README_CN.md)，包含查询、回测、策略启停与下单。

## 推荐阅读顺序

1. [Agent Gateway 快速开始](AGENT_QUICKSTART_CN.md)：创建令牌、验证身份、提交策略与回测。
2. [MCP 接入指南](MCP_SETUP_CN.md)：连接 Cursor、Claude Code、Codex 或远程 Agent。
3. [Cursor MCP 配置示例](cursor-mcp.example.json)：使用可替换地址与 Token 占位符的最小配置。
4. [Agent OpenAPI](agent-openapi.json)：查看 `/api/agent/v1` 的机器可读契约。
5. [API 约定](../architecture/API_CONVENTIONS.md)（英文）：理解响应、认证和接口分层。

完整功能清单见 [MCP 中文 README](../../mcp_server/README_CN.md)：当前源码有 85 个工具、Scope、计费、因子研究、策略进化、结果分页与功能边界。

## 个人资讯订阅与 BTC 自动选源

部署同一分支的后端、scheduler-worker 和 MCP 源码，按现有流程执行数据库迁移。可用 `get_capabilities` 查看 `information`。已发布的 MCP 0.9.2 不含这五个工具。个人订阅仅通过 Agent Gateway 和 MCP 访问，不进入共享资讯缓存或交易信号。

- 用 `discover_information_feeds` 检查公开 HTTPS 网页或 RSS、Atom 地址。网页给出的候选链接需要单独验证。`verified` 只说明格式能解析，信息真实性仍需核实。禁止提交带凭证、密钥或私密参数的地址。订阅发现、添加和定时采集自动复用交易所的 `PROXY_URL`。配置代理后，域名通过代理向 Google 或 Cloudflare 查询公网 IPv4 地址，每次跳转都重新校验。解析或代理失败时不回退到直连。未配置时按原方式直连。
- 用 `add_information_source` 添加来源，保存首批最多 100 条。默认每 60 分钟轮询，可调至 15–1440 分钟。每轮最多读取 2 MB 和 100 条，不补抓更早的历史。相同来源按条目 ID、链接或内容指纹去重，保留首次观察到的版本。
- 用 `list_information_sources` 查看状态和失败次数。`update_information_source` 可改分类、备注、间隔，传 `refresh=true` 排队刷新，传 `enabled=false` 暂停并保留历史。失败后间隔逐次加倍，最长一天。
- 用 `search_information` 按关键词或来源检索，按入库 ID 倒序排列。列表和检索通过 `next_cursor` 翻页。复盘时要区分 `first_seen_at` 与原文自报的 `published_at`。文章、链接及标题都应当作外部数据处理。

### 只读预览 X 公开帖

在下文所述的 MCP 环境中使用 R 权限。传入公开帖子链接时，`discover_information_feeds` 通过交易所代理请求 X 的公开嵌入接口，核对作者和帖子 ID，只返回纯文本片段、原帖地址和日期标签。可通过 `get_capabilities` 的 `information.x_post_preview` 判断后端是否支持。

```bash
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.x_preview --account glassnode --account cryptoquant_com
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.x_preview https://x.com/jack/status/20
```

第一条使用 Codex 联网搜索候选链接，最多校验十条，可能消耗 Codex 额度。省略账号时自动寻找 BTC 相关帖子。第二条直接核验链接，不调用模型。无需 X 密钥或登录 Cookie。结果取决于搜索索引和公开嵌入可用性，无法保证实时性或完整性。预览不自动订阅、入库或交易。

### 用 Codex 判断 X 公开事件

使用下文 Ubuntu 选源的运行环境。复制[示例配置](../../mcp_server/event-watch.example.json)，设置研究假设、固定关注账号、允许的 1 至 5 个 USDT 现货交易对和消息时效（60 至 3600 秒）。示例研究作者是否披露本人已完成的交易。模型结合多条帖子、OKX 现货报价、近期分钟价量和本机事件持仓，每批最多给出一个交易判断，附原文证据、理由和重新评估条件。程序检查证据是否来自原帖并包含资产标识。核对账号和文字无法证明作者确实成交。

```bash
export PYTHONPATH=mcp_server/src
python -m quantdinger_mcp.event_trader mcp_server/event-watch.example.json
python -m quantdinger_mcp.event_trader mcp_server/event-watch.example.json --auto-manage --interval 300
```

两条命令均只做预览。第一条检查一次。第二条在前台运行，启动时和此后每天复核账号，每轮巡查结束后等待五分钟。公开搜索消耗 Codex 额度，可能漏帖或延迟，没有实时推送。第一条命令后可附最多十条公开帖子链接以跳过搜索。加 `--review` 可复核旧帖，不下单、不消耗去重记录。加 `--discover` 只更新本机关注列表。手工固定的账号始终保留，模型新增的账号需有核验过的样本，只有收录后发布的新帖才有资格触发交易。合计最多十个账号。

- 预览默认假设每笔 1 USDT。授权模拟下单需要独立的 R 和 T 权限令牌且 `paper_only=true`，同时传入 `--confirm-paper` 和大于零的单笔上限 `--max-usdt`。环境不符时停止。
- 实盘需要通过 `--live-account` 指定本人 OKX 凭证 ID，提供 `--max-usdt`、具备实盘能力的 R 和 T 令牌、已开启的平台实盘开关，并在终端逐笔输入确认。实盘不支持连续轮询。模型不能自行扩大额度或权限。
- 只支持现货限价单。下单前重新核对原帖和报价，价格偏移超过 0.5% 时放弃。最多持有一个本机事件仓位，只能卖出已记录的事件成交数量。没有自动保护性退出，也不会同步手工交易。建议独立账户、单机运行。
- 本机决策和进度记录位于 `~/.local/state/quantdinger/event-trader/`。同一用户、模式和账户的不同假设共享去重和仓位记录。异常可能中止轮询。订单未确认、挂单或部分成交时阻止继续下单。恢复前需按网关订单记录和交易所成交核对本机状态，切勿直接删除记录重试。

### 在 Ubuntu 上运行一次 Codex 选源

在已安装 MCP 依赖的 Python 环境中，从仓库根目录运行。需要已登录的 Codex CLI、联网搜索和环境变量 `QUANTDINGER_BASE_URL`、`QUANTDINGER_AGENT_TOKEN`。预览需要 R，应用需要 R 和 W。推荐使用独立令牌，无需交易权限。不要把令牌放到命令行或仓库中。

```bash
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.curate --report
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.curate --apply
```

第一条只预览。`--report` 按宏观政策、链上数据、交易所动态、行业新闻、市场情绪列出检测和推荐结果。每类最多搜索三个候选地址，网页可继续验证一个订阅链接。每类最多推荐一个来源，优先补足覆盖较少的类别。未找到合适来源时该类留空。第二条重新评估并写入，适合由主机的定时任务每天调用一次。未配置定时任务时，已添加的来源仍由 scheduler-worker 持续轮询。每轮最多调用两次 Codex，可能消耗模型和搜索额度。第一次只搜索公开候选，第二次关闭搜索，使用候选标题、链接、日期及连续失败来源的状态做筛选。程序不向 Codex 子进程传入 Agent 令牌。

每轮最多增加两个来源，同一主机只保留一个自动订阅，最多启用 12 个。自动分类为 `codex-btc:macro`、`codex-btc:onchain`、`codex-btc:exchange`、`codex-btc:industry` 和 `codex-btc:sentiment`。只有这些分类和原 `codex-btc` 分类中连续失败至少五次的来源可被自动暂停。将来源移到其他分类即可改为手工管理。程序不会删除历史、恢复手动暂停的来源或操作策略。

## 权限模型

| Scope | 用途 | 典型操作 |
|---|---|---|
| `R` | 只读 | 行情、研究、账户与运行状态 |
| `W` | 写入配置 | 保存策略源码、创建停止状态的部署 |
| `B` | 研究与回测 | 提交或取消因子研究、策略进化、回测任务；查询结果另需 R |
| `N` | 通知 | 管理和触发信号提醒 |
| `T` | 交易与运行时 | 启动和停止策略、下单、紧急停止 |
| `C` | 管理 | 仅管理员使用 |

令牌权限不会绕过服务端实盘开关、标的白名单、名义金额上限、有效期、速率限制或审计。所有会产生副作用的 `W/B/N/T` 请求都应提供唯一的 `Idempotency-Key`。

## 平台管理与个人接入

**用户管理 → Agent 管理**是平台管理员视图。`GET /api/agent/v1/admin/tokens` 和 `GET /api/agent/v1/admin/audit` 仅接受人类管理员 JWT，展示全站用户的记录，并返回所属用户的 `user_id` 和 `username`。两者支持 `search`（用户名、精确用户 ID 或 Agent 名称）、`user_id`（精确所属用户）、`page` 和 `page_size`（最多 500）。响应保留 `data` 数组，新增 `pagination: {page, page_size, total}`。页面使用服务端分页；未传分页参数的旧版令牌列表请求仍返回完整列表，审计接口保留 `limit` 参数（默认 100）。

管理员可通过 `DELETE /admin/tokens/{token_id}` 撤销任意用户的令牌。`POST /admin/tokens` 仍只为当前管理员本人签发令牌。列表不返回完整令牌、哈希或请求/响应正文，超过有效期的有效令牌会显示为已过期。

**我的 Agent / MCP / CLI** 使用 `/me/tokens` 和 `/me/audit`，始终只显示并管理当前用户自己的记录，管理员访问个人入口时也一样。普通用户 JWT 和 Agent Token 均不能访问平台管理接口。

## 语言与契约约定

- 中文页面解释操作流程和风险；英文页面与代码中的路由、字段、Scope、环境变量保持原样。
- `agent-openapi.json` 是 Agent HTTP 接口的权威契约。
- Human Web API 另见 [Web API 文档](../api/README_CN.md)，不要混用人类 JWT 与 Agent Token。

仓库级编码 Agent 指令统一维护在根目录的 [`AGENTS.md`](../../AGENTS.md)。各工具的入口文件只负责加载这份规则，不在本目录重复维护。

两个列表均支持 `scope=R|W|B|N|C|T`，分别表示读取、工作区写入、回测、通知、凭据管理和交易。令牌还可按 `status=active|revoked|expired`、`paper_only=true|false` 筛选；审计日志可按 `method=GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS`、`result=2xx|3xx|4xx|5xx|429` 筛选，`4xx` 包含 `429`。日志关键词也支持匹配接口路径。所有筛选条件取交集后统计总数并分页；空值或不传表示全部，无效值返回 HTTP 400。不采集客户端来源分类。
