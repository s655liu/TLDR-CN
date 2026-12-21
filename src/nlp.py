"""AI & Offline NLP Engine: Bilingual TL;DR Summarization + Sentiment + Topic Tagging.

Supports:
  - Google Gemini REST API (GEMINI_API_KEY)
  - OpenAI-compatible APIs: OpenAI, DeepSeek, Qwen/DashScope, SiliconFlow (OPENAI_API_KEY)
  - Local Ollama (OLLAMA_BASE_URL)
  - Built-in Zero-Key Offline Chinese/English Extractive NLP Fallback
"""

import json
import math
import re
from collections import Counter
from typing import Any, Dict, List, Optional

import requests

from src.config import Config, TOPIC_DEFINITIONS
from src.fetcher import classify_topics

POSITIVE_LEXICON = {
    # Chinese tech positive signals
    "突破", "领先", "发布", "开源", "创新", "升级", "增长", "融资", "盈利", "成功",
    "加速", "优化", "超越", "高效", "合作", "落地", "利好", "强劲", "获批", "首个",
    "新高", "显著", "提升", "支持", "安全强化", "修复", "抗量子", "国产化", "里程碑",
    # English tech positive signals
    "breakthrough", "launch", "open-source", "open source", "faster", "record",
    "growth", "funding", "innovation", "milestone", "upgrade", "improves", "patched",
    "adoption", "outperforms", "surge", "rally", "partnership",
}

NEGATIVE_LEXICON = {
    # Chinese tech/security negative signals
    "漏洞", "攻击", "泄露", "黑客", "勒索", "木马", "风险", "警告", "暴跌", "亏损",
    "裁员", "制裁", "封禁", "限制", "瘫痪", "故障", "崩溃", "欺诈", "盗窃", "违规",
    "罚款", "下滑", "失败", "危机", "恶意", "入侵", "高危", "断供", "停服", "被盗",
    # English tech/security negative signals
    "vulnerability", "cve", "breach", "hack", "exploit", "ransomware", "malware",
    "attack", "crash", "outage", "ban", "sanction", "layoff", "lawsuit", "fine",
    "critical flaw", "compromised", "leak", "scam", "fraud", "decline", "drop",
}


def get_active_provider() -> Dict[str, str]:
    """Resolve active AI provider & model from configuration."""
    pref = Config.AI_PROVIDER

    if pref == "offline":
        return {"provider": "offline", "model": "extractive-zh-en-v1"}

    if pref == "gemini" or (pref == "auto" and Config.GEMINI_API_KEY):
        if Config.GEMINI_API_KEY:
            return {"provider": "gemini", "model": Config.GEMINI_MODEL}

    if pref == "openai" or (pref == "auto" and Config.OPENAI_API_KEY):
        if Config.OPENAI_API_KEY:
            return {"provider": "openai", "model": Config.OPENAI_MODEL}

    if pref == "ollama" or (pref == "auto" and Config.OLLAMA_BASE_URL):
        if Config.OLLAMA_BASE_URL:
            return {"provider": "ollama", "model": Config.OLLAMA_MODEL}

    return {"provider": "offline", "model": "extractive-zh-en-v1"}


def _contains_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def _split_sentences(text: str) -> List[str]:
    """Split Chinese and English text into clean sentences."""
    if not text:
        return []
    raw_parts = re.split(r"(?<=[。！？；!?])\s*|\n+|(?<=\.)\s+(?=[A-Z\u4e00-\u9fff])", text)
    sentences = []
    for part in raw_parts:
        s = re.sub(r"\s+", " ", part).strip()
        if len(s) >= 10:
            sentences.append(s)
    return sentences


def _tokenize_for_scoring(text: str) -> List[str]:
    """Lightweight Chinese bigram + English word tokenizer for extractive scoring."""
    tokens: List[str] = []
    # English/number tokens
    tokens.extend(re.findall(r"[a-zA-Z0-9][a-zA-Z0-9\-\.]{1,}", text.lower()))
    # Chinese character bigrams
    cjk_runs = re.findall(r"[\u4e00-\u9fff]{2,}", text)
    for run in cjk_runs:
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])
    return tokens


