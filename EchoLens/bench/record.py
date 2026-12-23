"""Record a real browser run and a fault injection, then mux the exact input WAV."""

import asyncio
import base64
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter as clock

from echolens.__main__ import display
from echolens.engine import Agent
from echolens.speech import FIXTURE, replay, samples
from echolens.surfaces import browser

from .run import EXPECTED

HERE = Path(__file__).resolve().parent
FPS = 20
INTRO = 6
RUN = 20
RACE = 7
FINAL = 9


async def record_frames(surface, start, duration, directory):
    frames = []
    while clock() < start + duration:
        t = clock()
        async with surface.capture_lock:
            jpg = await surface.session.send(
                "Page.captureScreenshot", {"format": "jpeg", "quality": 95}
            )
        index = max(0, round((clock() - start) * FPS))
        name = f"frame_{len(frames):04}.jpg"
        (directory / name).write_bytes(base64.b64decode(jpg["data"]))
        frames.append((index, name))
        await asyncio.sleep(max(0, 0.064 - (clock() - t)))
    return frames


async def render(folder):
    async with browser(True) as s:
        title = await s.page.context.new_page()
        await title.goto((HERE / "title.html").as_uri())

        async def still(name):
            await title.screenshot(path=folder / name, type="jpeg", quality=97)

        await still("intro.jpg")
        await title.evaluate(
            "data=>window.report(data)",
            json.loads((HERE / "results" / "summary.json").read_text())["summary"],
        )
        await still("report.jpg")
        await title.close()
        agent = Agent(s).start()
        ui = asyncio.create_task(display(agent, "AUDIO REPLAY"))
        try:
            await asyncio.wait_for(agent.snapshot(), 4)
            start = clock()
            pcm = samples()
            frames = asyncio.create_task(record_frames(s, start, RUN + RACE, folder))
            await replay(agent, pcm, start)
            await asyncio.sleep(max(0, start + RUN - clock()))
            log = await s.page.evaluate("window.clicks.slice()")
            if log != list(EXPECTED):
                raise RuntimeError(f"Unexpected click log {log}")
            ui.cancel()
            await asyncio.gather(ui, return_exceptions=True)
            await s.page.evaluate("""()=>{
                document.querySelector('h1').textContent='What if a button moves?';
                document.querySelector('article').innerHTML='<p class="kicker">CONTROLLED TEST &nbsp; / &nbsp; LAYOUT CHANGE</p><h2 style="font-size:32px;letter-spacing:-1px">We will swap the button order.</h2><p style="font-size:23px;line-height:1.45">The next command targets Weekly. We move it after OCR finds the button and before the final click check.</p><p style="font-size:24px;color:#166749;font-weight:bold" id="verdict">Waiting for the command…</p>';
            }""")
            ui = asyncio.create_task(display(agent, "RACE TEST"))
            original = agent.dispatch

            async def rearrange(plan):
                await s.page.evaluate(
                    "document.querySelector('nav').style.flexDirection='row-reverse'"
                )
                result = await original(plan)
                if result.status != "Screen changed":
                    raise RuntimeError("Expected rejection")
                await s.page.evaluate("""()=>{
                    document.getElementById("verdict").textContent="Blocked. The click count stayed at eight.";
                }""")
                return result

            agent.dispatch = rearrange
            await replay(agent, pcm[:100], start + RUN + 1.7)
            captured = await frames
            agent.check()
            if (
                await s.page.evaluate("window.clicks") != log
                or agent.stats["Screen changed"] != 1
            ):
                raise RuntimeError("Guard test failed")
            print("Confirmed browser clicks", log, "and one rejected stale plan")
        finally:
            ui.cancel()
            await asyncio.gather(ui, return_exceptions=True)
            await agent.close()
    # Select the last observation at each output timestamp. Keep wall-clock timing.
    names = ["intro.jpg"] * (INTRO * FPS)
    n = 0
    for i in range((RUN + RACE) * FPS):
        while n + 1 < len(captured) and captured[n + 1][0] <= i:
            n += 1
        names.append(captured[n][1])
    return names + ["report.jpg"] * (FINAL * FPS)


def make(destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        names = asyncio.run(render(folder))
        delay = INTRO * 1000
        audio = f"[1:a]adelay={delay}:all=1[a];[2:a]adelay={delay + RUN * 1000 + 1700}:all=1[b];[a][b]amix=inputs=2:normalize=0,apad[out]"
        args = [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "image2pipe",
            "-framerate",
            str(FPS),
            "-vcodec",
            "mjpeg",
            "-i",
            "-",
            "-i",
            str(FIXTURE),
            "-t",
            "2",
            "-i",
            str(FIXTURE),
            "-filter_complex",
            audio,
            "-map",
            "0:v",
            "-map",
            "[out]",
            "-t",
            str(len(names) / FPS),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(destination),
        ]
        with subprocess.Popen(args, stdin=subprocess.PIPE) as proc:
            for name in names:
                proc.stdin.write((folder / name).read_bytes())
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError("Video encoding failed")


if __name__ == "__main__":
    make(Path(sys.argv[1] if len(sys.argv) > 1 else "EchoLens-Demo.mp4"))
