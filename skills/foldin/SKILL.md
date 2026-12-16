---
name: foldin
description: Merge several marked-up Word (.docx) copies of one document into a single file with real tracked changes, and explain the clashes. Use when somebody has received edited, commented or redlined copies back from different people and wants them combined, consolidated or merged, or asks who changed what across copies.
---

# Foldin

`foldin` merges returned Word copies onto the current version of a document. It is deterministic. Never merge the copies by hand or rewrite the Word file yourself: use the command, then explain its report.

## Before you start

Run `foldin --help`. If it is missing, ask before installing: `pip install git+https://github.com/thepranky/foldin` (Python 3.12 or later).

Work out, from the files or by asking:

1. The **current version**: the document everything should be merged onto.
2. The **copies** that came back, and **who** sent each one.
3. Any **earlier versions** a copy might have been made from.

Don't guess a person's name from a file name without checking it with the user. It goes on their changes.

## Merge

```
foldin merge CURRENT.docx COPY1.docx:Anne COPY2.docx:Ben --version EARLIER.docx --out merged.docx
```

- Repeat `--version` for each earlier version. Give every version and copy a different file name.
- Write to a new file. Never use an input as `--out`.

| Exit code | Meaning |
|---|---|
| 0 | Everything went in cleanly |
| 1 | Merged, but there are clashes or changes it couldn't place |
| 2 | Nothing was written; the error is on stderr as JSON |

On `ambiguous_base`, ask the user which version that copy was made from, then add `--base COPY.docx=VERSION.docx`. Don't choose for them.

## Report back

The JSON report has `inputs`, `collisions` and `unplaced`. Tell the user, in this order:

1. How many clashes there are. For each: where it is, who is involved and what each person wrote. The wordings are in the "Foldin" comments in the merged file.
2. Every entry in `unplaced`: who changed what, and that they need to make that change themselves.
3. What went in from each person. `placed` doesn't include clashes. `duplicates` are changes already there or made by somebody else too.

Don't pick a side in a clash, and don't accept or reject changes unless asked. If the user wants a view, give it separately from the report.

In Word: accept the shared deletion, accept the wording they want, reject the other, then delete the comment.

## One copy only

`foldin changes BASE.docx COPY.docx` lists what one copy changed, including edits made without Track Changes.
