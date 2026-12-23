import asyncio
import time
import unittest
from unittest.mock import patch

from bench.run import EXPECTED
from echolens.engine import Agent, Plan, replace
from echolens.speech import LABELS, STEP, Intent, Listener, decoder, samples, target
from echolens.surfaces import browser
from echolens.vision import Frame, Word, unique

W = Word("weekly", 32, 15, 95)
F = Frame.make(b"old")
G = Frame.make(b"new")


class Parsing(unittest.TestCase):
    def test_restrict(self):
        for text in [
            "cancel",
            "click",
            "click reset no",
            "click daily then click monthly",
            "click purchase",
            "play",
            "click daily no click other",
            "open daily",
            "click daily click weekly",
        ]:
            self.assertIsNone(target(text))
        self.assertEqual(target("click weekly no click monthly"), "monthly")
        self.assertEqual(target("click monthly actually click daily"), "daily")
        self.assertEqual(target("click next", ["next"]), "next")

    def test_exact_and_unique(self):
        self.assertIsNone(unique([W, W], "weekly"))
        self.assertIsNone(unique([W], "week"))
        self.assertIsNone(unique([Word("weekly", 10, 10, 58)], "weekly"))
        self.assertEqual(unique([W], "weekly"), W)

    def test_decoder_and_endpoint(self):
        for sequential, adaptive in [(True, False), (False, False), (False, True)]:
            partials = []
            listener = Listener(
                decoder(LABELS),
                lambda: 1,
                partials.append,
                sequential,
                adaptive=adaptive,
            )
            finals = []
            for i, pcm in enumerate(samples(), 1):
                intent = listener.feed(pcm, i * STEP)
                if intent:
                    finals.append(target(intent.text))
                    self.assertAlmostEqual(
                        i * STEP - intent.end, 0.32 if adaptive else 0.48
                    )
            self.assertEqual(tuple(finals), EXPECTED)
            if not sequential:
                self.assertIn("click weekly no", partials)
            self.assertFalse(listener.active)

    def test_silence_never_clicks(self):
        listener = Listener(
            decoder(LABELS), lambda: self.fail("False onset"), lambda t: None
        )
        for i in range(100):
            self.assertIsNone(listener.feed(bytes(640), i * 0.02))

    def test_gap_discards_partial(self):
        l = Listener(decoder(LABELS), lambda: 1, lambda text: None)
        for i, c in enumerate(samples()[:105]):
            if i == 61:
                l.reset()
            self.assertIsNone(l.feed(c, i * 0.02))

    def test_bad_vocabulary(self):
        with self.assertRaises(ValueError):
            decoder(["x; weekly"])

    def test_queue_is_bounded(self):
        q = asyncio.Queue(1)
        for i in range(200):
            replace(q, i)
        self.assertEqual(q.qsize(), 1)
        self.assertEqual(q.get_nowait(), 199)


class Fake:
    def __init__(self):
        self.current = F
        self.clicks = []
        self.hook = None

    async def capture(self):
        if self.hook:
            self.hook()
        return self.current

    async def click(self, word, valid):
        if valid():
            self.clicks.append(word.label)
        return "Clicked"


def plan(agent, age=0):
    now = time.perf_counter()
    return Plan(
        Intent(agent.epoch, "click weekly", now - 1, now - age, now, now), F, W, now
    )


