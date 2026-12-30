from __future__ import annotations

import os
import plistlib
import re
import subprocess
from pathlib import Path
from typing import Any

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

LABELS = {
    "morning": "com.local.ai-intel-radar.morning",
    "evening": "com.local.ai-intel-radar.evening",
}


def parse_hhmm(value: str) -> tuple[int, int]:
    match = TIME_RE.match(value.strip())
    if not match:
        raise ValueError(f"时间格式无效（需 24 小时制 HH:MM，例如 08:30 或 20:30）：{value}")
    return int(match.group(1)), int(match.group(2))


def launch_agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def plist_path_for(slot: str, agents_dir: Path | None = None) -> Path:
    if slot not in LABELS:
        raise ValueError(f"未知定时档位：{slot}")
    base = agents_dir or launch_agents_dir()
    return base / f"{LABELS[slot]}.plist"


def build_plist_dict(slot: str, time_str: str, cli_bin: Path) -> dict[str, Any]:
    hour, minute = parse_hhmm(time_str)
    label = LABELS[slot]
    return {
        "Label": label,
        "ProgramArguments": [str(cli_bin), "run", "--edition", slot],
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "RunAtLoad": False,
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "AI_INTEL_RADAR_HOME": str(cli_bin.resolve().parents[1]),
        },
    }


def _launchctl(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=15)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def sync_launch_agents(
    settings: dict[str, Any],
    cli_bin: Path,
    agents_dir: Path | None = None,
    apply_launchctl: bool = True,
) -> dict[str, Any]:
    """Synchronize independent morning & evening LaunchAgents with settings.json."""
    base_dir = agents_dir or launch_agents_dir()
    base_dir.mkdir(parents=True, exist_ok=True)
    sched = settings.get("schedule") or {}
    uid = os.getuid()
    domain = f"gui/{uid}"
    summary: dict[str, Any] = {}

    for slot in ("morning", "evening"):
        slot_cfg = sched.get(slot) or {}
        enabled = bool(slot_cfg.get("enabled", False))
        time_str = str(slot_cfg.get("time") or ("08:30" if slot == "morning" else "20:30"))
        label = LABELS[slot]
        p_path = plist_path_for(slot, base_dir)

        if enabled:
            payload = build_plist_dict(slot, time_str, cli_bin)
            tmp_path = p_path.with_suffix(".plist.tmp")
            with tmp_path.open("wb") as fh:
                plistlib.dump(payload, fh, fmt=plistlib.FMT_XML)
            os.replace(tmp_path, p_path)

            loaded = False
            note = "plist 已写入"
            if apply_launchctl:
                # Bootout first if already loaded so schedule changes apply cleanly
                _launchctl(["bootout", f"{domain}/{label}"])
                rc, out = _launchctl(["bootstrap", domain, str(p_path)])
                if rc == 0:
                    loaded = True
                    note = f"已激活每日 {time_str} 自动运行"
                else:
                    note = f"launchctl bootstrap 返回 {rc}: {out[:120]}"
            summary[slot] = {
                "enabled": True,
                "time": time_str,
                "label": label,
                "plist": str(p_path),
                "loaded": loaded,
                "note": note,
            }
        else:
            if apply_launchctl:
                _launchctl(["bootout", f"{domain}/{label}"])
            if p_path.exists():
                p_path.unlink(missing_ok=True)
            summary[slot] = {
                "enabled": False,
                "time": time_str,
                "label": label,
                "plist": str(p_path),
                "loaded": False,
                "note": "已关闭（不触发自动定时）",
            }
    return summary


def inspect_launch_agents(
    settings: dict[str, Any],
    agents_dir: Path | None = None,
    check_launchctl: bool = True,
) -> dict[str, Any]:
    base_dir = agents_dir or launch_agents_dir()
    sched = settings.get("schedule") or {}
    uid = os.getuid()
    domain = f"gui/{uid}"
    out: dict[str, Any] = {}
    for slot in ("morning", "evening"):
        slot_cfg = sched.get(slot) or {}
        label = LABELS[slot]
        p_path = plist_path_for(slot, base_dir)
        loaded = False
        if check_launchctl:
            rc, _ = _launchctl(["print", f"{domain}/{label}"])
            loaded = rc == 0
        out[slot] = {
            "enabled": bool(slot_cfg.get("enabled", False)),
            "time": str(slot_cfg.get("time") or ("08:30" if slot == "morning" else "20:30")),
            "plist_exists": p_path.is_file(),
            "launchd_loaded": loaded,
            "label": label,
        }
    return out
