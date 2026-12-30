from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import atomic_write_json
from .models import RunResult
from .obsidian import EDITION_LABELS

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#2563eb"/>
      <stop offset="100%" stop-color="#7c3aed"/>
    </linearGradient>
  </defs>
  <rect width="128" height="128" rx="28" fill="url(#g)"/>
  <circle cx="64" cy="64" r="42" fill="none" stroke="rgba(255,255,255,0.28)" stroke-width="5"/>
  <circle cx="64" cy="64" r="24" fill="none" stroke="rgba(255,255,255,0.55)" stroke-width="5"/>
  <path d="M64 64 L96 36" stroke="#ffffff" stroke-width="6" stroke-linecap="round"/>
  <circle cx="64" cy="64" r="8" fill="#ffffff"/>
</svg>
"""

MANIFEST_JSON = {
    "name": "AI 情报雷达",
    "short_name": "AI 雷达",
    "start_url": "./",
    "display": "standalone",
    "background_color": "#0b1020",
    "theme_color": "#2563eb",
    "icons": [{"src": "icon.svg", "sizes": "any", "type": "image/svg+xml"}],
}

INDEX_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <meta name="apple-mobile-web-app-title" content="AI 雷达" />
  <meta name="theme-color" content="#0f172a" />
  <link rel="manifest" href="manifest.webmanifest" />
  <link rel="icon" href="icon.svg" type="image/svg+xml" />
  <link rel="apple-touch-icon" href="icon.svg" />
  <title>AI 情报雷达 · 手机阅读台</title>
  <style>
    :root {
      --bg: #f4f6fb;
      --card: #ffffff;
      --text: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --accent: #2563eb;
      --accent-soft: #eff6ff;
      --major-bg: #fff1f2;
      --major-border: #fda4af;
      --major-text: #be123c;
      --agent-bg: #f0fdf4;
      --agent-text: #166534;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #0b1120;
        --card: #111827;
        --text: #f8fafc;
        --muted: #94a3b8;
        --border: #1f2937;
        --accent: #60a5fa;
        --accent-soft: #172554;
        --major-bg: #2a1218;
        --major-border: #9f1239;
        --major-text: #fda4af;
        --agent-bg: #0c261a;
        --agent-text: #86efac;
      }
    }
    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "SF Pro Text", "Helvetica Neue", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
      padding-bottom: calc(28px + env(safe-area-inset-bottom));
    }
    .topbar {
      position: sticky;
      top: 0;
      z-index: 20;
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      background: color-mix(in srgb, var(--bg) 86%, transparent);
      border-bottom: 1px solid var(--border);
      padding: calc(12px + env(safe-area-inset-top)) 14px 10px;
    }
    .topbar-inner, .main { max-width: 720px; margin: 0 auto; }
    .row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    .brand { font-size: 18px; font-weight: 700; letter-spacing: -0.02em; }
    .sub { font-size: 12px; color: var(--muted); margin-top: 2px; }
    .actions { display: flex; gap: 8px; align-items: center; }
    button, select {
      font: inherit;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--card);
      color: var(--text);
      padding: 6px 11px;
      font-size: 13px;
      cursor: pointer;
    }
    .btn-primary {
      background: var(--accent);
      color: #fff;
      border-color: transparent;
      font-weight: 600;
    }
    .tabs {
      display: flex;
      gap: 6px;
      overflow-x: auto;
      padding-top: 10px;
      scrollbar-width: none;
    }
    .tabs::-webkit-scrollbar { display: none; }
    .tab {
      flex: 0 0 auto;
      padding: 6px 12px;
      border-radius: 999px;
      font-size: 13px;
      background: var(--card);
      border: 1px solid var(--border);
      color: var(--muted);
    }
    .tab.active {
      background: var(--accent-soft);
      color: var(--accent);
      border-color: color-mix(in srgb, var(--accent) 45%, var(--border));
      font-weight: 600;
    }
    .main { padding: 12px 14px 0; }
    .banner {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 11px 13px;
      font-size: 13px;
      color: var(--muted);
      margin-bottom: 12px;
    }
    .major-box {
      background: var(--major-bg);
      border: 1px solid var(--major-border);
      border-radius: 14px;
      padding: 12px 14px;
      margin-bottom: 14px;
    }
    .major-box h2 {
      margin: 0 0 8px;
      font-size: 14px;
      color: var(--major-text);
    }
    .major-link {
      display: block;
      text-decoration: none;
      color: var(--text);
      padding: 6px 0;
      border-top: 1px solid color-mix(in srgb, var(--major-border) 45%, transparent);
    }
    .major-link:first-of-type { border-top: none; padding-top: 0; }
    .major-link strong { font-size: 14px; display: block; }
    .major-link span { font-size: 12px; color: var(--muted); }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 14px;
      margin-bottom: 11px;
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      font-size: 11.5px;
      color: var(--muted);
      margin-bottom: 6px;
    }
    .pill {
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 600;
      background: var(--accent-soft);
      color: var(--accent);
    }
    .pill.social { background: #f3e8ff; color: #7e22ce; }
    @media (prefers-color-scheme: dark) {
      .pill.social { background: #3b0764; color: #e9d5ff; }
    }
    .score { font-weight: 700; color: var(--text); }
    .card-title {
      display: block;
      font-size: 16px;
      font-weight: 700;
      color: var(--text);
      text-decoration: none;
      line-height: 1.38;
      margin-bottom: 6px;
    }
    .card-orig { font-size: 12px; color: var(--muted); margin-bottom: 6px; }
    .card-desc { font-size: 13.5px; color: var(--text); opacity: 0.9; margin: 0 0 8px; }
    .agent-tip {
      font-size: 12.5px;
      background: var(--agent-bg);
      color: var(--agent-text);
      border-radius: 10px;
      padding: 7px 10px;
      margin-bottom: 8px;
    }
    .tags { display: flex; flex-wrap: wrap; gap: 5px; }
    .tag {
      font-size: 11px;
      color: var(--muted);
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 1px 6px;
    }
    .toast {
      position: fixed;
      left: 50%;
      bottom: calc(20px + env(safe-area-inset-bottom));
      transform: translateX(-50%);
      background: #0f172a;
      color: #fff;
      padding: 10px 16px;
      border-radius: 999px;
      font-size: 13px;
      box-shadow: 0 8px 24px rgba(0,0,0,0.28);
      display: none;
      z-index: 50;
      max-width: 90vw;
      text-align: center;
    }
    .footer { text-align: center; font-size: 12px; color: var(--muted); padding: 14px 0 6px; }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="row">
        <div>
          <div class="brand">📡 AI 情报雷达</div>
          <div class="sub" id="subtitle">正在加载最新一期…</div>
        </div>
        <div class="actions">
          <select id="historySelect" aria-label="历史期数"></select>
          <button class="btn-primary" id="refreshBtn" type="button">🔄 刷新</button>
        </div>
      </div>
      <div class="tabs" id="tabs">
        <button class="tab active" data-filter="all">全部</button>
        <button class="tab" data-filter="major">🔥 重大事件</button>
        <button class="tab" data-filter="primary">🔬 一手源 60%</button>
        <button class="tab" data-filter="social">🌐 海外社媒 40%</button>
      </div>
    </div>
  </header>

  <main class="main">
    <div class="banner" id="statsBanner" style="display:none;"></div>
    <section class="major-box" id="majorBox" style="display:none;"></section>
    <section id="feedList"></section>
    <div class="footer" id="footerNote"></div>
  </main>

  <div class="toast" id="toast"></div>

  <script>
    const REPO_SLUG = __REPO_SLUG_JSON__;
    const EDITION_MAP = { morning: "早报", evening: "晚报", manual: "手动刷新" };
    let currentData = null;
    let currentFilter = "all";

    function showToast(msg, ms = 3200) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.style.display = "block";
      clearTimeout(el._timer);
      el._timer = setTimeout(() => { el.style.display = "none"; }, ms);
    }

    function esc(s) {
      return String(s || "").replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[c]));
    }

    function formatTime(iso) {
      try {
        const d = new Date(iso);
        return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
      } catch { return iso || ""; }
    }

    function renderItems() {
      const list = document.getElementById("feedList");
      if (!currentData) return;
      const all = [...(currentData.primary_sources || []), ...(currentData.social_sources || [])]
        .sort((a, b) => (b.is_major - a.is_major) || (b.score - a.score));

      let items = all;
      if (currentFilter === "major") items = all.filter(i => i.is_major);
      else if (currentFilter === "primary") items = currentData.primary_sources || [];
      else if (currentFilter === "social") items = currentData.social_sources || [];

      if (!items.length) {
        list.innerHTML = '<div class="banner">当前筛选条件下暂无条目。</div>';
        return;
      }

      list.innerHTML = items.map(item => {
        const isSocial = item.bucket === "social";
        const bucketBadge = isSocial
          ? '<span class="pill social">海外社媒</span>'
          : '<span class="pill">一手源</span>';
        const majorBadge = item.is_major ? '<span class="pill" style="background:#ffe4e6;color:#be123c;">🔥 重大</span>' : '';
        const origLine = (item.zh_title && item.zh_title !== item.title)
          ? `<div class="card-orig">${esc(item.title)}</div>` : "";
        const tags = (item.tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join("");
        const agentTip = item.agent_value
          ? `<div class="agent-tip">🤖 <b>Agent / 工作价值：</b>${esc(item.agent_value)}</div>` : "";
        return `
          <article class="card">
            <div class="meta">
              ${majorBadge}${bucketBadge}
              <span>${esc(item.source_name)}</span>
              <span>·</span>
              <span class="score">${Number(item.score || 0).toFixed(1)}分</span>
            </div>
            <a class="card-title" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.zh_title || item.title)}</a>
            ${origLine}
            <p class="card-desc">${esc(item.highlight)}</p>
            ${agentTip}
            <div class="tags">${tags}</div>
          </article>`;
      }).join("");
    }

    function renderPage(data) {
      currentData = data;
      const ed = EDITION_MAP[data.edition] || data.edition || "最新";
      document.getElementById("subtitle").textContent = `${ed} · 更新于 ${formatTime(data.generated_at)}`;

      const c = data.counts || {};
      const total = c.selected || 0;
      const pPct = total ? Math.round(((c.primary || 0) / total) * 100) : 0;
      const banner = document.getElementById("statsBanner");
      banner.style.display = "block";
      banner.textContent = `扫描抓取 ${c.fetched || 0} 条 → 精选 ${total} 条（一手源 ${c.primary || 0} 条 ${pPct}% ｜ 海外社媒 ${c.social || 0} 条 ${100 - pPct}%）`;

      const majors = data.major_events || [];
      const majorBox = document.getElementById("majorBox");
      if (majors.length) {
        majorBox.style.display = "block";
        majorBox.innerHTML = `<h2>🔥 本期重大事件高亮（${majors.length} 条）</h2>` + majors.map(m =>
          `<a class="major-link" href="${esc(m.url)}" target="_blank" rel="noopener noreferrer">
            <strong>${esc(m.zh_title || m.title)}</strong>
            <span>${esc(m.major_reason || m.source_name)}</span>
          </a>`
        ).join("");
      } else {
        majorBox.style.display = "none";
      }

      const health = data.source_health || [];
      const okCnt = health.filter(h => h.status === "ok").length;
      document.getElementById("footerNote").textContent = `共监测 ${health.length} 个源（正常 ${okCnt}） · 个人 AI 情报雷达`;
      renderItems();
    }

    async function loadFile(path) {
      const resp = await fetch(path + "?t=" + Date.now());
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      renderPage(await resp.json());
    }

    async function init() {
      try {
        const idxResp = await fetch("data/index.json?t=" + Date.now());
        if (idxResp.ok) {
          const idx = await idxResp.json();
          const sel = document.getElementById("historySelect");
          sel.innerHTML = (idx.editions || []).map(e =>
            `<option value="data/${esc(e.file)}">${esc(e.label)}</option>`
          ).join("");
          sel.onchange = () => loadFile(sel.value).catch(() => showToast("加载历史期数失败"));
        }
      } catch {}
      try {
        await loadFile("data/latest.json");
      } catch {
        document.getElementById("subtitle").textContent = "暂无数据，请先触发一次抓取";
      }
    }

    document.getElementById("tabs").addEventListener("click", (e) => {
      const btn = e.target.closest(".tab");
      if (!btn) return;
      document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
      btn.classList.add("active");
      currentFilter = btn.dataset.filter;
      renderItems();
    });

    document.getElementById("refreshBtn").addEventListener("click", async () => {
      if (!REPO_SLUG) {
        await loadFile("data/latest.json");
        showToast("已重新加载本地最新数据");
        return;
      }
      let tk = localStorage.getItem("ai_radar_trigger_token") || "";
      if (!tk) {
        tk = prompt("首次手机远程刷新：请输入你为本仓库生成的 GitHub 触发令牌（仅保存在本机浏览器，不上传）：") || "";
        tk = tk.trim();
        if (!tk) return;
        localStorage.setItem("ai_radar_trigger_token", tk);
      }
      showToast("正在通知云端抓取最新 AI 情报…", 4500);
      try {
        const r = await fetch(`https://api.github.com/repos/${REPO_SLUG}/actions/workflows/radar.yml/dispatches`, {
          method: "POST",
          headers: {
            "Accept": "application/vnd.github+json",
            "Authorization": `Bearer ${tk}`,
            "Content-Type": "application/json"
          },
          body: JSON.stringify({ ref: "main", inputs: { edition: "manual" } })
        });
        if (r.status === 204) {
          showToast("✅ 已触发云端刷新！约 25 秒后自动推送并更新页面", 6000);
          setTimeout(() => init(), 30000);
        } else if (r.status === 401 || r.status === 403) {
          localStorage.removeItem("ai_radar_trigger_token");
          showToast("令牌无效或权限不足，已清除，请点刷新重新填写", 5000);
        } else {
          showToast("触发失败（HTTP " + r.status + "）", 4500);
        }
      } catch {
        showToast("网络连接异常，请稍后再试", 4000);
      }
    });

    init();
  </script>
</body>
</html>
"""