class Guards(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = Fake()
        with patch("echolens.engine.decoder", return_value=None):
            self.agent = Agent(self.fake)

    async def test_changed_screen(self):
        self.fake.current = G
        result = await self.agent.dispatch(plan(self.agent))
        self.assertEqual(result.status, "Screen changed")
        self.assertFalse(self.fake.clicks)

    async def test_changed_voice_during_check(self):
        self.fake.hook = self.agent.begin
        result = await self.agent.dispatch(plan(self.agent))
        self.assertEqual(result.status, "Superseded")
        self.assertFalse(self.fake.clicks)

    async def test_timeout(self):
        r = await self.agent.dispatch(plan(self.agent, 2))
        self.assertEqual(r.status, "Superseded")
        self.assertFalse(self.fake.clicks)

    async def test_valid(self):
        self.assertEqual(
            (await self.agent.dispatch(plan(self.agent))).status, "Clicked"
        )
        self.assertEqual(self.fake.clicks, ["weekly"])

    async def test_atomic_latest(self):
        a = self.agent
        a.publish(F)
        a.publish(F)
        a.publish(G)
        self.assertIs(a.latest, G)
        self.assertEqual(a.stats["changes"], 2)
        self.assertEqual(a.stats["coalesced"], 1)

    async def test_obsolete_ocr_dropped(self):
        a = self.agent
        seen = []

        def slow(frame):
            seen.append(frame)
            time.sleep(0.04)
            return (W,)

        a.ocr = slow
        worker = asyncio.create_task(a.perceive())
        try:
            a.publish(F)
            while not seen:
                await asyncio.sleep(0.001)
            for k in range(40):
                a.publish(Frame.make(bytes([k])))
            a.publish(G)
            frame, _words = await asyncio.wait_for(a.snapshot(), 1)
            self.assertEqual(frame, G)
            self.assertEqual(a.stats["obsolete"], 1)
            self.assertEqual(seen, [F, G])
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


class Integration(unittest.IsolatedAsyncioTestCase):
    async def test_move_reject_then_reground(self):
        async with browser(True) as surface:
            agent = Agent(surface).start()
            try:
                first, words = await asyncio.wait_for(agent.snapshot(), 4)
                before = unique(words, "weekly")
                self.assertIsNotNone(before)
                await surface.page.evaluate(
                    "document.querySelector('nav').style.flexDirection='row-reverse'"
                )
                old = Plan(plan(agent).intent, first, before, time.perf_counter())
                self.assertEqual((await agent.dispatch(old)).status, "Screen changed")
                self.assertEqual(await surface.page.evaluate("window.clicks"), [])
                self.assertEqual(
                    await surface.click(before, lambda: True), "Hit test failed"
                )
                deadline = time.perf_counter() + 2
                while agent.latest.key == first.key:
                    self.assertLess(time.perf_counter(), deadline)
                    await asyncio.sleep(0.01)
                new, words = await asyncio.wait_for(agent.snapshot(), 3)
                after = unique(words, "weekly")
                self.assertNotEqual(before.x, after.x)
                newplan = Plan(plan(agent).intent, new, after, time.perf_counter())
                self.assertEqual((await agent.dispatch(newplan)).status, "Clicked")
                self.assertEqual(
                    await surface.page.evaluate("window.clicks"), ["weekly"]
                )
            finally:
                await agent.close()


class MicrophoneAdapter(unittest.IsolatedAsyncioTestCase):
    async def test_pcm_through_input_callback(self):
        """Feed the real callback with fake device blocks. No hardware required."""
        import sys
        from types import SimpleNamespace

        from echolens.speech import microphone

        callbacks = []

        class Stream:
            def __init__(self, **config):
                callbacks.append(config["callback"])

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        with patch.dict(
            sys.modules, {"sounddevice": SimpleNamespace(RawInputStream=Stream)}
        ):
            fake = Fake()
            a = Agent(fake, ocr=lambda _: (W,)).start()
            task = asyncio.create_task(microphone(a))
            try:
                await asyncio.sleep(0.01)
                for block in samples()[:95]:
                    callbacks[0](block, 320, None, False)
                    await asyncio.sleep(0.002)
                r = await asyncio.wait_for(a.results.get(), 1)
                self.assertEqual((r.intent.text, r.status), ("click weekly", "Clicked"))
                self.assertEqual(fake.clicks, ["weekly"])
                epoch = a.epoch
                callbacks[0](bytes(640), 320, None, True)
                await asyncio.sleep(0.02)
                self.assertGreater(a.epoch, epoch)
                self.assertTrue(a.listener.suppress)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await a.close()
