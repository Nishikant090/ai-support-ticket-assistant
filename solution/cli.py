"""Command-line interface. See docs/BUILD.md for the required commands."""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from . import config
from .access import ROLES, render_view
from .index import build_index, load_index, save_index
from .metrics import compute, diagnostics
from .pipeline import analyze_ticket, fallback_prediction


def cmd_index(args) -> int:
    index = build_index(args.tickets)
    path = save_index(index)
    n_t = sum(s["kind"] == "ticket" for s in index.sources)
    n_n = sum(s["kind"] == "module_note" for s in index.sources)
    print(f"Indexed {n_t} past tickets and {n_n} module-note chunks -> {path.relative_to(config.ROOT)} "
          f"(fingerprint {index.fingerprint})")
    return 0


def _read_jsonl(path: str):
    with open(path, encoding="utf-8-sig") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                yield json.loads(line), None
            except json.JSONDecodeError as exc:
                m = re.search(r'"ticket_id"\s*:\s*"([^"]*)"', line)
                yield {"ticket_id": m.group(1) if m else f"LINE-{n}"}, f"invalid JSON on line {n}: {exc.msg}"


def cmd_predict(args) -> int:
    index = load_index()
    count = 0
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as out:
        for ticket, error in _read_jsonl(args.input):
            if error:
                pred = fallback_prediction(ticket["ticket_id"], error)
            else:
                pred = analyze_ticket(ticket, index)
            out.write(json.dumps(pred, ensure_ascii=False) + "\n")
            out.flush()
            count += 1
    print(f"Wrote {count} predictions -> {args.output}")
    return 0


def cmd_evaluate(args) -> int:
    items = json.loads(Path(args.gold).read_text(encoding="utf-8"))
    index = load_index()
    inputs = [it["input"] for it in items]
    golds = [it["gold"] for it in items]
    t0 = time.perf_counter()
    preds = [analyze_ticket(t, index) for t in inputs]
    wall = time.perf_counter() - t0

    name = args.name if args.name is not None else config.CANDIDATE_NAME
    if not name:
        print("warning: candidate name is empty; pass --name or set CANDIDATE_NAME in .env", file=sys.stderr)
    metrics = {
        "schema_version": "1.0",
        "candidate_name": name,
        "dataset": Path(args.gold).name,
        "n_tickets": len(items),
        "metrics": compute(preds, golds),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

    details_dir = Path(args.details_dir)
    details_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(args.gold).stem
    with open(details_dir / f"{stem}_predictions.jsonl", "w", encoding="utf-8") as fh:
        for p in preds:
            fh.write(json.dumps(p, ensure_ascii=False) + "\n")
    diag = diagnostics(preds, golds, inputs)
    diag["wall_time_s"] = round(wall, 3)
    diag["metrics"] = metrics["metrics"]
    (details_dir / f"{stem}_details.json").write_text(json.dumps(diag, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(metrics, indent=2))
    print(f"module_accuracy={diag['module_accuracy']}  p95_latency_ms={diag['latency_ms']['p95']}  "
          f"details -> {details_dir.as_posix()}/{stem}_details.json")
    return 0


def cmd_view(args) -> int:
    for pred, error in _read_jsonl(args.predictions):
        if not error and pred.get("ticket_id") == args.ticket_id:
            print(json.dumps(render_view(pred, args.role, args.user, args.assigned_to), indent=2, ensure_ascii=False))
            return 0
    print(json.dumps({"error": f"ticket {args.ticket_id} not found in {args.predictions}"}))
    return 1


def cmd_devtest(args) -> int:
    """Leave-one-out check on the past tickets (labels derived from how each was resolved).

    For each past ticket: remove it from the knowledge base, run the assistant on its
    original text, and compare with what actually happened. Used to tune thresholds
    without looking at the practice tickets.
    """
    from .kb import raw_tickets, ticket_source
    from .metrics import f1

    tickets = raw_tickets(args.tickets)
    preds, golds, rows = [], [], []
    for t in tickets:
        index = build_index(args.tickets, exclude_ids={t["ticket_id"]})
        inp = {k: t.get(k) for k in ("ticket_id", "created_at", "client_id", "priority", "module",
                                     "subject", "description", "attachments_text")}
        p = analyze_ticket(inp, index)
        src = ticket_source(t)
        g = {"solvable": not src["out_of_scope"], "clear": not src["after_asking"],
             "technical": src["role"] == "developer", "module": src["module"]}
        preds.append(p)
        golds.append(g)
        wrong = [k for k, ok in (("solvable", p["solvable_by_ai"]["value"] == g["solvable"]),
                                 ("clear", p["clarity"]["is_clear"] == g["clear"]),
                                 ("technical", p["requires_technical_team"] == g["technical"]),
                                 ("module", p["classification"]["module"] == g["module"])) if not ok]
        if wrong:
            rows.append(f"{t['ticket_id']}: wrong {wrong}  pred_module={p['classification']['module']} gold_module={g['module']}")
    n = len(tickets)
    report = {
        "n": n,
        "solvability_accuracy": round(sum(p["solvable_by_ai"]["value"] == g["solvable"] for p, g in zip(preds, golds)) / n, 4),
        "clarity_f1": round(f1([not p["clarity"]["is_clear"] for p in preds], [not g["clear"] for g in golds]), 4),
        "technical_routing_f1": round(f1([p["requires_technical_team"] for p in preds], [g["technical"] for g in golds]), 4),
        "module_accuracy_vs_inferred": round(sum(p["classification"]["module"] == g["module"] for p, g in zip(preds, golds)) / n, 4),
    }
    print(json.dumps(report, indent=2))
    if args.verbose:
        print("\n".join(rows))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m solution", description="AI support ticket assistant")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("index", help="build the knowledge-base search index")
    p.add_argument("--tickets", default=str(config.DEFAULT_TICKETS))
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("predict", help="analyse tickets from a JSONL file")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.set_defaults(func=cmd_predict)

    p = sub.add_parser("evaluate", help="run on a gold file and write metrics.json")
    p.add_argument("--gold", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--name", default=None, help="candidate name (default: CANDIDATE_NAME from .env)")
    p.add_argument("--details-dir", default="eval_output")
    p.set_defaults(func=cmd_evaluate)

    p = sub.add_parser("view", help="show one ticket as a given viewer sees it")
    p.add_argument("--predictions", required=True)
    p.add_argument("--ticket-id", required=True)
    p.add_argument("--role", required=True, choices=ROLES)
    p.add_argument("--user", default=None)
    p.add_argument("--assigned-to", default=None)
    p.set_defaults(func=cmd_view)

    p = sub.add_parser("devtest", help="leave-one-out check on the past tickets (for tuning)")
    p.add_argument("--tickets", default=str(config.DEFAULT_TICKETS))
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_devtest)

    args = ap.parse_args(argv)
    return args.func(args)
