"""Chinese & English web article scraper (upgraded from TL-DR's scraper.py)."""

import ipaddress
import re
import socket
from typing import Dict, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from src.config import Config

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

NOISE_TAGS = [
    "script", "style", "noscript", "iframe", "svg", "nav", "footer",
    "header", "aside", "form", "button", "advertisement",
]


def is_valid_url(text: str) -> bool:
    """Return True if text looks like an http(s) URL."""
    if not text or "\n" in text.strip():
        return False
    parsed = urlparse(text.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and "." in parsed.netloc


def _is_safe_public_host(url: str) -> bool:
    """Prevent SSRF against localhost / private LAN addresses."""
    try:
        hostname = urlparse(url).hostname
        if not hostname:
            return False
        if hostname.lower() in ("localhost", "127.0.0.1", "::1"):
            return False
        infos = socket.getaddrinfo(hostname, None)
        for info in infos:
            ip_str = info[4][0]
            ip = ipaddress.ip_address(ip_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        return True
    except Exception:
        # Allow DNS failures to be surfaced cleanly by requests
        return True


def clean_html_text(html_or_text: str) -> str:
    """Strip HTML tags and normalize whitespace for Chinese/English text."""
    if not html_or_text:
        return ""
    if "<" in html_or_text and ">" in html_or_text:
        soup = BeautifulSoup(html_or_text, "html.parser")
        for tag in soup(NOISE_TAGS):
            tag.decompose()
        text = soup.get_text(separator="\n")
    else:
        text = html_or_text

    # Normalize lines & whitespace
    lines = [re.sub(r"[ \t\u3000]+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines)


def _decode_response(res: requests.Response) -> str:
    """Properly decode Chinese web pages (UTF-8, GB18030, GBK)."""
    content_type = res.headers.get("Content-Type", "").lower()
    if "charset=" in content_type:
        return res.text
    apparent = (res.apparent_encoding or "utf-8").lower()
    if apparent in ("gb2312", "gbk"):
        apparent = "gb18030"
    res.encoding = apparent
    return res.text


def scrape_url(url: str, timeout: Optional[int] = None) -> Dict[str, str]:
    """Fetch a webpage and extract its title and main readable content."""
    url = url.strip()
    if not is_valid_url(url):
        raise ValueError(f"Invalid URL: {url}")
    if not _is_safe_public_host(url):
        raise ValueError("Refusing to fetch private or local network address.")

    res = requests.get(
        url,
        headers=DEFAULT_HEADERS,
        timeout=timeout or Config.REQUEST_TIMEOUT,
        allow_redirects=True,
    )
    res.raise_for_status()
    html = _decode_response(res)
    soup = BeautifulSoup(html, "html.parser")

    # Extract title before decomposing tags
    title = ""
    og_title = soup.find("meta", attrs={"property": "og:title"})
    if og_title and og_title.get("content"):
        title = og_title["content"].strip()
    elif soup.title and soup.title.string:
        title = soup.title.string.strip()
    elif soup.find("h1"):
        title = soup.find("h1").get_text(strip=True)

    # Remove noise elements
    for tag in soup(NOISE_TAGS):
        tag.decompose()

    # Prefer semantic article containers
    container = (
        soup.find("article")
        or soup.find("main")
        or soup.find("div", class_=re.compile(r"(article|post|content|entry|detail)", re.I))
        or soup.body
        or soup
    )

    paragraphs = []
    for p in container.find_all(["p", "h2", "h3", "li"]):
        txt = re.sub(r"\s+", " ", p.get_text()).strip()
        # Support Chinese (no spaces!) and English: require at least 12 characters
        if len(txt) >= 12:
            paragraphs.append(txt)

    if not paragraphs:
        fallback = clean_html_text(container.get_text())
        paragraphs = [line for line in fallback.splitlines() if len(line) >= 12]

    # Deduplicate consecutive identical lines
    deduped = []
    for para in paragraphs:
        if not deduped or deduped[-1] != para:
            deduped.append(para)

    content = "\n".join(deduped)[:12000]
    if not content:
        raise ValueError("Could not extract readable text from the page.")

    return {
        "url": res.url,
        "title": title or urlparse(url).netloc,
        "content": content,
    }
