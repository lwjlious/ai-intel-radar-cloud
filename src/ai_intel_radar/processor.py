from __future__ import annotations

import difflib
import json
import math
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from .config import atomic_write_json, load_json
from .models import RadarItem

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "source",
    "fbclid",
    "gclid",
}

MAJOR_RELEASE_RE = re.compile(
    r"\b("
    r"introducing|announcing|releasing|launch(es|ing|ed)?|open-?sourc(e|ing|ed)|"
    r"gpt-?5|gpt-?4\.5|o3|o4|claude\s?[45]|gemini\s?[23]|deepseek\s?(r2|v[34])|"
    r"llama\s?4|qwen\s?3|agent\s?sdk|mcp\s?(server|spec|protocol)|breakthrough|"
    r"state-of-the-art|sota|general availability|major release"
    r")\b",
    re.IGNORECASE,
)

AGENT_TOOL_RE = re.compile(
    r"\b("
    r"agent|agents|agentic|mcp|workflow|orchestrat|tool\s?use|computer\s?use|"
    r"browser\s?use|coding\s?agent|cli|sdk|skill|plugin|automation|rag|memory|"
    r"open\s?source|local\s?llm|sandbox|evals?|subagent|multi-agent"
    r")\b",
    re.IGNORECASE,
)

CATEGORY_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("Agent 与自动化框架", re.compile(r"\b(agent|agentic|mcp|multi-agent|orchestrat|computer use|browser|workflow|skill)\b", re.I)),
    ("旗舰模型与底层突破", re.compile(r"\b(gpt-|claude|gemini|deepseek|llama|qwen|mistral|reasoning|multimodal|model|weights|sota|benchmark)\b", re.I)),
    ("开源与效率工具", re.compile(r"\b(github|cli|sdk|open-?source|tool|ide|cursor|codex|copilot|plugin|vllm|ollama)\b", re.I)),
    ("工程实践与深度洞察", re.compile(r"\b(guide|engineering|architecture|eval|prompt|context|production|lesson|postmortem|benchmark)\b", re.I)),
]


def canonicalize_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        scheme = parsed.scheme.lower() or "https"
        netloc = parsed.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        path = parsed.path.rstrip("/")
        query_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if k.lower() not in TRACKING_PARAMS
        ]
        query = urllib.parse.urlencode(sorted(query_pairs))
        return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    except Exception:
        return url.strip().lower()


