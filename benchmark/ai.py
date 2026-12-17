"""Give an AI model the same files and no merge tool, in a folder that holds nothing else.

    python -m benchmark.ai WORK --model claude|chatgpt --python PYTHON_WITH_LXML [--cases 01,04] [--jobs 3]

This uses your own signed-in ``claude`` or ``codex`` command and counts against that account.
Score the result with ``python -m benchmark.run WORK --tool ai-claude``.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROMPT = (Path(__file__).parent / "ai_prompt.md").read_text(encoding="utf-8")


def command(model, folder, name):
    if model == "claude":
        return ["claude", "-p", "--model", name or "claude-opus-5-5", "--setting-sources", "", "--strict-mcp-config", "--allowedTools", "Bash,Read,Write,Edit",
                "--max-budget-usd", "8", "--output-format", "stream-json", "--verbose"]
    return ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--json", "-s", "workspace-write", "-C", str(folder), "-m", name or "gpt-6.1-sol", "-c", 'model_reasoning_effort="high"', "-"]


def one(work, model, case, python, name, limit):
    truth = json.loads((work / "truth" / f"{case}.json").read_text(encoding="utf-8"))
    out = work / "outputs" / f"ai-{model}" / case
    folder = work / "ai" / model / case
    if (out / "merged.docx").exists():
        return f"{case}: already done"
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(work / "inputs" / case, folder)
    prompt = PROMPT.format(current=truth["current"], versions=", ".join(f"`{v}`" for v in truth["versions"]), pending=truth["pending_author"], python=python,
                           copies="\n".join(f"  - `{c['file']}` from {c['person']}" for c in truth["copies"]))
    out.mkdir(parents=True, exist_ok=True)
    started, ended = time.monotonic(), "finished"
    with open(out / "log.jsonl", "w", encoding="utf-8") as log:
        try:
            done = subprocess.run(command(model, folder, name), input=prompt, text=True, cwd=folder, stdout=log, stderr=subprocess.STDOUT, timeout=limit)
            ended = "finished" if done.returncode == 0 else f"exit {done.returncode}"
        except subprocess.TimeoutExpired:
            ended = "ran out of time"
    for file in ("merged.docx", "report.json"):
        if (folder / file).exists():
            shutil.copy(folder / file, out / file)
    minutes = round((time.monotonic() - started) / 60, 1)
    (out / "run.json").write_text(json.dumps({"minutes": minutes, "ended": ended}), encoding="utf-8")
    return f"{case}: {ended} after {minutes} min, {'has' if (out / 'merged.docx').exists() else 'NO'} merged.docx"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("--model", choices=["claude", "chatgpt"], required=True)
    parser.add_argument("--name", help="Exact model name, when not the default.")
    parser.add_argument("--python", required=True)
    parser.add_argument("--cases", default="")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--minutes", type=int, default=40)
    args = parser.parse_args()
    wanted = [c for c in args.cases.split(",") if c]
    cases = [p.stem for p in sorted((args.work / "truth").glob("*.json")) if not wanted or p.stem[:2] in wanted]
    with ThreadPoolExecutor(args.jobs) as pool:
        for line in pool.map(lambda c: one(args.work.resolve(), args.model, c, args.python, args.name, args.minutes * 60), cases):
            print(line, flush=True)


if __name__ == "__main__":
    main()