def _offline_sentiment(text: str) -> Dict[str, Any]:
    """Lexicon-calibrated 3-way sentiment classifier (positive/neutral/negative)."""
    lower = text.lower()
    pos_hits = sum(1 for kw in POSITIVE_LEXICON if kw in lower)
    neg_hits = sum(1 for kw in NEGATIVE_LEXICON if kw in lower)

    # Softmax-like probability distribution with a neutral prior
    pos_raw = 0.6 + pos_hits * 1.15
    neg_raw = 0.6 + neg_hits * 1.25
    neu_raw = 1.45 if (pos_hits == 0 and neg_hits == 0) else 0.85

    exps = {
        "positive": math.exp(min(pos_raw, 10.0)),
        "neutral": math.exp(min(neu_raw, 10.0)),
        "negative": math.exp(min(neg_raw, 10.0)),
    }
    total = sum(exps.values())
    scores = {k: round(v / total, 4) for k, v in exps.items()}
    label = max(scores, key=scores.get)
    return {"sentiment": label, "sentiment_scores": scores}


def analyze_offline(title: str, text: str, seed_topics: Optional[List[str]] = None) -> Dict[str, Any]:
    """Zero-API-key extractive summarizer, sentiment analyzer & topic tagger."""
    combined = f"{title}\n{text}".strip()
    topics = classify_topics(title, text, seed_topics)
    sent = _offline_sentiment(combined)

    sentences = _split_sentences(text)
    if not sentences:
        summary_zh = title[:240]
        key_points = [title[:140]] if title else []
    else:
        all_tokens = _tokenize_for_scoring(combined)
        freq = Counter(all_tokens)
        title_tokens = set(_tokenize_for_scoring(title))
        topic_kws = {
            kw.lower()
            for t in topics
            for kw in TOPIC_DEFINITIONS.get(t, {}).get("keywords", [])
        }

        scored = []
        for idx, s in enumerate(sentences):
            s_tokens = _tokenize_for_scoring(s)
            if not s_tokens:
                continue
            tf_score = sum(freq[tok] for tok in s_tokens) / (len(s_tokens) ** 0.7)
            title_overlap = sum(2.0 for tok in s_tokens if tok in title_tokens)
            kw_bonus = sum(1.5 for kw in topic_kws if kw in s.lower())
            pos_bonus = 2.0 if idx == 0 else (1.0 if idx == 1 else 0.0)
            scored.append((tf_score + title_overlap + kw_bonus + pos_bonus, idx, s))

        scored.sort(key=lambda x: x[0], reverse=True)
        top_indices = sorted(idx for _, idx, _ in scored[:2])
        chosen = [sentences[i] for i in top_indices]
        summary_zh = " ".join(chosen)
        if len(summary_zh) > 320:
            summary_zh = summary_zh[:317].rstrip() + "..."
        chosen_set = set(chosen)
        extra_points = [
            s[:140] + ("..." if len(s) > 140 else "")
            for _, _, s in scored
            if s not in chosen_set
        ]
        key_points = extra_points[:2]

    return {
        "title_en": "",
        "summary_zh": summary_zh,
        "summary_en": "",
        "key_points": key_points,
        "topics": topics,
        "sentiment": sent["sentiment"],
        "sentiment_scores": sent["sentiment_scores"],
        "ai_provider": "offline",
    }


def _build_llm_prompt(title: str, text: str) -> str:
    snippet = text[:4500]
    return (
        "你是一位精炼的中文新闻分析师，专注以下两大领域：\n"
        "1. 中国科技：人工智能（AI/大模型）、网络安全与密码学（RSA/后量子密码/漏洞）、比特币与区块链、芯片半导体。\n"
        "2. 加拿大总理马克·卡尼（Mark Carney）的新计划、经济财政、关税贸易、住房、气候能源、国防与外交政策。\n"
        "请阅读下方新闻（若原文为英文，请直接用流畅自然的简体中文撰写摘要与要点）并严格返回纯 JSON（不要包含 markdown 代码块），结构如下：\n"
        "{\n"
        '  "summary_zh": "1-2句凝练的简体中文 TL;DR 核心摘要",\n'
        '  "key_points": ["中文核心要点1", "中文核心要点2", "中文核心要点3"],\n'
        '  "topics": ["从以下集合中选1-3个: ai, cybersecurity, crypto, chips, tech, carney_economy, carney_policy"],\n'
        '  "sentiment": "positive | neutral | negative",\n'
        '  "sentiment_scores": {"positive": 0.0, "neutral": 0.0, "negative": 0.0}\n'
        "}\n"
        "注意：只有明确涉及马克·卡尼（Mark Carney）的新闻才使用 carney_economy 或 carney_policy。\n"
        "确保 sentiment_scores 三个浮点数在 0 到 1 之间且之和为 1.0。\n\n"
        f"标题：{title}\n"
        f"正文：\n{snippet}"
    )


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    """Extract JSON payload robustly from LLM output."""
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("LLM response did not contain a JSON object.")
    return json.loads(cleaned[start : end + 1])


