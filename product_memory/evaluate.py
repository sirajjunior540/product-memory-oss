"""Retrieval and activation evaluation — the harnesses that decide changes.

Two different questions, so two different scores.

Ranking work is easy to fool yourself about: a change that rescues the query
you happened to test can quietly ruin five you did not. This runs a fixed set
of real questions with known answers and reports MRR and recall per mode, so
a change ships on evidence rather than on the feel of one lucky query.

Add a case whenever retrieval misses something in real use. Do not delete a
case because it fails — that is the finding.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import PACKAGE_ROOT

QUERIES_PATH = PACKAGE_ROOT / "eval" / "queries.json"
ACTIVATIONS_PATH = PACKAGE_ROOT / "eval" / "activations.json"


def load_cases(path: Path = QUERIES_PATH) -> list[dict]:
    return json.loads(path.read_text())["cases"]


def _rank_of(ids: list[str], want: str) -> int | None:
    return ids.index(want) + 1 if want in ids else None


def run(limit: int = 10) -> dict:
    """Score every retrieval mode. Returns {mode: {mrr, found, total, misses}}."""
    from . import index, semantic

    cases = load_cases()
    modes: dict[str, dict] = {}

    def score(name: str, get_ids) -> None:
        total, found, misses = 0.0, 0, []
        for case in cases:
            rank = _rank_of(get_ids(case["q"]), case["want"])
            if rank:
                found += 1
                total += 1 / rank
            else:
                misses.append(case["q"])
        modes[name] = {"mrr": round(total / len(cases), 3), "found": found,
                       "total": len(cases), "misses": misses}

    score("keyword", lambda q: [
        h.item.id for h in index.search(q, hybrid=False, limit=limit)])

    if semantic.available():
        score("recall-only", lambda q: [
            h.item.id for h in index.search(q, hybrid=True, limit=limit)])
        score("semantic-only", lambda q: semantic.semantic_ids(q, limit=limit))

        # Fusion is re-scored on every run rather than assumed dead: it lost
        # with the current encoder, and re-measuring is the only way a better
        # one ever gets noticed.
        for weight in (0.3, 0.5, 1.0):
            def fused(q, w=weight):
                kw = [h.item.id for h in index.search(q, hybrid=False, limit=limit * 2)]
                sem = semantic.semantic_ids(q, limit=limit * 3)
                scores: dict[str, float] = {}
                for rank, item in enumerate(kw):
                    scores[item] = scores.get(item, 0.0) + 1.0 / (semantic.RRF_K + rank + 1)
                for rank, item in enumerate(sem):
                    scores[item] = scores.get(item, 0.0) + w / (semantic.RRF_K + rank + 1)
                return [i for i, _ in sorted(scores.items(), key=lambda kv: -kv[1])][:limit]

            score(f"fused w={weight}", fused)
    return modes


def report(limit: int = 10) -> int:
    modes = run(limit=limit)
    baseline = modes["keyword"]["mrr"]
    width = max(len(m) for m in modes)
    print(f"{'mode'.ljust(width)}   MRR    found   vs keyword")
    for name, res in modes.items():
        delta = res["mrr"] - baseline
        note = "  baseline" if name == "keyword" else (
            f"{delta:+.3f} {'better' if delta > 0 else 'worse' if delta < 0 else 'same'}")
        print(f"{name.ljust(width)}  {res['mrr']:.3f}  {res['found']}/{res['total']}   {note}")
    if modes["keyword"]["misses"]:
        print("\nkeyword misses — either a ranking bug or a note worth writing:")
        for q in modes["keyword"]["misses"]:
            print(f"  - {q}")
    return 0


# ------------------------------------------------------- activation scoring
#
# Ranking is scored by MRR: how high did the right note come. Activation cannot
# be scored that way, because there is no ranked list — an intention either
# fires or it does not, and the expensive mistake is asymmetric. A missed fire
# costs one forgotten obligation. A false fire costs the reader's attention on
# every future fire, including the real ones, which is how a feature like this
# gets switched off. So every event asserts its full expected set, and anything
# firing outside it is a failure rather than a rounding error.


def load_activation_cases(path: Path = ACTIVATIONS_PATH) -> dict:
    return json.loads(path.read_text())


def activation_run(path: Path = ACTIVATIONS_PATH) -> dict:
    """Score the matcher on positive AND negative cases.

    Runs against `intentions.activations` directly — no store, no index, no git
    checkout — because a false-fire number that needs a fixture repo to produce
    is a number nobody re-measures.
    """
    from datetime import date

    from . import intentions
    from .models import MemoryItem

    data = load_activation_cases(path)
    items = [
        MemoryItem(type="intention", status="verified",
                   state=spec.get("state", "pending"), **{
                       k: v for k, v in spec.items() if k != "state"
                   })
        for spec in data["intentions"]
    ]

    events, fires, expected, missed, false_fires = 0, 0, 0, [], []
    for case in data["events"]:
        events += 1
        symbols = case.get("symbols")
        got = {
            p.id for p in intentions.activations(
                items,
                paths=case.get("paths") or [],
                symbols=set(symbols) if symbols is not None else None,
                task=case.get("task", ""),
                today=date.fromisoformat(case["today"]),
            )
        }
        want = set(case["expect"])
        expected += len(want)
        fires += len(got)
        for miss in sorted(want - got):
            missed.append(f"{case['name']}: {miss} should have fired")
        for extra in sorted(got - want):
            false_fires.append(f"{case['name']}: {extra} fired and should not have")

    hit = expected - len(missed)
    return {
        "events": events,
        "expected": expected,
        "fired": fires,
        "recall": round(hit / expected, 3) if expected else 1.0,
        "precision": round(hit / fires, 3) if fires else 1.0,
        "missed": missed,
        "false_fires": false_fires,
    }


def activation_report(path: Path = ACTIVATIONS_PATH) -> int:
    if not path.exists():
        return 0
    res = activation_run(path)
    print(f"\nactivation ({res['events']} events, {res['expected']} expected fires)")
    print(f"  recall    {res['recall']:.3f}   fires missed:  {len(res['missed'])}")
    print(f"  precision {res['precision']:.3f}   FALSE fires:   {len(res['false_fires'])}")
    for line in res["false_fires"]:
        print(f"  FALSE  {line}")
    for line in res["missed"]:
        print(f"  MISS   {line}")
    if res["false_fires"]:
        print("\n  a false fire is the failure that matters: it spends the "
              "reader's attention\n  on every later fire too. Tighten the "
              "trigger, do not loosen the test.")
    return 1 if (res["false_fires"] or res["missed"]) else 0
