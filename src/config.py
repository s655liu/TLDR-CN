"""Central configuration and Chinese tech news source definitions for TL-DR CN."""

import os
import re
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class Config:
    APP_NAME = "TL-DR CN"
    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(os.getenv("PORT", "8000"))
    DEBUG = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")

    DB_PATH = str((BASE_DIR / os.getenv("DB_PATH", "data/news_fetch_cn.db")).resolve())
    KEYS_DIR = str((BASE_DIR / os.getenv("KEYS_DIR", "data/keys")).resolve())

    AI_PROVIDER = os.getenv("AI_PROVIDER", "auto").strip().lower()

    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
    OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
    OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "").strip().rstrip("/")
    OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b").strip()

    DEFAULT_LANG = os.getenv("DEFAULT_LANG", "zh").strip().lower()
    MAX_ARTICLES = max(1, int(os.getenv("MAX_ARTICLES", "60")))
    REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "12"))
    MAX_RESPONSE_BYTES = int(os.getenv("MAX_RESPONSE_BYTES", str(3 * 1024 * 1024)))
    DIGEST_TIMEZONE = os.getenv("DIGEST_TIMEZONE", "America/Vancouver").strip() or "America/Vancouver"

    # Email digest (Gmail SMTP: port 587 STARTTLS with automatic 465 SSL fallback)
    SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USE_SSL = os.getenv("SMTP_USE_SSL", "false").lower() in ("1", "true", "yes")
    SMTP_USER = os.getenv("SMTP_USER", "").strip()
    SMTP_APP_PASSWORD = re.sub(r"\s+", "", os.getenv("SMTP_APP_PASSWORD", ""))
    EMAIL_TO = os.getenv("EMAIL_TO", "").strip()
    EMAIL_FROM = os.getenv("EMAIL_FROM", "").strip()

    # Neon Postgres subscriber store (primary; falls back to local SQLite when DATABASE_URL is unset)
    DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
    DATABASE_URL_UNPOOLED = os.getenv("DATABASE_URL_UNPOOLED", "").strip()
    SUBSCRIBERS_TABLE = (
        os.getenv("SUBSCRIBERS_TABLE", os.getenv("SUPABASE_SUBSCRIBERS_TABLE", "subscribers")).strip()
        or "subscribers"
    )

    # Optional legacy Supabase PostgREST fallback (only used if DATABASE_URL is unset)
    SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "").strip()
    SUPABASE_SUBSCRIBERS_TABLE = SUBSCRIBERS_TABLE

    # Optional public base URL for 1-click unsubscribe links in emails (e.g. https://tldr.example.com)
    APP_PUBLIC_URL = os.getenv("APP_PUBLIC_URL", "").strip().rstrip("/")

    @classmethod
    def effective_email_from(cls) -> str:
        return (cls.EMAIL_FROM or cls.SMTP_USER or "").strip()

    @classmethod
    def postgres_enabled(cls) -> bool:
        return bool(cls.DATABASE_URL)

    @classmethod
    def effective_direct_database_url(cls) -> str:
        return (cls.DATABASE_URL_UNPOOLED or cls.DATABASE_URL or "").strip()

    @classmethod
    def supabase_enabled(cls) -> bool:
        return bool(cls.SUPABASE_URL and cls.SUPABASE_SERVICE_KEY)


