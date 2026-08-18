# 📒 个人记账 Discord 助手

银行卡 / 支付宝 / 微信 动帐自动记账，在你自己的 Discord 服务器里用 bot 管理，只有你指定的人能用。

## 功能

| 命令 | 说明 |
| --- | --- |
| `/import 类型 附件` | 导入账单 CSV：支付宝 / 微信 / 银行流水（核心用法） |
| `/add 金额 商户 [分类] [备注]` | 手动补记一笔（正数=支出，负数=收入） |
| `/list [天数] [分类] [条数]` | 查看最近记录 |
| `/stats [YYYY-MM]` | 月度收支统计（按分类汇总） |
| `/remove 编号` | 删除一条记录 |
| `/help` | 命令帮助 |

> 所有命令仅对 `.env` 中 `user_id_me` / `user_id_longlong` 指定的用户开放。

## 工作原理

```
支付宝账单 CSV ──┐
微信账单 CSV ────┼─→ /import 命令 → 解析 → SQLite（指纹去重）→ Discord 展示/统计
银行流水 CSV ────┘
```

**为什么用账单而不是实时短信**：银行短信通常只有大额（如 300 元以上）才通知，数据不完整。账单是完整数据源。

**三来源去重口径**（解决"支付宝/微信绑同一张卡 → 重复"）：

1. 支付宝/微信账单**全量导入**（包括银行卡支付的行），提供商户名和分类；
2. 银行流水导入时，与库里已有的支付宝/微信记录做匹配——**同一天（±1 天）且同金额且走银行卡支付** → 跳过银行流水这条；
3. 每笔记录有指纹（来源+时间+金额+商户），同一份文件重复导入不会重复记账。

**建议导入顺序**：支付宝 → 微信 → 银行流水（数据质量最好）。

## 目录结构

```
expenses-tracker/
├── main.py            # 入口：同时启动 bot 和可选 Webhook
├── bot.py             # Discord 命令
├── webhook.py         # 可选：接收动帐通知的 HTTP 接口
├── imports.py         # 支付宝/微信/银行流水 解析
├── parsers.py         # 银行短信解析（Webhook 用）
├── db.py              # SQLite + 指纹去重
├── config.py          # .env 配置
├── requirements.txt
├── deploy/            # systemd 单元文件
└── tests/test_core.py # 核心逻辑测试
```

