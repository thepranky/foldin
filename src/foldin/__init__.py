"""Combine markups: a deterministic engine that merges returned Word copies onto one document.

``combine`` takes the current version, the returned copies and the
document's earlier versions. It finds the version each copy was reviewed on,
works out what each person changed, carries those changes onto the current
version, writes them as tracked changes with a note on each clash, and
checks the result. Nothing here calls a model provider.
"""

from __future__ import annotations

from dataclasses import dataclass

from foldin.errors import MergeError

MAX_SNIPPET = 200


class AmbiguousBase(MergeError):
    """A copy sits between versions: the person picks which one it was reviewed on."""

    def __init__(self, index, name, candidates):
        super().__init__("ambiguous_base", f"Choose which version {name} was reviewed on.", 409)
        self.details = {"input": index, "name": name,
                        "candidates": [{"version_id": version_id, "similarity": score} for version_id, score in candidates]}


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
        in_collision.update(m.input for m in collision.members)
        if collision.members and isinstance(collision.members[0], ParaInsert):
            snippet, authors = " / ".join(m.text for m in collision.members), [m.author for m in collision.members]
        else:
            text = paras[collision.para_key].text
            snippet = text[collision.start:collision.end] or text
            authors = [author for author, _ in collision_versions(collision, text)]
        collisions.append({"story": collision.story, "paragraph_index": para_index(collision.para_key),
                           "snippet": _snippet(snippet), "authors": list(collision.people or dict.fromkeys(authors)),
                           "against_current": collision.against_current})
    unplaced = []
    for item in plan.unplaced:
        unplaced_by[item.input] = unplaced_by.get(item.input, 0) + 1
        unplaced.append({"story": item.story, "paragraph_index": para_index(item.para_key) if item.para_key else None,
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
    from foldin.reading import read_docx
    from foldin.writing import write

    current_id, current_raw = current
    current_view = read_docx(current_raw)
    views = {}

    def version(version_id):
        if version_id == current_id:
            return current_view
        if version_id not in views:
            if version_id not in versions:
                raise MergeError("invalid", "Choose a version of this document as the base.", 400)
            raw = versions[version_id]
            # Values may be loaders, so versions are read only when a copy needs them.
            views[version_id] = read_docx(raw() if callable(raw) else raw)
        return views[version_id]

    changesets, infos, copies = [], [], {}
    for index, item in enumerate(inputs):
        copy = read_docx(item.raw)
        base_id = item.base_version_id
        if base_id is None:
            candidates = [(version_id, version(version_id)) for version_id in [current_id, *[v for v in versions if v != current_id]]]
            found = match_base(copy, candidates)
            if found.state == "unrelated":
                raise MergeError("not_a_copy", f"This file isn't a copy of {title}.", 400)
            if found.state == "ambiguous":
                raise AmbiguousBase(index, item.name, found.candidates)
            base_id = found.version_id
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
