# TL-DR CN · 中国科技新闻简报

一个受 `../TL-DR` 启发的**纯中文新闻抓取、AI 摘要与每日 7 封主题邮件简报平台**，基于 Python / Flask + SQLite + Gmail SMTP + GitHub Actions 构建，每天 **温哥华时间上午 9:00（America/Vancouver）前** 自动将 7 封精选中文专刊（5 封中国科技 + 2 封马克·卡尼新政）发送至配置的收件邮箱。

## 每日 7 封主题专刊（类似 TLDR Newsletter）

每封邮件独立主题、包含多篇不重复精选文章（默认每封 5 篇，共约 35 篇），带来源、情绪标签、中文 TL;DR 摘要与原文链接：

1. **TL-DR CN · 人工智能** — 大模型 · 智能体 · 开源 AI · 具身智能
2. **TL-DR CN · 网络安全与密码学** — RSA · 后量子加密 · 漏洞攻防 · 数据安全
3. **TL-DR CN · 比特币与区块链** — 比特币 · 零知识证明 · Web3 · 链上技术
4. **TL-DR CN · 芯片与半导体** — GPU · 光刻机 · 国产算力 · 晶圆制造
5. **TL-DR CN · 中国科技综合** — 互联网大厂 · 云计算 · 开源生态 · 前沿硬件
6. **TL-DR CN · 马克·卡尼 · 经济与财政** — Mark Carney 预算 · 关税贸易 · 税务 · 住房与产业投资
7. **TL-DR CN · 马克·卡尼 · 新政与外交** — Mark Carney 政府议程 · 法案 · 能源气候 · 国防与对外政策

## 云端自动发送配置（GitHub Actions，电脑关机也能自动发）

工作流文件已内置于 [.github/workflows/daily_digest.yml](.github/workflows/daily_digest.yml)，定时为 **`17 12 * * *`（12:17 UTC = 温哥华冬令时 4:17 AM PST / 夏令时 5:17 AM PDT）**，避开 GitHub 定时队列高峰，并通过 `actions/cache` 持久化 SQLite 历史记录避免跨天重复推送，确保全年在 **温哥华时间 9:00 AM 前**送达。

### 只需 3 步开启自动发邮件：

1. **推送本项目到你的 GitHub 仓库**（建议 Private 私有仓库）
2. **获取 Gmail 16 位应用专用密码**：
   - 确保 Google 账号已开启两步验证（2-Step Verification）
   - 打开 [Google 应用专用密码](https://myaccount.google.com/apppasswords)，创建一个名为 `TL-DR CN` 的应用密码
3. **在 GitHub 仓库中添加 Secrets**（`Settings → Secrets and variables → Actions → New repository secret`）：
   - **必填**：
     - `SMTP_USER`：发件 Gmail 邮箱地址（例如 `your-email@gmail.com`）
     - `SMTP_APP_PASSWORD`：粘贴刚生成的 16 位 Gmail 应用专用密码
   - **推荐（Neon Postgres 多用户订阅库，本地 GUI 添加、GitHub Actions 自动群发）**：
     - 项目已支持 Neon Serverless Postgres（表结构见 [`neon_schema.sql`](neon_schema.sql)，首次连接自动幂等建表）
     - 将本地 `.env` 中的以下两项同步添加到 GitHub Secrets：
       - `DATABASE_URL`：Neon 池化连接串（`-pooler`，用于日常查询与投递）
       - `DATABASE_URL_UNPOOLED`：Neon 直连串（无 `-pooler`，用于自动建表/迁移）
     - *说明：Neon 闲置时自动 scale-to-zero，有请求自动毫秒级唤醒，无需担心免费项目长期停机。*
   - **可选（单人回退 / 退订链接 / AI 大模型）**：
     - `EMAIL_TO`：备用收件邮箱（当 Neon 订阅表暂无活跃订阅者时回退使用）
     - `APP_PUBLIC_URL`：若日后公开部署网页控制台，填写公网地址即可在邮件底部自动附带一键退订链接（本地运行时留空即可）
     - `GEMINI_API_KEY`（推荐，[Google AI Studio](https://aistudio.google.com/) 免费额度即可覆盖每日 35 篇摘要）
     - 或 `OPENAI_API_KEY` + `OPENAI_BASE_URL` + `OPENAI_MODEL`（支持 OpenAI、DeepSeek、Qwen/DashScope）
     - *如果不填任何 AI Key，也会自动使用内置的离线中文摘要引擎正常运行！*

### 本地管理订阅者

启动本地网页控制台（`.\.venv\Scripts\python.exe app.py`）后，点击顶部 **「订阅管理」**：
- 添加或编辑任意邮箱，自由勾选要接收的 7 封主题专刊（如仅接收中国科技 5 刊或马克·卡尼 2 刊）
- 支持随时暂停、启用或移除订阅者
- 配置了 `DATABASE_URL` 时实时读写 Neon Postgres；未配置时自动回退到本地 SQLite

> 提示：个人 Gmail SMTP 每日发信上限约 **500 封**。7 封专刊模式下，建议总活跃订阅人数控制在约 65 人以内（或按需勾选部分专刊）。

配置完成后，可在 GitHub 仓库的 **Actions → TL-DR CN Daily 7-Email Digest (Before 9 AM Vancouver) → Run workflow** 立即手动测试运行（支持先勾选 `dry_run: true` 在日志中预览）。

## 本地运行与开发

```powershell
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. (可选) 本地测试发邮件或配置 LLM
Copy-Item .env.example .env

# 3. 启动网页控制台 (http://127.0.0.1:8000)
.\.venv\Scripts\python.exe app.py
```

### 命令行快捷工具

```powershell
# 查看当前 Neon Postgres / 本地 SQLite 订阅者列表
.\.venv\Scripts\python.exe send_digest.py --list-subscribers

# 预演全部 7 封主题专刊（不发邮件，直接在控制台查看内容）
.\.venv\Scripts\python.exe send_digest.py --dry-run

# 立即抓取并发送给全部活跃订阅者（回退 EMAIL_TO）
.\.venv\Scripts\python.exe send_digest.py

# 仅发送给指定测试邮箱
.\.venv\Scripts\python.exe send_digest.py --to test@example.com

# 仅发送单封 AI 专刊
.\.venv\Scripts\python.exe send_digest.py --single --topic ai
```

## 运行测试

```powershell
.\.venv\Scripts\pytest.exe -v
```
