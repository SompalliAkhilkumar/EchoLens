"""Stress only the frame mailbox, without a browser or an OCR subprocess."""

import asyncio
import json
import time

from echolens.engine import Agent
from echolens.vision import Frame


async def main():
    processed = []

    def slow(frame):
        processed.append(int.from_bytes(frame.pixels, "big"))
        time.sleep(0.5)
        return ()

    agent = Agent(None, ocr=slow)
    worker = asyncio.create_task(agent.perceive())
    try:
        start = time.perf_counter()
        for index in range(90):
            await asyncio.sleep(max(0, start + index / 30 - time.perf_counter()))
            agent.publish(Frame.make(index.to_bytes(2, "big")))
        end = time.perf_counter()
        frame, _ = await asyncio.wait_for(agent.snapshot(), 1.5)
        data = {
            "input_hz": 30,
            "consumer_delay_ms": 500,
            "processed": processed,
            "last_index": int.from_bytes(frame.pixels, "big"),
            "counts": dict(agent.stats),
            "drain_ms": round((time.perf_counter() - end) * 1000, 2),
        }
        print(json.dumps(data, indent=2))
        assert data["last_index"] == 89 and len(processed) < 10
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
