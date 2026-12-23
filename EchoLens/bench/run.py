"""Real-time WAV -> browser. In a clean shell: python -m bench.run"""

import argparse
import asyncio
import csv
import json
import math
import os
import platform
import statistics as st
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from time import perf_counter as clock

from echolens.engine import Agent
from echolens.speech import replay, samples
from echolens.surfaces import browser

EXPECTED = (
    "weekly",
    "monthly",
    "daily",
    "compare",
    "monthly",
    "reset",
    "weekly",
    "daily",
)
# Seconds from the start of commands.wav. Independent of the detector's decisions.
# First and last 20 ms blocks at RMS >= 110, manually grouped by utterance.
REF = (
    (0.48, 1.28),
    (2.66, 3.46),
    (4.86, 5.72),
    (7.08, 7.92),
    (9.26, 11.32),
    (12.56, 13.48),
    (14.78, 15.64),
    (17, 17.84),
)
MODES = ("sequential", "concurrent-fixed", "concurrent")


def ms(t):
    return round(1000 * t, 3)


def summarize(rows):
    out = {}
    for mode in MODES:
        group = [row for row in rows if row["mode"] == mode]
        good = [row for row in group if row["correct"]]
        summary = {
            "trials": len(group),
            "correct": len(good),
            "under_1s": sum(0 <= row["end_ms"] < 1000 for row in good),
        }
        if good:
            for key in (
                "end_ms",
                "onset_ms",
                "endpoint_ms",
                "finalize_ms",
                "plan_ms",
                "dispatch_ms",
            ):
                vals = sorted(row[key] for row in good)
                summary[key] = {
                    "median": round(st.median(vals), 2),
                    "p95": vals[math.ceil(0.95 * len(vals)) - 1],
                    "max": max(vals),
                }
        out[mode] = summary
    return out


async def run_one(s, mode, rep, pcm):
    await s.page.reload()
    await s.page.evaluate("document.fonts.ready")
    agent = Agent(
        s, sequential=mode == "sequential", adaptive=mode == "concurrent"
    ).start()
    try:
        # Startup excluded. Both modes get the same quiet settling period.
        await asyncio.sleep(0.5)
        start = clock()
        await replay(agent, pcm, start)
        await asyncio.sleep(0.15)
        agent.check()
        elapsed = clock() - start
        logged = await s.page.evaluate("window.clicks.slice()")
        results = []
        while not agent.results.empty():
            results.append(agent.results.get_nowait())
        observed = [r.label for r in results if r.status == "Clicked"]
        match = logged == observed
        rows = []
        for j, ((begin, end), label) in enumerate(zip(REF, EXPECTED), 1):
            candidates = [
                r for r in results if begin - 0.1 <= r.intent.onset - start < end + 0.05
            ]
            row = {
                "repeat": rep,
                "mode": mode,
                "trial": j,
                "expected": label,
                "recognized": "",
                "actual": "",
                "status": "Missing",
                "correct": False,
                "end_ms": None,
                "onset_ms": None,
                "endpoint_ms": None,
                "finalize_ms": None,
                "plan_ms": None,
                "dispatch_ms": None,
            }
            if len(candidates) == 1:
                r = candidates[0]
                i = r.intent
                row.update(
                    recognized=i.text,
                    actual=r.label,
                    status=r.status,
                    correct=match
                    and r.status == "Clicked"
                    and r.label == label
                    and r.finished >= start + end,
                    end_ms=ms(r.finished - start - end),
                    onset_ms=ms(r.finished - start - begin),
                    endpoint_ms=ms(i.endpoint - start - end),
                    finalize_ms=ms(i.ready - i.endpoint),
                    plan_ms=ms(r.planned - i.ready),
                    dispatch_ms=ms(r.finished - r.planned),
                )
            elif candidates:
                row["status"] = "Multiple results"
            rows.append(row)
        metrics = {
            "repeat": rep,
            "mode": mode,
            "seconds": round(elapsed, 3),
            "counts": dict(agent.stats),
            "clicks": logged,
            "exact_sequence": logged == list(EXPECTED),
            "events": len(results),
        }
        return rows, metrics
    finally:
        await agent.close()


async def main(args):
    path = args.out
    path.mkdir(exist_ok=True, parents=True)
    pcm = samples()
    rows = []
    runs = []
    async with browser(True) as s:
        environment = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "chromium": await s.page.evaluate("navigator.userAgent"),
            "packages": {
                k: version(k) for k in ("pocketsphinx", "Pillow", "playwright")
            },
            "tesseract": (
                await asyncio.to_thread(
                    subprocess.check_output,
                    [os.getenv("TESSERACT_CMD", "tesseract"), "--version"],
                    text=True,
                )
            ).splitlines()[0],
        }
        for n in range(args.repeats):
            for mode in MODES[n % 3 :] + MODES[: n % 3]:
                group, metrics = await run_one(s, mode, n + 1, pcm)
                print(metrics, flush=True)
                rows.extend(group)
                runs.append(metrics)
                with (path / "trials.csv").open("w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(
                        f, fieldnames=rows[0].keys(), lineterminator="\n"
                    )
                    writer.writeheader()
                    writer.writerows(rows)
                data = {
                    "environment": environment,
                    "runs": runs,
                    "summary": summarize(rows),
                }
                (path / "summary.json").write_text(
                    json.dumps(data, indent=2) + "\n", encoding="utf-8"
                )
    print(json.dumps(data["summary"], indent=2))
    if not all(r["correct"] for r in rows) or not all(
        r["exact_sequence"] for r in runs
    ):
        sys.exit(1)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--out", type=Path, default=Path("runs/bench"))
    args = p.parse_args()
    if args.repeats < 1:
        p.error("repeats must be positive")
    asyncio.run(main(args))
