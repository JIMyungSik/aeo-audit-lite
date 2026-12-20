#!/usr/bin/env python3
"""AEO & Local SEO Audit CLI (Lite) — zero-dependency Python 3.9+ auditing tool.

Checks technical SEO and AI-search (ChatGPT, Claude, Perplexity) crawlability
signals for any public URL using only the Python standard library.
Read-only: sends HTTP GET requests and never modifies remote resources.
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

__version__ = "0.1.0"

USER_AGENT = f"Mozilla/5.0 (compatible; AEOAuditCLI/{__version__})"
DEFAULT_TIMEOUT = 15
MAX_BYTES = 1_000_000
AI_BOTS = ("GPTBot", "OAI-SearchBot", "ClaudeBot", "PerplexityBot")
TRACKED_AGENTS = ("*",) + AI_BOTS
SKIP_TEXT_TAGS = frozenset({"script", "style", "noscript", "template", "svg"})
FEED_MIME_TYPES = frozenset(
    {
        "application/rss+xml",
        "application/atom+xml",
        "application/xml",
        "text/xml",
    }
)


def normalize_url(raw: str) -> str:
    url = raw.strip()
    if not url:
        raise ValueError("URL cannot be empty")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    if not parsed.netloc:
        raise ValueError(f"Invalid URL: {raw!r}")
    path = parsed.path or "/"
    rebuilt = f"{parsed.scheme.lower()}://{parsed.netloc}{path}"
    if parsed.query:
        rebuilt += f"?{parsed.query}"
    return rebuilt


def origin_of(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme.lower()}://{parsed.netloc}"


def fetch(url: str, timeout: int = DEFAULT_TIMEOUT, retries: int = 2) -> dict[str, Any]:
    """Fetch a URL and return status, final_url, body, headers, content_type, error."""
    req = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml,text/plain;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "gzip, identity",
        },
    )
    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            with urlopen(req, timeout=timeout) as res:
                raw = res.read(MAX_BYTES)
                headers = {k.lower(): v for k, v in res.headers.items()}
                if "gzip" in headers.get("content-encoding", "").lower():
                    try:
                        raw = gzip.decompress(raw)
                    except OSError:
                        pass
                body = raw.decode("utf-8", "replace")
                return {
                    "status": getattr(res, "status", 200),
                    "final_url": res.geturl(),
                    "body": body,
                    "headers": headers,
                    "content_type": headers.get("content-type", ""),
                    "error": "",
                }
        except HTTPError as exc:
            headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
            try:
                raw = exc.read(200_000)
                if "gzip" in headers.get("content-encoding", "").lower():
                    try:
                        raw = gzip.decompress(raw)
                    except OSError:
                        pass
                body = raw.decode("utf-8", "replace")
            except Exception:
                body = ""
            return {
                "status": exc.code,
                "final_url": exc.geturl() or url,
                "body": body,
                "headers": headers,
                "content_type": headers.get("content-type", ""),
                "error": f"HTTP {exc.code}",
            }
        except (URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            if attempt < retries:
                time.sleep(0.4)
    return {
        "status": 0,
        "final_url": url,
        "body": "",
        "headers": {},
        "content_type": "",
        "error": last_error or "Connection failed",
    }


class PageHTMLParser(HTMLParser):
    """Extract SEO, Open Graph, JSON-LD, feed links, headings, and visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.in_title = False
        self.title_parts: list[str] = []
        self.in_h1 = False
        self.h1_parts: list[str] = []
        self.h1_list: list[str] = []
        self.in_ldjson = False
        self.ldjson_parts: list[str] = []
        self.ldjson_blocks: list[str] = []
        self.skip_depth = 0
        self.text_parts: list[str] = []
        self.meta_by_name: dict[str, str] = {}
        self.meta_by_prop: dict[str, str] = {}
        self.canonical = ""
        self.feed_links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}

        if t == "html" and attr_map.get("lang") and not self.lang:
            self.lang = attr_map["lang"]
        elif t == "title":
            self.in_title = True
        elif t == "h1":
            self.in_h1 = True
            self.h1_parts = []
        elif t == "meta":
            name = attr_map.get("name", "").lower()
            prop = attr_map.get("property", "").lower()
            content = attr_map.get("content", "")
            if name and name not in self.meta_by_name:
                self.meta_by_name[name] = content
            if prop and prop not in self.meta_by_prop:
                self.meta_by_prop[prop] = content
        elif t == "link":
            rel_tokens = set(attr_map.get("rel", "").lower().split())
            href = attr_map.get("href", "")
            if "canonical" in rel_tokens and href and not self.canonical:
                self.canonical = href
            if "alternate" in rel_tokens and href:
                link_type = attr_map.get("type", "").lower().split(";")[0].strip()
                if link_type in FEED_MIME_TYPES:
                    self.feed_links.append(href)
        elif t == "script":
            script_type = attr_map.get("type", "").lower().split(";")[0].strip()
            if script_type == "application/ld+json":
                self.in_ldjson = True
                self.ldjson_parts = []
            self.skip_depth += 1
            return

        if t in SKIP_TEXT_TAGS:
            self.skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self.in_title = False
        elif t == "h1" and self.in_h1:
            self.in_h1 = False
            text = re.sub(r"\s+", " ", "".join(self.h1_parts)).strip()
            self.h1_list.append(text)
            self.h1_parts = []
        elif t == "script":
            if self.in_ldjson:
                self.in_ldjson = False
                raw = "".join(self.ldjson_parts).strip()
                if raw:
                    self.ldjson_blocks.append(raw)
                self.ldjson_parts = []
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return

        if t in SKIP_TEXT_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        if self.in_h1:
            self.h1_parts.append(data)
        if self.in_ldjson:
            self.ldjson_parts.append(data)
        if self.skip_depth == 0:
            self.text_parts.append(data)

    @property
    def title(self) -> str:
        return re.sub(r"\s+", " ", html.unescape("".join(self.title_parts))).strip()

    @property
    def visible_text(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.text_parts)).strip()


