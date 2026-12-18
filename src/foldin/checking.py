"""The merge check: re-read the written document and confirm every planned change is really there.

The check reads the output on its own terms, without the writer's state. A
revision is "new" when its w:id did not exist in the current version. For
each planned change it looks for new revisions by that person, with that
text, at that place. Anything missing is a failed placement, reported as
unplaced: never silently dropped.
"""

from __future__ import annotations

import io
from dataclasses import replace

from foldin.changes import (
    SIGNED,
    Collision,
    Edit,
    Format,
    Layout,
    NoteDelete,
    NoteInsert,
    ParaDelete,
    ParaInsert,
    Unplaced,
    apply_edits,
    collision_deleter,
    collision_versions,
    unplaced_change,
)
from foldin.formatting import paragraph_state, value
from foldin.leftovers import Package
from foldin.reading import (
    DELETIONS,
    INSERTIONS,
    NOTES,
    Archive,
    W,
    automatic_nodes,
    read_docx,
    story_paragraphs,
    story_parts,
    walk,
)

CHECK_FAILED = "check failed"
REVISIONS = (*INSERTIONS, *DELETIONS, W + "rPrChange", W + "pPrChange")
LINK = W + "hyperlink"
REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _revision_ids(raw):
    with Archive(io.BytesIO(raw)) as archive:
        return {node.get(W + "id") for _, _, root in story_parts(archive) for node in root.iter(*REVISIONS)}


