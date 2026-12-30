from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
    append_bounded_log,
    atomic_write_json,
    get_tool_root,
    load_json,
    load_secrets,
    load_settings,
    load_sources,
    save_settings,
)
from .fetchers import fetch_all_sources
from .models import RunResult
from .notifiers import (
    build_push_markdown,
    build_telegram_html,
    dispatch_notifications,
    send_feishu,
    send_macos_notification,
    send_telegram,
    send_wechat,
)
from .obsidian import write_obsidian_and_agent_outputs
from .processor import (
    dedupe_items,
    enrich_with_llm,
    load_active_seen,
    save_active_seen,
    score_item_deterministic,
    select_with_ratio,
)
from .scheduler import inspect_launch_agents, parse_hhmm, sync_launch_agents
from .webapp import write_mobile_webapp


def _parse_bool_toggle(value: str) -> bool:
    low = value.strip().lower()
    if low in ("on", "true", "1", "yes", "enable", "enabled"):
        return True
    if low in ("off", "false", "0", "no", "disable", "disabled"):
        return False
    raise ValueError(f"无效开关值（请用 on 或 off）：{value}")


def cmd_run(args: argparse.Namespace) -> int:
    tool_root = get_tool_root()
    settings = load_settings(tool_root)
    sources = load_sources(tool_root)
    secrets = load_secrets(tool_root)

    now_utc = datetime.now(timezone.utc)
    local_dt = now_utc.astimezone()
    run_id = local_dt.strftime("%Y%m%d-%H%M%S")

    cloud_mode = bool(getattr(args, "cloud_mode", False))
    if cloud_mode:
        sources = [s for s in sources if not str(s.get("type", "")).startswith("opencli_")]

    raw_items, health = fetch_all_sources(sources, secrets, now=now_utc)
    storage_cfg = settings.get("storage") or {}
    active_seen = load_active_seen(tool_root, int(storage_cfg.get("seen_retention_days", 30)))

    fresh_items = dedupe_items(raw_items, active_seen, skip_seen=not args.include_seen)
    # If all items were already seen on an immediate manual refresh, gracefully fallback to latest unseen-relaxed pool
    fallback_note = ""
    if not fresh_items and raw_items:
        fresh_items = dedupe_items(raw_items, {}, skip_seen=False)
        fallback_note = "（近期内容均已看过，本次已回退展示最新高分条目）"

    sel_cfg = settings.get("selection") or {}
    major_threshold = float(sel_cfg.get("major_score_threshold", 8.6))
    for item in fresh_items:
        score_item_deterministic(item, now_utc, major_threshold)

    max_items = int(sel_cfg.get("max_items", 15))
    primary_ratio = float(sel_cfg.get("primary_ratio", 0.6))
    max_per_source = int(sel_cfg.get("max_per_source", 3))

    # Optional LLM enrichment on top candidates before final ranking
    llm_cfg = settings.get("llm") or {}
    max_candidates = int(llm_cfg.get("max_candidates", 40))
    candidates = sorted(fresh_items, key=lambda x: x.score, reverse=True)[:max_candidates]
    llm_used, llm_note = enrich_with_llm(candidates, settings, secrets)
    if fallback_note:
        llm_note += fallback_note

    selected, primary_items, social_items = select_with_ratio(
        candidates,
        max_items=max_items,
        primary_ratio=primary_ratio,
        max_per_source=max_per_source,
    )
    max_major_items = int(sel_cfg.get("max_major_items", 3))
    major_candidates = sorted([i for i in selected if i.is_major], key=lambda x: x.score, reverse=True)
    major_items = major_candidates[:max_major_items]
    major_ids = {i.id for i in major_items}
    for item in selected:
        if item.is_major and item.id not in major_ids:
            item.is_major = False
            item.major_reason = ""

    result = RunResult(
        run_id=run_id,
        edition=args.edition,
        generated_at=now_utc.isoformat(),
        llm_used=llm_used,
        llm_note=llm_note,
        total_fetched=len(raw_items),
        total_after_dedupe=len(fresh_items),
        selected_items=selected,
        major_items=major_items,
        primary_items=primary_items,
        social_items=social_items,
        source_health=health,
    )

    obsidian_dir = Path(settings["obsidian_dir"]).expanduser() if settings.get("obsidian_dir") else None
    web_dir_arg = getattr(args, "web_dir", None)
    web_url = (getattr(args, "web_url", None) or secrets.get("RADAR_WEB_URL") or settings.get("web_url") or "").strip()
    repo_slug = (getattr(args, "repo_slug", None) or secrets.get("RADAR_REPO") or settings.get("repo_slug") or "").strip()
    web_outputs: dict[str, str] = {}

    if not args.dry_run:
        if not cloud_mode and not getattr(args, "no_obsidian", False) and obsidian_dir is not None:
            write_obsidian_and_agent_outputs(
                result,
                obsidian_dir=obsidian_dir,
                local_dt=local_dt,
                max_archive_days=int(storage_cfg.get("max_agent_archive_days", 30)),
            )
        if web_dir_arg:
            web_outputs = write_mobile_webapp(
                result,
                web_dir=Path(web_dir_arg).expanduser(),
                local_dt=local_dt,
                repo_slug=repo_slug,
                max_history_days=int(storage_cfg.get("max_web_history_days", 7)),
            )
        save_active_seen(
            tool_root,
            active_seen,
            selected,
            max_entries=int(storage_cfg.get("max_seen_entries", 5000)),
        )

    if args.no_notify:
        result.notifications = [{"channel": "all", "status": "skipped", "note": "--no-notify"}]
    else:
        result.notifications = dispatch_notifications(
            result,
            settings=settings,
            secrets=secrets,
            local_dt=local_dt,
            dry_run=args.dry_run,
            web_url=web_url,
            cloud_mode=cloud_mode,
        )

    status_snapshot = {
        "run_id": result.run_id,
        "edition": result.edition,
        "generated_at": result.generated_at,
        "dry_run": args.dry_run,
        "cloud_mode": cloud_mode,
        "total_fetched": result.total_fetched,
        "selected": len(result.selected_items),
        "primary": len(result.primary_items),
        "social": len(result.social_items),
        "major": len(result.major_items),
        "llm_used": result.llm_used,
        "obsidian_note_path": result.obsidian_note_path,
        "agent_feed_latest_path": result.agent_feed_latest_path,
        "web_outputs": web_outputs,
        "notifications": result.notifications,
    }
    if not args.dry_run:
        atomic_write_json(tool_root / "data" / "last_status.json", status_snapshot)
        append_bounded_log(
            tool_root,
            f"[{local_dt.strftime('%Y-%m-%d %H:%M:%S')}] edition={result.edition} "
            f"fetched={result.total_fetched} selected={len(selected)} "
            f"(primary={len(primary_items)},social={len(social_items)},major={len(major_items)}) "
            f"llm={llm_used} note={Path(result.obsidian_note_path).name if result.obsidian_note_path else 'none'}",
            max_bytes=int(storage_cfg.get("max_log_bytes", 524288)),
        )

    if args.json:
        print(json.dumps(status_snapshot, ensure_ascii=False, indent=2))
    else:
        print(
            f"✅ 完成 [{result.edition}]：抓取 {result.total_fetched} 条 → 精选 {len(selected)} 条"
            f"（一手源 {len(primary_items)} / 海外社媒 {len(social_items)} / 重大事件 {len(major_items)}）"
        )
        if result.obsidian_note_path:
            print(f"📝 Obsidian 日报：{result.obsidian_note_path}")
            print(f"🤖 Agent 标准化底库：{result.agent_feed_latest_path}")
        print(f"🧠 提炼状态：{result.llm_note}")
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    tool_root = get_tool_root()
    settings = load_settings(tool_root)
    sched = settings.setdefault("schedule", {})
    morning = sched.setdefault("morning", {"enabled": True, "time": "08:30"})
    evening = sched.setdefault("evening", {"enabled": True, "time": "20:30"})

    changed = False
    if args.morning is not None:
        morning["enabled"] = _parse_bool_toggle(args.morning)
        changed = True
    if args.evening is not None:
        evening["enabled"] = _parse_bool_toggle(args.evening)
        changed = True
    if args.morning_time is not None:
        parse_hhmm(args.morning_time)
        morning["time"] = args.morning_time.strip()
        changed = True
    if args.evening_time is not None:
        parse_hhmm(args.evening_time)
        evening["time"] = args.evening_time.strip()
        changed = True

    if changed:
        save_settings(tool_root, settings)

    cli_bin = tool_root / "bin" / "ai-intel-radar"
    if changed or args.apply:
        result = sync_launch_agents(settings, cli_bin=cli_bin, apply_launchctl=True)
    else:
        result = inspect_launch_agents(settings, check_launchctl=True)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for slot, label in (("morning", "早报定时"), ("evening", "晚报定时")):
            info = result[slot]
            state = "开启" if info.get("enabled") else "关闭"
            print(f"- {label}：{state}（{info.get('time')}） | {info.get('note') or ('已挂载' if info.get('launchd_loaded') else '未挂载')}")
    return 0