def extract_json_ld(blocks: list[str]) -> tuple[list[str], int]:
    """Return (unique_schema_types, parse_error_count)."""
    types: list[str] = []
    errors = 0
    for block in blocks:
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            errors += 1
            continue
        stack: list[Any] = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop(0)
            if isinstance(item, dict):
                graph = item.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
                raw_type = item.get("@type")
                if isinstance(raw_type, str) and raw_type:
                    types.append(raw_type)
                elif isinstance(raw_type, list):
                    for t in raw_type:
                        if isinstance(t, str) and t:
                            types.append(t)
    deduped = list(dict.fromkeys(types))
    return deduped, errors


def parse_robots_txt(text: str) -> dict[str, Any]:
    """Parse robots.txt into RFC 9309 User-agent groups and Sitemap directives."""
    groups: list[dict[str, Any]] = []
    sitemaps: list[str] = []

    current_agents: list[str] = []
    current_rules: list[tuple[str, str]] = []
    seen_rule = False

    def flush() -> None:
        nonlocal current_agents, current_rules, seen_rule
        if current_agents:
            groups.append({"agents": current_agents, "rules": current_rules})
        current_agents = []
        current_rules = []
        seen_rule = False

    cleaned = text.lstrip("\ufeff")
    for raw_line in cleaned.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = line.split(":", 1)
        field = field.strip().lower()
        value = value.strip()

        if field == "sitemap":
            if value:
                sitemaps.append(value)
        elif field == "user-agent":
            if seen_rule:
                flush()
            if value:
                current_agents.append(value.lower())
        elif field in ("allow", "disallow"):
            seen_rule = True
            current_rules.append((field, value))

    flush()
    return {"groups": groups, "sitemaps": list(dict.fromkeys(sitemaps))}


def _robots_pattern_matches(pattern: str, path: str) -> bool:
    if not pattern:
        return False
    end_anchor = pattern.endswith("$")
    body = pattern[:-1] if end_anchor else pattern
    regex = "^" + ".*".join(re.escape(part) for part in body.split("*"))
    if end_anchor:
        regex += "$"
    return re.match(regex, path) is not None


def _evaluate_rules(rules: list[tuple[str, str]], path: str) -> tuple[str | None, str]:
    """Evaluate Allow/Disallow rules for a path using longest-match precedence.

    Returns ("allow" | "disallow" | None, matched_directive_text).
    """
    best_len = -1
    best_action: str | None = None
    best_rule = ""

    for directive, pattern in rules:
        if directive == "disallow" and pattern == "":
            # Per RFC 9309, empty Disallow means nothing is disallowed.
            if best_len < 0:
                best_action = "allow"
                best_rule = "Disallow: (empty)"
            continue
        if directive == "allow" and pattern == "":
            continue
        if not _robots_pattern_matches(pattern, path):
            continue
        match_len = len(pattern)
        if match_len > best_len or (match_len == best_len and directive == "allow"):
            best_len = match_len
            best_action = directive
            best_rule = f"{directive.capitalize()}: {pattern}"

    return best_action, best_rule


