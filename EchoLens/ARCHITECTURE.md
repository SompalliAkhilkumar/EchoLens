# How EchoLens turns speech into a click

EchoLens handles one task well: click a single visible English label. Speech and screen recognition run locally. PocketSphinx decodes a small grammar, Tesseract locates the label in pixels, and a deterministic policy decides whether a click is safe enough to attempt. There is no remote model, prompt cache, or model-generated coordinate.

The supported demo is an isolated browser dashboard. The Windows adapter can observe an explicitly selected rectangle in another application. It defaults to preview and has a separate opt-in for physical clicks. The browser is the measured environment.

## Independent work

```mermaid
flowchart TD
  A["Screen capture"] --> B{"Pixels changed?"}
  B -->|Yes| C["Replace pending frame"]
  B -->|No| A
  C --> D["OCR worker"]
  D --> E{"Still current?"}
  E -->|Yes| F["Latest word boxes"]
  E -->|No| C2["Discard obsolete result"]
  G["Microphone or WAV"] --> H["Streaming speech decoder"]
  H -->|Partial| I["Transcript preview"]
  H -->|Final| J["Parse last requested label"]
  F --> K["Require one confident match"]
  J --> K
  K --> L["Check age, intent and pixels"]
  L -->|Current| M["Hit-test and click"]
  L -->|Changed| N["Reject and wait"]
```

The event loop coordinates observation, OCR, speech input, planning and execution. The browser uses asynchronous Playwright calls. Blocking OCR runs in a worker thread that invokes the Tesseract executable. PocketSphinx consumes one 20 ms audio block at a time on the event loop. A slow decoder can still block that loop, which is why the microphone path drops discontinuous utterances.

| Component | State it owns | What happens under load |
| --- | --- | --- |
| Observer | Latest region PNG and fingerprint | One pending frame replaces its predecessor. |
| OCR | One in-flight scan and the last accepted index | A completed scan can only publish if its fingerprint still matches. |
| Listener | 200 ms pre-roll, one utterance and an intent number | Audio queue holds 12 blocks. Overflow or a gap abandons the utterance and waits for quiet. |
| Planner | One pending final intent | A newer intent replaces unplanned work. A changing screen can delay planning by at most 650 ms. |
| Executor | One pending plan, one active check | New speech invalidates pending work. Plans older than 1.5 s from speech end expire. |

## Observation and grounding

The browser scans a 738 × 64 CSS-pixel toolbar in a 1280 × 720 viewport at device scale 1. No button centers are stored. The Windows adapter uses a user-supplied crop in primary screen pixels. Keeping the scope narrow also keeps transcript text out of the OCR input.

The observer targets 30 captures per second in Chromium. A digest of the PNG skips unchanged images. The OCR worker doubles image size for small text, removes light backgrounds, and requests Tesseract word boxes. It maps the center of each recognized word back to the original scale. A label must have exactly one recognized match and a Tesseract confidence of at least 60. This score is a heuristic. OCR can miss a duplicate, so it cannot guarantee uniqueness on an arbitrary screen.

When the screen changes faster than OCR can finish, older work cannot queue indefinitely. During continuous motion the agent may refuse to act altogether. The [pressure test](bench/pressure.py) exercises this behavior separately from browser timings.

## From speech to one intent

Audio is 16 kHz, mono, signed 16-bit PCM. A 320-sample block has 20 ms of sound. The energy gate starts an utterance at RMS 110 by default and increments the intent number immediately. The application displays interim hypotheses but never clicks from them. It checks the interim text every third block.

A complete command permits an endpoint after 16 silent blocks (320 ms). An incomplete command and the fixed comparison use 24 blocks (480 ms). Only the final transcript enters the planner. The grammar permits a single correction with “no” or “actually”. For example, “click weekly, no, click monthly” resolves to Monthly. A correction spoken after the endpoint may become a new command. A completed click cannot be undone.

An utterance exceeding the 400-block buffer, including pre-roll, is discarded. “Stop” and “cancel” are handled as no-action utterances. A constrained recognizer can map unrelated speech to a valid command. Use low-risk test applications in a quiet room.

## Commit checks

1. Require the current intent number and a recent speech endpoint.
2. Re-capture the region after planning. In armed Windows mode, move the pointer first to expose hover changes.
3. Reject a changed image or a new utterance. A different label at the previous coordinates must never inherit the queued click.
4. In Chromium, run a hit test and activate the matching enabled button in one renderer task. Check that the page recorded exactly one additional click with the expected label. The DOM serves as a final veto and a receipt. OCR supplies the coordinates.
5. In Windows preview, print the proposed point. In armed mode, recheck the foreground window, pointer and Escape state before sending a left button press and release. A Windows dispatch has no application receipt.

The pixel check and physical input are separate operations. A narrow race remains if a window changes after the check or if speech starts after dispatch. A hidden state change with identical pixels is also invisible. Do not use this prototype on sensitive or irreversible controls.

## Cost and privacy

The unchanged-screen path captures and hashes pixels, with no repeat OCR. This saves OCR work relative to scanning every frame. Continuous capture still uses CPU and can increase total work relative to a purely on-demand design. All speech and vision inference stays local after setup. The CLI prints transcripts and the dashboard keeps four recent results in memory. The live path writes no audio or screenshots. The separate recorder only runs the bundled synthetic sample against the local dashboard.

## Repository map

| Path | Responsibility |
| --- | --- |
| [echolens/speech.py](echolens/speech.py) | PCM, grammar, endpoint detection, replay and microphone input |
| [echolens/vision.py](echolens/vision.py) | Pixel fingerprints, OCR and unique word matching |
| [echolens/engine.py](echolens/engine.py) | State, workers, freshness checks and timings |
| [echolens/surfaces.py](echolens/surfaces.py) | Chromium and Windows input/output adapters |
| [echolens/__main__.py](echolens/__main__.py) | CLI, status panel and shutdown |
| [bench/run.py](bench/run.py) | Three-mode experiment and per-trial data |
| [bench/record.py](bench/record.py) | Walkthrough recording and moving-control test |
| [tests/test_agent.py](tests/test_agent.py) | Grammar, audio, backpressure and browser regression tests |

## Next experiments

Measure different speakers and ambient noise with hardware timestamps. Track false clicks per hour of unrelated audio and missed corrections as pause duration varies. Compare full-screen OCR with the same small crop and count CPU time as well as latency. For general desktop use, add accessibility-based control identity and an application-specific confirmation step.
