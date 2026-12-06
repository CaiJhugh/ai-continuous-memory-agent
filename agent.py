#!/usr/bin/env python3
"""
24/7 Continuous AI Intelligence & Server Health Agent (Stateful + Compaction)
-----------------------------------------------------------------------------
Zero external dependencies (Python standard library only).

Every cycle:
1. Health Watch: checks Tencent Cloud dual live demos (Project 01 + Project 02).
2. Signal Radar: fetches live Hacker News top stories, filters AI/Agent/Automation
   candidates, skips any ID already in SQLite `seen_items`, and scores brand-new
   items using the compacted Long-Term Memory Snapshot as context (DeepSeek primary
   with SiliconFlow Qwen3-32B automatic fallback).
3. Persistent Memory + Auto-Compaction: stores all evaluated items in SQLite and
   compacts old logs into a dense snapshot whenever uncompacted count >= threshold.
4. Quiet-by-Default Alerting: stays 100% silent when servers are healthy and no
   new item scores >= ALERT_SCORE_THRESHOLD; pushes a concise WeChat alert via
   PushPlus ONLY on outage or high-signal discovery.
"""

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from memory_store import (
    BASE_DIR,
    compact_if_needed,
    get_latest_snapshot,
    init_db,
    is_seen,
    load_dotenv,
    save_item,
)

load_dotenv(BASE_DIR / ".env")

HEALTH_TARGETS = [
    ("Project 01 (合规 RAG)", "http://43.139.10.174/"),
    ("Project 02 (B2B Outbound)", "http://43.139.10.174/outbound/api/health"),
]

HN_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"

KEYWORDS = (
    "ai", "agent", "agents", "llm", "claude", "openai", "deepseek", "qwen",
    "gemini", "mcp", "n8n", "automation", "workflow", "rag", "harness",
    "memory", "graph", "saas", "coding", "cursor", "codex", "model",
)
KEYWORD_PATTERN = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in KEYWORDS) + r")\b", re.IGNORECASE)

PROVIDERS = {
    "deepseek": {
        "url": "https://api.deepseek.com/chat/completions",
        "model": "deepseek-chat",
        "api_key_env": "DEEPSEEK_API_KEY",
        "extra_body": {},
    },
    "siliconflow": {
        "url": "https://api.siliconflow.cn/v1/chat/completions",
        "model": "Qwen/Qwen3-32B",
        "api_key_env": "SILICONFLOW_API_KEY",
        "extra_body": {"enable_thinking": False},
    },
}


def check_health() -> list:
    results = []
    for name, url in HEALTH_TARGETS:
        started = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ContinuousAgent/1.0"}, method="GET")
            with urllib.request.urlopen(req, timeout=8) as resp:
                code = resp.status
            ok = 200 <= code < 300
            results.append({"name": name, "url": url, "ok": ok, "status": code, "latency_sec": round(time.time() - started, 2), "error": ""})
        except Exception as exc:
            results.append({"name": name, "url": url, "ok": False, "status": 0, "latency_sec": round(time.time() - started, 2), "error": str(exc)[:120]})
    return results


def fetch_unseen_hn_candidates(scan_limit: int = 30, max_candidates: int = 5) -> list:
    try:
        with urllib.request.urlopen(HN_TOP_URL, timeout=10) as resp:
            story_ids = json.loads(resp.read().decode("utf-8"))[:scan_limit]
    except Exception as exc:
        print(f"[WARN] Failed to fetch HN top stories: {exc}")
        return []

    candidates = []
    for sid in story_ids:
        item_key = f"hn_{sid}"
        if is_seen(item_key):
            continue
        try:
            with urllib.request.urlopen(HN_ITEM_URL.format(item_id=sid), timeout=6) as resp:
                story = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue
        if not isinstance(story, dict) or story.get("type") != "story":
            continue
        title = str(story.get("title", "")).strip()
        if KEYWORD_PATTERN.search(title):
            candidates.append(
                {
                    "item_id": item_key,
                    "title": title,
                    "url": story.get("url") or f"https://news.ycombinator.com/item?id={sid}",
                    "points": story.get("score", 0),
                }
            )
            if len(candidates) >= max_candidates:
                break
    return candidates


