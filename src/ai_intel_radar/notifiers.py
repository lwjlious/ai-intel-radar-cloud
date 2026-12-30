from __future__ import annotations

import base64
import hashlib
import hmac
import html
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from .models import RunResult
from .obsidian import EDITION_LABELS


def build_push_markdown(
    result: RunResult,
    local_dt: datetime,
    max_chars: int = 3200,
    web_url: str = "",
) -> str:
    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    date_str = local_dt.strftime("%Y-%m-%d %H:%M")
    lines: list[str] = [
        f"📡 **AI 情报雷达 · {ed_label}**（{date_str}）",
        f"精选 {len(result.selected_items)} 条（一手源 {len(result.primary_items)} ｜ 海外社媒 {len(result.social_items)}）",
        "",
    ]

    if result.major_items:
        lines.append("🔥 **重大事件高亮**")
        for item in result.major_items[:3]:
            title = item.zh_title or item.title
            reason = f" [{item.major_reason}]" if item.major_reason else ""
            lines.append(f"- [{title}]({item.url}){reason}")
        lines.append("")

    lines.append("🔬 **一手硬核源**")
    for item in result.primary_items[:6]:
        title = item.zh_title or item.title
        lines.append(f"- [{title}]({item.url})（{item.source_name}）")
    lines.append("")

    if result.social_items:
        lines.append("🌐 **海外社媒**")
        for item in result.social_items[:4]:
            title = item.zh_title or item.title
            lines.append(f"- [{title}]({item.url})（{item.source_name}）")
        lines.append("")

    if web_url:
        lines.append(f"📱 [打开手机竖屏阅读台（含近 7 天归档）]({web_url})")
    if result.obsidian_note_path:
        lines.append(f"📝 Obsidian 日报：`{Path(result.obsidian_note_path).name}`")

    text = "\n".join(lines).strip()
    if len(text) > max_chars:
        text = text[: max_chars - 24].rstrip() + "\n…（更多见手机阅读台/日报）"
    return text


def build_telegram_html(
    result: RunResult,
    local_dt: datetime,
    max_chars: int = 3800,
    web_url: str = "",
) -> str:
    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    date_str = local_dt.strftime("%Y-%m-%d %H:%M")
    lines: list[str] = [
        f"📡 <b>AI 情报雷达 · {html.escape(ed_label)}</b>（{date_str}）",
        f"精选 <b>{len(result.selected_items)}</b> 条（一手源 {len(result.primary_items)} ｜ 海外社媒 {len(result.social_items)}）",
        "",
    ]

    if result.major_items:
        lines.append("🔥 <b>重大事件高亮</b>")
        for item in result.major_items[:3]:
            title = html.escape(item.zh_title or item.title)
            url = html.escape(item.url, quote=True)
            reason = f" [{html.escape(item.major_reason)}]" if item.major_reason else ""
            lines.append(f'• <a href="{url}">{title}</a>{reason}')
        lines.append("")

    lines.append("🔬 <b>一手硬核源</b>")
    for item in result.primary_items[:6]:
        title = html.escape(item.zh_title or item.title)
        url = html.escape(item.url, quote=True)
        src = html.escape(item.source_name)
        lines.append(f'• <a href="{url}">{title}</a> <i>({src})</i>')
    lines.append("")

    if result.social_items:
        lines.append("🌐 <b>海外社媒</b>")
        for item in result.social_items[:4]:
            title = html.escape(item.zh_title or item.title)
            url = html.escape(item.url, quote=True)
            src = html.escape(item.source_name)
            lines.append(f'• <a href="{url}">{title}</a> <i>({src})</i>')
        lines.append("")

    if web_url:
        lines.append(f'📱 <a href="{html.escape(web_url, quote=True)}">打开手机竖屏阅读台（含近 7 天归档）</a>')

    text = "\n".join(lines).strip()
    if len(text) > max_chars:
        text = text[: max_chars - 30].rstrip() + "\n…（更多见手机阅读台）"
    return text


