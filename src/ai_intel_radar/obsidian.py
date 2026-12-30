from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import atomic_write_json
from .models import RadarItem, RunResult

EDITION_LABELS = {
    "morning": "早报",
    "evening": "晚报",
    "manual": "手动刷新",
}


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _format_metrics(metrics: dict[str, Any]) -> str:
    parts: list[str] = []
    if metrics.get("points"):
        parts.append(f"🔥 {metrics['points']} 赞")
    if metrics.get("comments"):
        parts.append(f"💬 {metrics['comments']} 评")
    if metrics.get("stars"):
        parts.append(f"⭐ {metrics['stars']:,}")
    if metrics.get("likes"):
        parts.append(f"❤️ {metrics['likes']:,}")
    return " · ".join(parts)


def _render_item_block(idx: int, item: RadarItem) -> list[str]:
    display_title = item.zh_title or item.title
    metric_str = _format_metrics(item.metrics)
    tags_str = " ".join(f"`{t}`" for t in item.tags)
    meta_parts = [f"来源：**{item.source_name}**", f"分类：{item.category}", f"评分：**{item.score:.1f}/10**"]
    if metric_str:
        meta_parts.append(metric_str)
    lines = [
        f"### {idx}. [{display_title}]({item.url})",
        f"- {' ｜ '.join(meta_parts)}",
    ]
    if item.zh_title and item.zh_title != item.title:
        lines.append(f"- 原标题：{item.title}")
    lines.append(f"- **核心亮点**：{item.highlight}")
    if item.agent_value:
        lines.append(f"- **对工作 / 个人 Agent 的用途**：{item.agent_value}")
    if tags_str:
        lines.append(f"- 标签：{tags_str}")
    lines.append("")
    return lines


def render_obsidian_markdown(result: RunResult, local_dt: datetime) -> str:
    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    date_str = local_dt.strftime("%Y-%m-%d")
    time_str = local_dt.strftime("%H:%M")

    total_sel = len(result.selected_items)
    p_cnt = len(result.primary_items)
    s_cnt = len(result.social_items)
    p_pct = int(round((p_cnt / total_sel) * 100)) if total_sel else 0
    s_pct = 100 - p_pct if total_sel else 0

    ok_sources = [h for h in result.source_health if h.status == "ok"]
    skipped_sources = [h for h in result.source_health if h.status == "skipped"]
    error_sources = [h for h in result.source_health if h.status == "error"]

    lines: list[str] = [
        "---",
        f'title: "AI 情报雷达 · {date_str} {ed_label}"',
        f"date: {date_str}",
        f"generated_at: {result.generated_at}",
        f"edition: {result.edition}",
        f"major_count: {len(result.major_items)}",
        f"selected_count: {total_sel}",
        f"primary_count: {p_cnt}",
        f"social_count: {s_cnt}",
        "tags: [AI情报雷达, AI前沿, Agent体系]",
        "---",
        "",
        f"# 📡 AI 情报雷达 · {date_str} {ed_label}（{time_str}）",
        "",
        f"> 本期共扫描 **{len(result.source_health)}** 个订阅源（成功 **{len(ok_sources)}**，跳过 **{len(skipped_sources)}**，异常 **{len(error_sources)}**），"
        f"抓取 **{result.total_fetched}** 条，去重后精选 **{total_sel}** 条"
        f"（一手硬核源 **{p_cnt}** 条 `{p_pct}%` ｜ 海外社媒 **{s_cnt}** 条 `{s_pct}%`）。  ",
        f"> 提炼模式：{result.llm_note}",
        "",
    ]

    if result.major_items:
        lines.extend(
            [
                "> [!IMPORTANT] 🔥 本期重大事件高亮提醒",
            ]
        )
        for item in result.major_items:
            title = item.zh_title or item.title
            reason = f"（{item.major_reason}）" if item.major_reason else ""
            lines.append(f"> - **[{title}]({item.url})** {reason} — {item.highlight[:110]}")
        lines.append("")
    else:
        lines.extend(
            [
                "> [!NOTE] 本期无须立即打断的重大突发事件，以下为常规高价值精选。",
                "",
            ]
        )

    lines.extend(["---", "", f"## 🔬 全球硬核一手源精选（{p_cnt} 条 · 目标权重 60%）", ""])
    if result.primary_items:
        for idx, item in enumerate(result.primary_items, start=1):
            lines.extend(_render_item_block(idx, item))
    else:
        lines.extend(["_本期暂无新增一手源条目。_", ""])

    lines.extend(["---", "", f"## 🌐 海外社媒精选（{s_cnt} 条 · 目标权重 40%）", ""])
    if result.social_items:
        for idx, item in enumerate(result.social_items, start=1):
            lines.extend(_render_item_block(idx, item))
    else:
        lines.extend(["_本期暂无新增海外社媒条目（可检查 YouTube 源或受控浏览器桥接状态）。_", ""])

    lines.extend(["---", "", "## 🩺 本轮采集健康简报", ""])
    if skipped_sources or error_sources:
        for h in skipped_sources:
            lines.append(f"- ⏭️ **{h.source_name}**：已跳过（{h.note}）")
        for h in error_sources:
            lines.append(f"- ⚠️ **{h.source_name}**：抓取异常（{h.note}）")
    else:
        lines.append("- ✅ 全部启用的订阅源均正常连通并完成采集。")
    lines.append(f"- 正常源明细：共 {len(ok_sources)} 个源返回有效数据，标准化 Agent 底库已同步更新至 `_agent_feed/latest.json`。")
    lines.append("")
    return "\n".join(lines)