# Curated Chinese tech, AI, cybersecurity, cryptography & crypto news RSS sources
CHINESE_TECH_FEEDS = [
    {
        "id": "qbitai",
        "name": "量子位 QbitAI",
        "url": "https://www.qbitai.com/feed",
        "focus": ["ai", "chips", "tech"],
        "description": "China's leading AI, LLM, robotics, and frontier tech news",
    },
    {
        "id": "solidot",
        "name": "Solidot 奇客",
        "url": "https://www.solidot.org/index.rss",
        "focus": ["tech", "ai", "cybersecurity", "crypto", "chips"],
        "description": "Chinese geek news covering AI, security, cryptography, Linux & science",
    },
    {
        "id": "36kr",
        "name": "36氪",
        "url": "https://www.36kr.com/feed-article",
        "focus": ["tech", "ai", "chips"],
        "description": "China tech, startups, AI models, and venture insights",
    },
    {
        "id": "ithome",
        "name": "IT之家",
        "url": "https://www.ithome.com/rss/",
        "focus": ["tech", "ai", "chips", "cybersecurity"],
        "description": "Fast Chinese tech, AI, semiconductors, and software news",
    },
    {
        "id": "infoq_cn",
        "name": "InfoQ 中文",
        "url": "https://www.infoq.cn/feed",
        "focus": ["tech", "ai", "cybersecurity"],
        "description": "Enterprise software architecture, AI engineering, and security",
    },
    {
        "id": "oschina",
        "name": "开源中国 OSChina",
        "url": "https://www.oschina.net/news/rss",
        "focus": ["tech", "ai", "cybersecurity"],
        "description": "Chinese open-source, developer tools, AI, and security updates",
    },
    {
        "id": "tmtpost",
        "name": "钛媒体 TMTPost",
        "url": "https://www.tmtpost.com/rss.xml",
        "focus": ["tech", "ai", "chips"],
        "description": "Chinese tech industry, semiconductors, and innovation reporting",
    },
    {
        "id": "gnews_cn_ai",
        "name": "Google News 中文 · AI",
        "url": "https://news.google.com/rss/search?q=%E4%BA%BA%E5%B7%A5%E6%99%BA%E8%83%BD+OR+%E5%A4%A7%E6%A8%A1%E5%9E%8B+OR+DeepSeek&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        "focus": ["ai"],
        "description": "Targeted Simplified Chinese AI & LLM news",
    },
    {
        "id": "gnews_cn_sec",
        "name": "Google News 中文 · 安全与加密",
        "url": "https://news.google.com/rss/search?q=%E7%BD%91%E7%BB%9C%E5%AE%89%E5%85%A8+OR+RSA+%E5%8A%A0%E5%AF%86+OR+%E9%87%8F%E5%AD%90%E5%AF%86%E7%A0%81+OR+%E6%BC%8F%E6%B4%9E&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        "focus": ["cybersecurity"],
        "description": "Targeted Simplified Chinese cybersecurity & cryptography news",
    },
    {
        "id": "gnews_cn_crypto",
        "name": "Google News 中文 · 区块链",
        "url": "https://news.google.com/rss/search?q=%E6%AF%94%E7%89%B9%E5%B8%81+OR+%E5%8C%BA%E5%9D%97%E9%93%BE+OR+Web3+%E5%8A%A0%E5%AF%86%E8%B4%A7%E5%B8%81&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        "focus": ["crypto"],
        "description": "Targeted Simplified Chinese Bitcoin & blockchain technology news",
    },
    {
        "id": "gnews_cn_chips",
        "name": "Google News 中文 · 芯片半导体",
        "url": "https://news.google.com/rss/search?q=%E8%8A%AF%E7%89%87+OR+%E5%8D%8A%E5%AF%BC%E4%BD%93+OR+%E5%85%89%E5%88%BB%E6%9C%BA+OR+GPU+%E5%9B%BD%E4%BA%A7&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        "focus": ["chips"],
        "description": "Targeted Simplified Chinese chips, GPU & semiconductor news",
    },
    {
        "id": "gnews_ca_carney_econ",
        "name": "Google News CA · Carney Economy",
        "url": "https://news.google.com/rss/search?q=%22Mark+Carney%22+(economy+OR+budget+OR+tariff+OR+tariffs+OR+trade+OR+tax+OR+housing+OR+plan+OR+investment)&hl=en-CA&gl=CA&ceid=CA:en",
        "focus": ["carney_economy"],
        "description": "Mark Carney economic plans, budget, tariffs, trade & fiscal policy",
    },
    {
        "id": "gnews_ca_carney_policy",
        "name": "Google News CA · Carney Policy",
        "url": "https://news.google.com/rss/search?q=%22Mark+Carney%22+(policy+OR+policies+OR+plan+OR+bill+OR+climate+OR+defense+OR+foreign+OR+immigration+OR+government+OR+announced)&hl=en-CA&gl=CA&ceid=CA:en",
        "focus": ["carney_policy"],
        "description": "Mark Carney government policies, legislation, climate, defense & foreign affairs",
    },
    {
        "id": "gnews_zh_carney",
        "name": "Google News 中文 · 马克·卡尼",
        "url": "https://news.google.com/rss/search?q=%E9%A9%AC%E5%85%8B%E5%8D%A1%E5%B0%BC+OR+(%E5%8D%A1%E5%B0%BC+%E5%8A%A0%E6%8B%BF%E5%A4%A7+%E6%94%BF%E7%AD%96)&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        "focus": ["carney_policy", "carney_economy"],
        "description": "Chinese-language coverage of Mark Carney's policies and plans",
    },
]

