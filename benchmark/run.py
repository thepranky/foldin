"""Run merge tools over the built benchmark and score them.

    python -m benchmark.run WORK --tool foldin
    python -m benchmark.run WORK --tool docxodus --python PATH_TO_PYTHON_WITH_DOCX_SCALPEL
    python -m benchmark.run WORK --tool NAME      # only score WORK/outputs/NAME/<case>/merged.docx
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import zipfile
from collections import Counter
from pathlib import Path

from benchmark.score import score

WHEN = "2026-12-01T09:00:00Z"
DOCXODUS = """
import json, sys, docx_scalpel as d
job = json.load(sys.stdin); read = lambda p: open(p, "rb").read()
people = [d.DocxDiffReviewer(read(p), a) for p, a in job["copies"]]
settings = d.DocxDiffConsolidateSettings(conflict_resolution=d.ConflictResolution.STACK_ALL)
open(job["out"], "wb").write(d.docx_diff_consolidate(read(job["current"]), people, settings))
rows = d.docx_diff_get_conflicts(read(job["current"]), people, settings)
json.dump({"clashes": [{"people": [c.author for c in r.competitors], "wording": [str(c) for c in r.competitors]} for r in rows]}, open(job["report"], "w", encoding="utf-8"))
"""


def foldin(folder, truth, out, _):
    from foldin import AmbiguousBase, MergeInput, combine

    read = lambda name: (folder / name).read_bytes()  # noqa: E731
    versions = {name: read(name) for name in truth["versions"]}
    inputs = [MergeInput(c["file"], read(c["file"]), c["person"]) for c in truth["copies"]]
    asked = 0
    while True:
        try:
            result = combine((truth["current"], read(truth["current"])), inputs, versions, when=WHEN)
            break
        except AmbiguousBase as question:  # Foldin asks a person; the benchmark answers truthfully and counts the question
            asked += 1
            at = question.details["input"]
            inputs[at] = MergeInput(inputs[at].name, inputs[at].raw, inputs[at].author, truth["copies"][at]["base"] + ".docx")
    right = sum(row["base_version_id"] == c["base"] + ".docx" for row, c in zip(result.report["inputs"], truth["copies"]))
    (out / "merged.docx").write_bytes(result.docx)
    (out / "report.json").write_text(json.dumps(result.report, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"bases_right": right, "asked": asked}


def docxodus(folder, truth, out, python):
    job = {"current": str(folder / truth["current"]), "copies": [[str(folder / c["file"]), c["person"]] for c in truth["copies"]],
           "out": str(out / "merged.docx"), "report": str(out / "report.json")}
    subprocess.run([python, "-I", "-c", DOCXODUS], input=json.dumps(job), text=True, check=True, capture_output=True, timeout=900)
    return {}


TOOLS = {"foldin": foldin, "docxodus": docxodus}


def total(rows):
    changes, clashes, counts, faults = Counter(), Counter(), Counter(), Counter()
    for row in rows:
        changes.update(row["changes"])
        clashes.update(row["clashes"])
        faults.update(row["faults"])
        counts.update({k: row.get(k, 0) for k in ("damaged", "invented", "doubled", "needless", "asked", "bases_right")})
    return {"agreements": len(rows), "changes": dict(changes), "clashes": dict(clashes), **counts, "faults": dict(faults), "failed": sum(bool(r["error"]) for r in rows)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("--tool", required=True)
    parser.add_argument("--python", default="python3")
    args = parser.parse_args()
    rows = []
    for path in sorted((args.work / "truth").glob("*.json")):
        truth = json.loads(path.read_text(encoding="utf-8"))
        folder, out = args.work / "inputs" / truth["name"], args.work / "outputs" / args.tool / truth["name"]
        out.mkdir(parents=True, exist_ok=True)
        info, error, started = {}, None, time.monotonic()
        try:
            if args.tool in TOOLS:
                info = TOOLS[args.tool](folder, truth, out, args.python)
            seconds = time.monotonic() - started
            report = out / "report.json"
            result = score(truth, (folder / truth["current"]).read_bytes(), (out / "merged.docx").read_bytes(),
                           json.loads(report.read_text(encoding="utf-8")) if report.exists() else None,
                           {c["file"]: (folder / c["file"]).read_bytes() for c in truth["copies"]})
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, SyntaxError, subprocess.SubprocessError) as problem:
            error, seconds = f"{type(problem).__name__}: {problem}"[:300], time.monotonic() - started
            singles = [o for o in truth["ops"] if not o.get("clash")]
            result = {"changes": {"lost": len(singles)}, "clashes": {"lost": len({o["clash"] for o in truth["ops"] if o.get("clash")})}, "damaged": 0, "invented": 0, "needless": 0, "doubled": 0, "faults": {}}
        result.update(info, case=truth["name"], round=truth["round"], error=error, seconds=round(seconds, 2))
        (out / "score.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        rows.append(result)
        print(f"{truth['name']:32} changes {result['changes']}  clashes {result['clashes']}  damaged {result['damaged']}  invented {result['invented']}  needless notes {result['needless']}  doubled {result['doubled']}  faults {sum(result['faults'].values())}"
              f"  {result['seconds']}s {info or ''} {error or ''}")
    summary = {"tool": args.tool, **{kind: total([r for r in rows if r["round"] == kind]) for kind in ("one version", "several versions")}}
    (args.work / "outputs" / args.tool / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    for kind in ("one version", "several versions"):
        print(f"{kind}: {json.dumps(summary[kind])}")


if __name__ == "__main__":
    main()