## 本地快速开始

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # 然后填好配置
.venv/bin/python main.py
```

### `.env` 配置

| 键 | 说明 |
| --- | --- |
| `discord_bot_token` | bot 令牌（Discord 开发者平台） |
| `user_id_me` / `user_id_longlong` | 允许使用 bot 的 Discord 用户 ID（右键用户头像 → 复制用户 ID，需开开发者模式） |
| `guild_id` | 你的服务器 ID（右键服务器名 → 复制服务器 ID） |
| `channel_id` | 记账通知/展示频道 ID（右键频道 → 复制频道 ID） |
| `webhook_secret` | 用 `openssl rand -hex 24` 生成；只有启用 Webhook 时才用到 |
| `WEBHOOK_PORT` | Webhook 端口，默认 8080 |

填好 `guild_id` 和 `channel_id` 后启动，斜杠命令会自动同步到你的服务器。

## 部署到服务器（Linux + systemd）

```bash
# 1. 上传代码到 /opt/expenses-tracker（含 .env）
# 2. 安装依赖
cd /opt/expenses-tracker
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# 3. 注册服务
sudo cp deploy/expenses-tracker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now expenses-tracker
# 查看日志
journalctl -u expenses-tracker -f
```

Webhook 端口（默认 8080）如需公网访问，记得在云厂商安全组放行，或用 nginx 反代 + HTTPS。

### 数据库文件在哪？需要单独部署吗？

不需要。本项目用的是 **SQLite**——数据库就是**一个文件**（`expenses.db`），程序打开这个文件直接用，没有独立的数据库服务（不用装 MySQL/PostgreSQL）。

- **本地跑** → 数据存在本机项目目录的 `expenses.db`；
- **服务器跑** → 服务器上首次启动会自动创建 `/opt/expenses-tracker/expenses.db`（想换位置就在服务器的 `.env` 里设 `DB_PATH`）。

⚠️ **本地和服务器是两个独立的库，不会自动同步**。部署时二选一：

1. **以服务器为准（推荐）**：直接部署，服务器从空库开始，之后所有账单都在服务器上用 `/import` 导入（你本地目前只有测试数据的话，这样最干净）；
2. **保留本地数据**：把本地的 `expenses.db` 拷到服务器：
   ```bash
   scp expenses.db user@服务器:/opt/expenses-tracker/
   ```

（PyCharm 里看到的"Data Source"只是它的查看/编辑工具，指向的就是这个文件，不是另一个数据库，不影响部署。）

## 账单导出与导入（核心流程）

### 支付宝

1. 支付宝 App → 我的 → 账单 → 右上角 `⋯` → **开具交易流水证明**（或"导出账单"）→ 发送到邮箱；
2. 邮箱下载 CSV（文件名类似 `alipay_record_xxx.csv`）；
3. Discord 里 `/import 支付宝` + 上传该文件。

### 微信

1. 微信 → 我 → 服务 → 钱包 → 账单 → 常见问题 → **下载账单** → 用于个人对账 → 选时间范围 → 邮箱接收（含解压密码）；
2. 解压得到 CSV（微信支付账单明细）；
3. `/import 微信` + 上传。

### 银行流水

1. 手机银行 App 导出交易流水/收支明细到邮箱（多数银行支持 CSV/Excel）；
2. **导出为 CSV 或 TSV**（不是 PDF/图片）；
3. `/import 银行流水` + 上传。

导入后 bot 会汇报：新增几笔、跳过几笔（非收支/异常状态）、识别到哪些字段（`时间=✓ 金额=✓ …`）。**先看"识别字段"是否全 ✓**，银行流水字段名各家不同，若 ✗ 按下面的方法调整映射。

## 自定义银行流水字段映射

各家银行导出的表头不一样。打开 `imports.py`，改 `BANK_COL_SYNONYMS`：

```python
BANK_COL_SYNONYMS = {
    "ts":      ("交易时间", "交易日期", "记账日期", "日期", ...),
    "amount":  ("交易金额", "金额(元)", "金额", "发生额", ...),
    "kind":    ("收/支", "收支", "交易类型", "借贷标志", ...),
    "merchant":("交易对手", "交易对方", "商户", "对方户名", ...),
    "note":    ("交易备注", "备注", "摘要", "交易描述", ...),
}
```

在对应元组里加上你银行的表头名即可。改完重启服务。

## 可选：实时 Webhook（短信转发 / iOS 快捷指令）

银行短信实时触发并不可靠（小额不通知），**不建议作为主链路**；但如果你想叠加一个"尽力而为"的实时层：

- 服务启动后，`POST http://<服务器>:8080/hook`，Header `Authorization: Bearer <webhook_secret>`，Body `{"text": "短信内容"}`；
- 安卓：短信转发器 SmsForwarder 配置 Webhook 转发规则；
- iPhone：快捷指令 → 自动化 → 收到银行 App 通知 → 获取网页内容 POST（锁屏/低电量可能漏，属正常）。

## 测试

```bash
python3 tests/test_core.py
```

覆盖：银行短信解析、数据库去重、三来源导入、跨来源去重。

## 常见问题

- **数据容量**：SQLite 单库上限 281TB，个人记账一年约 5~10MB，记 10 年也就几十 MB，完全不用担心。备份只需复制 `expenses.db` 这一个文件。
- **导入报"没识别出表头"**：文件不是 CSV/TSV，或表头字段不包含 `交易时间/金额` 等关键词。支付宝/微信请用 App 官方导出；银行流水确认导出的是 CSV。
- **统计里多了转账**：银行流水中的转账收支会照实记录（个人口径）。想排除可在导入后手动 `/remove`，或后续按分类过滤。
- **花呗/信用卡**：花呗消费在支付宝账单里记支出；还花呗的银行卡扣款在银行流水里是转账，两笔独立、不冲突。
