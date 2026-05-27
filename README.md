# 💹 Investment Opinion Tracker

自动追踪指定 **X (Twitter) 账号** 和 **Telegram 频道** 的投资观点，
提取情感（看多/看空）、涉及资产、核心观点，持久化到 SQLite 并推送通知。

---

## 📁 项目结构

```
investment_tracker/
├── main.py                    # 主入口（追踪 + 仪表板 + 查询 CLI）
├── config.yaml                # ⭐ 所有配置（账号、密钥、关键词等）
├── requirements.txt
├── tracker/
│   ├── database.py            # SQLite 持久化层
│   ├── analyzer.py            # 关键词过滤 + AI 情感分析
│   ├── x_tracker.py           # X/Twitter 定时轮询
│   ├── telegram_tracker.py    # Telegram 实时监听 / 轮询
│   └── notifier.py            # 控制台 / 文件 / TG Bot 通知
├── investment_opinions.db     # 数据库（运行后自动生成）
├── opinions.jsonl             # JSONL 导出（运行后自动生成）
└── tracker.log                # 运行日志（运行后自动生成）
```

---

## 🚀 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置 API 密钥

编辑 `config.yaml`，填入你的密钥：

#### X (Twitter) API
1. 前往 [developer.twitter.com](https://developer.twitter.com) 申请 App
2. 复制 **Bearer Token** 填入 `twitter.bearer_token`
3. 在 `twitter.accounts` 中添加要追踪的账号

> ⚠️ 免费 API Tier 每月 500K reads，建议 `poll_interval_seconds >= 300`

#### Telegram API
1. 前往 [my.telegram.org/apps](https://my.telegram.org/apps) 创建 App
2. 复制 `api_id`（整数）和 `api_hash` 填入配置
3. 填写你的手机号 `phone_number`（含国家代码，如 `+8613800000000`）
4. 在 `telegram.channels` 中添加要追踪的频道用户名

> 首次运行会要求输入短信验证码，之后 Session 文件会缓存登录状态。

### 3. 运行

```bash
# 启动追踪（X + Telegram 同时运行）
python main.py

# 仅显示仪表板（不追踪，适合查看历史数据）
python main.py --dashboard

# 搜索关键词
python main.py --search TSLA

# 查看最近 12 小时的内容
python main.py --recent 12

# 按账号筛选
python main.py --author CathieDWood

# 按情感筛选
python main.py --sentiment 看多

# 导出为 CSV
python main.py --export opinions.csv
```

---

## ⚙️ 配置说明

### 追踪账号

```yaml
twitter:
  accounts:
    - username: "elonmusk"        # X 用户名（不含 @）
      label: "Elon Musk"          # 显示名称
      tags: ["crypto", "tesla"]   # 自定义标签

telegram:
  channels:
    - username: "WallStreetBets"  # 公开频道用户名
      label: "WSB"
    # 私有频道（已加入）：
    - username: "joinchat/XXXXX"
      label: "私有频道"
```

### 关键词过滤

在 `config.yaml` 的 `filters` 部分自定义投资关键词：

```yaml
filters:
  investment_keywords:
    - buy
    - sell
    - 看多
    - 目标价
    # 添加更多...
  block_keywords:
    - sponsored    # 屏蔽广告
  min_length: 20   # 最短字符数
```

### 开启 AI 分析（Claude）

```yaml
ai_analysis:
  enabled: true
  anthropic_api_key: "sk-ant-..."
  model: "claude-haiku-4-5-20251001"  # 速度快、成本低
```

开启后每条投资观点将调用 Claude 做：
- 情感判断（看多/看空/中性）
- 涉及资产提取（$TSLA、BTC 等）
- 核心观点摘要
- 置信度评估

### 通知推送

```yaml
notifications:
  console: true            # 控制台彩色输出（默认开启）
  save_to_file: true       # 保存到 opinions.jsonl
  desktop: false           # 桌面弹窗（需安装 plyer）
  telegram_bot:
    enabled: false         # Telegram Bot 推送
    bot_token: "xxx"
    chat_id: "yyy"
```

---

## 🗄️ 数据库查询示例

```python
from tracker.database import Database
db = Database("investment_opinions.db")

# 最近 24 小时的所有观点
opinions = db.get_recent(hours=24, limit=100)

# 按账号查询
opinions = db.get_by_author("CathieDWood")

# 只看看多观点
opinions = db.get_by_sentiment("看多", hours=48)

# 关键词搜索
opinions = db.search("TSLA")

# 统计摘要
stats = db.get_stats(hours=24)
```

---

## ⚠️ 注意事项

| 事项 | 说明 |
|------|------|
| X API | 免费 Tier 有速率限制，轮询间隔建议 ≥5 分钟 |
| Telegram | 使用用户端 API（非 Bot），需真实账号登录 |
| 仅供个人研究 | 请遵守各平台服务条款，不可商业化抓取 |
| 投资风险 | 追踪内容仅供参考，不构成任何投资建议 |

---

## 🔧 常见问题

**Q: Telegram 登录失败？**  
A: 确保 `phone_number` 格式正确（含 `+` 和国家代码），检查 `api_id` 是整数而非字符串。

**Q: X API 返回 401？**  
A: Bearer Token 有误，检查是否含多余空格。确认在 developer.twitter.com 开启了 v2 权限。

**Q: 如何追踪私有 Telegram 频道？**  
A: 用你的账号加入该频道后，将 `username` 设为频道链接中的 invite hash（`joinchat/XXXXXX`）。

**Q: 关键词命中但不是真正的投资观点？**  
A: 开启 `ai_analysis.enabled: true`，Claude 会做二次过滤，准确率更高。