def cmd_channel(args: argparse.Namespace) -> int:
    tool_root = get_tool_root()
    settings = load_settings(tool_root)
    notifs = settings.setdefault("notifications", {})
    mapping = {
        "feishu": args.feishu,
        "telegram": args.telegram,
        "wechat": args.wechat,
        "macos_notification": args.macos,
    }
    changed = False
    for key, val in mapping.items():
        if val is not None:
            notifs.setdefault(key, {})["enabled"] = _parse_bool_toggle(val)
            changed = True
    if changed:
        save_settings(tool_root, settings)

    summary = {k: bool((notifs.get(k) or {}).get("enabled", False)) for k in ("feishu", "telegram", "wechat", "macos_notification")}
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        labels = {"feishu": "飞书推送", "telegram": "Telegram 推送", "wechat": "微信推送", "macos_notification": "macOS 重大事件弹窗"}
        for k, v in summary.items():
            print(f"- {labels[k]}：{'开启' if v else '关闭'}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    tool_root = get_tool_root()
    settings = load_settings(tool_root)
    sources = load_sources(tool_root)
    secrets = load_secrets(tool_root)
    last_path = tool_root / "data" / "last_status.json"
    last_run = load_json(last_path) if last_path.is_file() else None
    sched = inspect_launch_agents(settings, check_launchctl=True)
    notifs = settings.get("notifications") or {}

    payload = {
        "tool_root": str(tool_root),
        "obsidian_dir": settings.get("obsidian_dir"),
        "sources_enabled": sum(1 for s in sources if s.get("enabled", True)),
        "sources_total": len(sources),
        "llm_key_configured": bool(secrets.get("LLM_API_KEY") or secrets.get("DEEPSEEK_API_KEY")),
        "schedule": sched,
        "channels": {k: bool((notifs.get(k) or {}).get("enabled", False)) for k in ("feishu", "telegram", "wechat", "macos_notification")},
        "last_run": last_run,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        m = sched["morning"]
        e = sched["evening"]
        print(f"📡 AI 情报雷达状态")
        print(f"- 订阅源：{payload['sources_enabled']}/{payload['sources_total']} 启用")
        print(f"- 早报定时：{'开' if m['enabled'] else '关'} ({m['time']}) | 晚报定时：{'开' if e['enabled'] else '关'} ({e['time']})")
        print(f"- 大模型中文提炼密钥：{'已配置' if payload['llm_key_configured'] else '未配置（当前走本地规则模式）'}")
        print(f"- 推送通道：飞书={'开' if payload['channels']['feishu'] else '关'} / Telegram={'开' if payload['channels']['telegram'] else '关'} / 微信={'开' if payload['channels']['wechat'] else '关'} / 桌面弹窗={'开' if payload['channels']['macos_notification'] else '关'}")
        if last_run:
            print(f"- 最近运行：{last_run.get('generated_at')}（精选 {last_run.get('selected')} 条）")
    return 0


def cmd_notify_test(args: argparse.Namespace) -> int:
    tool_root = get_tool_root()
    settings = load_settings(tool_root)
    secrets = load_secrets(tool_root)
    notifs = settings.get("notifications") or {}
    dry_run = not args.execute
    sample = "📡 **AI 情报雷达 · 通道测试**\n这是一条通道连通性测试消息（来自本机 AI 情报雷达）。"

    ch = args.channel
    if ch == "feishu":
        res = send_feishu(notifs.get("feishu") or {}, sample, secrets=secrets, dry_run=dry_run)
    elif ch == "telegram":
        res = send_telegram(notifs.get("telegram") or {}, secrets, sample, dry_run=dry_run)
    elif ch == "wechat":
        res = send_wechat(notifs.get("wechat") or {}, secrets, "AI 情报雷达测试", sample, dry_run=dry_run)
    else:
        dummy = RunResult(
            run_id="test",
            edition="manual",
            generated_at=datetime.now(timezone.utc).isoformat(),
            llm_used=False,
            llm_note="",
            total_fetched=0,
            total_after_dedupe=0,
            selected_items=[],
            major_items=[],
            primary_items=[],
            social_items=[],
            source_health=[],
        )
        res = send_macos_notification({"major_only": False}, dummy, datetime.now().astimezone(), dry_run=dry_run)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_open_latest(args: argparse.Namespace) -> int:
    tool_root = get_tool_root()
    settings = load_settings(tool_root)
    latest = Path(settings["obsidian_dir"]).expanduser() / "最新AI情报日报.md"
    if not latest.is_file():
        print(f"尚未生成日报：{latest}", file=sys.stderr)
        return 1
    subprocess.run(["/usr/bin/open", str(latest)], check=False)
    print(str(latest))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-intel-radar", description="Personal AI technology & tooling intelligence radar")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Fetch, score, write Obsidian digest & dispatch enabled notifications")
    p_run.add_argument("--edition", choices=["morning", "evening", "manual"], default="manual")
    p_run.add_argument("--dry-run", action="store_true", help="Preview run without writing Obsidian/state or sending real notifications")
    p_run.add_argument("--no-notify", action="store_true", help="Skip all notification channels for this run")
    p_run.add_argument("--include-seen", action="store_true", help="Do not skip previously delivered URLs")
    p_run.add_argument("--cloud-mode", action="store_true", help="Cloud mode: public sources only, auto-enable secret channels, skip local Obsidian/macOS UI")
    p_run.add_argument("--no-obsidian", action="store_true", help="Skip writing Obsidian markdown files")
    p_run.add_argument("--web-dir", help="Optional output directory to generate mobile-first static web app (e.g. docs)")
    p_run.add_argument("--web-url", help="Public URL of the mobile web reader included in push cards")
    p_run.add_argument("--repo-slug", help="GitHub owner/repo slug for in-page 1-tap refresh trigger")
    p_run.add_argument("--json", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_sched = sub.add_parser("schedule", help="Toggle or update independent morning/evening LaunchAgents")
    p_sched.add_argument("--morning", choices=["on", "off"])
    p_sched.add_argument("--evening", choices=["on", "off"])
    p_sched.add_argument("--morning-time", help="HH:MM (24h), e.g. 08:30")
    p_sched.add_argument("--evening-time", help="HH:MM (24h), e.g. 20:30")
    p_sched.add_argument("--apply", action="store_true", help="Force sync LaunchAgents with settings.json")
    p_sched.add_argument("--json", action="store_true")
    p_sched.set_defaults(func=cmd_schedule)

    p_ch = sub.add_parser("channel", help="Enable or disable notification channels")
    p_ch.add_argument("--feishu", choices=["on", "off"])
    p_ch.add_argument("--telegram", choices=["on", "off"])
    p_ch.add_argument("--wechat", choices=["on", "off"])
    p_ch.add_argument("--macos", choices=["on", "off"])
    p_ch.add_argument("--json", action="store_true")
    p_ch.set_defaults(func=cmd_channel)

    p_st = sub.add_parser("status", help="Inspect current configuration, schedule, and last run status")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_nt = sub.add_parser("notify-test", help="Test a push channel (dry-run by default; pass --execute to really send)")
    p_nt.add_argument("--channel", choices=["feishu", "telegram", "wechat", "macos"], required=True)
    p_nt.add_argument("--execute", action="store_true", help="Actually send the test message")
    p_nt.set_defaults(func=cmd_notify_test)

    p_open = sub.add_parser("open-latest", help="Open the latest Obsidian AI digest")
    p_open.set_defaults(func=cmd_open_latest)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
