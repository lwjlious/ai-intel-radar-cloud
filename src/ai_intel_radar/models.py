from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class RadarItem:
    """Normalized intelligence item shared across fetchers, processor, Obsidian & Agent feed."""

    id: str
    title: str
    url: str
    source_id: str
    source_name: str
    bucket: str  # "primary" (60%) | "social" (40%)
    published_at: str  # ISO-8601 UTC string
    raw_summary: str = ""
    author: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
    source_weight: float = 1.0

    # Populated during processing
    score: float = 0.0
    is_major: bool = False
    major_reason: str = ""
    category: str = "AI 动态"
    tags: list[str] = field(default_factory=list)
    zh_title: str = ""
    highlight: str = ""
    agent_value: str = ""

    def to_agent_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "zh_title": self.zh_title or self.title,
            "url": self.url,
            "source_id": self.source_id,
            "source_name": self.source_name,
            "bucket": self.bucket,
            "category": self.category,
            "tags": self.tags,
            "score": round(self.score, 2),
            "is_major": self.is_major,
            "major_reason": self.major_reason,
            "highlight": self.highlight or self.raw_summary[:220],
            "agent_value": self.agent_value,
            "author": self.author,
            "published_at": self.published_at,
            "metrics": self.metrics,
        }


@dataclass
class SourceHealth:
    source_id: str
    source_name: str
    bucket: str
    status: str  # "ok" | "skipped" | "error"
    fetched_count: int = 0
    note: str = ""
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunResult:
    run_id: str
    edition: str  # "morning" | "evening" | "manual"
    generated_at: str
    llm_used: bool
    llm_note: str
    total_fetched: int
    total_after_dedupe: int
    selected_items: list[RadarItem]
    major_items: list[RadarItem]
    primary_items: list[RadarItem]
    social_items: list[RadarItem]
    source_health: list[SourceHealth]
    obsidian_note_path: str = ""
    obsidian_latest_path: str = ""
    agent_feed_latest_path: str = ""
    agent_feed_archive_path: str = ""
    notifications: list[dict[str, Any]] = field(default_factory=list)