class _Output:
    """Per current paragraph key: new insertions and deletions at base offsets; plus new paragraphs per story."""

    def __init__(self, raw, old_ids, signed):
        self.segments, self.new_paragraphs, self.noted_paragraphs, self.events = {}, {}, set(), {}
        self.paragraphs_gone = set()  # those whose paragraph mark is newly struck out too
        self.old_ids = old_ids
        self.package, self.paragraphs, self.parts, self.rows, self.note_texts = Package(raw), {}, {}, [], {}
        with Archive(io.BytesIO(raw)) as archive:
            ours, self.notes = set(), []
            if "word/comments.xml" in archive.namelist():
                from lxml import etree

                for comment in etree.fromstring(archive.read("word/comments.xml")).iter(W + "comment"):
                    if comment.get(W + "author") == signed:
                        ours.add(comment.get(W + "id"))
                        self.notes.append("\n".join("".join(t.text or "" for t in p.iter(W + "t")) for p in comment.iter(W + "p")))
            for name, part, root in story_parts(archive):
                index, automatic = 0, automatic_nodes(root)
                self.parts[name] = part
                if name.startswith(("footnote", "endnote")):
                    self.note_texts[name] = " ".join("".join(e.text for e in walk(p) if e.kind == "text") for p in story_paragraphs(root))
                if not name.startswith("box"):
                    for mark in root.iterfind(f".//{W}trPr/*"):
                        if mark.tag in {W + "ins", W + "del"} and mark.get(W + "id") not in old_ids:
                            row = mark.getparent().getparent()
                            kind = "text" if mark.tag == W + "ins" else "deleted"
                            texts = tuple("".join(e.text for e in walk(p) if e.kind == kind) for p in row.iter(W + "p"))
                            self.rows.append((mark.tag, name, mark.get(W + "author"), texts))
                for paragraph in story_paragraphs(root):
                    mark = paragraph.find(f"{W}pPr/{W}rPr/{W}ins")
                    if mark is not None and mark.get(W + "id") not in old_ids:
                        text = "".join(e.text for e in walk(paragraph) if e.kind == "text")
                        self.new_paragraphs.setdefault(name, []).append((mark.get(W + "author"), text))
                        continue
                    key = f"{name}:{index}"
                    index += 1
                    self.paragraphs[key] = paragraph
                    self.segments[key] = self._segments(paragraph, old_ids)
                    gone = paragraph.find(f"{W}pPr/{W}rPr/{W}del")
                    if gone is not None and gone.get(W + "id") not in old_ids:
                        self.paragraphs_gone.add(key)
                    self.events[key] = [(e.kind, e.text, e.revision.tag if e.revision is not None else None,
                                         e.revision.get(W + "id") if e.revision is not None else None,
                                         e.node in automatic)
                                        for e in walk(paragraph) if e.kind != "mark"]
                    if any(e.kind == "mark" and e.node.tag == W + "commentRangeStart" and e.node.get(W + "id") in ours
                           for e in walk(paragraph)):
                        self.noted_paragraphs.add(key)

    @staticmethod
    def _segments(paragraph, old_ids):
        out, offset = [], 0
        for event in walk(paragraph):
            if event.kind == "mark":
                continue
            revision = event.revision
            new = revision is not None and revision.get(W + "id") not in old_ids
            if event.kind == "deleted":
                if new:
                    out.append((offset, "del", revision.get(W + "author"), event.text))
                    offset += len(event.text)
                continue
            if new and revision.tag in INSERTIONS:
                if out and out[-1][1] == "ins" and out[-1][0] == offset and out[-1][2] == revision.get(W + "author"):
                    out[-1] = (offset, "ins", out[-1][2], out[-1][3] + event.text)
                else:
                    out.append((offset, "ins", revision.get(W + "author"), event.text))
                continue
            offset += len(event.text)
        return out

    def view_for(self, key, input_index, owners, *, typed_only=False):
        """The paragraph with only this input's new revisions accepted and every other new revision rejected."""
        out = []
        for kind, text, tag, revision_id, automatic in self.events.get(key, []):
            if automatic and typed_only:
                continue
            new = revision_id is not None and revision_id not in self.old_ids
            mine = new and input_index in owners.get(revision_id, ())
            if kind == "deleted":
                if new and not mine:
                    out.append(text)
            elif tag is None or tag in INSERTIONS and (not new or mine):
                out.append(text)
        return "".join(out)

    def _characters(self, key):
        """(position in the current version, run, revision or None) for each piece of text the current version had, and each new note."""
        offset = 0
        for event in walk(self.paragraphs[key]) if key in self.paragraphs else ():
            revision = event.revision
            new = revision is not None and revision.get(W + "id") not in self.old_ids
            if event.kind == "mark" or new and revision.tag in INSERTIONS:
                yield offset, offset, event, revision if new else None
            elif event.kind == "text" or new:
                yield offset, offset + len(event.text), event, revision if new else None
                offset += len(event.text)

    def formatted(self, item):
        """Does every word of a formatting change have its new settings, with the change recorded under the right name?"""
        def shown(found):
            return "" if found == "0" else found  # bold switched off reads as no bold

        for start, end, event, _ in self._characters(item.para_key):
            if start == end or end <= item.start or start >= item.end:
                continue
            properties = event.node.getparent().find(W + "rPr")
            change = properties.find(W + "rPrChange") if properties is not None else None
            if change is None or change.get(W + "id") in self.old_ids or change.get(W + "author") != item.author:
                return False
            if start < item.start or end > item.end or any(shown(value(properties, s.name)) != shown(s.new) for s in item.settings):
                return False
        return True

    def laid_out(self, item):
        paragraph = self.paragraphs.get(item.para_key)
        change = paragraph.find(f"{W}pPr/{W}pPrChange") if paragraph is not None else None
        if change is None or change.get(W + "id") in self.old_ids or change.get(W + "author") != item.author:
            return False
        simple, nested = paragraph_state(paragraph, self.package)
        found = {**simple, **nested}
        # A style brings settings of its own, so after a change of style only the style and list are compared.
        restyled = any(s.name == "pStyle/val" for s in item.settings)
        return all(found.get(s.name, "") == s.new for s in item.settings if not restyled or s.name in {"pStyle/val", "numPr"})

    def linked(self, item):
        """Are an edit's new words inside a link to the right place, or outside any link?"""
        resolve = self.package.resolver(self.parts[item.story])
        for _, _, event, revision in self._characters(item.para_key):
            if event.kind != "text" or revision is None or revision.tag not in INSERTIONS or revision.get(W + "author") != item.author or event.text not in item.text:
                continue
            holder = next((a for a in event.node.iterancestors() if a.tag == LINK), None)
            found = (resolve(holder.get(REL_ID)) if holder.get(REL_ID) else "", holder.get(W + "anchor") or "") if holder is not None else ("", "")
            if found == item.link:
                return True
        return False

    def noted(self, item):
        for start, _, event, revision in self._characters(item.para_key):
            if event.node.tag not in NOTES or revision is None or revision.get(W + "author") != item.author:
                continue
            kind = event.node.tag.rsplit("}", 1)[1].removesuffix("Reference")
            number = f"{kind}:{event.node.get(W + 'id')}"
            if isinstance(item, NoteDelete) and revision.tag in DELETIONS and number == item.note_story:
                return True
            if isinstance(item, NoteInsert) and revision.tag in INSERTIONS and start == item.offset and self.note_texts.get(number) == item.note.text:
                return True
        return False

    def deleted_by(self, key, author, start, end):
        covered = set()
        for offset, kind, who, text in self.segments.get(key, []):
            if kind == "del" and who == author:
                covered.update(range(offset, offset + len(text)))
        return all(position in covered for position in range(start, end))

    def inserted(self, key, author, offset, text):
        """Is ``text`` inserted by ``author`` at ``offset``, possibly among other insertions at the same point?"""
        found = "".join(t for o, kind, who, t in self.segments.get(key, []) if kind == "ins" and o == offset and who == author)
        return text in found if found else False


