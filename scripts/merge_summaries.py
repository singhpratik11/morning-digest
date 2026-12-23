#!/usr/bin/env python3
"""Merge the summary run's output into data/summaries.json.

The run writes data/new_summaries.json: {"items": {"<url>": {"summary": "...", "score": 1-5}}}, one entry for
every story in data/todo.json. This checks it, adds it to what is already there, and forgets stories older
than three days. Exits with an error, changing nothing, if a story is missing or a score is not 1 to 5.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
FMT = "%Y-%m-%dT%H:%M:%SZ"


def load(name, default=None):
    try:
        return json.load(open(os.path.join(D, name), encoding="utf-8"))
    except FileNotFoundError:
        if default is None:
            raise
        return default


def main():
    todo, new = load("todo.json"), load("new_summaries.json")["items"]
    urls = [x["url"] for x in todo["items"]]
    bad = [u for u in urls if u not in new or not str(new[u].get("summary", "")).strip()
           or new[u].get("score") not in (1, 2, 3, 4, 5)]
    if bad:
        sys.exit("Missing summary, or score not 1-5, for:\n" + "\n".join(bad))
    old, now = load("summaries.json", {}), datetime.now(timezone.utc)
    items, scores, at = old.get("items") or {}, old.get("scores") or {}, old.get("at") or {}
    for u in urls:
        items[u], scores[u], at[u] = new[u]["summary"].strip(), new[u]["score"], now.strftime(FMT)
    cut = (now - timedelta(days=3)).strftime(FMT)
    for u in list(items):
        at.setdefault(u, old.get("generatedAt") or now.strftime(FMT))
        if at[u] < cut:
            for d in (items, scores, at):
                d.pop(u, None)
    with open(os.path.join(D, "summaries.json"), "w", encoding="utf-8") as f:
        json.dump({"date": todo["date"], "generatedAt": now.strftime(FMT), "items": items, "scores": scores, "at": at},
                  f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.remove(os.path.join(D, "new_summaries.json"))
    print("added", len(urls), "| kept", len(items), "| scored 4-5:", sum(1 for u in urls if scores[u] >= 4))


if __name__ == "__main__":
    main()
