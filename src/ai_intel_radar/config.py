from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def get_tool_root() -> Path:
    env_root = os.environ.get("AI_INTEL_RADAR_HOME")
    if env_root:
        return Path(env_root).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp_path, path)


def load_secrets(tool_root: Path) -> dict[str, str]:
    """Load optional key=value pairs from config/secrets.env plus current environment.

    Process environment takes precedence over secrets.env.
    """
    secrets: dict[str, str] = {}
    env_file = tool_root / "config" / "secrets.env"
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and val:
                secrets[key] = val
    for key in (
        "DEEPSEEK_API_KEY",
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "FEISHU_WEBHOOK_URL",
        "FEISHU_WEBHOOK_SECRET",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "WECHAT_WEBHOOK_URL",
        "WECHAT_MODE",
        "GITHUB_TOKEN",
        "RADAR_WEB_URL",
        "RADAR_REPO",
    ):
        env_val = os.environ.get(key, "").strip()
        if env_val:
            secrets[key] = env_val
    return secrets


def load_settings(tool_root: Path) -> dict[str, Any]:
    return load_json(tool_root / "config" / "settings.json")


def save_settings(tool_root: Path, settings: dict[str, Any]) -> None:
    atomic_write_json(tool_root / "config" / "settings.json", settings)


def load_sources(tool_root: Path) -> list[dict[str, Any]]:
    data = load_json(tool_root / "config" / "sources.json")
    return list(data.get("sources", []))


def append_bounded_log(tool_root: Path, line: str, max_bytes: int = 524288) -> None:
    """SSD-safe bounded logger: rotates once at max_bytes (default 512 KB), max ~1 MB total."""
    log_dir = tool_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "run.log"
    if log_file.exists() and log_file.stat().st_size >= max_bytes:
        backup = log_dir / "run.log.1"
        if backup.exists():
            backup.unlink(missing_ok=True)
        os.replace(log_file, backup)
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(line.rstrip("\n") + "\n")