def write_obsidian_and_agent_outputs(
    result: RunResult,
    obsidian_dir: Path,
    local_dt: datetime,
    max_archive_days: int = 30,
) -> None:
    obsidian_dir.mkdir(parents=True, exist_ok=True)
    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    date_str = local_dt.strftime("%Y-%m-%d")

    note_name = f"{date_str}-{ed_label}.md"
    if result.edition == "manual":
        note_name = f"{date_str}-{ed_label}-{local_dt.strftime('%H%M')}.md"
    note_path = obsidian_dir / note_name
    latest_md_path = obsidian_dir / "最新AI情报日报.md"

    md_content = render_obsidian_markdown(result, local_dt)
    _atomic_write_text(note_path, md_content)
    _atomic_write_text(latest_md_path, md_content)

    # Structured Agent-consumable JSON feed (cold/hot bounded archive)
    feed_dir = obsidian_dir / "_agent_feed"
    feed_dir.mkdir(parents=True, exist_ok=True)
    agent_payload = {
        "schema_version": 1,
        "run_id": result.run_id,
        "edition": result.edition,
        "generated_at": result.generated_at,
        "obsidian_note": str(note_path),
        "llm_used": result.llm_used,
        "counts": {
            "fetched": result.total_fetched,
            "after_dedupe": result.total_after_dedupe,
            "selected": len(result.selected_items),
            "major": len(result.major_items),
            "primary": len(result.primary_items),
            "social": len(result.social_items),
        },
        "major_events": [i.to_agent_dict() for i in result.major_items],
        "primary_sources": [i.to_agent_dict() for i in result.primary_items],
        "social_sources": [i.to_agent_dict() for i in result.social_items],
        "source_health": [h.to_dict() for h in result.source_health],
    }
    latest_json = feed_dir / "latest.json"
    archive_json = feed_dir / f"{date_str}-{result.edition}.json"
    atomic_write_json(latest_json, agent_payload)
    atomic_write_json(archive_json, agent_payload)

    # Prune old archive files to keep SSD & vault clean
    cutoff = local_dt.date() - timedelta(days=max_archive_days)
    for old_file in feed_dir.glob("20*.json"):
        try:
            file_date = datetime.strptime(old_file.name[:10], "%Y-%m-%d").date()
            if file_date < cutoff:
                old_file.unlink(missing_ok=True)
        except ValueError:
            continue

    result.obsidian_note_path = str(note_path)
    result.obsidian_latest_path = str(latest_md_path)
    result.agent_feed_latest_path = str(latest_json)
    result.agent_feed_archive_path = str(archive_json)
