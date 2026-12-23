"""Run the demo, listen on a microphone or preview Windows desktop clicks."""

import argparse
import asyncio
from contextlib import suppress

from .engine import Agent
from .speech import LABELS, microphone, replay, samples
from .surfaces import Windows, browser


def panel(agent, source):
    recent = []
    for r in agent.recent:
        recent.append(
            [
                r.label or "—",
                r.status,
                f"{r.ms:.0f} ms" if r.status == "Clicked" else "—",
            ]
        )
    last = next((round(r.ms) for r in agent.recent if r.status == "Clicked"), None)
    counts = agent.stats
    return {
        "source": source,
        "text": agent.transcript,
        "status": agent.status,
        "rms": agent.rms,
        "recent": recent,
        "ms": last,
        "stats": f"{counts['frames']} frames   /   {counts['ocr']} OCR scans   /   {counts['checks']} checks",
    }


async def display(agent, source):
    page = agent.surface.page
    while not page.is_closed():
        agent.check()
        await page.evaluate("s=>window.display(s)", panel(agent, source))
        await asyncio.sleep(0.06)


async def log(agent):
    while True:
        r = await agent.results.get()
        print(
            f"{r.intent.text or '(unrecognized)':32} {r.status:16} {r.ms:.0f} ms after speech",
            flush=True,
        )


async def listen(agent):
    task = asyncio.create_task(microphone(agent))
    try:
        while not task.done():
            agent.check()
            if isinstance(agent.surface, Windows):
                if agent.surface.stopped():
                    break
            elif agent.surface.page.is_closed():
                break
            await asyncio.sleep(0.03)
        if task.done():
            await task
    finally:
        agent.invalidate()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def run(surface, args):
    agent = Agent(
        surface,
        labels=args.labels,
        threshold=args.threshold,
        adaptive=not args.fixed,
        fps=args.fps,
    ).start()
    tasks = [asyncio.create_task(log(agent))]
    try:
        if not args.region:
            tasks.append(
                asyncio.create_task(
                    display(agent, "MICROPHONE" if args.mic else "AUDIO REPLAY")
                )
            )
        if args.mic:
            print(
                "Listening. Say click plus one of:", ", ".join(args.labels), flush=True
            )
            await listen(agent)
        else:
            await replay(agent, samples())
            await asyncio.sleep(0.5)
            print("Browser received:", await surface.page.evaluate("window.clicks"))
            if args.hold:
                while not surface.page.is_closed():
                    agent.check()
                    await asyncio.sleep(0.2)
        for t in tasks:
            if t.done():
                await t
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await agent.close()


async def main(args):
    if args.region:
        print(
            "Select your target window within five seconds. Hold Escape or change focus to stop.",
            flush=True,
        )
        print(
            "REAL LEFT CLICKS ENABLED"
            if args.arm
            else "Preview only. No mouse events.",
            flush=True,
        )
        await asyncio.sleep(5)
        await run(Windows(args.region, args.arm), args)
    else:
        from playwright.async_api import Error

        async with browser(args.headless) as s:
            try:
                await run(s, args)
            except Error:
                if not s.page.is_closed():
                    raise


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--mic",
        action="store_true",
        help="Listen on the default microphone instead of replaying the WAV",
    )
    p.add_argument(
        "--hold", action="store_true", help="Keep dashboard open after replay"
    )
    p.add_argument("--headless", action="store_true")
    p.add_argument(
        "--region",
        type=int,
        nargs=4,
        metavar=("X", "Y", "W", "H"),
        help="Windows only, use primary screen pixels",
    )
    p.add_argument(
        "--labels",
        nargs="+",
        help="Single lowercase English words to recognize in a Windows region",
    )
    p.add_argument(
        "--arm",
        action="store_true",
        help="Allow real Windows clicks in the selected region",
    )
    p.add_argument(
        "--threshold",
        type=int,
        default=110,
        help="Speech onset threshold in PCM RMS units",
    )
    p.add_argument("--fps", type=int, default=30)
    p.add_argument(
        "--fixed", action="store_true", help="Always wait for 480 ms of silence"
    )
    args = p.parse_args()
    if args.arm and not args.region:
        p.error("Use --arm only with --region.")
    if args.region and (not args.mic or not args.labels):
        p.error("--region requires --mic and --labels.")
    if args.labels and not args.region:
        p.error("Use --labels only with --region.")
    if not (1 <= args.fps <= 60 and 1 <= args.threshold <= 30000):
        p.error("Use fps 1–60 and threshold 1–30000.")
    if args.headless and (args.mic or args.hold):
        p.error("Use --headless with replay only.")
    if args.region and args.fps == 30:
        args.fps = 10
    args.labels = tuple(args.labels or LABELS)
    try:
        asyncio.run(main(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    cli()
