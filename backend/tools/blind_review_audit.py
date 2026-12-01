"""TSB-372-R2-GATE-02-C — inspect blind-review integrity and the rating sheet.

Read-only. This tool never writes a session, never re-scores anything and never
repairs a row: a check that edits its subject cannot be evidence about it.

Usage::

    # Check the live database (read-only session)
    python tools/blind_review_audit.py --db ../backend/data/travel_storyboard.db \\
        --json out.json --markdown out.md

    # Print the nine-dimension rating sheet a reviewer fills in
    python tools/blind_review_audit.py --sheet 2.0

Exit codes follow the verdict, so CI can gate on it:

    0  INTEGRITY_PASS
    1  INTEGRITY_FAIL
    2  INTEGRITY_NO_DATA or a usage error
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import evaluation_ab as ab
from app.services import review_integrity as ri

EXIT_BY_VERDICT = {
    ri.INTEGRITY_PASS: 0,
    ri.INTEGRITY_FAIL: 1,
    ri.INTEGRITY_NO_DATA: 2,
}


def load_rows(db_path: Path, *, project_id: str | None = None) -> list[dict]:
    """Read A/B sessions straight from SQLite, without touching the ORM app DB.

    Reading the file directly (``mode=ro``) means an audit can be run against a
    backup copy of the project database without any chance of a write, and
    without the app's migration or lifespan side effects.
    """
    import sqlite3

    if not db_path.is_file():
        raise FileNotFoundError(str(db_path))
    uri = f"file:{db_path.as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        sql = "select id, project_id, status, context_json from evaluation_sessions where kind='ab'"
        args: tuple = ()
        if project_id:
            sql += " and project_id=?"
            args = (project_id,)
        sql += " order by created_at, id"
        rows = []
        for sid, pid, status, raw in con.execute(sql, args):
            try:
                context = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                context = {"_unreadable": str(raw)[:80]}
            rows.append({"id": sid, "project_id": pid, "status": status,
                         "context_json": context if isinstance(context, dict) else {}})
        return rows
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=None,
                        help="SQLite file to audit (opened read-only)")
    parser.add_argument("--project", default=None, help="limit to one project id")
    parser.add_argument("--sheet", default=None, metavar="VERSION",
                        help="print the rating sheet for a dimension set (1.0 or 2.0)")
    parser.add_argument("--json", type=Path, default=None, help="write the report here")
    parser.add_argument("--markdown", type=Path, default=None, help="also write Markdown")
    args = parser.parse_args(argv)

    if args.sheet:
        try:
            sheet = ri.rating_sheet(args.sheet)
        except ab.AbError as exc:
            print(f"REFUSED: {exc.code}: {exc.message}", file=sys.stderr)
            return 2
        print(f"# 评分表（维度集 {args.sheet}）")
        print()
        print("| 序号 | 维度 | 名称 | 刻度 | 权重 |")
        print("| --- | --- | --- | --- | --- |")
        for index, entry in enumerate(sheet, 1):
            weight = "—" if entry["weight"] is None else f"{entry['weight']:.0%}"
            print(f"| {index} | `{entry['dimension']}` | {entry['label']} | "
                  f"{entry['scale']} | {weight} |")
        print()
        if all(e["weight"] is None for e in sheet):
            print("注：该维度集早于加权方案，未定义权重；事后补权重会改变历史分数的含义。")
        return 0

    if args.db is None:
        parser.error("--db is required unless --sheet is given")

    try:
        rows = load_rows(args.db, project_id=args.project)
    except FileNotFoundError:
        print(f"REFUSED: database not found: {args.db}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - a failed audit must say so, not crash
        print(f"REFUSED: cannot read database: {exc}", file=sys.stderr)
        return 2

    report = ri.check_sessions(rows)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(ri.to_markdown(report), encoding="utf-8")

    print(f"verdict   : {report['verdict']}")
    print(f"checked   : {report['sessions_checked']} "
          f"(submitted {report['sessions_submitted']})")
    print(f"by set    : {report['sessions_by_dimension_set']}")
    for problem in report["problems"]:
        print(f"  PROBLEM [{problem['code']}] {problem['session_id'][:8]}: "
              f"{problem['detail']}")
    for warning in report["warnings"]:
        print(f"  warning [{warning['code']}] {warning['session_id'][:8]}: "
              f"{warning['detail']}")
    print()
    print("NOTE: structure only — this is not evidence that a human finished reviewing.")
    return EXIT_BY_VERDICT.get(report["verdict"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
