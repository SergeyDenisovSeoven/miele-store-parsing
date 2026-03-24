from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

from lxml.html import fromstring as html_fromstring, tostring as html_tostring


SPACE_RE = re.compile(r"\s+")
PRICE_RE = re.compile(r"(\d[\d\s]*)")
FILE_META_RE = re.compile(r"(?P<ext>[A-Za-z0-9]+)\s*,\s*(?P<size>.+)")
COUNTRY_RE = re.compile(r"Сделано в\s*(?P<country>.+)", re.I)
CODE_RE = re.compile(r"Код товара:\s*(?P<code>[\w\-\/]+)", re.I)
# Matches Bitrix resize_cache image URLs: /upload/resize_cache/iblock/{hash}/{hash2}/{WxH}_1/file.ext
_RESIZE_CACHE_RE = re.compile(
    r"/upload/resize_cache/iblock/([a-f0-9]+)/([a-zA-Z0-9]+)/\d+_\d+_\d+/(.+)"
)
# Parses data-srcset into list of (url, descriptor)
_SRCSET_RE = re.compile(r"([^\s,]+)\s+(\d+w|\d+x)")

DISALLOWED_VIDEO_SUFFIXES = (".mp4", ".webm", ".ogg", ".avi")


def norm_space(value: str | None) -> str | None:
    if value is None:
        return None
    compact = SPACE_RE.sub(" ", value.replace("\xa0", " ")).strip()
    return compact or None


def join_text(values: Iterable[str | None]) -> str | None:
    parts = [norm_space(value) for value in values]
    parts = [part for part in parts if part]
    return " ".join(parts) if parts else None


def parse_price(value: str | None) -> int | None:
    if not value:
        return None
    match = PRICE_RE.search(value.replace("\xa0", " "))
    if not match:
        return None
    return int(match.group(1).replace(" ", ""))


def parse_file_meta(value: str | None) -> tuple[str | None, str | None]:
    value = norm_space(value)
    if not value:
        return None, None
    match = FILE_META_RE.match(value)
    if not match:
        return None, value
    return match.group("ext").lower(), norm_space(match.group("size"))


def canonicalize_url(url: str) -> str:
    split = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(split.query, keep_blank_values=True) if k.lower() not in {"k_region", "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content"}]
    normalized_path = split.path.rstrip("/") if split.path.endswith(".html") else split.path
    return urlunsplit((split.scheme, split.netloc, normalized_path, "&".join(f"{k}={v}" for k, v in query), ""))


def absolute_url(base_url: str, maybe_relative: str | None) -> str | None:
    if not maybe_relative:
        return None
    return urljoin(base_url, maybe_relative)


def make_product_key(url: str) -> str:
    return hashlib.sha1(canonicalize_url(url).encode("utf-8")).hexdigest()


def extract_slug(url: str | None) -> str | None:
    """Extract symbolic code (slug) from a product URL.

    Takes the last path segment and strips the ``.html`` suffix.
    Example: ``/market/cat/product-name.html`` → ``product-name``
    """
    if not url:
        return None
    path = urlsplit(url).path.rstrip("/")
    last_segment = path.rsplit("/", 1)[-1] if "/" in path else path
    if last_segment.endswith(".html"):
        last_segment = last_segment[:-5]
    return last_segment or None


_COUNTRY_NORM: dict[str, str] = {
    "германии": "Германия",
    "германия": "Германия",
    "швейцарии": "Швейцария",
    "швейцария": "Швейцария",
    "турции": "Турция",
    "турция": "Турция",
    "чехии": "Чехия",
    "чехия": "Чехия",
    "китае": "Китай",
    "китай": "Китай",
    "италии": "Италия",
    "италия": "Италия",
}


def detect_country(text: str | None) -> str | None:
    text = norm_space(text)
    if not text:
        return None
    match = COUNTRY_RE.search(text)
    if match:
        raw = norm_space(match.group("country")) or ""
        return _COUNTRY_NORM.get(raw.lower().rstrip("."), raw)
    return text


def detect_code_store(text: str | None) -> str | None:
    text = norm_space(text)
    if not text:
        return None
    match = CODE_RE.search(text)
    if match:
        return norm_space(match.group("code"))
    return None