def _round_trip(output, plan, current, copies, failed_items):
    """For each copy reviewed on the current version: accepting only its changes must reproduce its changed paragraphs.

    This compares with the copy itself, not with the plan, so a change placed in
    the wrong spot is caught even when the writer did what the plan said.
    Paragraphs with that person's collisions or unplaced changes are skipped:
    those are already shown to the person.
    """
    from foldin.changes import normalize, pair_stories
    from foldin.structure import line_up, newly_struck

    out = []
    for index, copy in sorted((copies or {}).items()):
        flagged = {u.para_key for u in plan.unplaced if u.input == index}
        flagged |= {c.para_key for c in plan.collisions if any(index in plan.made_by(m) for m in c.members)}
        for name, copy_name in pair_stories(current, copy):
            if name is None or copy_name is None:
                continue
            story, copy_story = current.stories[name], copy.stories[copy_name]
            for step in line_up(story, copy_story, newly_struck(story, copy_story)):
                now, theirs = step.base, step.copy
                if step.action != "pair" or now.key in flagged or normalize(now.text)[0] == normalize(theirs.text)[0]:
                    continue
                if normalize(output.view_for(now.key, index, plan.owners))[0] == normalize(theirs.text)[0]:
                    continue
                # Clause and page numbers that Word refreshes are left alone, so compare only what people typed.
                typed = "".join(c for c, automatic in zip(theirs.text, theirs.automatic) if not automatic)
                if normalize(output.view_for(now.key, index, plan.owners, typed_only=True))[0] == normalize(typed)[0]:
                    continue
                items = [i for i in plan.placed if i.input == index and getattr(i, "para_key", None) == now.key
                         and i not in failed_items]
                if not items:
                    continue
                first = items[0]
                out.append((first, Unplaced(index, first.author, name, now.key, theirs.text, CHECK_FAILED)))
                out.extend((item, None) for item in items[1:])
    return out


