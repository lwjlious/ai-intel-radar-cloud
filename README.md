# AI Intel Radar · Cloud & Mobile Edition

个人 AI 技术革新与好用工具情报雷达（全天候云端早晚定时 + 手机竖屏阅读台 + 飞书 / Telegram / 微信三端推送）。

## 配置密钥（GitHub Settings → Secrets and variables → Actions）

### Secrets（按需填写，填哪个渠道自动开启哪个，未填自动跳过）
- `FEISHU_WEBHOOK_URL`：飞书群自定义机器人 Webhook 地址（可选配 `FEISHU_WEBHOOK_SECRET` 签名密钥）
- `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID`：Telegram Bot 令牌与你的 Chat ID
- `WECHAT_WEBHOOK_URL`：企业微信群机器人 Webhook（或 Server酱 / PushPlus 推送地址）
- `DEEPSEEK_API_KEY`（可选）：填入后自动开启中文深度提炼与 Agent 价值分析

### Variables（可选开关）
- `MORNING_ENABLED`：`true` / `false`（独立开关每日 08:30 早报）
- `EVENING_ENABLED`：`true` / `false`（独立开关每日 20:30 晚报）
- `WECHAT_MODE`：`wecom_webhook`（默认） / `serverchan` / `pushplus` / `generic_webhook`