def _feishu_webhook_sign(secret: str, timestamp: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    hmac_code = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def send_feishu_webhook(
    webhook_url: str,
    result: RunResult,
    local_dt: datetime,
    markdown_text: str,
    secret: str = "",
    web_url: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    date_str = local_dt.strftime("%Y-%m-%d %H:%M")
    header_color = "red" if result.major_items else "blue"
    card_elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": markdown_text},
    ]
    if web_url:
        card_elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "📱 打开手机竖屏阅读台"},
                        "type": "primary",
                        "url": web_url,
                    }
                ],
            }
        )

    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": f"📡 AI 情报雷达 · {ed_label}（{date_str}）"},
                "template": header_color,
            },
            "elements": card_elements,
        },
    }
    if secret:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _feishu_webhook_sign(secret, ts)

    if dry_run:
        return {
            "channel": "feishu",
            "mode": "webhook",
            "status": "dry_run",
            "preview_chars": len(markdown_text),
        }

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(webhook_url, json=payload)
            resp.raise_for_status()
            body = resp.json()
            if body.get("code", 0) != 0 and body.get("StatusCode", 0) != 0:
                return {"channel": "feishu", "mode": "webhook", "status": "error", "note": str(body)[:160]}
            return {"channel": "feishu", "mode": "webhook", "status": "sent"}
    except Exception as exc:
        return {"channel": "feishu", "mode": "webhook", "status": "error", "note": f"{type(exc).__name__}: {str(exc)[:140]}"}


def send_feishu(
    cfg: dict[str, Any],
    markdown_text: str,
    secrets: dict[str, str] | None = None,
    result: RunResult | None = None,
    local_dt: datetime | None = None,
    web_url: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    sec = secrets or {}
    webhook_url = (sec.get("FEISHU_WEBHOOK_URL") or cfg.get("webhook_url") or "").strip()
    if webhook_url:
        dt = local_dt or datetime.now().astimezone()
        res = result or RunResult("test", "manual", dt.isoformat(), False, "", 0, 0, [], [], [], [], [])
        return send_feishu_webhook(
            webhook_url=webhook_url,
            result=res,
            local_dt=dt,
            markdown_text=markdown_text,
            secret=sec.get("FEISHU_WEBHOOK_SECRET", "").strip(),
            web_url=web_url,
            dry_run=dry_run,
        )

    lark_bin = cfg.get("lark_cli_bin") or "/Users/apple/AGENTHUB/AGENTTOOL/feishu-cli/bin/lark-cli"
    user_id = (cfg.get("target_user_id") or "").strip()
    chat_id = (cfg.get("target_chat_id") or "").strip()
    if not user_id and not chat_id:
        return {"channel": "feishu", "status": "skipped", "note": "未配置 FEISHU_WEBHOOK_URL 或 target_user_id"}
    if not Path(lark_bin).exists():
        return {"channel": "feishu", "status": "skipped", "note": "未找到 lark-cli 且未配置 FEISHU_WEBHOOK_URL"}

    cmd = [lark_bin, "im", "+messages-send", "--as", "bot"]
    if chat_id:
        cmd.extend(["--chat-id", chat_id])
    else:
        cmd.extend(["--user-id", user_id])
    cmd.extend(["--markdown", markdown_text])

    if dry_run:
        return {
            "channel": "feishu",
            "mode": "lark_cli",
            "status": "dry_run",
            "target": chat_id or user_id,
            "preview_chars": len(markdown_text),
        }

    env = dict(os.environ)
    env.setdefault("LARKSUITE_CLI_CONFIG_DIR", "/Users/apple/AGENTHUB/AGENTTOOL/feishu-cli/config")
    env.setdefault("LARKSUITE_CLI_DATA_DIR", "/Users/apple/AGENTHUB/AGENTTOOL/feishu-cli/data")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25, env=env)
    if proc.returncode == 0:
        return {"channel": "feishu", "mode": "lark_cli", "status": "sent", "target": chat_id or user_id}
    err = (proc.stderr or proc.stdout).strip()[:200]
    return {"channel": "feishu", "mode": "lark_cli", "status": "error", "note": err}


