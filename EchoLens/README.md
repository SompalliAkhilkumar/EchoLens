# EchoLens

Say **“click weekly, no, click monthly.”** The agent waits for the final phrase, finds Monthly in the current screen pixels, and clicks it once. If the toolbar moves between planning and dispatch, it refuses the click.

[Watch the 42-second walkthrough](demo/EchoLens-Demo.mp4) · [Architecture](ARCHITECTURE.md) · [Benchmarks](BENCHMARKS.md) · [Raw trials](bench/results/trials.csv)

![The dashboard after the speaker corrected Weekly to Monthly](demo/dashboard.png)

EchoLens is a small, local computer-use agent for visible text controls. It combines streaming English speech recognition, change-triggered OCR and guarded clicks. The example dashboard uses synthetic electricity data. The recording feeds synthetic audio through the actual recognizer in real time. No cloud account or API key is needed.

**Measured result.** Across 24 synthetic replay trials per mode, median time from speech end to a confirmed browser click fell from 640 ms to 362 ms. The adaptive mode’s p95 was 381 ms. From speech onset, its median was 1.22 s.

## Quick start on Windows

Use Python 3.12, a Tesseract 5 installation with English language data and an internet connection for initial package and Chromium installation. Extract the repository. Double-click **run_demo.cmd** to install the Python dependencies in a local virtual environment and run the replay. In PowerShell, `.\run_demo.cmd mic` starts microphone mode. For manual setup, open PowerShell in the folder containing this README.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
tesseract --list-langs
```

If PowerShell cannot find an installed Tesseract executable, set its actual path in this session. For a typical installation, use the following commands.

```powershell
$env:TESSERACT_CMD = "C:\Program Files\Tesseract-OCR\tesseract.exe"
& $env:TESSERACT_CMD --list-langs
```

Check that the list includes `eng`. Run the recorded example first. Use the second command to listen on your microphone.

```powershell
.\.venv\Scripts\python.exe -m echolens --hold
.\.venv\Scripts\python.exe -m echolens --mic
```

Close the browser after the first run to return to PowerShell. The replay feeds the bundled WAV directly to the recognizer and does not play it through your speakers. The video contains the audible commands.

## Linux setup and headless replay

For a Debian or Ubuntu environment with Python 3.12 and Chromium system libraries installed, use the following commands.

```bash
sudo apt-get install tesseract-ocr tesseract-ocr-eng libportaudio2 python3-venv
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m echolens --headless
```

If browser system libraries are missing, install them with `python -m playwright install --with-deps chromium`. The environment variable `ECHOLENS_CHROMIUM` can point to an existing compatible Chromium executable. Omit `--headless` to see the window. Use `--mic` to test the default microphone. Stop with Ctrl+C or close the dashboard.

## What to try

| Say | Expected effect |
| --- | --- |
| Click weekly | The chart shows seven bars. |
| Click compare | The previous period appears in amber. |
| Click weekly, no, click monthly | Only Monthly receives the click if spoken as one utterance. |
| Click reset | Return to Daily and turn off comparison. |
| Cancel | No action. Continue listening. |

The supported labels are Daily, Weekly, Monthly, Compare and Reset. This is a constrained English command grammar. It does not handle dictation, arbitrary app navigation, unlabeled icons or multi-step planning. Watch the transcript. If the room is noisy, try `--threshold 250`. Use `--fixed` for a longer pause before dispatch. A microphone must accept mono 16 kHz input and have permission to record. Live microphone and Windows behavior require local validation.

## Optional Windows desktop experiment

Start with a quiet, harmless window containing clearly printed labels. The example below observes a rectangle on the primary display. Replace its left, top, width and height with the actual pixel values for your window. Change the labels to match the visible controls.

```powershell
.\.venv\Scripts\python.exe -m echolens --mic --region 100 200 760 90 --labels daily weekly monthly
```

Switch to that window during the five-second countdown. The default is **preview only**. Check the printed coordinates. Add `--arm` only to enable physical left clicks in the same rectangle. Changing focus or holding Escape stops the Windows adapter. A hover style can invalidate a click. This path is experimental and has no automatic proof that the target application accepted an action. Keep private information and sensitive actions outside the rectangle.

## Tests and reproduction

Run these commands from the repository root using the virtual environment's Python. On Windows, substitute `.\.venv\Scripts\python.exe` for `python`.

```bash
python -m unittest discover -v
python -m bench.run --repeats 3
python -m bench.pressure
python -m bench.record runs/walkthrough.mp4
```

The tests require Chromium and English Tesseract. The benchmark takes about three minutes and writes to `runs/bench/`. The pressure test prints JSON. The optional recorder requires FFmpeg with H.264 and AAC encoding and reads the committed benchmark summary for its closing card. It adds recording overhead, so live demo timings can differ from benchmark results.

## Scope and attribution

Prepared for the Scogo AI internship challenge by Sompalli Akhil Kumar with AI assistance. The bundled WAV is an AI-generated test fixture. Its transcript and expected click sequence are documented in [BENCHMARKS.md](BENCHMARKS.md). All samples are local. No real customer data is included.
