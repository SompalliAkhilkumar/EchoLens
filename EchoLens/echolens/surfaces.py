"""The default surface is an isolated Chromium tab. Windows is explicitly opt-in."""

import asyncio
import base64
import os
from contextlib import asynccontextmanager
from pathlib import Path

from .vision import Frame


class Browser:
    # Bounded observation area. No per-button coordinates.
    def __init__(self, page, session):
        self.region = {"x": 48, "y": 174, "width": 738, "height": 64, "scale": 1}
        self.page = page
        self.session = session
        self.capture_lock = asyncio.Lock()

    async def capture(self):
        # CDP clipping can temporarily offset the whole viewport. Serialize the
        # recorder and OCR snapshots so their emulation overrides never overlap.
        async with self.capture_lock:
            response = await self.session.send(
                "Page.captureScreenshot",
                {
                    "format": "png",
                    "clip": self.region,
                    "captureBeyondViewport": False,
                    "optimizeForSpeed": True,
                },
            )
        return Frame.make(base64.b64decode(response["data"]))

    async def click(self, word, valid):
        x, y = word.x + self.region["x"], word.y + self.region["y"]
        if not valid():
            return "Superseded"
        # One renderer task: hit-test the OCR coordinates, validate and activate.
        # No labels or coordinates are read from the DOM for planning.
        return await self.page.evaluate(
            """([x,y,label])=>{
            const b=document.elementFromPoint(x,y);
            if(!b || !b.matches('nav button:enabled') ||
                b.innerText.trim().toLowerCase()!==label) return 'Hit test failed';
            const count=window.clicks.length;
            b.click();
            return window.clicks.length===count+1 && window.clicks[count]===label ?
              'Clicked' : 'Unconfirmed';
        }""",
            [x, y, word.label],
        )


@asynccontextmanager
async def browser(headless=False):
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        instance = await pw.chromium.launch(
            headless=headless, executable_path=os.getenv("ECHOLENS_CHROMIUM")
        )
        try:
            context = await instance.new_context(
                viewport={"width": 1280, "height": 720}, device_scale_factor=1
            )
            page = await context.new_page()
            await page.goto(
                (Path(__file__).with_name("assets") / "dashboard.html").as_uri()
            )
            await page.evaluate("document.fonts.ready")
            session = await context.new_cdp_session(page)
            yield Browser(page, session)
        finally:
            await instance.close()


class Windows:
    """Observe a primary-screen rectangle. Requires the same foreground window throughout."""

    def __init__(self, region, arm):
        if os.name != "nt":
            raise SystemExit("--region requires a Windows desktop.")
        import ctypes
        from ctypes import wintypes

        self.user = ctypes.windll.user32
        self.user.SetProcessDPIAware()
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.WindowFromPoint.argtypes = [wintypes.POINT]
        self.user.WindowFromPoint.restype = wintypes.HWND
        self.user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user.GetAncestor.restype = wintypes.HWND
        self.point = wintypes.POINT
        self.byref = ctypes.byref
        x, y, w, h = region
        if not (
            0 <= x < x + w <= self.user.GetSystemMetrics(0)
            and 0 <= y < y + h <= self.user.GetSystemMetrics(1)
        ):
            raise ValueError("Select a rectangle within the primary screen.")
        self.box = x, y, x + w, y + h
        self.arm = arm
        self.hwnd = self.user.GetForegroundWindow()
        if not self.hwnd:
            raise RuntimeError("No foreground window.")

    def grab(self):
        import io

        from PIL import ImageGrab

        with ImageGrab.grab(bbox=self.box) as im:
            buf = io.BytesIO()
            im.save(buf, format="PNG", compress_level=1)
            return Frame.make(buf.getvalue())

    async def capture(self):
        return await asyncio.to_thread(self.grab)

    def stopped(self):
        return (
            bool(self.user.GetAsyncKeyState(0x1B) & 0x8000)
            or self.user.GetForegroundWindow() != self.hwnd
        )

    async def prepare(self, word, valid):
        if not self.arm:
            return True
        x, y = self.box[0] + word.x, self.box[1] + word.y
        if not valid() or self.stopped() or not self.user.SetCursorPos(x, y):
            return False
        # Hover effects invalidate the plan during the subsequent pixel check.
        await asyncio.sleep(0.06)
        return True

    async def click(self, word, valid):
        x = self.box[0] + word.x
        y = self.box[1] + word.y
        if not valid() or self.stopped():
            return "Superseded"
        hwnd = self.user.WindowFromPoint(self.point(x, y))
        if self.user.GetAncestor(hwnd, 2) != self.hwnd:
            return "Hit test failed"
        if not self.arm:
            print(f"Preview {word.label} at {x}, {y}", flush=True)
            return "Preview"
        cursor = self.point()
        if not self.user.GetCursorPos(self.byref(cursor)) or (cursor.x, cursor.y) != (
            x,
            y,
        ):
            return "Pointer moved"
        if not valid() or self.stopped():
            return "Superseded"
        self.user.mouse_event(2, 0, 0, 0, 0)
        self.user.mouse_event(4, 0, 0, 0, 0)
        return "Dispatched"
