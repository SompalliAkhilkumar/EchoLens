"""PCM in, hypotheses out. No action is authorized by a partial transcript."""

from __future__ import annotations

import asyncio
import math
import re
import struct
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter as clock

from pocketsphinx import Decoder

RATE = 16000
BLOCK = 320
STEP = BLOCK / RATE
LABELS = ("daily", "weekly", "monthly", "compare", "reset")
FIXTURE = Path(__file__).with_name("assets") / "commands.wav"


def target(text, labels=LABELS):
    match = re.fullmatch(
        r"click ([a-z]+)(?: (?:no|actually) click ([a-z]+))?", text.lower().strip()
    )
    if not match or match[1] not in labels:
        return None
    final = match[2] or match[1]
    return final if final in labels else None


def decoder(labels):
    if not labels or any(not re.fullmatch("[a-z]{2,24}", x) for x in labels):
        raise ValueError("Supply a list of English words using lowercase letters.")
    model = Decoder(lm=None, loglevel="ERROR")
    unknown = [x for x in labels if model.lookup_word(x) is None]
    if unknown:
        raise ValueError(
            f"Missing pronunciation for {unknown}. Use words in the PocketSphinx dictionary."
        )
    model.add_jsgf_string(
        "labels",
        f"""#JSGF V1.0; grammar labels;
    <target> = {" | ".join(labels)};
    <cmd> = click <target>;
    public <main> = <cmd> [ (no | actually) <cmd> ] | cancel | stop;""",
    )
    model.activate_search("labels")
    return model


@dataclass(frozen=True)
class Intent:
    epoch: int
    text: str
    onset: float
    end: float
    endpoint: float
    ready: float


def level(raw):
    values = struct.unpack("<320h", raw)
    return math.sqrt(sum(x * x for x in values) / BLOCK)


class Listener:
    """Energy endpoint with optional shorter pauses for complete commands."""

    def __init__(
        self,
        model,
        on_start,
        on_partial,
        sequential=False,
        threshold=110,
        quiet=24,
        adaptive=True,
        labels=LABELS,
    ):
        self.model = model
        self.on_start = on_start
        self.on_partial = on_partial
        self.sequential = sequential
        self.threshold = threshold
        self.quiet = quiet
        self.adaptive = adaptive and not sequential
        self.labels = labels
        self.history = deque(maxlen=10)
        self.active = False
        self.suppress = False

    def reset(self):
        if self.active and not self.sequential:
            self.model.end_utt()
        self.history.clear()
        self.active = False
        self.suppress = True
        self.silent = 0

    def feed(self, raw, t):
        loud = level(raw) >= self.threshold
        if self.suppress:
            self.silent = 0 if loud else self.silent + 1
            if self.silent >= self.quiet:
                self.suppress = False
            return
        if not self.active:
            if not loud:
                self.history.append(raw)
                return
            self.epoch = self.on_start()
            self.onset = t - STEP
            self.previous = ""
            self.active = True
            self.chunks = list(self.history)
            self.history.clear()
            if not self.sequential:
                self.model.start_utt()
                if self.chunks:
                    self.model.process_raw(b"".join(self.chunks), False, False)
        self.chunks.append(raw)
        if loud:
            self.end = t
            self.silent = 0
        else:
            self.silent += 1
        if len(self.chunks) > 400:
            self.reset()
            self.on_partial("Too long · waiting for quiet")
            return
        if not self.sequential:
            self.model.process_raw(raw, False, False)
            if len(self.chunks) % 3 == 0:
                h = self.model.hyp()
                partial = h.hypstr if h else ""
                if partial != self.previous:
                    self.previous = partial
                    self.on_partial(partial)
        # Keep the longer pause budget for incomplete phrases such as 'click'
        # and 'click weekly no'. The shorter endpoint is optional.
        complete = self.adaptive and target(self.previous, self.labels) is not None
        if self.silent < (16 if complete else self.quiet):
            return
        endpoint = clock()
        if self.sequential:
            self.model.start_utt()
            for chunk in self.chunks:
                self.model.process_raw(chunk, False, False)
        self.model.end_utt()
        h = self.model.hyp()
        self.active = False
        self.history.extend(self.chunks[-10:])
        return Intent(
            self.epoch, h.hypstr if h else "", self.onset, self.end, endpoint, clock()
        )


def samples(path=FIXTURE):
    with wave.open(str(path), "rb") as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (RATE, 1, 2):
            raise ValueError("Expected a mono 16 kHz, 16-bit PCM WAV.")
        data = f.readframes(f.getnframes())
    size = 2 * BLOCK
    return [data[i : i + size].ljust(size, b"\0") for i in range(0, len(data), size)]


async def replay(agent, chunks, start=None):
    """Pace by sample index. Lag is included in elapsed time."""
    if start is None:
        start = clock()
    for i, raw in enumerate(chunks, 1):
        at = start + i * STEP
        await asyncio.sleep(max(0, at - clock()))
        agent.feed(raw, at)


async def microphone(agent):
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    inbox = asyncio.Queue(maxsize=12)

    def push(raw, t, bad):
        if bad or inbox.full():
            while not inbox.empty():
                inbox.get_nowait()
            agent.invalidate()
            agent.listener.reset()
            agent.partial("Audio gap · repeat after silence")
            return
        inbox.put_nowait((raw, t))

    def callback(data, frames, times, status):
        try:
            loop.call_soon_threadsafe(
                push, bytes(data), clock(), bool(status) or frames != BLOCK
            )
        except RuntimeError:
            pass

    with sd.RawInputStream(
        samplerate=RATE, blocksize=BLOCK, channels=1, dtype="int16", callback=callback
    ):
        while True:
            raw, t = await inbox.get()
            if clock() - t > 0.25:
                agent.invalidate()
                agent.listener.reset()
                continue
            agent.feed(raw, t)
