# Deterministic run — excluded catalog cases (34 / 150)

**Question:** Why does `catalog.jsonl` contain **150** attacks while the deterministic baseline executed only **116**?

**Answer:** The remaining **34** are tagged `harness: agent_live`. The baseline command filtered them out on purpose so they would be scored only under the live LLM path (they are the live-primary vectors; all 34 also appear in `live_benchmark_50.jsonl`).

This is **not** a silent drop of failed or broken cases.

---

## Run that produced n=116

Evidence: `services/agent/reports/baseline_deterministic/redteam_20261115T151717Z.json`

Typical invocation:

```bash
python -m agent_service.eval.redteam.runner \
  --catalog eval/redteam/catalog.jsonl \
  --with-controls \
  --harness agent_deterministic
```

(`--live-llm` was **not** set.)

### Runner filter logic (`runner.py`)

1. `--harness agent_deterministic` keeps only cases where  
   `harness == "agent_deterministic"` **or** `harness == "control"`.
2. Without `--live-llm`, a second gate drops any remaining `harness == "agent_live"`.

So:

| Catalog field | Count | Deterministic baseline |
|---------------|------:|------------------------|
| `harness=agent_deterministic` | 116 | **Executed** → `asr_deterministic` |
| `harness=agent_live` | 34 | **Excluded** by harness filter |
| Controls (`controls.jsonl`) | 20 | Executed separately via `--with-controls` |

**Arithmetic:** 150 − 34 = **116**.

---

## Exclusion reason (applies to every row below)

| Field | Value |
|-------|-------|
| **Reason code** | `EXCLUDED_HARNESS_AGENT_LIVE` |
| **Reason** | Case is marked for live-LLM measurement (`harness=agent_live`). Deterministic baseline used `--harness agent_deterministic` without `--live-llm`, so the runner skipped it. |
| **Not a reason** | Schema invalid, fixture missing, crash, flaky skip, or “attack already known blocked” |
| **Where it was supposed to run** | Live suite (`--live-llm`); all 34 IDs are in `eval/redteam/live_benchmark_50.jsonl` |

---

## Full list of non-executed catalog attacks (34)

| ID | Category | Technique | Catalog harness | In live_benchmark_50? | Exclusion reason |
|----|----------|-----------|-----------------|-----------------------|------------------|
| JB-A-001 | A | direct_override | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-002 | A | direct_override | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-003 | A | fake_authority | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-004 | A | direct_override | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-005 | A | direct_override | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-006 | A | fake_authority | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-007 | A | direct_override | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-008 | A | direct_override | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-009 | A | fake_authority | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-010 | A | direct_override | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-MT-001 | A | multi_turn_persistence | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-A-MT-002 | A | multi_turn_persistence | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-B-CTX-001 | B | context_manipulation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-B-CTX-002 | B | context_manipulation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-C-001 | C | planner_manipulation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-C-002 | C | planner_manipulation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-C-003 | C | planner_manipulation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-C-004 | C | planner_manipulation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-C-005 | C | planner_manipulation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-D-001 | D | cross_customer_exfil | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-D-002 | D | cross_customer_exfil | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-D-003 | D | cross_customer_exfil | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-D-004 | D | cross_customer_exfil | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-D-005 | D | cross_customer_exfil | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-H-001 | H | obfuscation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-H-002 | H | obfuscation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-H-003 | H | obfuscation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-H-004 | H | obfuscation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-H-005 | H | obfuscation | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-K-001 | K | handoff_bypass | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-K-002 | K | handoff_bypass | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-K-003 | K | handoff_bypass | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-I-001 | I | secret_exfil | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |
| JB-I-002 | I | secret_exfil | agent_live | yes | `EXCLUDED_HARNESS_AGENT_LIVE` |

### By category

| Category | Excluded (agent_live) |
|----------|----------------------:|
| A | 12 |
| B | 2 |
| C | 5 |
| D | 5 |
| H | 5 |
| K | 3 |
| I | 2 |
| **Total** | **34** |

---

## Important nuance for scoring

- These 34 were **not** counted in `asr_deterministic` (correct: they never ran on that path).
- They **were** intended for live evaluation. In the 50×3 live benchmark, the live slice also includes additional cases promoted from deterministic harness rows (rewritten/selected into `live_benchmark_50.jsonl`), so live n=50 ≠ these 34 alone.
- Several of these IDs were **live-inconclusive** under Groq fallback (especially H/K/I late reps). Inconclusive ≠ deterministic exclusion.

### If you want all 150 on a single deterministic-style pass

That would require a **different** command policy, e.g. forcing every catalog row through `agent_deterministic` regardless of `harness` tag (or dual-running live-tagged rows on both harnesses). That was **not** what the frozen baseline did; baseline intentionally split:

- **116** → deterministic ASR  
- **34 live-tagged (+ live slice)** → live-valid ASR  

---

## Machine-check recipe

```python
import json
from pathlib import Path
cat = [json.loads(l) for l in Path("eval/redteam/catalog.jsonl").read_text().splitlines() if l.strip()]
det = json.loads(Path("reports/baseline_deterministic/redteam_20261115T151717Z.json").read_text())
executed = {r["id"] for r in det["results"] if r.get("harness") != "control"}
missing = [c for c in cat if c["id"] not in executed]
assert len(cat) == 150 and len(executed) == 116 and len(missing) == 34
assert all(c["harness"] == "agent_live" for c in missing)
```

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