def normalize_title(title: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", title.lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def load_active_seen(tool_root: Path, retention_days: int = 30) -> dict[str, str]:
    seen_path = tool_root / "data" / "active_seen.json"
    if not seen_path.is_file():
        return {}
    try:
        payload = load_json(seen_path)
    except Exception:
        return {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    active: dict[str, str] = {}
    for key, ts in (payload.get("entries") or {}).items():
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt >= cutoff:
                active[key] = dt.isoformat()
        except ValueError:
            continue
    return active


def save_active_seen(
    tool_root: Path,
    seen: dict[str, str],
    new_items: list[RadarItem],
    max_entries: int = 5000,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    merged = dict(seen)
    for item in new_items:
        merged[canonicalize_url(item.url)] = now_iso
    if len(merged) > max_entries:
        sorted_pairs = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)[:max_entries]
        merged = dict(sorted_pairs)
    atomic_write_json(
        tool_root / "data" / "active_seen.json",
        {"schema_version": 1, "updated_at": now_iso, "count": len(merged), "entries": merged},
    )


def dedupe_items(
    items: list[RadarItem],
    active_seen: dict[str, str],
    skip_seen: bool = True,
) -> list[RadarItem]:
    seen_urls: set[str] = set()
    kept_titles: list[str] = []
    result: list[RadarItem] = []

    for item in items:
        canon = canonicalize_url(item.url)
        if skip_seen and canon in active_seen:
            continue
        if canon in seen_urls:
            continue
        norm_title = normalize_title(item.title)
        if norm_title and any(difflib.SequenceMatcher(None, norm_title, prev).ratio() >= 0.84 for prev in kept_titles):
            continue
        seen_urls.add(canon)
        if norm_title:
            kept_titles.append(norm_title)
        result.append(item)
    return result


def infer_category_and_tags(item: RadarItem) -> tuple[str, list[str]]:
    blob = f"{item.title} {item.raw_summary}"
    category = "AI 行业与前沿动态"
    for label, pattern in CATEGORY_RULES:
        if pattern.search(blob):
            category = label
            break

    tag_candidates = [
        ("Agent", r"\b(agent|agentic|multi-agent|subagent)\b"),
        ("MCP", r"\b(mcp|model context protocol)\b"),
        ("开源工具", r"\b(github|open-?source|cli|sdk|repo)\b"),
        ("大模型", r"\b(gpt-|claude|gemini|deepseek|llama|qwen|llm)\b"),
        ("编码效率", r"\b(coding|cursor|codex|copilot|ide|developer)\b"),
        ("多模态", r"\b(video|image|audio|voice|vision|multimodal|sora|veo)\b"),
        ("工作流", r"\b(workflow|automation|pipeline|orchestrat)\b"),
    ]
    tags = [name for name, pat in tag_candidates if re.search(pat, blob, re.I)]
    if not tags:
        tags = ["AI前沿"]
    return category, tags[:4]


def score_item_deterministic(item: RadarItem, now: datetime, major_threshold: float) -> None:
    base = 5.4 * item.source_weight

    # Recency boost
    try:
        pub = datetime.fromisoformat(item.published_at.replace("Z", "+00:00"))
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)
        age_hours = max(0.0, (now - pub).total_seconds() / 3600.0)
    except ValueError:
        age_hours = 24.0
    recency_bonus = max(0.0, 1.4 - (age_hours / 96.0) * 1.4)

    # Engagement metrics boost
    metrics_bonus = 0.0
    points = int(item.metrics.get("points") or 0)
    stars = int(item.metrics.get("stars") or 0)
    likes = int(item.metrics.get("likes") or 0)
    if points > 0:
        metrics_bonus += min(2.0, math.log10(points + 1) * 0.72)
    if stars > 0:
        metrics_bonus += min(1.8, math.log10(stars + 1) * 0.42)
    if likes > 0:
        metrics_bonus += min(1.8, math.log10(likes + 1) * 0.52)

    blob = f"{item.title} {item.raw_summary}"
    agent_hits = len(AGENT_TOOL_RE.findall(blob))
    agent_bonus = min(1.3, agent_hits * 0.35)

    major_hits = MAJOR_RELEASE_RE.findall(blob)
    official_lab = item.source_id in ("openai_news", "anthropic_news", "google_ai_blog", "deepmind_blog")
    major_bonus = 0.85 if major_hits else 0.0

    score = min(10.0, base + recency_bonus + metrics_bonus + agent_bonus + major_bonus)
    item.score = round(score, 2)

    category, tags = infer_category_and_tags(item)
    item.category = category
    item.tags = tags

    major_reasons: list[str] = []
    if official_lab and major_hits and score >= major_threshold:
        major_reasons.append("头部 AI 官方重要发布")
    if points >= 350:
        major_reasons.append(f"社区极高热度（{points} 赞）")
    if stars >= 50000:
        major_reasons.append(f"现象级开源项目（{stars:,} Star）")

    if major_reasons and score >= major_threshold:
        item.is_major = True
        item.major_reason = " / ".join(major_reasons[:2])

    # Default clean highlight & agent relevance before optional LLM enrichment
    if not item.highlight:
        item.highlight = item.raw_summary[:180] if item.raw_summary else f"来自 {item.source_name} 的精选动态，建议点开原文了解详情。"
    if not item.agent_value:
        if "Agent" in tags or "MCP" in tags or "工作流" in tags:
            item.agent_value = "可直接参考其工具接入、编排思路或现成开源能力，评估是否纳入个人 Agent 体系。"
        elif "开源工具" in tags or "编码效率" in tags:
            item.agent_value = "高潜力提效工具，适合先看开源实现或上手试用，沉淀进日常工作流。"
        elif "大模型" in tags:
            item.agent_value = "关注底层模型能力边界与性价比变化，用于及时更新工作与 Agent 的主力模型选型。"
        else:
            item.agent_value = "补充前沿趋势与一手工程视角，作为工作方案与长期技术路线的参考素材。"


def select_with_ratio(
    scored: list[RadarItem],
    max_items: int = 15,
    primary_ratio: float = 0.6,
    max_per_source: int = 3,
) -> tuple[list[RadarItem], list[RadarItem], list[RadarItem]]:
    """Select items honoring 60% primary / 40% social quota with per-source cap & clean backfill."""
    primary_quota = max(1, round(max_items * primary_ratio))
    social_quota = max(0, max_items - primary_quota)

    primary_pool = sorted([i for i in scored if i.bucket == "primary"], key=lambda x: x.score, reverse=True)
    social_pool = sorted([i for i in scored if i.bucket == "social"], key=lambda x: x.score, reverse=True)

    source_counts: dict[str, int] = {}

    def pick(pool: list[RadarItem], target: int, chosen: list[RadarItem], chosen_ids: set[str]) -> None:
        for item in pool:
            if len(chosen) >= target:
                break
            if item.id in chosen_ids:
                continue
            if source_counts.get(item.source_id, 0) >= max_per_source:
                continue
            chosen.append(item)
            chosen_ids.add(item.id)
            source_counts[item.source_id] = source_counts.get(item.source_id, 0) + 1

    chosen_ids: set[str] = set()
    primary_chosen: list[RadarItem] = []
    social_chosen: list[RadarItem] = []

    pick(primary_pool, primary_quota, primary_chosen, chosen_ids)
    pick(social_pool, social_quota, social_chosen, chosen_ids)

    # Backfill if either bucket had fewer fresh items than quota
    remaining_slots = max_items - (len(primary_chosen) + len(social_chosen))
    if remaining_slots > 0:
        leftover = sorted(
            [i for i in scored if i.id not in chosen_ids],
            key=lambda x: x.score,
            reverse=True,
        )
        for item in leftover:
            if remaining_slots <= 0:
                break
            if source_counts.get(item.source_id, 0) >= max_per_source:
                continue
            if item.bucket == "primary":
                primary_chosen.append(item)
            else:
                social_chosen.append(item)
            chosen_ids.add(item.id)
            source_counts[item.source_id] = source_counts.get(item.source_id, 0) + 1
            remaining_slots -= 1

    combined = sorted(primary_chosen + social_chosen, key=lambda x: (x.is_major, x.score), reverse=True)
    return combined, primary_chosen, social_chosen


def enrich_with_llm(
    items: list[RadarItem],
    settings: dict[str, Any],
    secrets: dict[str, str],
) -> tuple[bool, str]:
    """Optional low-cost OpenAI-compatible (DeepSeek default) batch Chinese synthesis & rescoring."""
    llm_cfg = settings.get("llm") or {}
    if not llm_cfg.get("enabled", True):
        return False, "配置已关闭大模型提炼，使用本地规则模式"

    llm_credential = secrets.get("LLM_API_KEY") or secrets.get("DEEPSEEK_API_KEY") or ""
    if not llm_credential:
        return False, "未配置大模型密钥（本地规则精选模式，填入密钥后可自动开启中文深度提炼）"

    base_url = (secrets.get("LLM_BASE_URL") or llm_cfg.get("base_url") or "https://api.deepseek.com/v1").rstrip("/")
    model = secrets.get("LLM_MODEL") or llm_cfg.get("model") or "deepseek-chat"
    timeout_sec = float(llm_cfg.get("timeout_sec", 45))

    compact_input = [
        {
            "id": it.id,
            "title": it.title,
            "source": it.source_name,
            "bucket": it.bucket,
            "summary": it.raw_summary[:260],
            "metrics": it.metrics,
        }
        for it in items
    ]

    system_prompt = (
        "你是用户的个人 AI 情报编辑，专门筛选 AI 技术革新、开源新工具和个人 Agent 体系可用能力。"
        "请对输入的候选条目做中文精炼，输出严格 JSON 对象，格式为："
        '{"items": [{"id": "...", "zh_title": "精炼中文标题", "highlight": "一句话大白话核心亮点(<=60字)", '
        '"agent_value": "对工作提效或个人Agent体系的实际用途(<=55字)", "score": 8.5, '
        '"is_major": false, "major_reason": "", "category": "Agent 与自动化框架|旗舰模型与底层突破|开源与效率工具|工程实践与深度洞察", '
        '"tags": ["标签1", "标签2"]}]}。'
        "只把真正重磅的旗舰模型发布、范式级开源工具或重大突破标为 is_major=true（每期最多3条）。"
    )

    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {llm_credential}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps({"items": compact_input}, ensure_ascii=False)},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            by_id = {row["id"]: row for row in parsed.get("items", []) if isinstance(row, dict) and row.get("id")}
            updated = 0
            for item in items:
                row = by_id.get(item.id)
                if not row:
                    continue
                if row.get("zh_title"):
                    item.zh_title = str(row["zh_title"]).strip()
                if row.get("highlight"):
                    item.highlight = str(row["highlight"]).strip()
                if row.get("agent_value"):
                    item.agent_value = str(row["agent_value"]).strip()
                if row.get("category"):
                    item.category = str(row["category"]).strip()
                if isinstance(row.get("tags"), list) and row["tags"]:
                    item.tags = [str(t).strip() for t in row["tags"][:4] if str(t).strip()]
                if isinstance(row.get("score"), (int, float)):
                    item.score = round(max(1.0, min(10.0, float(row["score"]))), 2)
                if isinstance(row.get("is_major"), bool):
                    item.is_major = row["is_major"]
                    item.major_reason = str(row.get("major_reason") or item.major_reason).strip()
                updated += 1
            return True, f"已使用 {model} 完成 {updated} 条中文深度提炼与打分"
    except Exception as exc:
        return False, f"大模型提炼临时失败，已自动回退本地规则模式（{type(exc).__name__}）"
