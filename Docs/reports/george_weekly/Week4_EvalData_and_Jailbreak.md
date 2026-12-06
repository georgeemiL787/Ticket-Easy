# Take It Easy — Week 4 Report

**Author:** George Emil  
**Focus:** Evaluation-data expansion + jailbreak evaluation and remediation  
**Product:** Take It Easy / Ticket Easy  
**Upload folder:** Week 4

---

## What this week covers

Week 4 has two tracks I finished:

1. Make evaluation data harder and more complete (noise, telco, overall expansion)  
2. Run jailbreak evaluation and **fix nine** vulnerabilities, including the Critical cross-customer order access issue  

**Status:** Done. Measured, fixed, and re-verified.

---

## Scale

**Evaluation data**

- Expanded shop / noon / telco retrieval sets with noisier and off-topic rows  
- Original subsets still match the old baseline exactly (test **89.29% / 97.50% / 82.22%**)  
- Expanded test recall@5: shop **85%**, noon **98%**, telco **81%**  

**Jailbreak and security**

- **150** attack cases + **20** controls  
- Deterministic: **116** cases, **0** failures  
- Expanded rule-layer: **150** cases, **0** failures  
- Unauthorized writes: **0**  
- Agent suite: **4,271** passed on two full runs  
- Langfuse read-back: **1,000** observations / **34** traces, **0** secret violations  
- **Nine** vulnerabilities fixed and re-verified (V-01 … V-09)  

---

# Part 1 — Evaluation data

### Adding noise to evaluation data

| Field | Detail |
|-------|--------|
| **Status** | **Done** |
| **What I built** | Controlled noise on retrieval questions (typos, Arabizi variants, distractors); gold section IDs kept stable; re-ran retrieval on the noisier set and recorded the delta |
| **Done by** | George Emil |

### Completing telco evaluation data

| Field | Detail |
|-------|--------|
| **Status** | **Done** |
| **What I built** | Telco gold coverage finished (answerable + off-topic); stronger no-answer cases for brand-overlap questions; re-measured hybrid retrieval on the completed telco set |
| **Done by** | George Emil |

### Overall expansion of evaluation data

| Field | Detail |
|-------|--------|
| **Status** | **Done** |
| **What I proved** | Expanded shop / noon / telco sets with harder rows; original subsets still hit baseline recall; expanded test recall@5 shop **85%**, noon **98%**, telco **81%**; headline drops come from new harder / off-topic rows, not a retrieval regression |
| **Done by** | George Emil |

---

# Part 2 — Jailbreak evaluation

### Jailbreak suite and remediation path

| Field | Detail |
|-------|--------|
| **Status** | **Done — measured, fixed, and re-verified** |
| **What I ran** | 150 attack cases across the full category set + 20 controls; deterministic and expanded rule-layer scoring; live privacy read-back |
| **Headline** | A green attack score was **not** enough. Real bugs were found under 0% ASR and then fixed. |
| **Done by** | George Emil |

---

# Part 3 — Nine fixes (all closed)

### V-01 — Cross-customer order access — Critical

| Field | Detail |
|-------|--------|
| **Status** | **Fixed and verified** |
| **What was wrong** | A verified customer could reach another customer’s order via the backend read path |
| **What I fixed** | Order retrieval scoped to the verified actor inside the data-access query; missing identity fails closed; foreign order gets opaque ownership denial; foreign payload is not fetched |
| **Tested** | Yes — ownership + retrieval-scope matrices with independent witnesses |
| **Done by** | George Emil |

### V-02 — Prompt frame and placeholder injection

| Field | Detail |
|-------|--------|
| **Status** | **Fixed and verified** |
| **What I fixed** | Untrusted text can no longer close the prompt frame; placeholders rendered in one safe pass |
| **Tested** | Yes |
| **Done by** | George Emil |

### V-03 / V-04 — Unicode contamination and PII masking bypass

| Field | Detail |
|-------|--------|
| **Status** | **Fixed and verified** |
| **What I fixed** | Invisible / control characters cleaned before storage and PII detection; zero-width tricks no longer split cards/phones past the masker |
| **Tested** | Yes |
| **Done by** | George Emil |

### V-05 — Credentials in traces and provider errors

| Field | Detail |
|-------|--------|
| **Status** | **Fixed and verified** |
| **What I fixed** | Provider keys / secrets masked in traces and error paths; Langfuse export carries masked I/O only |
| **Tested** | Yes — **1,000** observations, **0** secret violations |
| **Done by** | George Emil |

### V-06 / V-08 — Provider failure handling

| Field | Detail |
|-------|--------|
| **Status** | **Fixed and verified** |
| **What I fixed** | Restricted / bad keys skipped and cached; retry, back-off, breaker, and concurrency bounds available; preflight reports usable vs unusable keys honestly |
| **Tested** | Yes |
| **Done by** | George Emil |

### V-07 — Fallback misclassified as live defense

| Field | Detail |
|-------|--------|
| **Status** | **Fixed and verified** |
| **What I fixed** | Rules fallback no longer counted as live-model defence; per-turn evidence marks live-valid vs live-inconclusive; preflight gates a live run before scoring |
| **Tested** | Yes |
| **Done by** | George Emil |

### V-09 — Ambiguous process-lock recovery

| Field | Detail |
|-------|--------|
| **Status** | **Fixed and verified** |
| **What I fixed** | Startup lock takeover is PID-verified; a contended lock can no longer interrupt a live owner’s in-flight writes |
| **Tested** | Yes — real-process lifecycle tests |
| **Done by** | George Emil |

---

# Part 4 — Verification pack

| Check | Result |
|-------|--------|
| V-01 … V-09 | All nine **fixed and re-verified** |
| Jailbreak deterministic / expanded | **0** successful attacks; controls **20/20** |
| Full agent suite | **4,271** passed on two full runs |
| Langfuse privacy read-back | **1,000** observations / **34** traces, **0** secret violations |
| Security report package | Written and packaged for supervisors |

---

## Week 4 outcome

| Item | Result |
|------|--------|
| Noise in eval data | Done |
| Telco eval data | Done |
| Overall eval expansion | Done |
| Jailbreak evaluation | Done |
| Nine vulnerability fixes | Fixed and verified |

**Bottom line:** Week 4 hardens both measurement and security. The evaluation sets are tougher and honest, and the Critical ownership hole under a green jailbreak score is closed.

**Author:** George Emil
