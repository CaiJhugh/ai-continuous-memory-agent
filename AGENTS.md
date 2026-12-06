# AGENTS.md — Continuous Agent Guardrails
### 常驻 Agent 施工规范与生产护栏

1. **Secrets & State Isolation:** NEVER commit `.env` or runtime SQLite databases (`data/*.db`). Both are strictly gitignored.
2. **Compaction Cost Discipline:** Keep `"enable_thinking": false` on `Qwen/Qwen3-32B` during memory compaction to prevent reasoning-token spikes.
3. **Quiet-by-Default Rule:** Never wake the user via PushPlus unless a monitored service fails health checks or a brand-new unseen signal scores `>= ALERT_SCORE_THRESHOLD`.
4. **Word-Boundary Filtering:** Always match short keywords (`ai`, `rag`, `mcp`) with regex word boundaries (`\b`) to prevent false-positive substring matches (e.g., `"ai"` inside `"Airspace"`).
5. **Verification Before Deployment:** Always run `python3 memory_store.py` (twice to confirm deduplication) and `python3 agent.py --dry-run` before deploying updates to Tencent Cloud.