def call_llm_json_with_fallback(messages: list) -> tuple:
    errors = []
    for provider_name in ("deepseek", "siliconflow"):
        cfg = PROVIDERS[provider_name]
        api_key = os.environ.get(cfg["api_key_env"], "").strip()
        if not api_key:
            errors.append(f"{provider_name}: missing key")
            continue
        payload = {
            "model": cfg["model"],
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        payload.update(cfg["extra_body"])
        req = urllib.request.Request(
            cfg["url"],
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            parsed = json.loads(data["choices"][0]["message"]["content"])
            return parsed, cfg["model"]
        except Exception as exc:
            errors.append(f"{provider_name}: {str(exc)[:80]}")
    raise RuntimeError(f"All LLM providers failed: {errors}")


def score_candidates_with_memory(candidates: list, memory_snapshot: str) -> tuple:
    if not candidates:
        return [], "none"

    items_text = "\n".join(
        f"- id={c['item_id']} | points={c['points']} | title={c['title']} | url={c['url']}"
        for c in candidates
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You are an AI Automation & Freelance Intelligence Radar for a builder focused on "
                "n8n/Python workflows, AI Agents, Harnesses, Memory/Compaction, multi-model routing, "
                "and high-ticket B2B/SaaS automation.\n"
                "Use the Long-Term Memory Snapshot to stay aligned with user priorities and skip noise.\n"
                "Return strict JSON ONLY: {\"items\": [{\"item_id\": str, \"score\": 0-100, "
                "\"zh_summary\": \"1句中文大白话摘要与商业/技术启发\"}]}.\n"
                "Scoring: 80-100 = must-read actionable signal; 50-79 = interesting but not urgent; <50 = noise."
            ),
        },
        {
            "role": "user",
            "content": (
                f"=== LONG-TERM MEMORY SNAPSHOT ===\n{memory_snapshot or '(None yet)'}\n\n"
                f"=== BRAND-NEW CANDIDATES ===\n{items_text}"
            ),
        },
    ]
    parsed, model_used = call_llm_json_with_fallback(messages)
    scored_map = {x["item_id"]: x for x in parsed.get("items", []) if isinstance(x, dict) and "item_id" in x}

    enriched = []
    for c in candidates:
        info = scored_map.get(c["item_id"], {})
        enriched.append(
            {
                "item_id": c["item_id"],
                "title": c["title"],
                "url": c["url"],
                "points": c["points"],
                "score": int(info.get("score", 50)),
                "zh_summary": str(info.get("zh_summary", c["title"])).strip(),
            }
        )
    return enriched, model_used