def evaluate_robots_agents(
    parsed_robots: dict[str, Any],
    robots_status: int,
    target_path: str,
) -> dict[str, dict[str, str]]:
    """Evaluate crawl status for *, GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot.

    Status values:
      - ALLOWED: explicitly permitted by matching Allow/non-blocking rule
      - BLOCKED: blocked by an explicit or wildcard Disallow rule
      - DEFAULT: no explicit agent rule (falls back to non-blocking wildcard or no robots.txt)
    """
    results: dict[str, dict[str, str]] = {}
    if robots_status != 200:
        for agent in TRACKED_AGENTS:
            results[agent] = {
                "status": "DEFAULT",
                "source": "none",
                "rule": f"robots.txt HTTP {robots_status or 'ERR'}",
            }
        return results

    groups = parsed_robots["groups"]
    wildcard_rules: list[tuple[str, str]] = []
    for g in groups:
        if "*" in g["agents"]:
            wildcard_rules.extend(g["rules"])

    for agent in TRACKED_AGENTS:
        key = agent.lower()
        if key == "*":
            if not wildcard_rules:
                results[agent] = {"status": "DEFAULT", "source": "none", "rule": "no * group"}
                continue
            action, rule = _evaluate_rules(wildcard_rules, target_path)
            if action == "disallow":
                results[agent] = {"status": "BLOCKED", "source": "explicit", "rule": rule}
            elif action == "allow":
                results[agent] = {"status": "ALLOWED", "source": "explicit", "rule": rule}
            else:
                results[agent] = {
                    "status": "ALLOWED",
                    "source": "explicit",
                    "rule": "no blocking rule for path",
                }
            continue

        explicit_rules: list[tuple[str, str]] = []
        has_explicit = False
        for g in groups:
            if key in g["agents"]:
                has_explicit = True
                explicit_rules.extend(g["rules"])

        if has_explicit:
            action, rule = _evaluate_rules(explicit_rules, target_path)
            if action == "disallow":
                results[agent] = {"status": "BLOCKED", "source": "explicit", "rule": rule}
            elif action == "allow":
                results[agent] = {"status": "ALLOWED", "source": "explicit", "rule": rule}
            else:
                results[agent] = {
                    "status": "ALLOWED",
                    "source": "explicit",
                    "rule": "explicit group, path not disallowed",
                }
        elif wildcard_rules:
            action, rule = _evaluate_rules(wildcard_rules, target_path)
            if action == "disallow":
                results[agent] = {
                    "status": "BLOCKED",
                    "source": "wildcard",
                    "rule": f"{rule} (via *)",
                }
            else:
                detail = f"{rule} (via *)" if rule else "inherits * (not blocked)"
                results[agent] = {
                    "status": "DEFAULT",
                    "source": "wildcard",
                    "rule": detail,
                }
        else:
            results[agent] = {"status": "DEFAULT", "source": "none", "rule": "no matching rule"}

    return results


def looks_like_html(body: str, content_type: str = "") -> bool:
    if "text/html" in content_type.lower():
        return True
    head = body.lstrip()[:200].lower()
    return head.startswith("<!doctype html") or head.startswith("<html")


