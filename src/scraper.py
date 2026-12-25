"""Chinese & English web article scraper with SSRF and response-size protections."""

import ipaddress
import re
import socket
from typing import Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse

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

_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def is_valid_url(text: str) -> bool:
    """Return True if text looks like an http(s) URL without control characters."""
    if not text:
        return False
    cleaned = text.strip()
    if any(ch in cleaned for ch in ("\n", "\r", "\t", " ")):
        return False
    parsed = urlparse(cleaned)
    hostname = parsed.hostname
    if parsed.scheme not in ("http", "https") or not hostname:
        return False
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return "." in hostname and not hostname.startswith(".")


def _is_public_ip(ip_obj: ipaddress._BaseAddress) -> bool:
    """Return True only for globally routable unicast IP addresses."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return (
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
        and not ip_obj.is_unspecified
    )


def _is_safe_public_host(url: str) -> bool:
    """Prevent SSRF against localhost, link-local, metadata, or private LAN addresses.

    Fails closed on resolution or parsing errors.
    """
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = (parsed.hostname or "").strip().lower().rstrip(".")
        if not hostname:
            return False
        if hostname in ("localhost", "127.0.0.1", "::1") or hostname.endswith((".localhost", ".local", ".internal")):
            return False

        try:
            ip = ipaddress.ip_address(hostname)
            return _is_public_ip(ip)
        except ValueError:
            pass

        infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        if not infos:
            return False
        for info in infos:
            ip_str = info[4][0].split("%")[0]
            ip = ipaddress.ip_address(ip_str)
            if not _is_public_ip(ip):
                return False
        return True
    except Exception:
        return False


def safe_http_get(
    url: str,
    *,
    timeout: Optional[int] = None,
    max_bytes: Optional[int] = None,
    max_redirects: int = 5,
    headers: Optional[Dict[str, str]] = None,
    session: Optional[requests.Session] = None,
) -> Tuple[str, bytes, Dict[str, str]]:
    """Fetch a URL while validating every redirect hop against SSRF and enforcing a size cap."""
    current_url = url.strip()
    limit_bytes = max_bytes if max_bytes is not None else Config.MAX_RESPONSE_BYTES
    req_timeout = timeout or Config.REQUEST_TIMEOUT
    req_headers = headers or DEFAULT_HEADERS
    client = session or requests

    for _ in range(max_redirects + 1):
        if not is_valid_url(current_url):
            raise ValueError(f"Invalid URL: {current_url}")
        if not _is_safe_public_host(current_url):
            raise ValueError("Refusing to fetch private, local, or unresolvable network address.")

        with client.get(
            current_url,
            headers=req_headers,
            timeout=req_timeout,
            allow_redirects=False,
            stream=True,
        ) as res:
            if res.status_code in _REDIRECT_STATUSES and res.headers.get("Location"):
                current_url = urljoin(current_url, res.headers["Location"].strip())
                continue

            res.raise_for_status()
            content_length = res.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > limit_bytes:
                        raise ValueError("Response exceeds maximum allowed size.")
                except ValueError as exc:
                    if "maximum allowed size" in str(exc):
                        raise

            chunks = []
            total = 0
            for chunk in res.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > limit_bytes:
                    raise ValueError("Response exceeds maximum allowed size.")
                chunks.append(chunk)

            return current_url, b"".join(chunks), dict(res.headers)

    raise ValueError(f"Too many redirects (>{max_redirects}) while fetching URL.")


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


def _decode_bytes(raw_bytes: bytes, content_type: str = "") -> str:
    """Properly decode Chinese & English web pages (UTF-8, GB18030, GBK)."""
    ct_lower = (content_type or "").lower()
    m = re.search(r"charset=([^\s;\"']+)", ct_lower)
    if m:
        charset = m.group(1).strip().lower()
        if charset in ("gb2312", "gbk"):
            charset = "gb18030"
        try:
            return raw_bytes.decode(charset, errors="replace")
        except LookupError:
            pass

    # Check HTML meta charset tag in the head bytes
    head_sample = raw_bytes[:2048].decode("ascii", errors="ignore").lower()
    m_meta = re.search(r"charset=[\"']?([a-z0-9_\-]+)", head_sample)
    if m_meta:
        charset = m_meta.group(1).strip().lower()
        if charset in ("gb2312", "gbk"):
            charset = "gb18030"
        try:
            return raw_bytes.decode(charset, errors="strict")
        except (LookupError, UnicodeDecodeError):
            pass

    for enc in ("utf-8", "gb18030"):
        try:
            return raw_bytes.decode(enc, errors="strict")
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def scrape_url(url: str, timeout: Optional[int] = None) -> Dict[str, str]:
    """Fetch a webpage and extract its title and main readable content."""
    final_url, raw_bytes, resp_headers = safe_http_get(url, timeout=timeout)
    content_type = resp_headers.get("Content-Type") or resp_headers.get("content-type") or ""
    html_text = _decode_bytes(raw_bytes, content_type)
    soup = BeautifulSoup(html_text, "html.parser")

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
        "url": final_url,
        "title": title or urlparse(final_url).netloc,
        "content": content,
    }
