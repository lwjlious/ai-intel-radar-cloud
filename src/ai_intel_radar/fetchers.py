from __future__ import annotations

import concurrent.futures
import email.utils
import hashlib
import html
import json
import re
import subprocess
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from .models import RadarItem, SourceHealth

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AI-Intel-Radar/0.1"

AI_KEYWORD_RE = re.compile(
    r"\b("
    r"ai|llm|llms|agent|agents|agentic|mcp|model context protocol|openai|chatgpt|gpt-\d|"
    r"anthropic|claude|gemini|deepmind|deepseek|qwen|llama|mistral|grok|perplexity|"
    r"hugging\s?face|cursor|windsurf|codex|copilot|rag|vllm|ollama|openclaw|langgraph|"
    r"autogen|crewai|reasoning|multimodal|diffusion|sora|veo|midjourney|transformer|"
    r"fine-?tun|reinforcement learning|rlhf|benchmark|evals?|inference|embedding|"
    r"voice ai|coding agent|computer use|browser agent|ai tool|workflow"
    r")\b",
    re.IGNORECASE,
)


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
    # Remove <img> tags completely so alt-text never pollutes article summaries
    text = re.sub(r"<img[^>]*>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def clean_summary_noise(raw: str) -> str:
    """Drop common YouTube/newsletter promo boilerplate and bare link dumps."""
    if not raw:
        return ""
    promo_re = re.compile(
        r"(join my newsletter|my links|subscribe|follow me on|connect your account|free credits|"
        r"patreon|discord\.gg|instagram:|twitter:|tiktok:|linkedin:|timestamps?:|chapters?:)",
        re.IGNORECASE,
    )
    cleaned_lines: list[str] = []
    for line in re.split(r"[\r\n]+", raw):
        s = line.strip()
        if not s:
            continue
        if promo_re.search(s):
            continue
        if re.match(r"^https?://\S+$", s):
            continue
        cleaned_lines.append(s)
    text = strip_html(" ".join(cleaned_lines)) if cleaned_lines else strip_html(raw)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\s+", " ", text).strip(" ·|-👇🏼👉🏻🔗")
    return text[:420]


def make_item_id(url: str, title: str) -> str:
    seed = f"{url.strip().lower()}|{title.strip().lower()}".encode("utf-8")
    return hashlib.sha256(seed).hexdigest()[:16]


def parse_datetime_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        pass
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    return None


def _within_window(dt: datetime | None, max_age_hours: int, now: datetime) -> bool:
    if dt is None:
        return True
    return dt >= now - timedelta(hours=max_age_hours)


def _matches_ai_filter(title: str, summary: str) -> bool:
    return bool(AI_KEYWORD_RE.search(f"{title} {summary}"))


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_child_text(elem: ET.Element, *names: str) -> str:
    targets = set(names)
    for child in elem:
        if _xml_local_name(child.tag) in targets:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def parse_rss_or_atom(
    xml_text: str,
    source: dict[str, Any],
    now: datetime,
) -> list[RadarItem]:
    root = ET.fromstring(xml_text)
    root_name = _xml_local_name(root.tag).lower()
    items: list[RadarItem] = []
    limit = int(source.get("limit", 10))
    max_age = int(source.get("max_age_hours", 168))
    ai_filter = bool(source.get("ai_filter", False))
    weight = float(source.get("weight", 1.0))

    if root_name == "feed":  # Atom (incl. YouTube Atom, Simon Willison)
        entries = [el for el in root if _xml_local_name(el.tag) == "entry"]
        for entry in entries:
            title = strip_html(_find_child_text(entry, "title"))
            if not title:
                continue
            link = ""
            for child in entry:
                if _xml_local_name(child.tag) == "link":
                    href = child.attrib.get("href", "").strip()
                    rel = child.attrib.get("rel", "alternate")
                    if href and (rel == "alternate" or not link):
                        link = href
            if not link:
                vid = _find_child_text(entry, "videoId")
                if vid:
                    link = f"https://www.youtube.com/watch?v={vid}"
            if not link:
                continue
            pub_raw = _find_child_text(entry, "published", "updated")
            pub_dt = parse_datetime_utc(pub_raw)
            if not _within_window(pub_dt, max_age, now):
                continue
            summary = _find_child_text(entry, "summary", "content")
            if not summary:
                for sub in entry.iter():
                    if _xml_local_name(sub.tag) == "description" and (sub.text or "").strip():
                        summary = sub.text.strip()
                        break
            summary_clean = clean_summary_noise(summary)
            if ai_filter and not _matches_ai_filter(title, summary_clean):
                continue
            author = ""
            for child in entry:
                if _xml_local_name(child.tag) == "author":
                    author = _find_child_text(child, "name")
                    break
            items.append(
                RadarItem(
                    id=make_item_id(link, title),
                    title=title,
                    url=link,
                    source_id=source["id"],
                    source_name=source["name"],
                    bucket=source["bucket"],
                    published_at=(pub_dt or now).isoformat(),
                    raw_summary=summary_clean,
                    author=author,
                    source_weight=weight,
                )
            )
            if len(items) >= limit:
                break
    else:  # RSS 2.0
        channel = None
        for child in root:
            if _xml_local_name(child.tag) == "channel":
                channel = child
                break
        node_iter = list(channel) if channel is not None else list(root)
        entries = [el for el in node_iter if _xml_local_name(el.tag) == "item"]
        for entry in entries:
            title = strip_html(_find_child_text(entry, "title"))
            link = _find_child_text(entry, "link").strip()
            summary = _find_child_text(entry, "description", "encoded", "summary")
            summary_clean = clean_summary_noise(summary)
            if not title and summary_clean:
                # Bluesky and microblog RSS items omit <title> and put post text in <description>
                first_chunk = re.split(r"(?<=[.!?。！？])\s+", summary_clean, maxsplit=1)[0]
                title = (first_chunk[:110].rstrip() + "…") if len(first_chunk) > 110 else first_chunk
            if not title or not link:
                continue
            pub_raw = _find_child_text(entry, "pubDate", "date", "published", "updated")
            pub_dt = parse_datetime_utc(pub_raw)
            if not _within_window(pub_dt, max_age, now):
                continue
            if ai_filter and not _matches_ai_filter(title, summary_clean):
                continue
            author = _find_child_text(entry, "creator", "author")
            items.append(
                RadarItem(
                    id=make_item_id(link, title),
                    title=title,
                    url=link,
                    source_id=source["id"],
                    source_name=source["name"],
                    bucket=source["bucket"],
                    published_at=(pub_dt or now).isoformat(),
                    raw_summary=summary_clean,
                    author=author,
                    source_weight=weight,
                )
            )
            if len(items) >= limit:
                break
    return items


def fetch_rss_source(client: httpx.Client, source: dict[str, Any], now: datetime) -> list[RadarItem]:
    resp = client.get(source["url"], follow_redirects=True)
    resp.raise_for_status()
    return parse_rss_or_atom(resp.text, source, now)


def fetch_hn_algolia(client: httpx.Client, source: dict[str, Any], now: datetime) -> list[RadarItem]:
    max_age = int(source.get("max_age_hours", 72))
    min_points = int(source.get("min_points", 50))
    limit = int(source.get("limit", 20))
    since_ts = int((now - timedelta(hours=max_age)).timestamp())
    queries = source.get("queries") or ["AI OR LLM OR Agent"]
    weight = float(source.get("weight", 1.2))
    items: list[RadarItem] = []
    seen_ids: set[str] = set()

    for q in queries:
        params = {
            "query": q,
            "tags": "story",
            "numericFilters": f"created_at_i>{since_ts},points>{min_points}",
            "hitsPerPage": str(limit),
        }
        resp = client.get("https://hn.algolia.com/api/v1/search", params=params)
        resp.raise_for_status()
        data = resp.json()
        for hit in data.get("hits", []):
            title = (hit.get("title") or "").strip()
            if not title:
                continue
            oid = str(hit.get("objectID") or "")
            url = (hit.get("url") or "").strip() or f"https://news.ycombinator.com/item?id={oid}"
            if oid in seen_ids:
                continue
            seen_ids.add(oid)
            points = int(hit.get("points") or 0)
            comments = int(hit.get("num_comments") or 0)
            pub_dt = parse_datetime_utc(hit.get("created_at")) or now
            hn_discussion = f"https://news.ycombinator.com/item?id={oid}" if oid else ""
            summary = f"HN 热度 {points} 赞 / {comments} 评论。"
            if hn_discussion and url != hn_discussion:
                summary += f" 讨论串：{hn_discussion}"
            items.append(
                RadarItem(
                    id=make_item_id(url, title),
                    title=title,
                    url=url,
                    source_id=source["id"],
                    source_name=source["name"],
                    bucket=source["bucket"],
                    published_at=pub_dt.isoformat(),
                    raw_summary=summary,
                    author=str(hit.get("author") or ""),
                    metrics={"points": points, "comments": comments},
                    source_weight=weight,
                )
            )
    items.sort(key=lambda x: x.metrics.get("points", 0), reverse=True)
    return items[:limit]


def fetch_github_search(
    client: httpx.Client,
    source: dict[str, Any],
    now: datetime,
    secrets: dict[str, str],
) -> list[RadarItem]:
    max_age = int(source.get("max_age_hours", 168))
    limit = int(source.get("limit", 12))
    since_date = (now - timedelta(hours=max_age)).strftime("%Y-%m-%d")
    queries = source.get("queries") or ["topic:ai-agents stars:>200"]
    weight = float(source.get("weight", 1.2))
    headers = {"Accept": "application/vnd.github+json"}
    if secrets.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {secrets['GITHUB_TOKEN']}"

    items: list[RadarItem] = []
    seen_repos: set[str] = set()
    for q in queries:
        full_q = f"{q} pushed:>={since_date}"
        resp = client.get(
            "https://api.github.com/search/repositories",
            params={"q": full_q, "sort": "updated", "order": "desc", "per_page": str(min(limit, 15))},
            headers=headers,
        )
        resp.raise_for_status()
        for repo in resp.json().get("items", []):
            full_name = repo.get("full_name") or ""
            if not full_name or full_name in seen_repos:
                continue
            seen_repos.add(full_name)
            url = repo.get("html_url") or ""
            desc = (repo.get("description") or "").strip()
            stars = int(repo.get("stargazers_count") or 0)
            lang = repo.get("language") or ""
            pub_dt = parse_datetime_utc(repo.get("pushed_at") or repo.get("updated_at")) or now
            title = f"{full_name}: {desc[:90]}" if desc else full_name
            summary = f"{desc}（⭐ {stars:,}" + (f"，{lang}" if lang else "") + "）"
            items.append(
                RadarItem(
                    id=make_item_id(url, full_name),
                    title=title,
                    url=url,
                    source_id=source["id"],
                    source_name=source["name"],
                    bucket=source["bucket"],
                    published_at=pub_dt.isoformat(),
                    raw_summary=summary.strip(),
                    author=(repo.get("owner") or {}).get("login", ""),
                    metrics={"stars": stars, "language": lang},
                    source_weight=weight,
                )
            )
    items.sort(key=lambda x: x.metrics.get("stars", 0), reverse=True)
    return items[:limit]


def fetch_anthropic_news(client: httpx.Client, source: dict[str, Any], now: datetime) -> list[RadarItem]:
    resp = client.get(source["url"], follow_redirects=True)
    resp.raise_for_status()
    page_html = resp.text
    limit = int(source.get("limit", 8))
    weight = float(source.get("weight", 1.4))

    # Extract anchor links pointing to /news/<slug>
    pattern = re.compile(
        r'<a[^>]+href="(/news/[a-zA-Z0-9][a-zA-Z0-9\-_]+)"[^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    items: list[RadarItem] = []
    seen: set[str] = set()
    skip_slugs = {"announcements", "policy", "product", "research", "company", "safety", "alignment"}
    date_re = re.compile(r"([A-Z][a-z]{2,8}\s+\d{1,2},\s+20\d{2})")
    for path, inner in pattern.findall(page_html):
        slug = path.rstrip("/").rsplit("/", 1)[-1].lower()
        if slug in skip_slugs or len(slug) < 6:
            continue
        url = f"https://www.anthropic.com{path}"
        if url in seen:
            continue
        text = strip_html(inner)
        if len(text) < 16:
            continue
        seen.add(url)
        dt_match = date_re.search(text)
        pub_dt = parse_datetime_utc(dt_match.group(1)) if dt_match else None
        if pub_dt and not _within_window(pub_dt, int(source.get("max_age_hours", 240)), now):
            continue
        body_text = date_re.sub("", text).strip(" ·|-")
        # Split heading vs trailing excerpt if both were concatenated inside the anchor card
        split_match = re.search(r"\b(We['’]re|We['’]ve|Today,|Introducing|Anthropic is|Read more)\b", body_text)
        if split_match and split_match.start() >= 18:
            clean_title = body_text[: split_match.start()].strip(" ·|-")
            excerpt = body_text[split_match.start() :].strip()
        else:
            clean_title = body_text[:110].rstrip() + ("…" if len(body_text) > 110 else "")
            excerpt = "Anthropic 官方公告与工程/模型更新。"
        items.append(
            RadarItem(
                id=make_item_id(url, clean_title),
                title=clean_title,
                url=url,
                source_id=source["id"],
                source_name=source["name"],
                bucket=source["bucket"],
                published_at=(pub_dt or now).isoformat(),
                raw_summary=excerpt[:260],
                author="Anthropic",
                source_weight=weight,
            )
        )
        if len(items) >= limit:
            break
    return items


def _check_opencli_bridge_ready() -> tuple[bool, str]:
    """Fast local probe (<1.5s) to check whether OpenCLI daemon + Edge extension are connected."""
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as local_client:
            resp = local_client.get("http://127.0.0.1:19825/status")
            if resp.status_code != 200:
                return False, "浏览器桥接服务未就绪"
            payload = resp.json()
            if payload.get("ok") and payload.get("extensionConnected"):
                return True, "ok"
            return False, "受控 Edge 浏览器未打开或扩展未连接"
    except Exception:
        return False, "受控 Edge 浏览器未运行（已自动跳过，不影响日报）"


def _parse_opencli_json_output(raw_stdout: str) -> list[dict[str, Any]]:
    text = raw_stdout.strip()
    if not text:
        return []
    # OpenCLI may print a prefix warning line before JSON array/object
    start_arr = text.find("[")
    start_obj = text.find("{")
    starts = [i for i in (start_arr, start_obj) if i != -1]
    if not starts:
        return []
    candidate = text[min(starts) :]
    data = json.loads(candidate)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        for key in ("items", "tweets", "posts", "data", "results"):
            if isinstance(data.get(key), list):
                return [row for row in data[key] if isinstance(row, dict)]
    return []


def fetch_opencli_twitter(source: dict[str, Any], now: datetime) -> tuple[list[RadarItem], str]:
    opencli_bin = source.get("opencli_bin") or "/Users/apple/AGENTHUB/AGENTTOOL/opencli/bin/opencli-edge"
    if not Path(opencli_bin).exists():
        return [], "skipped:未安装本机社媒桥接工具"
    ready, reason = _check_opencli_bridge_ready()
    if not ready:
        return [], f"skipped:{reason}"

    limit = int(source.get("limit", 12))
    mode = source.get("mode", "following")
    if mode == "search" and source.get("query"):
        cmd = [opencli_bin, "twitter", "search", str(source["query"]), "--limit", str(limit), "-f", "json"]
    else:
        cmd = [opencli_bin, "twitter", "timeline", "--type", "following", "--limit", str(limit), "-f", "json"]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["读取失败"]
        return [], f"skipped:X 临时未连通（{err[0][:80]}）"

    rows = _parse_opencli_json_output(proc.stdout)
    weight = float(source.get("weight", 1.3))
    items: list[RadarItem] = []
    for row in rows:
        text = strip_html(str(row.get("text") or row.get("content") or row.get("title") or ""))
        url = str(row.get("url") or row.get("link") or "").strip()
        if not text or not url:
            continue
        if not _matches_ai_filter(text, ""):
            continue
        author = str(row.get("author") or row.get("username") or row.get("handle") or "")
        likes = int(row.get("likes") or row.get("favorite_count") or row.get("faves") or 0)
        retweets = int(row.get("retweets") or row.get("retweet_count") or 0)
        pub_dt = parse_datetime_utc(str(row.get("created_at") or row.get("time") or "")) or now
        first_line = text.split("\n", 1)[0][:110]
        title = f"@{author}: {first_line}" if author and not first_line.startswith("@") else first_line
        items.append(
            RadarItem(
                id=make_item_id(url, title),
                title=title,
                url=url,
                source_id=source["id"],
                source_name=source["name"],
                bucket=source["bucket"],
                published_at=pub_dt.isoformat(),
                raw_summary=text[:360],
                author=author,
                metrics={"likes": likes, "retweets": retweets},
                source_weight=weight,
            )
        )
        if len(items) >= limit:
            break
    return items, "ok"


def fetch_opencli_reddit(source: dict[str, Any], now: datetime) -> tuple[list[RadarItem], str]:
    opencli_bin = source.get("opencli_bin") or "/Users/apple/AGENTHUB/AGENTTOOL/opencli/bin/opencli-edge"
    if not Path(opencli_bin).exists():
        return [], "skipped:未安装本机社媒桥接工具"
    ready, reason = _check_opencli_bridge_ready()
    if not ready:
        return [], f"skipped:{reason}"

    subreddit = str(source.get("subreddit") or "LocalLLaMA")
    limit = int(source.get("limit", 10))
    cmd = [opencli_bin, "reddit", "hot", "--subreddit", subreddit, "--limit", str(limit), "-f", "json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["读取失败"]
        return [], f"skipped:Reddit 临时未连通（{err[0][:80]}）"

    rows = _parse_opencli_json_output(proc.stdout)
    weight = float(source.get("weight", 1.15))
    items: list[RadarItem] = []
    for row in rows:
        title = strip_html(str(row.get("title") or ""))
        url = str(row.get("url") or row.get("permalink") or "").strip()
        if url.startswith("/"):
            url = f"https://www.reddit.com{url}"
        if not title or not url:
            continue
        score = int(row.get("score") or row.get("upvotes") or 0)
        comments = int(row.get("comments") or row.get("num_comments") or 0)
        pub_dt = parse_datetime_utc(str(row.get("created_at") or "")) or now
        items.append(
            RadarItem(
                id=make_item_id(url, title),
                title=title,
                url=url,
                source_id=source["id"],
                source_name=source["name"],
                bucket=source["bucket"],
                published_at=pub_dt.isoformat(),
                raw_summary=f"r/{subreddit} 热度 {score} 赞 / {comments} 评论。",
                author=str(row.get("author") or ""),
                metrics={"points": score, "comments": comments},
                source_weight=weight,
            )
        )
        if len(items) >= limit:
            break
    return items, "ok"


def _fetch_single_source(
    source: dict[str, Any],
    now: datetime,
    secrets: dict[str, str],
) -> tuple[list[RadarItem], SourceHealth]:
    t0 = time.monotonic()
    stype = source.get("type", "")
    sid = source["id"]
    sname = source["name"]
    bucket = source.get("bucket", "primary")

    try:
        if stype in ("rss", "youtube_rss"):
            with httpx.Client(timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
                items = fetch_rss_source(client, source, now)
            status, note = "ok", ""
        elif stype == "hn_algolia":
            with httpx.Client(timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
                items = fetch_hn_algolia(client, source, now)
            status, note = "ok", ""
        elif stype == "github_search":
            with httpx.Client(timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
                items = fetch_github_search(client, source, now, secrets)
            status, note = "ok", ""
        elif stype == "anthropic_news":
            with httpx.Client(timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
                items = fetch_anthropic_news(client, source, now)
            status, note = "ok", ""
        elif stype == "opencli_twitter":
            items, raw_status = fetch_opencli_twitter(source, now)
            if raw_status.startswith("skipped:"):
                status, note = "skipped", raw_status.split(":", 1)[1]
            else:
                status, note = "ok", ""
        elif stype == "opencli_reddit":
            items, raw_status = fetch_opencli_reddit(source, now)
            if raw_status.startswith("skipped:"):
                status, note = "skipped", raw_status.split(":", 1)[1]
            else:
                status, note = "ok", ""
        else:
            items, status, note = [], "skipped", f"未知源类型: {stype}"
    except Exception as exc:
        items = []
        status = "error"
        note = f"{type(exc).__name__}: {str(exc)[:120]}"

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return items, SourceHealth(
        source_id=sid,
        source_name=sname,
        bucket=bucket,
        status=status,
        fetched_count=len(items),
        note=note,
        elapsed_ms=elapsed_ms,
    )


def fetch_all_sources(
    sources: list[dict[str, Any]],
    secrets: dict[str, str],
    now: datetime | None = None,
) -> tuple[list[RadarItem], list[SourceHealth]]:
    now_dt = now or datetime.now(timezone.utc)
    enabled = [s for s in sources if s.get("enabled", True)]
    all_items: list[RadarItem] = []
    health_list: list[SourceHealth] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_fetch_single_source, src, now_dt, secrets): src for src in enabled}
        for fut in concurrent.futures.as_completed(futures):
            items, health = fut.result()
            all_items.extend(items)
            health_list.append(health)

    # Preserve original source config ordering for clean reporting
    order = {s["id"]: idx for idx, s in enumerate(enabled)}
    health_list.sort(key=lambda h: order.get(h.source_id, 999))
    return all_items, health_list
