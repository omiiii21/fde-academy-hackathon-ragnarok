"""Measure retrieval Recall@1 and Recall@5 overall and by source kind."""
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from retriever import retrieve  # noqa: E402


def main():
    rows = [
        json.loads(line)
        for line in (ROOT / "eval" / "retrieval_questions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_kind = defaultdict(lambda: {"n": 0, "r1": 0, "r5": 0})
    total_r1 = total_r5 = 0

    for row in rows:
        hits = retrieve(row["query"], role=row["role"], k=5)
        matched_ranks = [
            i + 1
            for i, h in enumerate(hits[:5])
            if row["expected_source"].lower() in (h["meta"].get("source") or "").lower()
            and row["expected_term"].lower() in h["text"].lower()
        ]
        hit1 = any(r == 1 for r in matched_ranks)
        hit5 = len(matched_ranks) > 0
        total_r1 += int(hit1)
        total_r5 += int(hit5)
        kind = row["kind"]
        by_kind[kind]["n"] += 1
        by_kind[kind]["r1"] += int(hit1)
        by_kind[kind]["r5"] += int(hit5)
        status = f"R@{matched_ranks[0]}" if matched_ranks else "MISS"
        print(f"{row['id']} [{kind:11s}] {status:5s} -> {row['expected_source']}")

    n = len(rows)
    print(f"\nOverall: Recall@1 = {total_r1}/{n} ({100*total_r1/n:.1f}%), Recall@5 = {total_r5}/{n} ({100*total_r5/n:.1f}%)")
    print("\nBy source kind:")
    for kind, d in sorted(by_kind.items()):
        print(f"  {kind:12s}: R@1={d['r1']}/{d['n']} ({100*d['r1']/d['n']:.0f}%), R@5={d['r5']}/{d['n']} ({100*d['r5']/d['n']:.0f}%)")


if __name__ == "__main__":
    main()
