"""Latest-only perception, intent planning and guarded dispatch."""

import asyncio
from collections import Counter
from dataclasses import dataclass
from time import perf_counter as clock

from .speech import LABELS, Intent, Listener, decoder, target
from .vision import Frame, Word, read_words, unique


@dataclass(frozen=True)
class Plan:
    intent: Intent
    frame: Frame
    word: Word
    planned: float


@dataclass(frozen=True)
class Result:
    intent: Intent
    status: str
    label: str
    planned: float
    finished: float

    @property
    def ms(self):
        return (self.finished - self.intent.end) * 1000


def replace(queue, item):
    if queue.full():
        queue.get_nowait()
    queue.put_nowait(item)


class Agent:
    def __init__(
        self,
        surface,
        *,
        labels=LABELS,
        sequential=False,
        fps=30,
        threshold=110,
        ocr=read_words,
        adaptive=True,
    ):
        self.surface = surface
        self.labels = labels
        self.sequential = sequential
        self.fps = fps
        self.ocr = ocr
        self.epoch = 0
        self.stats = Counter()
        self.latest = None
        self.index = None
        self.dirty = asyncio.Event()
        self.indexed = asyncio.Event()
        self.intents = asyncio.Queue(1)
        self.plans = asyncio.Queue(1)
        self.results = asyncio.Queue(32)
        self.listener = Listener(
            decoder(labels),
            self.begin,
            self.partial,
            sequential,
            threshold,
            adaptive=adaptive,
            labels=labels,
        )
        self.rms = 0
        self.status = "Listening"
        self.transcript = ""
        self.recent = []
        self.tasks = []
        self.failure = None

    def invalidate(self):
        self.epoch += 1
        return self.epoch

    def begin(self):
        self.transcript = ""
        self.status = "Hearing speech"
        return self.invalidate()

    def partial(self, text):
        self.transcript = text

    def feed(self, raw, t):
        from .speech import level

        self.rms = level(raw)
        intent = self.listener.feed(raw, t)
        if intent:
            self.transcript = intent.text
            self.status = "Locating target"
            replace(self.intents, intent)

    def start(self):
        workers = [self.infer(), self.execute()]
        if not self.sequential:
            workers.extend([self.observe(), self.perceive()])
        for worker in workers:
            task = asyncio.create_task(worker)
            self.tasks.append(task)
            task.add_done_callback(self._watch)
        return self

    def _watch(self, task):
        if not task.cancelled() and task.exception():
            self.invalidate()
            self.failure = task.exception()
            for other in self.tasks:
                other.cancel()

    def check(self):
        if self.failure:
            raise self.failure

    async def close(self):
        self.invalidate()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.check()

    def publish(self, frame):
        self.stats["frames"] += 1
        if self.latest and frame.key == self.latest.key:
            return
        if self.dirty.is_set():
            self.stats["coalesced"] += 1
        self.latest = frame
        self.stats["changes"] += 1
        self.dirty.set()

    async def observe(self):
        while True:
            start = clock()
            self.publish(await self.surface.capture())
            await asyncio.sleep(max(0, 1 / self.fps - (clock() - start)))

    async def scan(self, frame):
        self.stats["ocr"] += 1
        return await asyncio.to_thread(self.ocr, frame)

    async def perceive(self):
        while True:
            await self.dirty.wait()
            self.dirty.clear()
            frame = self.latest
            if self.index and self.index[0].key == frame.key:
                self.indexed.set()
                continue
            words = await self.scan(frame)
            if self.latest.key != frame.key:
                self.stats["obsolete"] += 1
                continue
            self.index = (frame, words)
            self.indexed.set()

    async def snapshot(self):
        while True:
            if self.index and self.latest and self.latest.key == self.index[0].key:
                return self.index
            self.indexed.clear()
            await self.indexed.wait()

    def finish(self, intent, status, label="", planned=None):
        now = clock()
        result = Result(intent, status, label, planned or now, now)
        self.stats[status] += 1
        if intent.epoch == self.epoch:
            self.status = status
        self.recent.insert(0, result)
        del self.recent[4:]
        replace(self.results, result)
        return result

    async def infer(self):
        while True:
            intent = await self.intents.get()
            label = target(intent.text, self.labels)
            if intent.epoch != self.epoch:
                self.finish(intent, "Superseded")
                continue
            if not label:
                self.finish(
                    intent,
                    "Cancelled"
                    if intent.text in ("stop", "cancel")
                    else "Unrecognized",
                )
                continue
            if self.sequential:
                frame = await self.surface.capture()
                self.stats["frames"] += 1
                words = await self.scan(frame)
            else:
                try:
                    frame, words = await asyncio.wait_for(self.snapshot(), 0.65)
                except TimeoutError:
                    self.finish(intent, "Unstable screen", label)
                    continue
            word = unique(words, label)
            if word is None:
                self.finish(intent, "No unique match", label)
                continue
            replace(self.plans, Plan(intent, frame, word, clock()))

    async def execute(self):
        while True:
            plan = await self.plans.get()
            await self.dispatch(plan)

    async def dispatch(self, plan):
        i = plan.intent

        def valid():
            return i.epoch == self.epoch and clock() - i.end < 1.5 and not self.failure

        def done(status):
            return self.finish(i, status, plan.word.label, plan.planned)

        if not valid():
            return done("Superseded")
        if hasattr(self.surface, "prepare") and not await self.surface.prepare(
            plan.word, valid
        ):
            return done("Superseded")
        fresh = await self.surface.capture()
        self.stats["checks"] += 1
        if not valid():
            return done("Superseded")
        if fresh.key != plan.frame.key:
            return done("Screen changed")
        status = await self.surface.click(plan.word, valid)
        return done(status)
