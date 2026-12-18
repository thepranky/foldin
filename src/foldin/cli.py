"""Command line for the merge engine: ``foldin merge`` and ``foldin changes``.

What it found goes to stdout as JSON. Every problem goes to stderr as JSON, with exit code 2.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from foldin import MergeInput, _read, combine
from foldin.changes import (
    Edit,
    Format,
    Layout,
    NoteDelete,
    NoteInsert,
    ParaDelete,
    ParaInsert,
    Unsupported,
    changes_for,
    missing_styles,
    unplaced_change,
)
from foldin.errors import MergeError


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise MergeError("usage", f"{message}. See {self.prog} --help.")


def _copy(value):
    """(path, name) from ``FILE:NAME``. File names may hold colons themselves."""
    path, colon, author = value.rpartition(":")
    if Path(value).exists() or not colon or not (Path(path).is_file() or path.lower().endswith(".docx")):
        return Path(value), Path(value).stem
    if not author.strip():
        raise MergeError("invalid", f"{value}: give the person's name after the colon.")
    return Path(path), author.strip()


def _same(one, other):
    return one.resolve() == other.resolve() or one.exists() and other.exists() and one.samefile(other)


def _pick(wanted, paths, answer):
    """Which of ``paths`` somebody means: the path as they typed it before, or a file name only one of them has."""
    found = [i for i, path in enumerate(paths) if wanted == str(path) or Path(wanted) == path] \
        or [i for i, path in enumerate(paths) if Path(wanted).exists() and _same(Path(wanted), path)] \
        or [i for i, path in enumerate(paths) if wanted == path.name]
    if len(found) != 1:
        raise MergeError("invalid", f"--base {answer}: {'several files are' if found else 'no file is'} called {wanted or 'that'}. "
                                    "Give a copy, then =, then a version, each as you typed it in this command.")
    return found[0]


def _split_answer(answer, copies, versions):
    """COPY=VERSION as (copy, version), at the = that names one of each: a file name may have an = in it too."""
    def names(wanted, paths):
        try:
            _pick(wanted, paths, answer)
            return True
        except MergeError:
            return False

    cuts = [k for k, c in enumerate(answer) if c == "="]
    fits = [k for k in cuts if names(answer[:k], copies) and names(answer[k + 1:], versions)]
    at = fits[0] if len(fits) == 1 else cuts[-1] if cuts else -1
    return (answer[:at], answer[at + 1:]) if at >= 0 else ("", answer)


def _merge(args):
    paths = [*args.version, args.current]
    versions = {path.name: path.read_bytes() for path in paths}
    if len(versions) != len(paths):
        raise MergeError("invalid", "Give each version a different file name.")
    copies = [_copy(value) for value in args.copies]
    for path in [*paths, *(path for path, _ in copies)]:
        if _same(path, args.out):
            raise MergeError("invalid", f"--out would overwrite {path}. Give it a new file name.")
    if args.out.is_dir() or not args.out.absolute().parent.is_dir():
        raise MergeError("invalid", f"--out {args.out}: give a file name in a folder that exists.")
    bases = {}
    for answer in args.base:
        name, base = _split_answer(answer, [path for path, _ in copies], paths)
        bases[_pick(name, [path for path, _ in copies], answer)] = paths[_pick(base, paths, answer)].name
    inputs = [MergeInput(path.name, path.read_bytes(), author, bases.get(i)) for i, (path, author) in enumerate(copies)]
    when = args.when or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = combine((args.current.name, versions[args.current.name]), inputs, versions, when=when, title=args.current.name, signed=args.signed)
    args.out.write_bytes(result.docx)
    print(json.dumps(result.report, indent=2, ensure_ascii=False))
    return 1 if result.report["collisions"] or result.report["unplaced"] else 0


def _row(item, paras, copy_paras=None):
    from foldin.planning import _note_places

    """One change, as the words before and after and the paragraph it is in."""
    text = paras.get(getattr(item, "para_key", None) or getattr(item, "after_key", None), "")
    row = {"author": getattr(item, "author", None), "paragraph": text, "old": "", "new": ""}
    if isinstance(item, Edit) and not item.relink:
        notes = [{"kind": note.kind, "text": note.text, "after": item.text[:at]} for at, note in item.notes]
        return {"kind": "edit", **row, "old": text[item.start:item.end], "new": item.text, **({"notes": notes} if notes else {})}
    if isinstance(item, ParaInsert):
        kind = {"para": "new clause", "row": "new table row", "table": "new table"}[item.kind]
        places = _note_places(item)
        notes = [{"kind": n.kind, "text": n.text, **({"after": places[k]} if k < len(places) else {})}
                 for k, n in enumerate(n[1] if isinstance(n, tuple) else n for n in item.notes)]
        row = {**row, **({"notes": notes} if notes else {})}
        if item.after_key is None:  # first in the document: before what is first now
            first = next((t for key, t in paras.items() if key.startswith(f"{item.story}:")), "")
            return {"kind": kind, **row, "paragraph": first, "new": item.text, "place": "before paragraph"}
        return {"kind": kind, **row, "new": item.text, "place": "before paragraph" if item.before else "after paragraph"}
    if isinstance(item, ParaDelete):
        return {"kind": "deleted table row" if item.row else "deleted clause", **row, "old": text}
    if isinstance(item, (Edit, Format, Layout, NoteInsert, NoteDelete)):
        change = unplaced_change(item, text[item.start:item.end] if isinstance(item, Edit) else "")
        kind = change.reason.removesuffix(f" by {item.author}").lower()
        words = "old" if isinstance(item, NoteDelete) else "new" if isinstance(item, NoteInsert) else "words"
        # Where in the clause a new note goes: after which words.
        place = {"after": text[:item.offset]} if isinstance(item, NoteInsert) else {}
        return {"kind": kind, **row, words: change.wording, **place, **({"detail": change.detail} if change.detail else {})}
    if isinstance(item, Unsupported):
        return {"kind": item.description.lower(), **row, "words": item.wording, **({"detail": item.detail} if item.detail else {}), "can_be_merged": False}
    ref = item.ref
    if copy_paras and ref.para_key in copy_paras:  # the words it is on in the copy; over several clauses, a line between each
        first = copy_paras[ref.para_key]
        on = first[ref.start:ref.end]
        if ref.end_key in copy_paras:
            story, last = ref.para_key.rsplit(":", 1)[0], int(ref.end_key.rsplit(":", 1)[1])
            between = [copy_paras.get(f"{story}:{n}", "") for n in range(int(ref.para_key.rsplit(":", 1)[1]) + 1, last)]
            on = "\n".join([first[ref.start:], *between, copy_paras[ref.end_key][:ref.end_offset]])
    else:
        on = item.new_words or text[item.start:item.end]
    return {"kind": "reply" if item.parent_key else "comment", **row, "author": item.ref.author, "on": on, "new": item.ref.text}


def _changes(args):
    base = _read(args.base.read_bytes(), args.base.name)
    author = args.author or args.copy.stem
    copy = _read(args.copy.read_bytes(), args.copy.name)
    found = changes_for(0, base, copy, author=author, signed=args.signed)
    paras = {p.key: p.text for story in base.stories.values() for p in story.paras}
    copy_paras = {p.key: p.text for story in copy.stories.values() for p in story.paras}
    items = [*found.edits, *found.others, *found.comments, *found.unsupported]
    rows = [_row(item, paras, copy_paras) for item in items]
    for item, row in zip(items, rows):
        row["author"] = row["author"] or author
        missing = missing_styles(item, base) if isinstance(item, ParaInsert) else []
        if missing:
            row["detail"] = "the base has no style " + ", ".join(f'"{name}"' for name in missing) + ": the words go in without it"
    # A deleted table row is one change, whatever its cells: its words, a bar between each cell.
    whole, merged = {}, []
    for item, row in zip(items, rows):
        if isinstance(item, ParaDelete) and item.row:
            if (item.row, row["author"]) in whole:
                whole[item.row, row["author"]]["old"] += " | " + row["old"]
                continue
            whole[item.row, row["author"]] = row
            row["paragraph"] = paras.get(item.row, row["paragraph"])
        merged.append(row)
    rows = merged
    print(json.dumps({"changes": rows, "ignored": found.ignored}, indent=2, ensure_ascii=False))
    return 0


def _parser():
    parser = _Parser(prog="foldin", description="Merge returned Word copies onto the current version of a document.")
    try:
        parser.add_argument("--version", action="version", version=f"foldin {version('foldin')}")
    except PackageNotFoundError:
        pass  # run from the source folder
    commands = parser.add_subparsers(dest="command", required=True)
    merge = commands.add_parser("merge", help="Merge copies. Exits 1 when something needs a person, 2 on an error.")
    merge.add_argument("current", type=Path)
    merge.add_argument("copies", nargs="+", metavar="COPY[:NAME]", help="A returned copy and who sent it. Without a name, the file name is used.")
    merge.add_argument("--version", type=Path, action="append", default=[], help="An earlier version the copies may be based on. Repeatable.")
    merge.add_argument("--base", action="append", default=[], metavar="COPY=VERSION", help="Which version a copy was made from, when it can't be told. Repeatable.")
    merge.add_argument("--out", type=Path, required=True, help="Where to write the merged file. Never one of the files being merged.")
    merge.add_argument("--when", help="Timestamp for the tracked changes, such as 2026-12-01T09:00:00Z, so a run can be repeated exactly.")
    merge.set_defaults(run=_merge)
    changes = commands.add_parser("changes", help="List what a copy changed, including what a merge can't carry.")
    changes.add_argument("base", type=Path)
    changes.add_argument("copy", type=Path)
    changes.add_argument("--author")
    changes.set_defaults(run=_changes)
    for command in (merge, changes):
        command.add_argument("--signed", default="Foldin", help="The name on the engine's own notes. Keep it the same from one merge to the next.")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # the report quotes documents, which a Windows code page may not hold
    try:
        args = _parser().parse_args(argv)
        return args.run(args)
    except MergeError as error:
        said = {"error": error.code, "message": error.message, **error.details}
    except OSError as error:
        said = {"error": "file", "message": f"{error.filename}: {error.strerror}" if error.filename else str(error)}
    except Exception as error:  # exit code 1 means a merge that needs a look, so a fault must never end that way
        said = {"error": "internal", "message": f"Foldin failed on these files: {type(error).__name__}: {error}"}
    print(json.dumps(said, ensure_ascii=False), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
