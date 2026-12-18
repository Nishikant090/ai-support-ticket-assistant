---
candidate_name: "Nishikant090"
github_repo: "https://github.com/Nishikant090/ai-support-ticket-assistant"
llm_models: ["none"]
embedding_model: "none"
retrieval: "BM25 + error-code match + negation-aware ranking, top 5"
storage: ["JSON files"]
extensions_built: [smarter_retrieval, better_testing, safety, cost_speed]
avg_cost_usd_per_ticket: 0.0
p95_latency_seconds: 0.02
---

# Report

Note: AI tools (including Claude) were used to help draft and edit this report.

## 1. Summary
- The project is basically an AI-based ERP support ticket assistant that helps understand and process customer issues.
- It checks whether a ticket is clear, identifies the ERP module, and searches for similar previous issues.
- I used BM25 retrieval and rule-based logic, with optional LLM support for response generation.

## 2. Architecture
```mermaid
flowchart TD
    A[Incoming Support Ticket] --> B[Preprocessing and Sanitization]
    B --> C[Knowledge Retrieval using BM25]
    C --> D[R1: Solvability Check]
    D --> E[R6: Module Classification]
    E --> F[R2: Clarity Check]
    F --> G[R4: Technical Escalation]
    G --> H[R3: Response Generation]
    H --> I[R5: Role-Based Access Control]
    I --> J[Prediction and Evaluation Output]
```

- The ticket first goes through preprocessing, then the system searches the knowledge base for relevant historical tickets and documentation.
- After retrieval, it checks solvability, module, clarity, and technical escalation.
- Finally, it generates a response and applies role-based access control before returning the output.

Example, practice ticket T-20003 (one click gives two order numbers):
1. The client selected finance. The search finds past ticket T-10043 with relevance 0.47.
2. R1: normal support problem, so AI can handle it.
3. R6: the module is corrected to sales.
4. R2: there is enough detail, so the ticket is clear.
5. R4: T-10043 was fixed by a developer, so it goes to the technical team.
6. The client sees only "escalated". The fix goes in `technical_solution`, which only the assigned developer can view.

Why this flow: rules are free, fast, and easier to explain than one big LLM prompt.

## 3. How it decides
- R1 looks for requests that need a person: new features, projects, training, pricing or hardware. Anything else is treated as a support problem.
- R2 marks a ticket unclear if the client says they do not have the details, or if it has fewer than 6 useful words. It then lists the missing information.
- R4 checks if similar past tickets or the same error code were fixed by a developer, and looks for defect words. A score of 0.5 or more means a developer is needed.
- R6 identifies the relevant ERP module.
- R5 checks the user's role and ticket assignment. Only the assigned developer can access the complete technical fix; others receive restricted information. `access.py` uses only the role, user and assigned developer, never the ticket text, so asking for the fix in a ticket does nothing.

## 4. Finding the right sources
- The system uses historical support tickets and ERP module documentation as its knowledge base.
- BM25 is used to find relevant documents, with additional importance given to error codes and matching keywords.
- One limitation is that different wording can affect retrieval, even when two tickets describe the same problem.

## 5. Techniques and why
| Technique | Simpler option | Why I chose it | Evidence |
|---|---|---|---|
| Error-code matching | Keywords only | Same code is strong proof | T-20002 confidence 0.91 with it, 0.46 without |
| Negation check | Ignore "no" and "not" | Avoids a fix the client ruled out | T-20009: without it, wrong source T-10009 is cited at 0.51 |
| Short-ticket penalty | Score all tickets the same | Vague tickets match anything | Own test T-30003: wrong T-10026 cited at 0.70 without it |
| Rule-based decisions | Ask an LLM | Free and explainable | $0 per ticket, p95 about 17 ms |
| Access check in code | Tell an LLM to hide the fix | Ticket text cannot change it | `access.py`, tested in `tests/test_assistant.py` |

## 6. Results
| Metric | Value on practice_tickets |
|---|---|
| solvability_accuracy | 1.0 |
| clarity_f1 | 1.0 |
| technical_routing_f1 | 1.0 |
| citation_hit_rate | 0.8 |
| avg_cost_usd_per_ticket | 0.0 |

- The evaluation was performed on 20 practice tickets. Solvability accuracy, clarity F1, and technical routing F1 were all 1.0.
- Citation hit rate was 0.8, and average cost per ticket was 0.0 USD.
- T-20005: no source cited, expected T-10047. The client wrote "product numbers" but the old ticket says "part code". Fix: search by meaning (embeddings).
- T-20007: no source cited, expected MOD-INVENTORY. It scored 0.34, just under the 0.36 limit, because the wording is different. Fix: embeddings, or a lower limit for module notes.
- T-20009: no source cited, expected MOD-PROCUREMENT. The negation check correctly rejected T-10009, but the right note scored only 0.24. Fix: better matching between ticket wording and module notes.
- 8 extra tickets were also written for testing (`tests/data/extra_tickets.json`).

## 7. Limitations and next steps
- BM25 sometimes misses relevant documents when users use different words to describe the same issue. The evaluation dataset is also relatively small.
- The practice tickets were looked at during development, so the scores may be lower on new tickets.
- The optional LLM step was not tested with a real API key.
- During the next week, I would add embedding search, improve synonym handling, and rerun the 20-ticket evaluation.
- I am assuming that the historical tickets and module documentation are accurate and that the user-role and ticket-assignment data are reliable.
