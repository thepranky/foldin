You are merging marked-up copies of a contract. Everything you need is in this folder.

- `{current}` is the current version of the agreement.
- `{versions}` are all its saved versions, oldest first.
- These people sent back a copy. Nobody recorded which saved version each copy was made from, and some are older than the current one. Some people used Track Changes, some just typed, and some did both. A copy may hold tracked changes by somebody else:
{copies}

Write `merged.docx`: the current version, with everyone's changes merged into it as real Word tracked changes.

1. Each change is tracked under the name of the person who made it. Typed changes belong to the person who sent the copy. Tracked changes keep the name already on them.
2. Rejecting every new tracked change must give back the current version exactly. Tracked changes by "{pending}" that are already open in the current version stay open.
3. A copy made from an older version must not undo what has changed since. Only bring in what that person changed.
4. Keep every new comment, with its author, on the same text. Keep replies as replies. Some people marked up a colleague's copy, so the same comment or change can be in two files. It goes in once, under the person who made it.
5. When two people changed the same words differently, or somebody changed words that have changed since, or two people added different new clauses at the same place, include every version as tracked changes and add a comment by "Merge" on that paragraph that names the people and quotes each person's wording.
6. Nothing may be lost silently. This includes formatting, indents, table rows, footnotes, links, text boxes and headers. If you can't carry a change, say so in a comment by "Merge" on that paragraph, with the person's name, the kind of change and the new wording.

Also write `report.json`: {{"clashes": [{{"people": [], "paragraph": "", "wording": []}}], "not_carried": [{{"person": "", "kind": "", "paragraph": "", "wording": ""}}]}}

The result is scored automatically on all six points, so check your own work before you finish. Use the Python at `{python}`, which has lxml and python-docx. Work only inside this folder, don't install anything, and don't use the internet.
