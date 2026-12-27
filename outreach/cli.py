"""Terminal interface. Approval happens here and nowhere else."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from outreach import app
from outreach.gmail import Gmail


def _show(drafts: list[dict[str, str]]) -> None:
    for i, d in enumerate(drafts, 1):
        print(f"\n{'=' * 70}\n{i}. To: {d['email']}\nSubject: {d['subject']}\n{'-' * 70}")
        print(d["body"])


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(prog="outreach")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Counts, follow-ups due, sends left today.")
    sub.add_parser("sync", help="Mark replies and bounces.")
    p = sub.add_parser("add-csv", help="Columns: email,track,name,company,segment,notes")
    p.add_argument("file", type=Path)
    p = sub.add_parser("import", help="Record people already emailed under a Gmail label.")
    p.add_argument("track")
    p.add_argument("label")
    p.add_argument("--segment", default="")
    p = sub.add_parser("preview", help="Draft a batch without sending.")
    p.add_argument("track")
    p.add_argument("--follow-up", action="store_true")
    p.add_argument("--limit", type=int)
    for name in ("approve", "send"):
        sub.add_parser(name).add_argument("batch_id")
    p = sub.add_parser("mark", help="Set a contact's status.")
    p.add_argument("email")
    p.add_argument("status")
    args = parser.parse_args(argv)

    try:
        engine = app.engine()
        if args.command == "status":
            print(json.dumps(engine.status(), indent=2))
        elif args.command == "sync":
            print(json.dumps(engine.sync(Gmail(app.home())), indent=2))
        elif args.command == "add-csv":
            with args.file.open(newline="", encoding="utf-8") as handle:
                added = sum(engine.add_contact(**row) for row in csv.DictReader(handle))
            print(f"Added {added} new contact(s).")
        elif args.command == "import":
            count = engine.import_label(Gmail(app.home()), args.track, args.label, args.segment)
            print(f"Imported {count} contact(s).")
        elif args.command == "preview":
            result = engine.preview(
                args.track, follow_up=args.follow_up, limit=args.limit, writer=app.writer()
            )
            _show(result["drafts"])
            print("\n".join(result["problems"]))
            print(f"\nBatch {result['batch_id']}: {len(result['drafts'])} draft(s). Nothing sent.")
        elif args.command == "approve":
            _show(engine.batch(args.batch_id)["drafts"])
            if input("\nType yes to approve these drafts: ").strip().lower() != "yes":
                print("Not approved.")
                return 1
            engine.approve(args.batch_id)
            print("Approved.")
        elif args.command == "send":
            print(json.dumps(engine.send(args.batch_id, Gmail(app.home())), indent=2))
        else:
            engine.set_status(args.email, args.status)
    except (FileNotFoundError, ValueError, PermissionError, KeyError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
