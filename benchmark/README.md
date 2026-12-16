# Contract merge benchmark

Twenty fictional agreements, 5 to 65 pages. The task: merge every marked-up copy into the current version.

**One version out (agreements 1 and 11 to 20).** This is the usual case, and it holds about two thirds of the planted changes. One version goes to five to nine specialists (tax, employment, data protection, insurance and so on) and everything that comes back has to be worked in. Specialists keep mostly to their own clauses and comment more than they edit. They answer the sender's questions, explain their edits in comments and leave bracketed drafting notes. They meet on the clauses everybody cares about, so clashes can have three sides. Some only comment, some send back an unchanged copy, and some mark up a colleague's copy. In two agreements the sender kept drafting in the meantime.

**Several versions out (agreements 2 to 10).** Two to five people send back copies of different versions, some old.

In both, some people track changes, some just type and some do both. Four copies were re-saved in another program. People also move and delete clauses (tracked moves are written as Word writes them), and change table rows, footnotes, links, text boxes and formatting.

Every change is planted, so the right answer is known. All names and wording are invented. A different `--seed` gives a new set of changes.

## Run it

From the repository root, after `pip install -e '.[dev]'`. LibreOffice (`soffice`) is needed for the four re-saved copies.

```
python -m benchmark.build WORK --seed 1
python -m benchmark.run WORK --tool foldin
python -m benchmark.run WORK --tool docxodus --python PYTHON_WITH_DOCX_SCALPEL
```

To score any other tool, write `WORK/outputs/NAME/<agreement>/merged.docx` (and `report.json`, if it makes one) and run with `--tool NAME`. Give the tool only `WORK/inputs`: `WORK/truth` holds the answers.

To try an AI model with no merge tool (this uses your own signed-in `claude` or `codex` command, and costs money or quota):

```
python -m benchmark.ai WORK --model claude --python PYTHON_WITH_LXML_AND_PYTHON_DOCX
python -m benchmark.run WORK --tool ai-claude
```

Keep `WORK` outside the repository. Don't commit what it produces.

## What is scored

The two situations are scored separately. Quote "one version" first.

Each planted change is one of:

- **kept**: a tracked change under the right name, in the right place. A joint name such as "Anne and Ben" counts for each person in it
- **reported**: not carried, but the reader is told who changed what
- **wrong name**: in the document, credited to somebody else
- **lost**: neither in the document nor reported

Each planted clash is **shown** (every wording is there and the people are named), **not pointed out** (every wording is there, but nobody is told they conflict) or **lost** (a wording is missing).

More counts:

- **damaged**: text of the current version that rejecting the changes does not give back
- **invented**: paragraphs with tracked changes that nobody made
- **doubled**: comments and new clauses that went in twice, as when two copies both hold them
- **needless**: the tool's own notes on paragraphs nobody changed
- **faults**: what the words alone don't show. Formatting or numbering of the current version that changed (**restyled**), new clauses and edited paragraphs that look different from the person's copy (**unlike the copy**), new words inside a cross-reference, where Word's next update wipes them (**inside a field**), changes that share an id (**same id**), and lost cross-reference targets (**bookmarks gone**)
- **asked**: how often Foldin couldn't tell which version a copy came from. It asks a person then, and the benchmark gives it the right answer

## Limits

- The same people wrote this benchmark and Foldin, and Foldin was improved using it. Quote results only from seeds that were not used while improving the engine.
- The agreements are generated. Real ones are messier in ways we haven't thought of.
- Docxodus expects every copy to be made from one document. Here many are not, which accounts for much of its damaged and invented count.
- An edit next to words that have changed since is shown as a clash over the whole phrase. The score can count it as a wrong name, because the phrase is longer than the planted edit. Read those cases before quoting the number.
- **unlike the copy** covers changes outside clashes, in copies that were not re-saved in another program.
- The score reads the file. It does not check that Microsoft Word opens it.
