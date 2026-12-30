from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from defusedxml import ElementTree as SafeET

TRACKING_PARAMS_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "ref_")
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Z0-9]+)\b", re.IGNORECASE)
ARXIV_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)", re.IGNORECASE)
PMID_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")


def canonicalize_url(raw_url: str) -> str:
    """Normalize URL and remove analytics/tracking query parameters."""
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith(TRACKING_PARAMS_PREFIXES)
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            urlencode(filtered_query, doseq=True),
            "",
        )
    )


def compute_dedup_hash(canonical_url: str, title: str = "") -> str:
    basis = f"{canonical_url.strip().lower()}|{title.strip().lower()[:140]}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def strip_html(text: str, max_len: int = 1200) -> str:
    no_tags = HTML_TAG_RE.sub(" ", text or "")
    compact = re.sub(r"\s+", " ", no_tags).strip()
    return compact[:max_len]


def parse_date_safe(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    raw = value.strip()
    # Try ISO 8601 first
    iso_candidate = raw.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso_candidate).date()
    except ValueError:
        pass
    # Try RFC 2822 (RSS pubDate)
    try:
        return parsedate_to_datetime(raw).date()
    except (TypeError, ValueError):
        pass
    # Fallback YYYY-MM-DD prefix
    match = re.match(r"(\d{4}-\d{2}-\d{2})", raw)
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            return None
    return None


def extract_doi(text: str) -> Optional[str]:
    match = DOI_RE.search(text or "")
    return match.group(1).rstrip(".,);") if match else None


def extract_arxiv_id(text: str) -> Optional[str]:
    match = ARXIV_RE.search(text or "")
    return match.group(1) if match else None


def extract_pmid(url: str) -> Optional[str]:
    match = PMID_RE.search(url or "")
    return match.group(1) if match else None


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def parse_feed_xml(xml_text: str, max_items: int = 20) -> list[dict[str, Optional[str]]]:
    """Safely parse RSS 2.0 / Atom 1.0 feeds using defusedxml (XXE-safe)."""
    root = SafeET.fromstring(xml_text)
    root_name = _local_name(root.tag)
    entries: list[dict[str, Optional[str]]] = []

    if root_name == "rss" or root_name == "rdf":
        items = [el for el in root.iter() if _local_name(el.tag) == "item"]
        for item in items[:max_items]:
            title = url = pub_date = summary = None
            for child in item:
                tag = _local_name(child.tag)
                text = (child.text or "").strip()
                if tag == "title" and text:
                    title = text
                elif tag == "link" and text:
                    url = text
                elif tag in {"pubdate", "date"} and text:
                    pub_date = text
                elif tag in {"description", "encoded"} and text and not summary:
                    summary = strip_html(text)
            if title and url:
                entries.append(
                    {"title": title, "url": url, "pub_date": pub_date, "summary": summary or ""}
                )
        return entries

    # Atom 1.0
    atom_entries = [el for el in root.iter() if _local_name(el.tag) == "entry"]
    for entry in atom_entries[:max_items]:
        title = url = pub_date = summary = None
        for child in entry:
            tag = _local_name(child.tag)
            text = (child.text or "").strip()
            if tag == "title" and text:
                title = text
            elif tag == "link":
                href = child.attrib.get("href", "").strip()
                rel = child.attrib.get("rel", "alternate").lower()
                if href and (rel == "alternate" or not url):
                    url = href
            elif tag in {"published", "updated"} and text and not pub_date:
                pub_date = text
            elif tag in {"summary", "content"} and text and not summary:
                summary = strip_html(text)
        if title and url:
            entries.append(
                {"title": title, "url": url, "pub_date": pub_date, "summary": summary or ""}
            )
    return entries


def parse_sitemap_news_urls(xml_text: str, max_items: int = 10) -> list[dict[str, Optional[str]]]:
    """Extract public /news/ or /research/ URLs from an official sitemap.xml (defusedxml)."""
    root = SafeET.fromstring(xml_text)
    results: list[dict[str, Optional[str]]] = []
    for url_node in root.iter():
        if _local_name(url_node.tag) != "url":
            continue
        loc = lastmod = None
        for child in url_node:
            tag = _local_name(child.tag)
            text = (child.text or "").strip()
            if tag == "loc":
                loc = text
            elif tag == "lastmod":
                lastmod = text
        if loc and any(seg in loc.lower() for seg in ("/news/", "/research/", "/blog/")):
            results.append({"url": loc, "lastmod": lastmod})
    results.sort(key=lambda item: item.get("lastmod") or "", reverse=True)
    return results[:max_items]
