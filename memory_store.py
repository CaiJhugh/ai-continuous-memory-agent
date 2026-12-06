#!/usr/bin/env python3
"""
Persistent Memory & Context Compaction Engine (SQLite + Open-Source Qwen3-32B)
------------------------------------------------------------------------------
Zero external dependencies (Python standard library sqlite3 + urllib only).

Core concepts demonstrated:
1. Persistent External Memory (`seen_items` table): remembers every seen ID across runs
   so a continuously running agent never forgets or sends duplicate alerts.
2. Context Compaction (`memory_snapshots` table): when raw uncompacted records exceed
   `threshold`, calls cost-effective open-source `Qwen/Qwen3-32B` (enable_thinking=False)
   to fold verbose logs into a dense long-term memory snapshot, slashing token usage.
"""

import json
import os
import sqlite3
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "memory.db"

SILICONFLOW_URL = "https://api.siliconflow.cn/v1/chat/completions"
COMPACT_MODEL = "Qwen/Qwen3-32B"
INPUT_RMB_PER_1M = 1.0
OUTPUT_RMB_PER_1M = 4.0


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv(BASE_DIR / ".env")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_items (
                item_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                score INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                compacted INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                items_compacted INTEGER NOT NULL,
                raw_chars INTEGER NOT NULL,
                compacted_chars INTEGER NOT NULL,
                savings_pct REAL NOT NULL,
                snapshot_text TEXT NOT NULL,
                model_used TEXT NOT NULL,
                cost_rmb REAL NOT NULL
            )
            """
        )


def is_seen(item_id: str) -> bool:
    with get_conn() as conn:
        row = conn.execute("SELECT 1 FROM seen_items WHERE item_id = ?", (item_id,)).fetchone()
        return row is not None


def save_item(item_id: str, source: str, title: str, summary: str, score: int) -> bool:
    """Save item if unseen. Returns True if newly inserted, False if duplicate."""
    if is_seen(item_id):
        return False
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO seen_items (item_id, source, title, summary, score, created_at, compacted)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (item_id, source, title, summary, score, now),
        )
    return True


def get_latest_snapshot() -> str:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT snapshot_text FROM memory_snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["snapshot_text"] if row else ""


def _call_qwen_compactor(previous_snapshot: str, raw_entries_text: str) -> dict:
    api_key = os.environ.get("SILICONFLOW_API_KEY", "").strip()
    if not api_key:
        raise ValueError("Missing SILICONFLOW_API_KEY in .env")

    prompt = (
        "You are a memory compaction engine for a 24/7 AI Automation Engineer's intelligence agent.\n"
        "Merge the Previous Long-Term Memory (if any) with the New Raw Logs below into ONE compact, "
        "high-density Long-Term Memory Snapshot (strictly under 120 words, bullet points).\n"
        "Keep ONLY: (1) recurring high-value trends/tools, (2) confirmed server health notes, "
        "(3) topics to keep watching or skip. Drop all verbose phrasing.\n\n"
        f"=== PREVIOUS SNAPSHOT ===\n{previous_snapshot or '(None yet)'}\n\n"
        f"=== NEW RAW LOGS ===\n{raw_entries_text}"
    )

    payload = {
        "model": COMPACT_MODEL,
        "enable_thinking": False,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": "Return concise plain-text bullet points only. No preamble."},
            {"role": "user", "content": prompt},
        ],
    }

    req = urllib.request.Request(
        SILICONFLOW_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    started = time.time()
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    latency = round(time.time() - started, 2)

    usage = data.get("usage", {})
    p_tok = usage.get("prompt_tokens", 0)
    c_tok = usage.get("completion_tokens", 0)
    cost_rmb = round((p_tok * INPUT_RMB_PER_1M + c_tok * OUTPUT_RMB_PER_1M) / 1_000_000, 6)

    return {
        "snapshot_text": data["choices"][0]["message"]["content"].strip(),
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "cost_rmb": cost_rmb,
        "latency_sec": latency,
    }


def compact_if_needed(threshold: int = 6) -> dict | None:
    """Compact raw uncompacted rows into a dense snapshot once count >= threshold."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM seen_items WHERE compacted = 0 ORDER BY created_at ASC"
        ).fetchall()

    if len(rows) < threshold:
        return None

    previous_snapshot = get_latest_snapshot()
    raw_lines = [
        f"- [{r['created_at']}] ({r['source']} | score={r['score']}) {r['title']}: {r['summary']}"
        for r in rows
    ]
    raw_text = "\n".join(raw_lines)
    raw_chars = len(previous_snapshot) + len(raw_text)

    res = _call_qwen_compactor(previous_snapshot, raw_text)
    snapshot_text = res["snapshot_text"]
    compacted_chars = len(snapshot_text)
    savings_pct = round((1 - compacted_chars / raw_chars) * 100, 1) if raw_chars > 0 else 0.0

    item_ids = [r["item_id"] for r in rows]
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO memory_snapshots
            (created_at, items_compacted, raw_chars, compacted_chars, savings_pct, snapshot_text, model_used, cost_rmb)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                len(rows),
                raw_chars,
                compacted_chars,
                savings_pct,
                snapshot_text,
                COMPACT_MODEL,
                res["cost_rmb"],
            ),
        )
        placeholders = ",".join("?" for _ in item_ids)
        conn.execute(f"UPDATE seen_items SET compacted = 1 WHERE item_id IN ({placeholders})", item_ids)

    return {
        "items_compacted": len(rows),
        "raw_chars": raw_chars,
        "compacted_chars": compacted_chars,
        "savings_pct": savings_pct,
        "latency_sec": res["latency_sec"],
        "cost_rmb": res["cost_rmb"],
        "snapshot_text": snapshot_text,
    }


