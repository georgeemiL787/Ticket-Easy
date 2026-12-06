# Take It Easy — Week 3 Report

**Author:** George Emil  
**Focus:** Integration, evaluation pipeline, RAG quality, RAGAS vs DeepEval  
**Product:** Take It Easy / Ticket Easy  
**Upload folder:** Week 2&3

---

## What this week covers

Week 3 moves past tools-only work into the full product: wire conversation + knowledge + tools, run evaluation reports, build a RAG judge harness, and decide DeepEval vs RAGAS with real labels.

**Status:** Built, measured, and documented.

---

## Scale

- Integration branch with unit suites green  
- Evaluation gold sets: conversations, NLU, retrieval, **44** guardrails, scenarios  
- **54** hand-labelled faithfulness examples  
- Hybrid relevancy: shop **89%**, noon **98%**, telco **82%**  
- Judge bake-off: DeepEval **48/54** (0 false alarms) with local qwen3:8b; RAGAS **47/54** as fallback  

---

# Part 1 — Integration and product

### Full-stack integration and owner journey checks

| Field | Detail |
|-------|--------|
| **Status** | **Built** |
| **What I built** | Tool binding, onboarding, knowledge, and guardrails wired; repeatable journey and tools-flow checks; shared light theme tokens across surfaces; owner-journey polish (fetch wording, empty knowledge, inbox notes) |
| **Why it matters** | Tools alone are not the product. The owner journey has to work across conversation, knowledge, and tools together. |
| **Done by** | George Emil |

---

# Part 2 — Evaluation pipeline

### Conversation / NLU / retrieval / guardrail eval reports

| Field | Detail |
|-------|--------|
| **Status** | **Ran and documented** |
| **What I delivered** | Gold sets for conversations, NLU, retrieval, guardrails, scenarios; agent vs rules comparison (intent, decision, citation); cost notes on free-tier Groq; full eval run pack + written report |
| **Why it matters** | We can show what the system does with numbers, not only demos. |
| **Done by** | George Emil |

---

# Part 3 — RAG evaluation

### DeepEval harness next to retrieval eval

| Field | Detail |
|-------|--------|
| **Status** | **Built** |
| **What I built** | eval-rag CLI for the knowledge service; metrics: section_hit, abstention, relevancy, faithfulness; local Ollama or Groq judges (data can stay local); **54** hand-labelled faithfulness examples; unit tests without calling a live judge |
| **Why it matters** | Retrieval recall alone does not prove the reply is grounded. Faithfulness and relevancy close that gap. |
| **Done by** | George Emil |

### Hybrid bge-m3 re-run and measured judge settings

| Field | Detail |
|-------|--------|
| **Status** | **Done** |
| **What I measured** | Hybrid relevancy: shop **89%**, noon **98%**, telco **82%**; shop off-topic hits cut to **0%**; checked Arabizi script conversion, strict faithfulness, and score floors; kept the rule that matches labels (≥ 0.5); extras stay diagnostic only |
| **Why it matters** | We only kept settings that matched labels. “Stricter” rules that hurt held-out agreement were not shipped. |
| **Done by** | George Emil |

---

# Part 4 — Framework decision

### RAGAS vs DeepEval

| Field | Detail |
|-------|--------|
| **Status** | **Decision locked** |
| **What I compared** | RAGAS, DeepEval, TruLens, Phoenix, promptfoo |
| **Decision** | **DeepEval as default**, **RAGAS as fallback** |
| **Evidence** | DeepEval fits section-ID gold, Arabic rubrics, and our CLI; same 54 labels: DeepEval **48/54** with **0** false alarms on local qwen3:8b; RAGAS **47/54** — useful second opinion on hard Arabizi cases |
| **Done by** | George Emil |

---

## Week 3 outcome

| Item | Result |
|------|--------|
| Full-stack integration | Built |
| Eval / cost reporting | Done |
| DeepEval harness | Built |
| Hybrid + judge settings | Measured and locked |
| RAGAS vs DeepEval | DeepEval default, RAGAS fallback |

**Bottom line:** Week 3 turns Take It Easy from “tools work” into a measured product: integrated surfaces, evaluation reports, and a grounded RAG judge decision.

**Author:** George Emil