def write_mobile_webapp(
    result: RunResult,
    web_dir: Path,
    local_dt: datetime,
    repo_slug: str = "",
    max_history_days: int = 7,
) -> dict[str, str]:
    """Render static mobile-first PWA reader & sanitized public JSON data."""
    web_dir.mkdir(parents=True, exist_ok=True)
    data_dir = web_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    ed_label = EDITION_LABELS.get(result.edition, result.edition)
    date_str = local_dt.strftime("%Y-%m-%d")
    stamp = local_dt.strftime("%H%M")
    edition_file = f"{date_str}-{result.edition}.json"
    if result.edition == "manual":
        edition_file = f"{date_str}-manual-{stamp}.json"

    # Public sanitized payload: NO local filesystem paths, NO secrets
    public_payload: dict[str, Any] = {
        "schema_version": 1,
        "run_id": result.run_id,
        "edition": result.edition,
        "generated_at": result.generated_at,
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
        "source_health": [
            {
                "source_id": h.source_id,
                "source_name": h.source_name,
                "bucket": h.bucket,
                "status": h.status,
                "fetched_count": h.fetched_count,
            }
            for h in result.source_health
        ],
    }

    latest_path = data_dir / "latest.json"
    edition_path = data_dir / edition_file
    atomic_write_json(latest_path, public_payload)
    atomic_write_json(edition_path, public_payload)

    # Prune archive older than max_history_days & rebuild index.json
    cutoff = local_dt.date() - timedelta(days=max_history_days)
    editions_list: list[dict[str, str]] = []
    for jf in sorted(data_dir.glob("20*.json"), reverse=True):
        try:
            fdate = datetime.strptime(jf.name[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if fdate < cutoff:
            jf.unlink(missing_ok=True)
            continue
        stem = jf.stem
        parts = stem.split("-")
        label_ed = EDITION_LABELS.get(parts[3], parts[3]) if len(parts) >= 4 else ""
        suffix = f" {parts[4][:2]}:{parts[4][2:]}" if len(parts) >= 5 and len(parts[4]) == 4 else ""
        editions_list.append({"file": jf.name, "label": f"{stem[:10]} {label_ed}{suffix}".strip()})

    # Cap dropdown to 20 most recent runs
    editions_list = editions_list[:20]
    atomic_write_json(
        data_dir / "index.json",
        {"updated_at": result.generated_at, "editions": editions_list},
    )

    # Static assets
    html_out = INDEX_HTML_TEMPLATE.replace("__REPO_SLUG_JSON__", json.dumps(repo_slug))
    html_path = web_dir / "index.html"
    tmp_html = html_path.with_suffix(".html.tmp")
    tmp_html.write_text(html_out, encoding="utf-8")
    os.replace(tmp_html, html_path)

    (web_dir / "icon.svg").write_text(ICON_SVG, encoding="utf-8")
    atomic_write_json(web_dir / "manifest.webmanifest", MANIFEST_JSON)

    return {
        "index_html": str(html_path),
        "latest_json": str(latest_path),
        "edition_json": str(edition_path),
    }
