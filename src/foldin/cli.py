"""Command line for the merge engine: ``foldin merge`` and ``foldin changes``."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from foldin import MergeInput, combine
from foldin.changes import changes_for
from foldin.errors import MergeError
from foldin.reading import read_docx


def _copy(value):
    path, _, author = value.rpartition(":")
    return (Path(path), author) if path and not Path(value).exists() else (Path(value), Path(value).stem)


def _merge(args):
    versions = {path.name: path.read_bytes() for path in [*args.version, args.current]}
    if len(versions) != len(args.version) + 1:
        raise MergeError("invalid", "Give each version a different file name.")
    copies = [_copy(value) for value in args.copies]
    bases = {}
    for answer in args.base:
        name, _, version = answer.rpartition("=")
        if name not in {path.name for path, _ in copies} or version not in versions:
            raise MergeError("invalid", f"--base {answer}: give a copy's file name, then =, then a version's file name.")
        bases[name] = version
    inputs = [MergeInput(path.name, path.read_bytes(), author, bases.get(path.name)) for path, author in copies]
    when = args.when or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = combine((args.current.name, args.current.read_bytes()), inputs, versions, when=when, title=args.current.name, signed=args.signed)
    args.out.write_bytes(result.docx)
    print(json.dumps(result.report, indent=2, ensure_ascii=False))
    return 1 if result.report["collisions"] or result.report["unplaced"] else 0


def _changes(args):
    found = changes_for(0, read_docx(args.base.read_bytes()), read_docx(args.copy.read_bytes()), author=args.author or args.copy.stem, signed=args.signed)
    rows = [{"kind": type(e).__name__, "author": e.author, "text": getattr(e, "text", "")} for e in found.edits]
    rows += [{"kind": "Comment", "author": c.ref.author, "text": c.ref.text} for c in found.comments]
    rows += [{"kind": "NotCarried", "reason": u.description, "text": u.wording} for u in found.unsupported]
    print(json.dumps({"changes": rows, "ignored": found.ignored}, indent=2, ensure_ascii=False))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="foldin", description="Merge returned Word copies onto the current version of a document.")
    commands = parser.add_subparsers(dest="command", required=True)
    merge = commands.add_parser("merge", help="Merge copies. Exits 1 when something needs a person, 2 on an error.")
    merge.add_argument("current", type=Path)
    merge.add_argument("copies", nargs="+", metavar="COPY[:AUTHOR]")
    merge.add_argument("--version", type=Path, action="append", default=[], help="An earlier version the copies may be based on. Repeatable.")
    merge.add_argument("--base", action="append", default=[], metavar="COPY=VERSION", help="Which version a copy was made from, by file name, when it can't be told. Repeatable.")
    merge.add_argument("--out", type=Path, required=True)
    merge.add_argument("--when", help="Timestamp for the tracked changes, so a run can be repeated exactly.")
    merge.set_defaults(run=_merge)
    changes = commands.add_parser("changes", help="List what a copy changed, including what a merge can't carry.")
    changes.add_argument("base", type=Path)
    changes.add_argument("copy", type=Path)
    changes.add_argument("--author")
    changes.set_defaults(run=_changes)
    for command in (merge, changes):
        command.add_argument("--signed", default="Foldin", help="The name on the engine's own notes. Keep it the same from one merge to the next.")
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except MergeError as error:
        print(json.dumps({"error": error.code, "message": error.message, **getattr(error, "details", {})}), file=sys.stderr)
    except OSError as error:
        print(json.dumps({"error": "file", "message": str(error)}), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