if __name__ == "__main__":
    init_db()

    sample_logs = [
        (
            "demo_01",
            "hn",
            "Show HN: Production Harness for Multi-Model AI Workflows",
            "Detailed breakdown of automated regression evals, 429 fallback routing, and SSRF guardrails for client n8n and Python pipelines. Strong enterprise demand for workflow hardening.",
            92,
        ),
        (
            "demo_02",
            "hn",
            "Why 80% of LangChain Agents Break After 10 Turns Without Memory Compaction",
            "Empirical benchmark showing unbounded conversation history triples latency and degrades tool-calling accuracy; folding older events into structured summaries restored 94% reliability.",
            89,
        ),
        (
            "demo_03",
            "health",
            "Tencent Cloud 43.139.10.174 Dual-Demo Health Check",
            "Project 01 (sales-qa-web :8081) returned HTTP 200 in 0.18s; Project 02 (/outbound/api/health :8082) returned HTTP 200 in 0.14s. Zero errors, silent mode maintained.",
            10,
        ),
        (
            "demo_04",
            "hn",
            "Open-Source Qwen3-32B Beats Proprietary APIs on Input-Heavy Classification Cost",
            "Community benchmark confirmed disabling thinking tokens cuts input-heavy enrichment spend by 35-40% with comparable JSON schema compliance.",
            85,
        ),
        (
            "demo_05",
            "hn",
            "Random Consumer Gaming GPU Rumor Thread",
            "Unrelated consumer hardware speculation with no B2B automation, Upwork freelance demand, or agent engineering relevance; marked low priority.",
            15,
        ),
        (
            "demo_06",
            "hn",
            "Upwork & Freelance Agencies Paying $500-$1500 for n8n + CRM Lead Enrichment",
            "Discussion among SaaS founders willing to pay for reliable outbound enrichment pipelines with Airtable/HubSpot sync, rate limiting, and audit reports instead of brittle scripts.",
            91,
        ),
    ]

    inserted = 0
    skipped = 0
    for item in sample_logs:
        if save_item(*item):
            inserted += 1
        else:
            skipped += 1

    print(f"\n=== Step 1: SQLite Persistent Memory Check ({DB_PATH.name}) ===")
    print(f"Newly saved: {inserted} | Duplicates blocked: {skipped}")

    report = compact_if_needed(threshold=6)
    if report:
        print("\n=== Step 2: Context Compaction Triggered (Qwen/Qwen3-32B) ===")
        print(f"Items compacted : {report['items_compacted']}")
        print(f"Raw memory size : {report['raw_chars']} chars")
        print(f"Compacted size  : {report['compacted_chars']} chars  (Saved {report['savings_pct']}%)")
        print(f"Latency / Cost  : {report['latency_sec']}s / ¥{report['cost_rmb']}")
        print("\n--- Long-Term Memory Snapshot ---")
        print(report["snapshot_text"])
    else:
        print("\n=== Step 2: Compaction Skipped (below threshold or already compacted) ===")
        print("--- Current Long-Term Memory Snapshot ---")
        print(get_latest_snapshot() or "(Empty)")
