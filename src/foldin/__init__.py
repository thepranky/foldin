"""Combine markups: a deterministic engine that merges returned Word copies onto one document.

``combine`` takes the current version, the returned copies and the
document's earlier versions. It finds the version each copy was reviewed on,
works out what each person changed, carries those changes onto the current
version, writes them as tracked changes with a note on each clash, and
checks the result. Nothing here calls a model provider.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from foldin.errors import MergeError

MAX_SNIPPET = 200


class AmbiguousBase(MergeError):
    """A copy sits between versions: the person picks which one it was reviewed on."""

    def __init__(self, index, name, candidates):
        super().__init__("ambiguous_base", f"Choose which version {name} was reviewed on.", 409,
                         {"input": index, "name": name,
                          "candidates": [{"version_id": version_id, "similarity": score} for version_id, score in candidates]})


@dataclass(frozen=True)
class MergeInput:
    name: str
    raw: bytes
    author: str
    base_version_id: str | None = None


@dataclass(frozen=True)
class MergeResult:
    docx: bytes
    report: dict


def _snippet(text):
    return text if len(text) <= MAX_SNIPPET else text[:MAX_SNIPPET - 1] + "…"


def _report(plan, current):
    from foldin.changes import ParaInsert, collision_versions
    from foldin.planning import para_index

    paras = {p.key: p for story in current.stories.values() for p in story.paras}
    collisions = []
    in_collision, unplaced_by = set(), {}
    for collision in plan.collisions:
        in_collision.update(collision.inputs or [m.input for m in collision.members])
        if collision.members and isinstance(collision.members[0], ParaInsert):
            snippet, versions = " / ".join(m.text for m in collision.members), [(m.author, m.text) for m in collision.members]
        else:
            text = paras[collision.para_key].text
            snippet = text[collision.start:collision.end] or text
            versions = collision_versions(collision, text)
        collisions.append({"story": collision.story, "paragraph_index": para_index(collision.para_key),
                           "snippet": _snippet(snippet), "authors": list(collision.people or dict.fromkeys(author for author, _ in versions)),
                           "against_current": collision.against_current,
                           "paragraph": paras[collision.para_key].text if collision.para_key in paras else "",
                           # What the note in the document says: each wording (None for a deletion), and what to accept and reject.
                           "wordings": [{"author": author, "text": text or None} for author, text in versions],
                           "note": "\n".join(plan.notes.get(id(collision), []))})
    unplaced = []
    for item in plan.unplaced:
        unplaced_by[item.input] = unplaced_by.get(item.input, 0) + 1
        unplaced.append({"story": item.story, "paragraph_index": para_index(item.para_key) if item.para_key else None,
                         "paragraph": paras[item.para_key].text if item.para_key in paras else "",
                         "snippet": _snippet(item.wording), "authors": [item.author], "reason": item.reason,
                         **({"detail": item.detail} if item.detail else {})})
    placed_by = {}
    rows = set()
    for item in plan.placed:
        row = (item.input, getattr(item, "row", None))
        if row[1] and row in rows:
            continue  # a deleted table row is one change, however many cells it has
        rows.add(row)
        placed_by[item.input] = placed_by.get(item.input, 0) + 1
    inputs = []
    for info in plan.inputs:
        status = "unplaced" if unplaced_by.get(info.index) else "collisions" if info.index in in_collision else "clean"
        inputs.append({"name": info.name, "author": info.author, "base_version_id": info.base_version_id, "status": status,
                       "placed": placed_by.get(info.index, 0), "unplaced": unplaced_by.get(info.index, 0),
                       "duplicates": info.duplicates, **info.ignored})
    return {"inputs": inputs, "collisions": collisions, "unplaced": unplaced}


def _checked(inputs, when, signed):
    for name in [*(item.author for item in inputs), signed]:
        if not name or not name.strip() or re.search(r"[\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]", name):
            raise MergeError("invalid", f"{name!r} can't be used as a person's name.", 400)
    try:
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)?", when):
            raise ValueError(when)
        datetime.fromisoformat(when)
    except ValueError as error:
        raise MergeError("invalid", f"{when!r} isn't a date and time such as 2026-12-01T09:00:00Z.", 400) from error


def _read(raw, name):
    """Read a file, or say which one couldn't be read."""
    from foldin.reading import read_docx

    try:
        return read_docx(raw)
    except MergeError as error:
        raise MergeError(error.code, f"{name}: {error.message}", error.status, {"name": name}) from error


def combine(current, inputs, versions, *, when, title="this document", signed="Foldin") -> MergeResult:
    """Merge ``inputs`` onto ``current`` = (version id, bytes).

    ``versions`` maps every earlier version id to its bytes, or to a function returning them.
    ``signed`` is the name on the engine's own notes. Use the same one every time: it is how the next merge recognises them.
    """
    from foldin.base_match import match_base
    from foldin.carry import carry
    from foldin.changes import changes_for
    from foldin.checking import failures, remove_failed
    from foldin.planning import InputInfo, plan
    from foldin.writing import write

    inputs = list(inputs)  # it is read twice
    _checked(inputs, when, signed)
    current_id, current_raw = current
    current_view = _read(current_raw, current_id)
    views = {}

    def version(version_id):
        if version_id == current_id:
            return current_view
        if version_id not in views:
            if version_id not in versions:
                raise MergeError("invalid", "Choose a version of this document as the base.", 400)
            raw = versions[version_id]
            # Values may be loaders, so versions are read only when a copy needs them.
            views[version_id] = _read(raw() if callable(raw) else raw, version_id)
        return views[version_id]

    changesets, infos, copies = [], [], {}
    for index, item in enumerate(inputs):
        copy = _read(item.raw, item.name)
        base_id = item.base_version_id
        if base_id is None:
            candidates = [(version_id, version(version_id)) for version_id in [current_id, *[v for v in versions if v != current_id]]]
            found = match_base(copy, candidates)
            if found.state == "unrelated":
                raise MergeError("not_a_copy", f"{item.name} isn't a copy of {title}.", 400, {"name": item.name})
            if found.state == "ambiguous":
                raise AmbiguousBase(index, item.name, found.candidates)
            base_id = found.version_id
            if len(found.candidates) > 1 and found.candidates[1][1] == 1.0:
                # The same words: the base is the one this copy changed least, links and formatting included.
                def size(version_id):
                    out = changes_for(index, version(version_id), copy, author=item.author, signed=signed)
                    return len(out.edits) + len(out.others)
                base_id = min((v for v, similarity in found.candidates if similarity == 1.0), key=size)
        base = version(base_id)
        if base_id == current_id:
            copies[index] = copy
        changes = changes_for(index, base, copy, author=item.author, signed=signed)
        changesets.append(carry(changes, base, current_view))
        infos.append(InputInfo(index, item.name, item.author, base_id, base_id, ignored=changes.ignored))
    merge_plan = plan(current_view, changesets, infos)
    output = write(current_raw, merge_plan, when=when, signed=signed)
    failed = failures(output, merge_plan, current_raw, copies, signed)
    if failed:
        remove_failed(merge_plan, failed)
        output = write(current_raw, merge_plan, when=when, signed=signed)
        if failures(output, merge_plan, current_raw, copies, signed):
            raise MergeError("merge_failed", "These files couldn't be combined safely, so nothing was written.", 500)
    return MergeResult(docx=output, report=_report(merge_plan, current_view))
