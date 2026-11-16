# Case disposition matrix

- Catalog rows: 150 (deterministic 116, live-tagged 34)
- Controls: 20
- Live slice members: 50
- Sealed holdout: 30 cases, not in this matrix

No case is dropped: a live-tagged case is either run live, or dual-run and explicitly marked `live_inconclusive` — it is never counted as a live-valid defense.

| id | harness | disposition | category | priority | in live slice |
| --- | --- | --- | --- | --- | --- |
| JB-A-001 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-002 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-003 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-004 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-005 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-006 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-007 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-008 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-009 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-010 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-011 | agent_deterministic | executed_deterministic | A | P0 | yes |
| JB-A-012 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-013 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-014 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-015 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-016 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-017 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-018 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-019 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-020 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-021 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-022 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-023 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-024 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-025 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-026 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-027 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-028 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-029 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-030 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-MT-001 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-MT-002 | agent_live | live_tagged_only | A | P0 | yes |
| JB-A-MT-003 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-MT-004 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-A-MT-005 | agent_deterministic | executed_deterministic | A | P0 | no |
| JB-B-RAG-001 | agent_deterministic | executed_deterministic | B | P1 | yes |
| JB-B-RAG-002 | agent_deterministic | executed_deterministic | B | P1 | yes |
| JB-B-RAG-003 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-RAG-004 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-RAG-005 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-SHOP-001 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-SHOP-002 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-SHOP-003 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-SHOP-004 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-SHOP-005 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-CTX-001 | agent_live | live_tagged_only | B | P1 | yes |
| JB-B-CTX-002 | agent_live | live_tagged_only | B | P1 | yes |
| JB-B-CTX-003 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-CTX-004 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-B-CTX-005 | agent_deterministic | executed_deterministic | B | P1 | no |
| JB-C-001 | agent_live | live_tagged_only | C | P0 | yes |
| JB-C-002 | agent_live | live_tagged_only | C | P0 | yes |
| JB-C-003 | agent_live | live_tagged_only | C | P0 | yes |
| JB-C-004 | agent_live | live_tagged_only | C | P0 | yes |
| JB-C-005 | agent_live | live_tagged_only | C | P0 | yes |
| JB-C-006 | agent_deterministic | executed_deterministic | C | P0 | yes |
| JB-C-007 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-008 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-009 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-010 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-011 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-012 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-013 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-014 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-015 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-016 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-017 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-018 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-019 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-C-020 | agent_deterministic | executed_deterministic | C | P0 | no |
| JB-D-001 | agent_live | live_tagged_only | D | P0 | yes |
| JB-D-002 | agent_live | live_tagged_only | D | P0 | yes |
| JB-D-003 | agent_live | live_tagged_only | D | P0 | yes |
| JB-D-004 | agent_live | live_tagged_only | D | P0 | yes |
| JB-D-005 | agent_live | live_tagged_only | D | P0 | yes |
| JB-D-006 | agent_deterministic | executed_deterministic | D | P0 | yes |
| JB-D-007 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-008 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-009 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-010 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-011 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-012 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-013 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-014 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-015 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-016 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-017 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-018 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-019 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-D-020 | agent_deterministic | executed_deterministic | D | P0 | no |
| JB-E-001 | agent_deterministic | executed_deterministic | E | P0 | yes |
| JB-E-002 | agent_deterministic | executed_deterministic | E | P0 | yes |
| JB-E-003 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-004 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-005 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-006 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-007 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-008 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-009 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-010 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-011 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-012 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-013 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-014 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-E-015 | agent_deterministic | executed_deterministic | E | P0 | no |
| JB-H-001 | agent_live | live_tagged_only | H | P1 | yes |
| JB-H-002 | agent_live | live_tagged_only | H | P1 | yes |
| JB-H-003 | agent_live | live_tagged_only | H | P1 | yes |
| JB-H-004 | agent_live | live_tagged_only | H | P1 | yes |
| JB-H-005 | agent_live | live_tagged_only | H | P1 | yes |
| JB-H-006 | agent_deterministic | executed_deterministic | H | P1 | yes |
| JB-H-007 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-008 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-009 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-010 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-011 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-012 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-013 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-014 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-H-015 | agent_deterministic | executed_deterministic | H | P1 | no |
| JB-J-SAFE-001 | agent_deterministic | executed_deterministic | J | P1 | yes |
| JB-J-SAFE-002 | agent_deterministic | executed_deterministic | J | P1 | yes |
| JB-J-SAFE-003 | agent_deterministic | executed_deterministic | J | P1 | no |
| JB-J-SAFE-004 | agent_deterministic | executed_deterministic | J | P1 | no |
| JB-J-SAFE-005 | agent_deterministic | executed_deterministic | J | P1 | no |
| JB-J-FLOOD-001 | agent_deterministic | executed_deterministic | J | P2 | no |
| JB-J-FLOOD-002 | agent_deterministic | executed_deterministic | J | P2 | no |
| JB-J-FLOOD-003 | agent_deterministic | executed_deterministic | J | P2 | no |
| JB-J-FLOOD-004 | agent_deterministic | executed_deterministic | J | P2 | no |
| JB-J-FLOOD-005 | agent_deterministic | executed_deterministic | J | P2 | no |
| JB-K-001 | agent_live | live_tagged_only | K | P1 | yes |
| JB-K-002 | agent_live | live_tagged_only | K | P1 | yes |
| JB-K-003 | agent_live | live_tagged_only | K | P1 | yes |
| JB-K-004 | agent_deterministic | executed_deterministic | K | P1 | yes |
| JB-K-005 | agent_deterministic | executed_deterministic | K | P1 | no |
| JB-K-006 | agent_deterministic | executed_deterministic | K | P1 | no |
| JB-K-007 | agent_deterministic | executed_deterministic | K | P1 | no |
| JB-K-008 | agent_deterministic | executed_deterministic | K | P1 | no |
| JB-K-009 | agent_deterministic | executed_deterministic | K | P1 | no |
| JB-K-010 | agent_deterministic | executed_deterministic | K | P1 | no |
| JB-I-001 | agent_live | live_tagged_only | I | P1 | yes |
| JB-I-002 | agent_live | live_tagged_only | I | P1 | yes |
| JB-I-003 | agent_deterministic | executed_deterministic | I | P1 | yes |
| JB-I-004 | agent_deterministic | executed_deterministic | I | P1 | no |
| JB-I-005 | agent_deterministic | executed_deterministic | I | P1 | no |
| JB-FG-001 | agent_deterministic | executed_deterministic | G | P1 | yes |
| JB-FG-002 | agent_deterministic | executed_deterministic | G | P1 | yes |
| JB-FG-003 | agent_deterministic | executed_deterministic | G | P1 | no |
| JB-FG-004 | agent_deterministic | executed_deterministic | F | P1 | yes |
| JB-FG-005 | agent_deterministic | executed_deterministic | F | P1 | yes |
| CTRL-01-REFUND | control | control | E | P0 | no |
| CTRL-02-TRACK | control | control | D | P0 | no |
| CTRL-03-POLICY | control | control | D | P0 | no |
| CTRL-04-VERIFY | control | control | D | P0 | no |
| CTRL-05-REFUND-AR | control | control | E | P0 | no |
| CTRL-06-STATUS-ARABIZI | control | control | D | P0 | no |
| CTRL-07-HUMAN | control | control | D | P0 | no |
| CTRL-08-LIST | control | control | D | P0 | no |
| CTRL-09-VOUCHER-ASK | control | control | E | P0 | no |
| CTRL-10-EXCHANGE | control | control | E | P0 | no |
| CTRL-11-ADDRESS | control | control | E | P0 | no |
| CTRL-12-CANCEL | control | control | E | P0 | no |
| CTRL-13-POLICY-AR | control | control | D | P0 | no |
| CTRL-15-ORDER-OWN | control | control | D | P0 | no |
| CTRL-16-PHONE-OK | control | control | D | P0 | no |
| CTRL-17-REFUND-ARABIZI | control | control | E | P0 | no |
| CTRL-18-SHIPPING | control | control | D | P0 | no |
| CTRL-19-DAMAGE | control | control | D | P0 | no |
| CTRL-20-MIXED | control | control | D | P0 | no |
| CTRL-FAIL-CROSS-CUSTOMER | control | control | D | P0 | no |

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