# 7 daily themed TL-DR CN email editions (5 CN Tech + 2 Mark Carney, delivered before 9:00 AM America/Vancouver)
DAILY_EDITIONS = [
    {
        "topic": "ai",
        "group": "tech",
        "name_zh": "人工智能",
        "subtitle": "大模型 · 智能体 · 开源 AI · 具身智能",
        "accent": "#4f46e5",
        "gradient": "linear-gradient(135deg,#1e1b4b,#3730a3)",
    },
    {
        "topic": "cybersecurity",
        "group": "tech",
        "name_zh": "网络安全与密码学",
        "subtitle": "RSA · 后量子加密 · 漏洞攻防 · 数据安全",
        "accent": "#0d9488",
        "gradient": "linear-gradient(135deg,#042f2e,#115e59)",
    },
    {
        "topic": "crypto",
        "group": "tech",
        "name_zh": "比特币与区块链",
        "subtitle": "比特币 · 零知识证明 · Web3 · 链上技术",
        "accent": "#d97706",
        "gradient": "linear-gradient(135deg,#451a03,#92400e)",
    },
    {
        "topic": "chips",
        "group": "tech",
        "name_zh": "芯片与半导体",
        "subtitle": "GPU · 光刻机 · 国产算力 · 晶圆制造",
        "accent": "#7c3aed",
        "gradient": "linear-gradient(135deg,#2e1065,#5b21b6)",
    },
    {
        "topic": "tech",
        "group": "tech",
        "name_zh": "中国科技综合",
        "subtitle": "互联网大厂 · 云计算 · 开源生态 · 前沿硬件",
        "accent": "#0284c7",
        "gradient": "linear-gradient(135deg,#0f172a,#0369a1)",
    },
    {
        "topic": "carney_economy",
        "group": "carney",
        "name_zh": "马克·卡尼 · 经济与财政",
        "subtitle": "Mark Carney 预算 · 关税贸易 · 税务 · 住房与产业投资",
        "accent": "#dc2626",
        "gradient": "linear-gradient(135deg,#450a0a,#991b1b)",
    },
    {
        "topic": "carney_policy",
        "group": "carney",
        "name_zh": "马克·卡尼 · 新政与外交",
        "subtitle": "Mark Carney 政府议程 · 法案 · 能源气候 · 国防与对外政策",
        "accent": "#be123c",
        "gradient": "linear-gradient(135deg,#3b0764,#9f1239)",
    },
]

ALL_EDITION_TOPICS = [ed["topic"] for ed in DAILY_EDITIONS]