def failures(output_raw, plan, current_raw, copies=None, signed=SIGNED):
    """(planned item, Unplaced or None) for every planned change the output doesn't hold or holds in the wrong place."""
    current = read_docx(current_raw)
    paras = {p.key: p for story in current.stories.values() for p in story.paras}
    output = _Output(output_raw, _revision_ids(current_raw), signed)
    out = []

    def failed(item, wording):
        if not isinstance(item, (Edit, ParaInsert, ParaDelete)) or isinstance(item, Edit) and item.relink:
            out.append((item, unplaced_change(item, reason=CHECK_FAILED)))
            return
        reason = "deleted" if isinstance(item, ParaDelete) else CHECK_FAILED  # what it was matters more to the reader than why it isn't here
        out.append((item, Unplaced(item.input, item.author, item.story, getattr(item, "para_key", None), wording, reason)))

    new_paragraphs = {story: list(rows) for story, rows in output.new_paragraphs.items()}

    def take_paragraph(story, author, text):
        rows = new_paragraphs.get(story, [])
        if (author, text) in rows:
            rows.remove((author, text))
            return True
        return False

    def take_insert(item):
        """Are all of the new paragraphs there, and each new table row marked as new?"""
        found = [take_paragraph(item.story, item.author, text) for text in item.texts or (item.text,)]
        if item.kind == "para" or not all(found):
            return all(found)
        marked = [text for tag, story, author, texts in output.rows if tag == W + "ins" and story == item.story and author == item.author for text in texts]
        return all(text in marked for text in item.texts)

    def row_deleted(item):
        text = paras[item.para_key].text
        return not item.row or any(tag == W + "del" and story == item.story and author == item.author and text in texts for tag, story, author, texts in output.rows)

    for item in plan.placed:
        if isinstance(item, ParaInsert):
            if not take_insert(item):
                failed(item, item.text)
        elif isinstance(item, ParaDelete):
            length = len(paras[item.para_key].text)
            ok = output.deleted_by(item.para_key, item.author, 0, length)
            if not ok and sum(n for n, _, _ in item.struck) == length:
                edges = [0]  # several people struck out its words: each part in its own name
                for size, _, _ in item.struck:
                    edges.append(edges[-1] + size)
                ok = all(output.deleted_by(item.para_key, who, a, b) for (_, who, _), a, b in zip(item.struck, edges, edges[1:]))
            if not ok or not row_deleted(item):
                failed(item, paras[item.para_key].text)
        elif isinstance(item, Format):
            if not output.formatted(item):
                failed(item, "")
        elif isinstance(item, Layout):
            if not output.laid_out(item):
                failed(item, "")
        elif isinstance(item, (NoteInsert, NoteDelete)):
            if not output.noted(item):
                failed(item, "")
        elif isinstance(item, Edit):
            ok = item.start == item.end or output.deleted_by(item.para_key, item.author, item.start, item.end)
            if not ok and sum(n for n, _, _ in item.struck) == item.end - item.start:
                # Several people struck out next to each other: each part in its own name.
                edges = [item.start]
                for size, _, _ in item.struck:
                    edges.append(edges[-1] + size)
                ok = all(output.deleted_by(item.para_key, who, a, b) for (_, who, _), a, b in zip(item.struck, edges, edges[1:]))
            if ok and item.text:
                ok = output.inserted(item.para_key, item.author, item.end if item.start != item.end else item.start, item.text)
            ok = ok and all(output.noted(NoteInsert(item.input, item.story, item.para_key, item.end, note, note.author or item.author, None))
                            for _, note in item.notes)
            if ok and item.text and item.link is not None:
                ok = output.linked(item)
            if not ok:
                failed(item, apply_edits(paras[item.para_key].text, [item]))
    for collision in plan.collisions:
        members = collision.members
        if members and isinstance(members[0], ParaInsert):
            missing = [m for m in members if not take_insert(m)]
            for member in missing:
                failed(member, member.text)
            continue
        text = paras[collision.para_key].text
        rows = collision_versions(collision, text)
        # Where one person deleted the clause, the other's wording may be a paragraph of its own.
        apart = collision.para_key in output.paragraphs_gone
        # A note about a header, footer or footnote sits in the body, so look for its words.
        ok = collision.para_key in output.noted_paragraphs if collision.story == "body" and not apart else any(
            all(f'{author}: "{version}"' in note if version else f"{author}: deleted it" in note or f"{author}: moved it" in note for author, version in rows) for note in output.notes)
        if collision.start != collision.end:
            ok = ok and output.deleted_by(collision.para_key, collision_deleter(rows), collision.start, collision.end)
        at = collision.end if collision.start != collision.end else collision.start
        ok = ok and all(not version or (take_paragraph(collision.story, author, version) if apart else output.inserted(collision.para_key, author, at, version))
                        for author, version in rows)
        if not ok:
            for member in members:
                versions = dict(rows)
                failed(member, versions.get(member.author) or text)
    out.extend(_round_trip(output, plan, current, copies, {item for item, _ in out}))
    return out


def verify(output_raw, plan, current_raw, copies=None):
    return [unplaced for _, unplaced in failures(output_raw, plan, current_raw, copies) if unplaced is not None]


def remove_failed(plan, failed):
    """Move failed items out of the plan and into its unplaced list."""
    items = [item for item, _ in failed]
    plan.placed = [item for item in plan.placed if item not in items]
    kept = []
    for collision in plan.collisions:
        if not any(member in items for member in collision.members):
            kept.append(collision)
            continue
        if collision.members and isinstance(collision.members[0], ParaInsert):
            # New paragraphs at one place: the ones that passed still go in.
            rest = [member for member in collision.members if member not in items]
            if len(rest) > 1:
                kept.append(replace(collision, members=rest))
            else:
                plan.placed = list(plan.placed) + rest
    plan.collisions = kept
    plan.unplaced = list(plan.unplaced) + [unplaced for _, unplaced in failed if unplaced is not None]


__all__ = ["failures", "verify", "remove_failed", "Collision"]
