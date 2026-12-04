#!/usr/bin/env python3
"""Report LLM calls of a project whose request templates still contain Chinese.

Read-only. Reads ``runtime/llm_logs/llm_calls.db`` (see ``novelvideo.llm_call_log``)
and re-checks the stored requests, so it also covers calls recorded before the
request-language guard existed:

    uv run python scripts/audit_llm_language.py <project_id> [--since-id N]

Exit status is 1 when any call carries Chinese in a system prompt, instruction or
schema, 0 otherwise. Only template parts are audited: the log does not know which
strings a caller supplied, so Chinese inside user prompts is not judged here.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from novelvideo import llm_call_log  # noqa: E402
from novelvideo.utils.language_guard import audit_logged_request  # noqa: E402


def audit(project_id: str, since_id: int = 0, db_path: Path | None = None) -> dict:
    path = db_path or llm_call_log.db_path()
    if not Path(path).is_file():
        return {"calls": 0, "flagged": [], "by_task": {}}
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, task_type, model, status, request_json FROM llm_calls"
            " WHERE project_id = ? AND id > ? ORDER BY id",
            (project_id, since_id),
        ).fetchall()
    flagged = []
    by_task: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in rows:
        try:
            violations = audit_logged_request(json.loads(row["request_json"]))
        except ValueError:
            violations = []
        counts = by_task[row["task_type"] or "(no task)"]
        counts[0] += 1
        if violations:
            counts[1] += 1
            flagged.append(
                {
                    "id": row["id"],
                    "task_type": row["task_type"],
                    "model": row["model"],
                    "violations": violations,
                }
            )
    return {"calls": len(rows), "flagged": flagged, "by_task": dict(by_task)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project_id")
    parser.add_argument("--since-id", type=int, default=0)
    args = parser.parse_args()
    result = audit(args.project_id, args.since_id)
    print(f"calls audited: {result['calls']}")
    for task, (total, bad) in sorted(result["by_task"].items()):
        print(f"  {task}: {total} calls, {bad} with Chinese in the request templates")
    for item in result["flagged"][:30]:
        shown = "; ".join(
            f"{v['where']}: {', '.join(v['runs'][:3])}" for v in item["violations"][:2]
        )
        print(f"  ! #{item['id']} {item['task_type']}: {shown}")
    if len(result["flagged"]) > 30:
        print(f"  ... and {len(result['flagged']) - 30} more")
    return 1 if result["flagged"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
