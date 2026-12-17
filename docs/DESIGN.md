# Design notes (code documentation)

These notes describe how the code works, to help readers find their way around the repository.
They are not the submission report (`submission/report.md`).

## Flow

```mermaid
flowchart TD
  A[Ticket JSON] --> B[Clean: drop injection sentences, mask emails/phones]
  B --> C[Hybrid retrieval: BM25 + error-code match + negation re-rank]
  C --> D{R1: out-of-scope rules or closest past ticket was a hand-off?}
  D -- yes --> M[visibility = manual, routed to a person]
  D -- no --> E[R6 module: error-code prefix + lexicon + sources + portal choice]
  E --> F[R2 clarity: admissions of missing info, vagueness]
  F --> G[R4 developer needed: same-code tickets, neighbours, defect wording]
  G --> H[R3 answer from cited sources; developer-only text split off by code]
  H --> I[R7 confidence from evidence; R8 telemetry]
  I --> J[(prediction JSONL)]
  J --> V[view: allow-list renderer per role R5]
```

| File | Responsibility |
|---|---|
| `solution/kb.py` | Turns past tickets and module notes into sources. Splits each solution into public text and developer-only text. Derives labels from how each past ticket was resolved. |
| `solution/index.py` | BM25 index saved to `index/kb_index.json`. Repeatable output. Its fingerprint covers the data and the indexing code, so a stale index is rebuilt. |
| `solution/retrieve.py` | Relevance scoring: coverage × BM25 rank × evidence factor, plus an error-code bonus and a negation penalty. |
| `solution/rules.py` | R1, R2, R4 and R6 decisions, each returning the evidence it used. |
| `solution/compose.py` | Source selection, citations, public solution, developer fix and confidence. |
| `solution/safety.py` | Detects injection and developer detail, and masks personal data. |
| `solution/access.py` | The `view` renderer, built from an allow-list. |
| `solution/llm.py` | Optional Claude step that only rewrites public wording. |
| `solution/metrics.py` | The 5 metrics from `validation/VALIDATION.md`, plus diagnostics. |

## Main decisions and why

- **Deterministic by default.** Every decision is plain code and can be explained, the cost is $0 per ticket and the latency is milliseconds. The data is small (60 tickets, 5 notes), so rules and keyword retrieval are enough. An LLM is optional and never makes routing or access decisions.
- **Error codes are first-class.** An exact code match is the strongest evidence for both retrieval and module classification. The code prefix gives the module because the portal module and even the past-ticket labels can be wrong; for example, T-10015 is labelled `sales` but is an inventory valuation issue.
- **Negation-aware re-ranking.** If a ticket says "not a draft" or "no holds or transfers", sources whose cause or fix contains that word are down-weighted. A source with the same error code but a contradicting fix loses its code bonus.
- **Evidence factor.** A two-word ticket can "fully match" almost anything, so relevance is scaled by `sqrt(min(1, terms/8))`.
- **Unclear tickets get a limited search.** A clear ticket needs relevance ≥ `ANSWER_MIN` (0.36) for an answer. An unclear ticket may use a weaker match (≥ `RELEVANT_MIN`, 0.30), but it is phrased as "if the details confirm it", the client is asked for the missing details first, and confidence is capped at 0.4.
- **No answer means saying so.** Below the thresholds, the solution says no documented answer exists, the system cites nothing, and confidence is 0.2 or lower.
- **Privacy in code, two layers.**
  1. At build time, sentences with developer markers go to `technical_solution`. Markers include `UPPER_SNAKE` names, `*-worker` style names, hotfix IDs, database/server/restart words, and text after "Assigned developer only:" unless it is addressed to a non-developer.
  2. At view time, the renderer copies only allowed fields. It adds `technical_solution` only when `--role developer` and `--user` equals `--assigned-to`, and it scrubs any shared text that still contains developer markers.
  The ticket text is never read by `view`.
- **Confidence comes from evidence.** It starts from the best source's relevance. It is multiplied by 0.75 for an unclear ticket, by 0.75 for an error code unknown to the knowledge base, and by 0.9 when sources disagree on the module. An LLM's self-reported confidence is never used.

## How thresholds were chosen

`python -m solution devtest` runs a leave-one-out check on the 60 past tickets. Each ticket is removed from the knowledge base and then analysed. Its labels come from how it was really resolved:
- developer needed: `resolved_by_role == developer`
- unclear: the solution starts with "after asking"
- out of scope: the solution hands off to the project team, account manager or client IT

The retrieval thresholds are percentiles of the leave-one-out top relevance: `ANSWER_MIN` ≈ 85th percentile and `RELEVANT_MIN` ≈ 70th. The vagueness threshold (6 informative words) separates the "after asking" tickets in that data. The practice tickets were used to measure the system, not to set these values.

## Known weak spots

- Keyword retrieval misses paraphrases. Examples: T-20007 ("use-by day" vs the note's "past its use-by date") and T-20005 (supplier "product numbers" vs "part code").
- The out-of-scope and defect-wording rules are hand-written lists. New phrasings will slip through.
- Module notes are split into short chunks. A long ticket that mentions two problems can leave the second chunk below the citation threshold.