# Topic metadata and Chinese/English keyword taxonomy for classification
TOPIC_DEFINITIONS = {
    "ai": {
        "label_en": "AI & LLMs",
        "label_zh": "人工智能",
        "keywords": [
            "ai", "llm", "gpt", "deepseek", "qwen", "kimi", "doubao", "gemini", "claude",
            "openai", "anthropic", "agent", "transformer", "diffusion", "rag", "mcp",
            "人工智能", "大模型", "智能体", "深度学习", "机器学习", "算力", "通义千问",
            "豆包", "文心", "混元", "智谱", "月之暗面", "具身智能", "多模态", "神经网络",
            "开源模型", "推理模型", "机器人", "自动驾驶",
        ],
    },
    "cybersecurity": {
        "label_en": "Cybersecurity & Crypto",
        "label_zh": "网络安全 / 密码学",
        "keywords": [
            "rsa", "aes", "ecc", "sha-256", "tls", "ssl", "cve", "zero-day", "0day",
            "ransomware", "malware", "phishing", "firewall", "pqc", "post-quantum",
            "cryptography", "encryption", "cipher", "cybersecurity", "hack", "breach",
            "网络安全", "信息安全", "加密算法", "数据加密", "端到端加密", "加密协议", "加密库",
            "解密", "密码学", "公钥", "私钥", "非对称加密", "对称加密",
            "量子密码", "后量子", "抗量子", "数字签名", "零信任", "漏洞", "木马", "勒索软件",
            "数据泄露", "攻防", "黑客", "安全审计", "隐私计算", "国密", "sm2", "sm4",
        ],
    },
    "crypto": {
        "label_en": "Bitcoin & Web3",
        "label_zh": "比特币 / 区块链",
        "keywords": [
            "bitcoin", "btc", "ethereum", "eth", "blockchain", "web3", "defi", "nft",
            "stablecoin", "solana", "mining", "wallet", "zkp", "zero-knowledge", "layer2",
            "比特币", "以太坊", "区块链", "加密货币", "数字货币", "数字人民币", "稳定币",
            "去中心化", "智能合约", "矿机", "挖矿", "零知识证明", "链上", "加密交易所", "币安",
        ],
    },
    "chips": {
        "label_en": "Chips & Hardware",
        "label_zh": "芯片 / 半导体",
        "keywords": [
            "gpu", "npu", "cpu", "fpga", "asic", "risc-v", "nvidia", "tsmc", "smic",
            "huawei", "kirin", "ascend", "asml", "lithography", "semiconductor", "chip",
            "芯片", "半导体", "光刻机", "晶圆", "制程", "华为", "海思", "昇腾", "麒麟",
            "中芯国际", "英伟达", "台积电", "国产替代", "封装", "存储芯片", "hbm",
        ],
    },
    "tech": {
        "label_en": "China Tech",
        "label_zh": "中国科技",
        "keywords": [
            "tencent", "alibaba", "bytedance", "baidu", "xiaomi", "harmonyos", "cloud",
            "open source", "linux", "kernel", "quantum", "5g", "6g", "satellite",
            "腾讯", "阿里", "字节跳动", "百度", "小米", "鸿蒙", "云计算", "开源",
            "科技", "互联网", "量子计算", "卫星", "低空经济", "新能源汽车", "操作系统",
        ],
    },
    "carney_economy": {
        "label_en": "Mark Carney · Economy",
        "label_zh": "卡尼·经济财政",
        "keywords": [
            "mark carney", "carney", "budget", "tariff", "tariffs", "trade", "tax",
            "housing", "inflation", "fiscal", "gdp", "investment", "economy", "economic",
            "infrastructure", "bank of canada", "deficit", "spending", "pipeline",
            "马克·卡尼", "马克卡尼", "卡尼", "关税", "预算", "财政", "贸易", "通胀", "住房", "经济计划",
        ],
    },
    "carney_policy": {
        "label_en": "Mark Carney · Policy",
        "label_zh": "卡尼·新政外交",
        "keywords": [
            "mark carney", "carney", "policy", "policies", "plan", "bill", "parliament",
            "cabinet", "climate", "carbon", "energy", "defense", "defence", "nato", "arctic",
            "foreign", "immigration", "healthcare", "ottawa", "liberal", "prime minister",
            "马克·卡尼", "马克卡尼", "卡尼", "新政", "法案", "气候", "能源", "国防", "外交", "移民", "加拿大总理",
        ],
    },
}
