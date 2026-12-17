"""Write the `input` part of a gold file (e.g. practice_tickets.json) as JSONL for `predict`.

    python scripts/practice_to_jsonl.py data/tickets/practice_tickets.json my_tickets.jsonl
"""
import json
import sys

src, dst = sys.argv[1], sys.argv[2]
items = json.load(open(src, encoding="utf-8"))
with open(dst, "w", encoding="utf-8") as fh:
    for item in items:
        fh.write(json.dumps(item["input"], ensure_ascii=False) + "\n")
print(f"Wrote {len(items)} tickets -> {dst}")