def extract_sitemap_locs(xml_text: str) -> list[str]:
    return [loc.strip() for loc in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", xml_text, re.I)]


def inspect_sitemap(origin: str, robots_sitemaps: list[str], timeout: int) -> dict[str, Any]:
    candidates = list(robots_sitemaps) if robots_sitemaps else []
    default_url = f"{origin}/sitemap.xml"
    if default_url not in candidates:
        candidates.append(default_url)

    chosen_url = candidates[0]
    res = fetch(chosen_url, timeout=timeout)
    if res["status"] != 200 and len(candidates) > 1:
        for alt in candidates[1:]:
            alt_res = fetch(alt, timeout=timeout)
            if alt_res["status"] == 200:
                chosen_url = alt
                res = alt_res
                break

    if res["status"] != 200:
        return {
            "url": chosen_url,
            "status": res["status"],
            "is_index": False,
            "url_count": 0,
            "sampled_children": 0,
        }

    xml_text = res["body"]
    is_index = "<sitemapindex" in xml_text.lower()
    locs = extract_sitemap_locs(xml_text)
    sampled_children = 0

    if is_index:
        child_urls = locs[:3]
        sampled_children = len(child_urls)
        collected: list[str] = []
        for child in child_urls:
            child_res = fetch(child, timeout=timeout)
            if child_res["status"] == 200:
                collected.extend(extract_sitemap_locs(child_res["body"]))
        locs = collected

    return {
        "url": chosen_url,
        "status": res["status"],
        "is_index": is_index,
        "url_count": len(locs),
        "sampled_children": sampled_children,
    }


def inspect_llms_txt(final_url: str, origin: str, timeout: int) -> dict[str, Any]:
    parsed = urlparse(final_url)
    candidates: list[str] = []
    if parsed.path and parsed.path != "/":
        sub_base = final_url.split("?", 1)[0].rstrip("/")
        candidates.append(f"{sub_base}/llms.txt")
    candidates.append(f"{origin}/llms.txt")

    last_res: dict[str, Any] = {"status": 0, "body": "", "content_type": ""}
    checked_url = candidates[-1]
    for url in candidates:
        res = fetch(url, timeout=timeout)
        checked_url = url
        last_res = res
        if res["status"] == 200 and not looks_like_html(res["body"], res["content_type"]):
            text = res["body"].strip()
            return {
                "url": url,
                "status": 200,
                "valid_text": len(text) >= 50,
                "chars": len(text),
                "lines": len(text.splitlines()) if text else 0,
                "html_fallback": False,
            }

    html_fallback = last_res["status"] == 200 and looks_like_html(
        last_res["body"], last_res["content_type"]
    )
    return {
        "url": checked_url,
        "status": last_res["status"],
        "valid_text": False,
        "chars": 0 if html_fallback else len(last_res["body"].strip()),
        "lines": 0,
        "html_fallback": html_fallback,
    }


def inspect_feed(
    final_url: str,
    origin: str,
    html_feed_links: list[str],
    timeout: int,
) -> dict[str, Any]:
    candidates: list[str] = [urljoin(final_url, href) for href in html_feed_links]
    for path in ("/feed.xml", "/rss.xml", "/atom.xml"):
        url = f"{origin}{path}"
        if url not in candidates:
            candidates.append(url)

    first_checked = candidates[0]
    first_status = 0
    for idx, url in enumerate(candidates):
        res = fetch(url, timeout=timeout)
        if idx == 0:
            first_status = res["status"]
        if res["status"] == 200:
            head = res["body"].lstrip()[:600].lower()
            if any(marker in head for marker in ("<rss", "<feed", "<rdf:rdf")):
                items = len(re.findall(r"<(?:item|entry)\b", res["body"], re.I))
                return {
                    "url": url,
                    "status": 200,
                    "valid_xml": True,
                    "items": items,
                }

    return {
        "url": first_checked,
        "status": first_status,
        "valid_xml": False,
        "items": 0,
    }


def audit_url(raw_url: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    started = time.monotonic()
    target = normalize_url(raw_url)
    page = fetch(target, timeout=timeout)
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    final_url = page["final_url"] or target
    origin = origin_of(final_url)
    parsed_final = urlparse(final_url)
    target_path = parsed_final.path or "/"

    if page["status"] == 0:
        return {
            "version": __version__,
            "input_url": target,
            "final_url": final_url,
            "checked_at": checked_at,
            "duration_s": round(time.monotonic() - started, 2),
            "http_status": 0,
            "error": page["error"],
            "score": 0,
            "max_score": 13,
            "checks": [],
        }

    parser = PageHTMLParser()
    parser.feed(page["body"])

    title = parser.title
    description = html.unescape(parser.meta_by_name.get("description", "")).strip()
    meta_robots = parser.meta_by_name.get("robots", "")
    viewport = parser.meta_by_name.get("viewport", "")
    og_title = html.unescape(parser.meta_by_prop.get("og:title", "")).strip()
    og_image = parser.meta_by_prop.get("og:image", "").strip()
    canonical_raw = parser.canonical
    canonical_resolved = urljoin(final_url, canonical_raw) if canonical_raw else ""
    canonical_matches = bool(canonical_resolved) and (
        canonical_resolved.rstrip("/") == final_url.rstrip("/")
    )
    h1_count = len(parser.h1_list)
    h1_text = parser.h1_list[0] if parser.h1_list else ""
    schema_types, schema_errors = extract_json_ld(parser.ldjson_blocks)

    visible_text = parser.visible_text
    visible_chars = len(visible_text)
    visible_words = len(visible_text.split()) if visible_text else 0

    robots_url = f"{origin}/robots.txt"
    robots_res = fetch(robots_url, timeout=timeout)
    parsed_robots = (
        parse_robots_txt(robots_res["body"])
        if robots_res["status"] == 200
        else {"groups": [], "sitemaps": []}
    )
    ai_agents = evaluate_robots_agents(parsed_robots, robots_res["status"], target_path)
    blocked_ai = [bot for bot in AI_BOTS if ai_agents[bot]["status"] == "BLOCKED"]
    wildcard_blocked = ai_agents["*"]["status"] == "BLOCKED"

    sitemap = inspect_sitemap(origin, parsed_robots["sitemaps"], timeout=timeout)
    llms = inspect_llms_txt(final_url, origin, timeout=timeout)
    feed = inspect_feed(final_url, origin, parser.feed_links, timeout=timeout)

    noindex = "noindex" in meta_robots.lower()
    http_ok = page["status"] == 200 and not noindex

    checks = [
        {
            "id": "http_status",
            "label": "HTTP 200 & Indexable",
            "category": "Technical SEO",
            "passed": http_ok,
            "detail": (
                f"HTTP {page['status']}" + (f" (meta robots: {meta_robots})" if noindex else "")
            ),
            "fix": (
                "Ensure the target URL returns HTTP 200 without a noindex directive."
                if not http_ok
                else ""
            ),
        },
        {
            "id": "title",
            "label": "Title Tag (10-70 chars)",
            "category": "On-Page SEO",
            "passed": 10 <= len(title) <= 70,
            "detail": f"{len(title)} chars"
            + (
                f' — "{title[:72]}..."'
                if len(title) > 75
                else (f' — "{title}"' if title else " (missing)")
            ),
            "fix": (
                "Write a unique <title> between 10 and 70 characters."
                if not (10 <= len(title) <= 70)
                else ""
            ),
        },
        {
            "id": "meta_description",
            "label": "Meta Description (50-160 chars)",
            "category": "On-Page SEO",
            "passed": 50 <= len(description) <= 160,
            "detail": f"{len(description)} chars" + ("" if description else " (missing)"),
            "fix": (
                "Add or trim <meta name=\"description\"> to 50-160 characters."
                if not (50 <= len(description) <= 160)
                else ""
            ),
        },
        {
            "id": "canonical",
            "label": "Canonical URL Match",
            "category": "Technical SEO",
            "passed": canonical_matches,
            "detail": canonical_resolved or "missing",
            "fix": (
                f'Set <link rel="canonical" href="{final_url}"> matching the final URL.'
                if not canonical_matches
                else ""
            ),
        },
        {
            "id": "h1",
            "label": "Single H1 Heading",
            "category": "On-Page SEO",
            "passed": h1_count == 1,
            "detail": f"{h1_count} found"
            + (
                f' — "{h1_text[:62]}..."'
                if len(h1_text) > 65
                else (f' — "{h1_text}"' if h1_text else "")
            ),
            "fix": (
                "Use exactly one descriptive <h1> tag per page."
                if h1_count != 1
                else ""
            ),
        },
        {
            "id": "viewport",
            "label": "Mobile Viewport Meta",
            "category": "Mobile UX",
            "passed": bool(viewport),
            "detail": viewport or "missing",
            "fix": (
                'Add <meta name="viewport" content="width=device-width, initial-scale=1.0">.'
                if not viewport
                else ""
            ),
        },
        {
            "id": "open_graph",
            "label": "Open Graph (og:title + og:image)",
            "category": "Social / Sharing",
            "passed": bool(og_title and og_image),
            "detail": (
                f"og:title={'OK' if og_title else 'MISSING'}, "
                f"og:image={'OK' if og_image else 'MISSING'}"
            ),
            "fix": (
                "Add both og:title and og:image meta tags for link previews."
                if not (og_title and og_image)
                else ""
            ),
        },
        {
            "id": "json_ld",
            "label": "JSON-LD Structured Data",
            "category": "AEO / Schema",
            "passed": bool(schema_types) and schema_errors == 0,
            "detail": (
                (", ".join(schema_types) if schema_types else "none")
                + (f" ({schema_errors} JSON parse error)" if schema_errors else "")
            ),
            "fix": (
                "Add valid application/ld+json schema (e.g. WebSite, LocalBusiness, Service, FAQPage)."
                if not (schema_types and schema_errors == 0)
                else ""
            ),
        },
        {
            "id": "robots_ai",
            "label": "robots.txt & AI Bot Access",
            "category": "AEO / Crawlability",
            "passed": robots_res["status"] == 200 and not blocked_ai and not wildcard_blocked,
            "detail": (
                f"HTTP {robots_res['status']}, "
                + ", ".join(f"{bot}={ai_agents[bot]['status']}" for bot in TRACKED_AGENTS)
            ),
            "fix": (
                "Serve /robots.txt (HTTP 200) and allow GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot."
                if not (robots_res["status"] == 200 and not blocked_ai and not wildcard_blocked)
                else ""
            ),
        },
        {
            "id": "sitemap",
            "label": "XML Sitemap",
            "category": "Technical SEO",
            "passed": sitemap["status"] == 200 and sitemap["url_count"] > 0,
            "detail": (
                f"HTTP {sitemap['status']}, {sitemap['url_count']} URLs"
                + (" (sitemapindex)" if sitemap["is_index"] else "")
            ),
            "fix": (
                "Publish a valid /sitemap.xml with indexable URLs and declare Sitemap: in robots.txt."
                if not (sitemap["status"] == 200 and sitemap["url_count"] > 0)
                else ""
            ),
        },
        {
            "id": "llms_txt",
            "label": "llms.txt AI Index",
            "category": "AEO / AI Discovery",
            "passed": llms["status"] == 200 and llms["valid_text"],
            "detail": (
                f"HTTP {llms['status']}, {llms['chars']} chars ({llms['url']})"
                + (" [HTML fallback]" if llms["html_fallback"] else "")
            ),
            "fix": (
                "Add a concise Markdown /llms.txt summarizing core services, pricing, and key URLs."
                if not (llms["status"] == 200 and llms["valid_text"])
                else ""
            ),
        },
        {
            "id": "feed",
            "label": "RSS / Atom Feed",
            "category": "AEO / Distribution",
            "passed": feed["status"] == 200 and feed["valid_xml"],
            "detail": (
                f"HTTP {feed['status']}, {feed['items']} items ({feed['url']})"
                if feed["valid_xml"]
                else f"HTTP {feed['status']} (no valid RSS/Atom feed detected)"
            ),
            "fix": (
                "Expose /feed.xml (RSS 2.0 or Atom) and link it via <link rel=\"alternate\" type=\"application/rss+xml\">."
                if not (feed["status"] == 200 and feed["valid_xml"])
                else ""
            ),
        },
        {
            "id": "content_depth",
            "label": "Visible Content Depth (>= 800 chars)",
            "category": "On-Page / AEO",
            "passed": visible_chars >= 800,
            "detail": f"{visible_chars:,} chars ({visible_words:,} words)",
            "fix": (
                "Expand visible HTML copy (services, pricing ranges, FAQs, service areas) above 800 chars."
                if visible_chars < 800
                else ""
            ),
        },
    ]

    score = sum(1 for c in checks if c["passed"])
    return {
        "version": __version__,
        "input_url": target,
        "final_url": final_url,
        "checked_at": checked_at,
        "duration_s": round(time.monotonic() - started, 2),
        "http_status": page["status"],
        "lang": parser.lang,
        "score": score,
        "max_score": len(checks),
        "signals": {
            "title": title,
            "title_chars": len(title),
            "meta_description": description,
            "meta_description_chars": len(description),
            "meta_robots": meta_robots,
            "canonical": canonical_resolved,
            "canonical_matches": canonical_matches,
            "h1_count": h1_count,
            "h1_text": h1_text,
            "viewport": viewport,
            "og_title": og_title,
            "og_image": og_image,
            "json_ld_types": schema_types,
            "json_ld_errors": schema_errors,
            "visible_chars": visible_chars,
            "visible_words": visible_words,
            "robots_txt": {
                "url": robots_url,
                "status": robots_res["status"],
                "sitemaps": parsed_robots["sitemaps"],
                "agents": ai_agents,
            },
            "sitemap": sitemap,
            "llms_txt": llms,
            "feed": feed,
        },
        "checks": checks,
    }


def render_text(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"AEO & Local SEO Audit — {report['final_url']}")
    lines.append(
        f"Score: {report['score']}/{report['max_score']}  |  "
        f"HTTP: {report['http_status']}  |  "
        f"Lang: {report.get('lang') or '-'}  |  "
        f"Time: {report['duration_s']}s"
    )
    if report.get("error"):
        lines.append(f"ERROR: {report['error']}")
        return "\n".join(lines)

    lines.append("-" * 78)
    for chk in report["checks"]:
        badge = "PASS" if chk["passed"] else "FAIL"
        lines.append(f"[{badge}] {chk['label']:<34} {chk['detail']}")

    robots = report["signals"]["robots_txt"]
    lines.append("-" * 78)
    lines.append(f"AI Crawler Access ({robots['url']} -> HTTP {robots['status']}):")
    for agent in TRACKED_AGENTS:
        info = robots["agents"][agent]
        lines.append(f"  {agent:<15} {info['status']:<8} ({info['rule']})")

    fixes = [c for c in report["checks"] if not c["passed"] and c["fix"]]
    if fixes:
        lines.append("-" * 78)
        lines.append("Priority Fixes:")
        for idx, chk in enumerate(fixes, 1):
            lines.append(f"  {idx}. [{chk['label']}] {chk['fix']}")
    return "\n".join(lines)


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# AEO & Local SEO Audit Report")
    lines.append("")
    lines.append(f"- **Target URL:** {report['final_url']}")
    lines.append(f"- **Score:** **{report['score']} / {report['max_score']}**")
    lines.append(f"- **HTTP Status:** {report['http_status']}")
    lines.append(f"- **Language:** `{report.get('lang') or 'unspecified'}`")
    lines.append(f"- **Audited At (UTC):** {report['checked_at']} ({report['duration_s']}s)")
    lines.append("")

    if report.get("error"):
        lines.append(f"> **Audit failed:** `{report['error']}`")
        return "\n".join(lines)

    lines.append("## 1. Signal Checklist")
    lines.append("")
    lines.append("| Status | Signal | Category | Observed |")
    lines.append("| :--- | :--- | :--- | :--- |")
    for chk in report["checks"]:
        status = "PASS" if chk["passed"] else "FAIL"
        detail = chk["detail"].replace("|", "\\|")
        lines.append(f"| **{status}** | {chk['label']} | {chk['category']} | {detail} |")
    lines.append("")

    robots = report["signals"]["robots_txt"]
    lines.append("## 2. AI Crawler Access (`robots.txt`)")
    lines.append("")
    lines.append(f"Checked `{robots['url']}` (HTTP `{robots['status']}`).")
    lines.append("")
    lines.append("| User-Agent | Access | Matched Rule |")
    lines.append("| :--- | :--- | :--- |")
    for agent in TRACKED_AGENTS:
        info = robots["agents"][agent]
        rule = info["rule"].replace("|", "\\|")
        lines.append(f"| `{agent}` | **{info['status']}** | {rule} |")
    lines.append("")

    fixes = [c for c in report["checks"] if not c["passed"] and c["fix"]]
    lines.append("## 3. Actionable Fixes")
    lines.append("")
    if not fixes:
        lines.append("All 13 technical SEO and AI-search signals passed.")
    else:
        for idx, chk in enumerate(fixes, 1):
            lines.append(f"{idx}. **{chk['label']}:** {chk['fix']}")
    lines.append("")
    lines.append("---")
    lines.append(f"*Generated by `aeo_audit.py` v{report['version']} (zero-dependency Python stdlib CLI).*")
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aeo_audit.py",
        description="Audit technical SEO and AI-search (ChatGPT/Claude/Perplexity) readiness for a URL.",
    )
    parser.add_argument("url", help="Target URL to audit (e.g. https://example.com)")
    fmt = parser.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="Output structured JSON")
    fmt.add_argument("--md", action="store_true", help="Output a client-ready 1-page Markdown report")
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP timeout in seconds (default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument("--out", type=Path, help="Optional file path to write the rendered output")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        report = audit_url(args.url, timeout=args.timeout)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        output = json.dumps(report, ensure_ascii=False, indent=2)
    elif args.md:
        output = render_markdown(report)
    else:
        output = render_text(report)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)

    return 1 if report.get("http_status", 0) == 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
