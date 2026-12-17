---
name: foldin
description: Merge several marked-up Word (.docx) copies of one document into a single file with real tracked changes, and explain the clashes. Use when somebody has received edited, commented or redlined copies back from different people and wants them combined, consolidated or merged, or asks who changed what across copies.
license: MIT
compatibility: Needs a shell and Python 3.12 or later. Installing needs access to PyPI.
---

# Foldin

`foldin` merges returned Word copies onto the current version of a document. It is deterministic and works offline. Never merge the copies by hand or rewrite the Word file yourself: use the command, then explain its report.

## Before you start

Run `foldin --version`. If it is missing, ask before installing: `pip install git+https://github.com/thepranky/foldin`.

Work out, from the files or by asking:

1. The **current version**: the document everything should be merged onto.
2. The **copies** that came back, and **who** sent each one.
3. Any **earlier versions** a copy might have been made from.

Check each person's name with the user instead of guessing it from a file name. It goes on their changes.

## Merge

```
foldin merge CURRENT.docx "COPY 1.docx:Anne Lee" COPY2.docx:Ben --version EARLIER.docx --out merged.docx
```

- Always give the name after the colon. Without one, the file name is used as the person's name.
- Repeat `--version` for each earlier version. Versions need different file names; copies don't.
- `--out` must be a new file.

| Exit code | Meaning |
|---|---|
| 0 | Merged, with nothing to settle |
| 1 | Merged, but there are clashes or changes it couldn't place |
| 2 | Not merged. The error is on stderr as JSON, and names the file at fault where there is one |

On `ambiguous_base`, show the user the candidates and ask which version that copy was made from. Then add `--base COPY=VERSION`, with both written as you typed them in the command. Don't choose for them.

## Report back

The report is JSON on stdout. Tell the user, in this order:

1. **Clashes** (`collisions`). For each:
   - where it is: quote the start of `paragraph`
   - what each person wrote: `wordings`. A `text` of null means they deleted it
   - how to settle it: follow `note`, which is also the comment in the document. The steps differ from clash to clash, so pass on that note's own instruction and never a general rule.
   - If `against_current` is true, the person worked from an older version and the text has changed since. `snippet` is what the current version says.
2. **Changes it couldn't place** (`unplaced`): who (`authors`), what kind (`reason`), the words (`snippet`) and where (`paragraph`). Somebody has to make these by hand.
3. **What was left alone** (in each of `inputs`, when not 0):
   - `comments_resolved` and `comments_removed`: comments this person resolved or deleted, which are still open in the merged file
   - `spacing`: paragraphs where they changed only spaces, tabs or line breaks, which were not carried
4. **What went in** for each person: `placed`, not counting clashes, and `comments_added`, the new comments and replies. `duplicates` were already there or made by somebody else too. Check `base_version_id`, the version Foldin took the copy to be made from.

Don't pick a side in a clash, and don't accept or reject changes unless asked. If the user wants a view, give it separately from the report. Remind them to read the merged document before relying on it.

## One copy only

`foldin changes BASE.docx COPY.docx --author Anne` lists what one copy changed, including edits made without Track Changes. Each row has the `paragraph` it is in and the `old` and `new` words.