def send_pushplus(title: str, markdown_content: str) -> tuple:
    token = os.environ.get("PUSHPLUS_TOKEN", "").strip()
    if not token:
        return False, "Missing PUSHPLUS_TOKEN in .env"
    payload = {
        "token": token,
        "title": title,
        "content": markdown_content,
        "template": "markdown",
    }
    req = urllib.request.Request(
        "https://www.pushplus.plus/send",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        return body.get("code") == 200, str(body.get("msg", ""))
    except Exception as exc:
        return False, str(exc)[:120]


def run_cycle(dry_run: bool = False, force_test_push: bool = False) -> None:
    init_db()
    alert_threshold = int(os.environ.get("ALERT_SCORE_THRESHOLD", "80"))
    compact_threshold = int(os.environ.get("COMPACTION_THRESHOLD", "12"))
    now = time.strftime("%Y-%m-%d %H:%M:%S")

    print(f"\n================ CONTINUOUS AGENT CYCLE ({now}) ================")

    # 1. Server Health Check
    health_results = check_health()
    down_services = [h for h in health_results if not h["ok"]]
    for h in health_results:
        badge = "OK" if h["ok"] else "DOWN"
        print(f"  [Health] {h['name']:<26} | HTTP {h['status']} | {h['latency_sec']}s | {badge}")
        if not h["ok"]:
            save_item(
                item_id=f"health_down_{int(time.time())}_{h['name']}",
                source="health",
                title=f"OUTAGE: {h['name']}",
                summary=f"{h['url']} failed ({h['error']})",
                score=100,
            )

    # 2. Live HN Signal Radar (with SQLite dedup + Memory Snapshot context)
    memory_snapshot = get_latest_snapshot()
    candidates = fetch_unseen_hn_candidates()
    print(f"  [Radar]  Brand-new unseen AI/Agent HN candidates found: {len(candidates)}")

    high_signals = []
    if candidates:
        scored_items, model_used = score_candidates_with_memory(candidates, memory_snapshot)
        print(f"  [LLM]    Scored {len(scored_items)} new items using {model_used}:")
        for item in scored_items:
            save_item(item["item_id"], "hn", item["title"], item["zh_summary"], item["score"])
            mark = "🔥 ALERT" if item["score"] >= alert_threshold else "   quiet"
            print(f"           [{item['score']:>3}] {mark} | {item['title'][:65]}")
            if item["score"] >= alert_threshold:
                high_signals.append(item)

    # 3. Context Compaction Check
    compact_report = compact_if_needed(threshold=compact_threshold)
    if compact_report:
        print(
            f"  [Memory] Compacted {compact_report['items_compacted']} logs: "
            f"{compact_report['raw_chars']} -> {compact_report['compacted_chars']} chars "
            f"(Saved {compact_report['savings_pct']}%, ¥{compact_report['cost_rmb']})"
        )
    else:
        print(f"  [Memory] Snapshot loaded ({len(memory_snapshot)} chars); compaction not needed yet.")

    # 4. Quiet-by-Default Decision
    should_wake = bool(down_services or high_signals or force_test_push)
    if not should_wake:
        print("  [Notify] 100% SILENT MODE — all servers healthy & no >=80 new signals. Zero interruption.")
        print("========================================================================\n")
        return

    lines = [f"**巡检时间：** `{now}`", ""]
    if down_services:
        lines.append("### 🚨 线上服务告警")
        for d in down_services:
            lines.append(f"- **{d['name']}** 异常：`{d['url']}`（`{d['error'] or d['status']}`）")
        lines.append("")
    else:
        lines.append("### ✅ 线上双公网服务全绿正常")
        for h in health_results:
            lines.append(f"- {h['name']}：`HTTP {h['status']}`（`{h['latency_sec']}s`）")
        lines.append("")

    if high_signals:
        lines.append(f"### 🔥 高价值 AI/自动化新信号（`>={alert_threshold}` 分，已去重）")
        for s in high_signals:
            lines.append(f"- **[{s['score']}分] [{s['title']}]({s['url']})**\n  {s['zh_summary']}")
    elif force_test_push:
        lines.append("### 🧪 常驻 Agent 微信通道自检")
        lines.append("- 本次为手动测试推送；日常运行无故障/无高分新信号时将保持 100% 静默不打扰。")

    title = "🚨 线上服务告警！" if down_services else (
        f"🔥 AI常驻哨兵：发现 {len(high_signals)} 条高价值新信号" if high_signals else "✅ AI常驻哨兵通道连通测试"
    )
    body_md = "\n".join(lines)

    if dry_run:
        print(f"  [Notify] DRY-RUN (not sent) — would push title: {title}")
    else:
        ok, msg = send_pushplus(title, body_md)
        print(f"  [Notify] PushPlus WeChat sent={ok} ({msg}) — {title}")

    print("========================================================================\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run one cycle of the 24/7 stateful continuous agent.")
    parser.add_argument("--dry-run", action="store_true", help="Do not send WeChat notification.")
    parser.add_argument("--force-test-push", action="store_true", help="Force a PushPlus WeChat test push.")
    args = parser.parse_args()
    run_cycle(dry_run=args.dry_run, force_test_push=args.force_test_push)
