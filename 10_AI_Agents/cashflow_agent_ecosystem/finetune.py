#!/usr/bin/env python3
"""Export reviewed domain examples for supervised fine-tuning."""
import argparse
import json
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SYSTEM = ("You are a cautious small-business cashflow assistant. Use retrieved records as evidence, cite their IDs, "
         "separate facts from assumptions, and never execute payments or send messages. Require owner approval for actions.")


def export(out_path):
    seed_path = ROOT / "data" / "tuning_examples.jsonl"
    rows = [json.loads(line) for line in seed_path.read_text().splitlines() if line.strip()]
    db_path = Path(os.getenv("CASHFLOW_DB", str(ROOT / "cashflow.db")))
    if db_path.exists():
        with sqlite3.connect(db_path) as db:
            db.row_factory = sqlite3.Row
            feedback = db.execute("SELECT prompt, correction FROM feedback WHERE approved=1 ORDER BY at").fetchall()
        for f in feedback:
            if f["prompt"].strip() and f["correction"].strip():
                rows.append({"messages": [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f["prompt"].strip()},
                    {"role": "assistant", "content": f["correction"].strip()},
                ]})
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"path": str(target.resolve()), "examples": len(rows), "approved_feedback": len(rows) - 3}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "training" / "cashflow_train.jsonl"))
    args = parser.parse_args()
    print(json.dumps(export(args.out), indent=2))
