# 24/7 Continuous AI Intelligence & Server Health Agent
### 带 SQLite 持久记忆与上下文自动压缩的 7×24 云端常驻数字员工

> **Author:** Hugh Cai (`CaiJhugh`) · Zero-Dependency Python (`sqlite3` + `urllib` stdlib only)  
> **Live Cloud Stack:** Tencent Cloud Ubuntu 24.04 (`cron` scheduled) · DeepSeek Primary + SiliconFlow `Qwen/Qwen3-32B` Compactor/Fallback · PushPlus WeChat Ops Alerting

---

## 1. Why This Exists｜为什么造它

Stateless scheduled scripts suffer from 3 classic production flaws:
1. **Amnesia & Duplicate Spam:** Every cron run forgets what it already saw and pushes repeated alerts.
2. **Unbounded Context Bloat:** Feeding raw historical logs back into LLMs spirals token costs and degrades judgment.
3. **Notification Fatigue:** Pinging humans every hour with "everything is fine" trains people to mute real outage alerts.

**This continuous agent solves all three with zero third-party frameworks:**
* **Persistent SQLite Memory (`memory_store.py`):** Tracks every evaluated signal in `seen_items` (`PRIMARY KEY`) so repeat runs block `100%` of duplicates at `$0` LLM cost.
* **Automatic Context Compaction (`Qwen/Qwen3-32B`, `enable_thinking=false`):** Once uncompacted logs hit the threshold (`12` locally / `20` in production), folds verbose records + prior snapshot into a dense long-term memory snapshot (`memory_snapshots`) — **empirically verified at `67.5%–67.6%` context reduction** (`2,320 → 755 chars`, `¥0.001875` per compaction) with zero preference drift.
* **Memory-Guided Scoring + Multi-Model Fallback (`agent.py`):** Injects the compacted long-term memory snapshot into each cycle's scoring prompt (`deepseek-chat` primary → `Qwen/Qwen3-32B` failover) while continuously checking live production endpoints (`Project 01` & `Project 02`).
* **Quiet-by-Default Ops Alerting:** Stays **100% silent** when all services return `HTTP 200` and no unseen signal scores `>= 80`; wakes the human via PushPlus WeChat **only** on real outages or high-signal discoveries.

---

## 2. Empirical Verification Log｜实测验收数据（2026-12-05）

| Test Stage | Observed Result | Cost |
| :--- | :--- | :---: |
| **Memory Dedup (`memory_store.py` Run 1 → Run 2)** | `6` saved → `6/6` duplicates blocked (`0` inserted) | `¥0` on repeat |
| **Live Context Compaction (Demo 6 logs)** | `1,615 → 524 chars` (**`-67.6%`**), `5.74s` | `¥0.00127` |
| **Live Context Compaction (Real HN 12 logs)** | `2,320 → 755 chars` (**`-67.5%`**) | `¥0.001875` |
| **Dual Public Service Health Check** | Project 01 (`HTTP 200`, `0.59s–1.32s`) · Project 02 (`HTTP 200`, `0.55s–0.61s`) | `¥0` |
| **Quiet-by-Default & PushPlus Wake-Up** | Unseen = `0` → `100% SILENT MODE`; `--force-test-push` → `PushPlus sent=True` | `¥0` |
| **Overnight Unattended Cloud Cron (`12.05 15:06 → 12.06 11:00`)** | Hourly `:00:01` execution on Tencent Cloud; autonomous overnight compaction (`0 → 301 chars`); dual services `0.01s–0.04s` HTTP 200; word-boundary regex `\b` fixed `"ai"` matching `"Airspace"` false positive | `< ¥0.01/day` |

---

## 3. Quickstart & 24/7 Cloud Cron｜快速启动与云端常驻部署

```bash
cp .env.example .env
# Fill DEEPSEEK_API_KEY, SILICONFLOW_API_KEY, PUSHPLUS_TOKEN

# Run one live cycle
python3 agent.py

# Test WeChat alert channel
python3 agent.py --force-test-push
```

**Cloud `crontab -e` (runs every hour on the hour, 24/7):**
```cron
0 * * * * cd /home/ubuntu/continuous-agent && /usr/bin/python3 agent.py >> /home/ubuntu/continuous-agent/agent.log 2>&1
```