def _normalize_llm_result(
    parsed: Dict[str, Any],
    provider_label: str,
    fallback_title: str,
    fallback_text: str,
    seed_topics: Optional[List[str]] = None,
) -> Dict[str, Any]:
    valid_topics = set(TOPIC_DEFINITIONS.keys())
    carney_topics = {"carney_economy", "carney_policy"}
    is_carney = (
        bool(seed_topics and any(t in carney_topics for t in seed_topics))
        or ("carney" in f"{fallback_title} {fallback_text}".lower())
        or ("卡尼" in f"{fallback_title} {fallback_text}")
    )
    raw_topics = parsed.get("topics") or []
    topics = [t for t in raw_topics if t in valid_topics]
    if is_carney:
        topics = [t for t in topics if t in carney_topics]
    else:
        topics = [t for t in topics if t not in carney_topics]
    if not topics:
        topics = classify_topics(fallback_title, fallback_text, seed_topics)

    raw_scores = parsed.get("sentiment_scores") or {}
    pos = max(0.0, float(raw_scores.get("positive", 0.33)))
    neu = max(0.0, float(raw_scores.get("neutral", 0.34)))
    neg = max(0.0, float(raw_scores.get("negative", 0.33)))
    total = pos + neu + neg or 1.0
    scores = {
        "positive": round(pos / total, 4),
        "neutral": round(neu / total, 4),
        "negative": round(neg / total, 4),
    }

    sentiment = str(parsed.get("sentiment", "")).lower().strip()
    if sentiment not in ("positive", "neutral", "negative"):
        sentiment = max(scores, key=scores.get)

    key_points = parsed.get("key_points") or []
    if not isinstance(key_points, list):
        key_points = [str(key_points)]
    key_points = [str(p).strip() for p in key_points if str(p).strip()][:4]

    summary_zh = str(parsed.get("summary_zh") or "").strip()
    summary_en = str(parsed.get("summary_en") or "").strip()
    if not summary_zh and summary_en:
        summary_zh = summary_en

    return {
        "title_en": str(parsed.get("title_en") or "").strip(),
        "summary_zh": summary_zh or fallback_title,
        "summary_en": summary_en,
        "key_points": key_points,
        "topics": topics[:3],
        "sentiment": sentiment,
        "sentiment_scores": scores,
        "ai_provider": provider_label,
    }


def _call_gemini(prompt: str) -> Dict[str, Any]:
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{Config.GEMINI_MODEL}:generateContent?key={Config.GEMINI_API_KEY}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(url, json=payload, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return _extract_json_object(text)


def _call_openai_compat(base_url: str, api_key: str, model: str, prompt: str) -> Dict[str, Any]:
    url = f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": "You return only valid JSON."},
            {"role": "user", "content": prompt},
        ],
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=45)
    resp.raise_for_status()
    data = resp.json()
    text = data["choices"][0]["message"]["content"]
    return _extract_json_object(text)


def analyze_article(
    title: str,
    text: str,
    seed_topics: Optional[List[str]] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Analyze a Chinese/English tech article using the active AI provider or offline fallback."""
    active = get_active_provider()
    provider = active["provider"]

    if not use_llm or provider == "offline":
        return analyze_offline(title, text, seed_topics)

    prompt = _build_llm_prompt(title, text)
    try:
        if provider == "gemini":
            parsed = _call_gemini(prompt)
            return _normalize_llm_result(
                parsed, f"gemini:{Config.GEMINI_MODEL}", title, text, seed_topics
            )
        if provider == "openai":
            models = [m.strip() for m in Config.OPENAI_MODEL.split(",") if m.strip()]
            last_exc = None
            for model_id in models:
                try:
                    parsed = _call_openai_compat(
                        Config.OPENAI_BASE_URL, Config.OPENAI_API_KEY, model_id, prompt
                    )
                    return _normalize_llm_result(
                        parsed, f"openai:{model_id}", title, text, seed_topics
                    )
                except Exception as model_exc:
                    last_exc = model_exc
                    continue
            raise last_exc or RuntimeError("No OPENAI_MODEL configured.")
        if provider == "ollama":
            parsed = _call_openai_compat(
                Config.OLLAMA_BASE_URL, "ollama", Config.OLLAMA_MODEL, prompt
            )
            return _normalize_llm_result(
                parsed, f"ollama:{Config.OLLAMA_MODEL}", title, text, seed_topics
            )
    except Exception as exc:
        # Graceful degradation to offline NLP so fetching never crashes
        fallback = analyze_offline(title, text, seed_topics)
        fallback["ai_warning"] = f"LLM ({provider}) failed, fell back to offline NLP: {exc}"
        return fallback

    return analyze_offline(title, text, seed_topics)