def map_doc_type(title: str | None) -> str:
    title = (title or "").lower()
    if "кулинар" in title:
        return "cookbook"
    if "схем" in title:
        return "scheme"
    if "установк" in title:
        return "installation_manual"
    if "инструкц" in title:
        return "manual"
    return "other"


def availability_from_schema(url: str | None) -> str | None:
    if not url:
        return None
    tail = url.rsplit("/", 1)[-1].lower()
    mapping = {
        "instock": "В наличии",
        "outofstock": "Нет в наличии",
        "preorder": "Предзаказ",
        "limitedavailability": "Ограничено",
    }
    return mapping.get(tail)


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def original_image_url(base_url: str, data_srcset: str | None, fallback_href: str | None) -> str | None:
    """Extract the highest-resolution (original) image URL from data-srcset.

    Bitrix stores images with ``data-srcset`` like:
        /upload/resize_cache/.../1106_880_1/img.jpg 768w, /upload/iblock/.../img.jpg 1280w

    The 1280w variant is the original un-resized file.  When ``data_srcset``
    is unavailable we try to strip the ``resize_cache`` parts from *fallback_href*.
    """
    if data_srcset:
        best_url, best_w = None, 0
        for match in _SRCSET_RE.finditer(data_srcset):
            url, descriptor = match.group(1), match.group(2)
            if descriptor.endswith("w"):
                w = int(descriptor[:-1])
                if w > best_w:
                    best_w = w
                    best_url = url
        if best_url:
            return absolute_url(base_url, best_url)

    # Fallback: try to reconstruct original from resize_cache URL
    if fallback_href:
        m = _RESIZE_CACHE_RE.search(fallback_href)
        if m:
            orig_path = f"/upload/iblock/{m.group(1)}/{m.group(2)}/{m.group(3)}"
            return absolute_url(base_url, orig_path)
        return absolute_url(base_url, fallback_href)

    return None


def is_video_url(url: str) -> bool:
    """Return True if the URL points to a video file."""
    lower = url.lower().split("?", 1)[0]
    return any(lower.endswith(ext) for ext in DISALLOWED_VIDEO_SUFFIXES)


def html_to_text(html_fragment: str) -> str:
    """Convert an HTML fragment to clean plain text, preserving paragraph boundaries."""
    try:
        tree = html_fromstring(f"<div>{html_fragment}</div>")
    except Exception:
        return norm_space(html_fragment)

    # text_content() strips all tags; we insert newlines between block elements
    for br in tree.iter("br"):
        br.tail = "\n" + (br.tail or "")
    for tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"):
        for el in tree.iter(tag):
            el.text = "\n" + (el.text or "")
            el.tail = "\n" + (el.tail or "")

    raw = tree.text_content()
    # Collapse runs of whitespace within lines, then collapse blank lines
    lines = [SPACE_RE.sub(" ", line).strip() for line in raw.splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines) or ""


def clean_html_fragment(html_fragment: str) -> str | None:
    """Sanitise an HTML fragment: remove class/style/data-* attrs; keep semantic tags."""
    try:
        tree = html_fromstring(f"<div>{html_fragment}</div>")
    except Exception:
        return None

    _ALLOWED_TAGS = {"p", "b", "strong", "i", "em", "ul", "ol", "li", "br", "a", "span", "h2", "h3", "h4", "h5"}

    # Remove "Развернуть" compressor buttons
    for el in tree.cssselect(".text-compressor-button"):
        el.getparent().remove(el)

    for el in tree.iter():
        if el.tag is not None and hasattr(el.tag, "lower"):
            # Strip all attributes except href on <a>
            kept = {}
            if el.tag == "a" and el.get("href"):
                kept["href"] = el.get("href")
            for attr in list(el.attrib):
                del el.attrib[attr]
            for k, v in kept.items():
                el.set(k, v)

    result = html_tostring(tree, encoding="unicode")
    # Remove the wrapper <div>
    if result.startswith("<div>") and result.endswith("</div>"):
        result = result[5:-6]
    result = result.strip()
    return result or None

