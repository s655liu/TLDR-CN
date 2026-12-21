# TL-DR CN · 中国科技新闻简报

一个受 `../TL-DR` 启发的**纯中文新闻抓取、AI 摘要与每日 7 封主题邮件简报平台**，基于 Python / Flask + SQLite + Gmail SMTP + GitHub Actions 构建，每天 **太平洋夏令时间上午 9:00（9:00 AM PDT）前** 自动将 7 封精选中文专刊（5 封中国科技 + 2 封马克·卡尼新政）发送至 `s314liu@gmail.com`。

## 每日 7 封主题专刊（类似 TLDR Newsletter）

每封邮件独立主题、包含多篇不重复精选文章（默认每封 5 篇），带来源、情绪标签、中文 TL;DR 摘要与原文链接：

1. **TL-DR CN · 人工智能** — 大模型 · 智能体 · 开源 AI · 具身智能
2. **TL-DR CN · 网络安全与密码学** — RSA · 后量子加密 · 漏洞攻防 · 数据安全
3. **TL-DR CN · 比特币与区块链** — 比特币 · 零知识证明 · Web3 · 链上技术
4. **TL-DR CN · 芯片与半导体** — GPU · 光刻机 · 国产算力 · 晶圆制造
5. **TL-DR CN · 中国科技综合** — 互联网大厂 · 云计算 · 开源生态 · 前沿硬件
6. **TL-DR CN · 马克·卡尼 · 经济与财政** — Mark Carney 预算 · 关税贸易 · 税务 · 住房与产业投资
7. **TL-DR CN · 马克·卡尼 · 新政与外交** — Mark Carney 政府议程 · 法案 · 能源气候 · 国防与对外政策

## 云端自动发送配置（GitHub Actions，电脑关机也能自动发）

工作流文件已内置于 [.github/workflows/daily_digest.yml](.github/workflows/daily_digest.yml)，定时为 **`15 15 * * *`（15:15 UTC = 8:15 AM PDT）**，避开整点/半点队列高峰，确保每天在 **9:00 AM PDT 之前**稳定送达。

### 只需 3 步开启自动发邮件：

1. **推送本项目到你的 GitHub 仓库**（建议 Private 私有仓库）
2. **获取 Gmail 16 位应用专用密码**：
   - 确保 Google 账号已开启两步验证（2-Step Verification）
   - 打开 [Google 应用专用密码](https://myaccount.google.com/apppasswords)，创建一个名为 `TL-DR CN` 的应用密码
3. **在 GitHub 仓库中添加 Secrets**（`Settings → Secrets and variables → Actions → New repository secret`）：
   - **必填**：
     - `SMTP_APP_PASSWORD`：粘贴刚生成的 16 位 Gmail 应用专用密码（`SMTP_USER` 与 `EMAIL_TO` 已默认指向 `s314liu@gmail.com`）
   - **可选（升级为 AI 大模型写摘要）**：
     - `GEMINI_API_KEY`（推荐，[Google AI Studio](https://aistudio.google.com/) 免费额度即可覆盖每日 25 篇摘要）
     - 或 `OPENAI_API_KEY` + `OPENAI_BASE_URL` + `OPENAI_MODEL`（支持 DeepSeek、Qwen、OpenAI）
     - *如果不填任何 AI Key，也会自动使用内置的离线中文摘要引擎正常运行！*

配置完成后，可在 GitHub 仓库的 **Actions → TL-DR CN Daily 5-Email Digest → Run workflow** 立即手动测试运行（支持先勾选 `dry_run: true` 在日志中预览）。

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
# 预演全部 5 封主题专刊（不发邮件，直接在控制台查看内容）
.\.venv\Scripts\python.exe send_digest.py --dry-run

# 立即抓取并发送全部 5 封主题专刊到 s314liu@gmail.com
.\.venv\Scripts\python.exe send_digest.py

# 仅发送单封 AI 专刊
.\.venv\Scripts\python.exe send_digest.py --single --topic ai
```

## 运行测试

```powershell
.\.venv\Scripts\pytest.exe -v
```