def send_telegram(
    cfg: dict[str, Any],
    secrets: dict[str, str],
    html_text: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    token = secrets.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = (secrets.get("TELEGRAM_CHAT_ID") or cfg.get("chat_id") or "").strip()
    if not token or not chat_id:
        return {"channel": "telegram", "status": "skipped", "note": "缺少 TELEGRAM_BOT_TOKEN 或 TELEGRAM_CHAT_ID"}
    if dry_run:
        return {"channel": "telegram", "status": "dry_run", "target": chat_id, "preview_chars": len(html_text)}

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": html_text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
            resp.raise_for_status()
            return {"channel": "telegram", "status": "sent", "target": chat_id}
    except Exception as exc:
        return {"channel": "telegram", "status": "error", "note": f"{type(exc).__name__}: {str(exc)[:140]}"}


def send_wechat(
    cfg: dict[str, Any],
    secrets: dict[str, str],
    title: str,
    markdown_text: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    webhook = secrets.get("WECHAT_WEBHOOK_URL", "").strip()
    mode = (secrets.get("WECHAT_MODE") or cfg.get("mode") or "wecom_webhook").strip()
    if not webhook:
        return {"channel": "wechat", "status": "skipped", "note": "未配置 WECHAT_WEBHOOK_URL"}
    if dry_run:
        return {"channel": "wechat", "status": "dry_run", "mode": mode, "preview_chars": len(markdown_text)}

    try:
        with httpx.Client(timeout=20.0) as client:
            if mode == "wecom_webhook":
                payload: dict[str, Any] = {"msgtype": "markdown", "markdown": {"content": markdown_text}}
            elif mode == "serverchan":
                payload = {"title": title, "desp": markdown_text}
            elif mode == "pushplus":
                payload = {"title": title, "content": markdown_text, "template": "markdown"}
            else:
                payload = {"title": title, "text": markdown_text}
            resp = client.post(webhook, json=payload)
            resp.raise_for_status()
            return {"channel": "wechat", "status": "sent", "mode": mode}
    except Exception as exc:
        return {"channel": "wechat", "status": "error", "note": f"{type(exc).__name__}: {str(exc)[:140]}"}


def send_macos_notification(
    cfg: dict[str, Any],
    result: RunResult,
    local_dt: datetime,
    dry_run: bool = False,
) -> dict[str, Any]:
    major_only = bool(cfg.get("major_only", True))
    if major_only and not result.major_items and result.edition != "manual":
        return {"channel": "macos_notification", "status": "skipped", "note": "本期无重大事件（major_only=true）"}

    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    if result.major_items:
        top = result.major_items[0]
        title = f"🔥 AI 情报雷达 · 重大事件（{len(result.major_items)}条）"
        body = (top.zh_title or top.title)[:90]
    else:
        title = f"📡 AI 情报雷达 · {ed_label}已更新"
        body = f"精选 {len(result.selected_items)} 条（一手 {len(result.primary_items)} / 社媒 {len(result.social_items)}）"

    if dry_run:
        return {"channel": "macos_notification", "status": "dry_run", "title": title, "body": body}

    safe_title = title.replace('"', '\\"')
    safe_body = body.replace('"', '\\"')
    script = f'display notification "{safe_body}" with title "{safe_title}"'
    try:
        subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=8, check=False)
        return {"channel": "macos_notification", "status": "sent", "title": title}
    except Exception as exc:
        return {"channel": "macos_notification", "status": "error", "note": str(exc)[:120]}


def dispatch_notifications(
    result: RunResult,
    settings: dict[str, Any],
    secrets: dict[str, str],
    local_dt: datetime,
    dry_run: bool = False,
    web_url: str = "",
    cloud_mode: bool = False,
) -> list[dict[str, Any]]:
    notif_cfg = settings.get("notifications") or {}
    md_text = build_push_markdown(result, local_dt, web_url=web_url)
    tg_html = build_telegram_html(result, local_dt, web_url=web_url)
    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    title = f"AI 情报雷达 · {local_dt.strftime('%Y-%m-%d')} {ed_label}"
    outcomes: list[dict[str, Any]] = []

    feishu_cfg = notif_cfg.get("feishu") or {}
    feishu_active = bool(feishu_cfg.get("enabled")) or (cloud_mode and bool(secrets.get("FEISHU_WEBHOOK_URL")))
    if feishu_active:
        outcomes.append(
            send_feishu(
                feishu_cfg,
                md_text,
                secrets=secrets,
                result=result,
                local_dt=local_dt,
                web_url=web_url,
                dry_run=dry_run,
            )
        )
    else:
        outcomes.append({"channel": "feishu", "status": "disabled"})

    tg_cfg = notif_cfg.get("telegram") or {}
    tg_active = bool(tg_cfg.get("enabled")) or (
        cloud_mode and bool(secrets.get("TELEGRAM_BOT_TOKEN")) and bool(secrets.get("TELEGRAM_CHAT_ID"))
    )
    if tg_active:
        outcomes.append(send_telegram(tg_cfg, secrets, tg_html, dry_run=dry_run))
    else:
        outcomes.append({"channel": "telegram", "status": "disabled"})

    wc_cfg = notif_cfg.get("wechat") or {}
    wc_active = bool(wc_cfg.get("enabled")) or (cloud_mode and bool(secrets.get("WECHAT_WEBHOOK_URL")))
    if wc_active:
        outcomes.append(send_wechat(wc_cfg, secrets, title, md_text, dry_run=dry_run))
    else:
        outcomes.append({"channel": "wechat", "status": "disabled"})

    mac_cfg = notif_cfg.get("macos_notification") or {}
    if not cloud_mode and mac_cfg.get("enabled"):
        outcomes.append(send_macos_notification(mac_cfg, result, local_dt, dry_run=dry_run))
    else:
        outcomes.append({"channel": "macos_notification", "status": "disabled"})

    return outcomes
