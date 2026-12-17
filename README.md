<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/thepranky/foldin/main/assets/logo-dark.svg">
    <img src="https://raw.githubusercontent.com/thepranky/foldin/main/assets/logo.svg" alt="Foldin: scrambled eggs in a pan" width="180">
  </picture>
</p>

# Foldin

You send a Word document to six people. Six marked-up copies come back. Foldin folds them into one document, as real tracked changes under each person's name.

- **Finds the version each copy was made from**, so an old copy doesn't undo later changes.
- **Works with or without Track Changes.** If somebody just typed, Foldin works out what they changed.
- **Shows every clash.** When two people change the same words, both wordings go in, with a comment saying who wrote what.
- **Tells you what it couldn't do.** A change it can't carry is named in a comment and in the report.
- **Uses no AI.** The same files always give the same result, and nothing leaves your machine.

## Use it

Python 3.12 or later.

```
pip install git+https://github.com/thepranky/foldin
```

```
foldin merge current.docx anne.docx:Anne ben.docx:Ben --version v1.docx --out merged.docx
```

`current.docx` is the latest version. Give each copy as `FILE:NAME`. Add `--version` for every earlier version a copy might have been made from.

The command prints a report. It exits with 0 when everything went in cleanly, 1 when a person needs to look at something, and 2 on an error. If it can't tell which version a copy came from, it stops and lists the candidates. Answer with `--base anne.docx=v1.docx`.

`--out` is never allowed to be one of the files being merged.

`foldin changes v1.docx anne.docx` lists what one copy changed, with the words before and after.

### From Python

```python
from foldin import MergeInput, combine

result = combine(
    ("v2", current_bytes),
    [MergeInput("anne.docx", anne_bytes, "Anne"), MergeInput("ben.docx", ben_bytes, "Ben")],
    {"v1": v1_bytes, "v2": current_bytes},
    when="2026-12-01T09:00:00Z",
)
result.docx    # the merged file
result.report  # what went in, what clashed, what couldn't be placed
```

### From an AI agent

[The Foldin skill](https://github.com/thepranky/foldin/blob/main/skills/foldin/SKILL.md) tells an agent how to run a merge and talk you through the clashes. It follows the [Agent Skills](https://agentskills.io) format, so the same folder works in Claude, Codex and other agents that can run commands.

- **Claude Code:** `/plugin marketplace add thepranky/foldin`, then `/plugin install foldin@foldin`
- **Codex:** `$skill-installer install https://github.com/thepranky/foldin/tree/main/skills/foldin`
- **Anything else:** copy `skills/foldin` into your agent's skills folder.

## What a clash looks like

The clause says 30 days. Anne wrote 60 and Ben wrote 45. The merged file has:

> Payment is due within ~~30~~ **60** **45** days of the invoice.

- 30 is struck out by "Anne and Ben", so rejecting Anne's changes doesn't disturb Ben's.
- 60 is inserted by Anne, and 45 by Ben.
- A comment from "Foldin" says:

> Anne and Ben changed this text differently. Accept the deletion, accept the wording you want and reject the other.
> Anne: "60"
> Ben: "45"

Use `--signed` (or `signed=`) to put another name on these comments. Keep the same name from one merge to the next: it is how Foldin recognises its own.

## What it carries

Words, comments and replies, formatting, indents, spacing, styles, list levels, new and deleted clauses, table rows and tables, footnotes, endnotes, and text boxes. Clause numbers and cross-reference fields are left working.

## How well it works

[The benchmark](https://github.com/thepranky/foldin/blob/main/benchmark/README.md) builds fictional agreements of 5 to 65 pages with planted changes, so the right answer is known. On 100 agreements that were not used while building Foldin (seeds 311 to 315):

| | One version sent out | Several versions out |
|---|---|---|
| Agreements | 55 | 45 |
| Changes merged under the right name | 7,523 of 7,536 | 3,463 of 3,547 |
| Reported instead | 8 | 74 |
| Scored as the wrong name | 5 | 10 |
| Lost | 0 | 0 |
| Clashes shown | 460 of 460 | 630 of 630 |

"Wrong name" counts edits next to words that had changed since, or that a colleague also changed, where the tracked change covers more than the planted words.

The same people wrote Foldin and the benchmark, and the agreements are generated. Real ones are messier.

## Limits

- **It hasn't been tested in Microsoft Word itself.** The tests check the file's structure and open it in LibreOffice. Please report any file Word complains about.
- `.docx` only, and no macros.
- Comments that a copy resolved or deleted stay as they were. The report counts them (`comments_resolved`, `comments_removed`), and no comment is added to the document. The same goes for changes to nothing but spaces, tabs or line breaks (`spacing`).
- Images, equations, page setup, table columns, style definitions and new text boxes are reported, not carried. So is joining two clauses into one.
- A style or list that the current version doesn't have is reported, not added.
- A clause moved with Track Changes goes in as a deletion and an insertion. If people move it to different places, it is in each of them, with a comment.
- A new clause that the current version already has in a different place is offered again, as a tracked insertion.
- If a copy and the current version both moved clauses, a new clause beside one of them may land on its other side.
- In a clash, each wording goes in without its own links or footnotes. Those are reported.
- A comment on a new clause sits at the end of the clause before it.
- A comment moved to other words stays where it was, and a link inside a new comment becomes plain text.
- Formatting changed only for Arabic, Hebrew or East Asian text, such as its own bold or font, is not noticed.
- If two people add the same new clauses in a different order, the first person's order is used.
- A new clause where the current version added a different one is shown as a clash, but not always at the start of a table or cell, or when the current version's new clause repeats words found elsewhere.
- In one copy, deletions by two people that touch each other go in under the first person's name.
- If two earlier versions have the same words and differ only in links or formatting, Foldin asks which one a copy was made from.
- A very long paragraph that repeats the same words, such as a schedule of several hundred items, can take half a minute.
- A new clause placed first in the second of two adjacent content controls goes to the end of the first.

Read the merged document before you rely on it.

## Develop

```
pip install -e '.[dev]'
python -m unittest discover -s tests -t .
ruff check .
```

Some tests need LibreOffice (`soffice`) and are skipped without it. Use invented documents only: never attach a real agreement to an issue or a test.

## Licence

[MIT](https://github.com/thepranky/foldin/blob/main/LICENSE)
