# EchoLens latency measurements

On the local Chromium dashboard, the adaptive concurrent agent completed all 24 trials within one second of the end of speech. Its median was **361.79 ms**, down **43.5%** from the sequential baseline. All three modes met the target on this test. From the **start** of speech, the fastest median was **1.22 seconds**.

These are warm, real-time synthetic speech replays on a small English vocabulary. They measure a browser click receipt. They do not establish live microphone latency, general desktop accuracy or a one-second guarantee.

## Results

Each configuration ran the same eight utterances three times. Times are milliseconds. The p95 is the nearest-rank 95th percentile, the 23rd sorted sample out of 24.

| Configuration | Correct | Correct under 1 s from end | End median | End p95 | End max | Onset median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Sequential, fixed pause | 24/24 | 24/24 | 640.05 | 682.30 | 689.86 | 1,494.81 |
| Concurrent, fixed pause | 24/24 | 24/24 | 532.35 | 549.52 | 550.85 | 1,375.20 |
| Concurrent, adaptive pause | 24/24 | 24/24 | 361.79 | 380.58 | 385.01 | 1,216.20 |

The two fixed-pause configurations isolate the effect of streaming audio and preparing OCR before the command ends. At the same 480 ms silence threshold the median fell **107.70 ms (16.8%)**. Allowing a shorter pause for complete hypotheses saved a further **170.56 ms** in these runs. The shorter endpoint accounts for the larger share of the gain and increases the risk of acting before a late correction.

### Where the time went

Median stage durations in milliseconds are computed separately, so their sum can differ from the overall median.

| Mode | End to endpoint | Finalize speech | Find target | Verify and click |
| --- | ---: | ---: | ---: | ---: |
| Sequential | 480.64 | 21.28 | 117.17 | 17.18 |
| Concurrent, fixed | 480.99 | 1.23 | 0.08 | 50.43 |
| Concurrent, adaptive | 320.99 | 1.12 | 0.07 | 39.97 |

The concurrent planner usually reads a prepared OCR index. That explains the small lookup time. OCR work still happens on the CPU. The final verification took longer in both concurrent configurations, where it shares the screenshot lock with continuous capture. The experiment did not separately profile lock contention.

## How to reproduce

From the project root, follow [setup](README.md) and run the following commands.

```bash
python -m unittest discover -v
python -m bench.run --repeats 3 --out runs/bench
python -m bench.pressure
```

Compare the generated CSV and JSON with the committed [trial data](bench/results/trials.csv), [run logs and summary](bench/results/summary.json) and [pressure test](bench/results/pressure.json). The main benchmark takes about three minutes. A failed or extra click produces a nonzero exit code. For a shorter smoke test use one repeat.

**Environment.** Linux x86-64, AMD EPYC 9V45 virtualized host, Python 3.12.16, Playwright 1.62.0, headless Chromium 143.0.7499.0, PocketSphinx 5.0.4, Pillow 13.0.0 and Tesseract 5.5.0 with English data. The browser executable was supplied through `ECHOLENS_CHROMIUM`. The viewport was 1280 × 720 at 1× scale. The OCR crop was 738 × 64. The recorder and dashboard telemetry refresh were disabled for timing.

### Input and scoring

The [19-second WAV](echolens/assets/commands.wav) contains one synthetic English voice. The harness feeds signed 16-bit mono samples at 16 kHz, in 20 ms blocks paced against a monotonic clock. Expected labels and reference times are available to the scorer alone. The application receives PCM bytes and timestamps. It has no access to the expected transcript.

| Trial | Approximate utterance | Onset–end in WAV (s) | Required click |
| ---: | --- | ---: | --- |
| 1 | Click weekly | 0.48–1.28 | Weekly |
| 2 | Click monthly | 2.66–3.46 | Monthly |
| 3 | Click daily | 4.86–5.72 | Daily |
| 4 | Click compare | 7.08–7.92 | Compare |
| 5 | Click week… no, click monthly | 9.26–11.32 | Monthly only |
| 6 | Click reset | 12.56–13.48 | Reset |
| 7 | Click weekly | 14.78–15.64 | Weekly |
| 8 | Click daily | 17.00–17.84 | Daily |

Reference boundaries are the first and last 20 ms blocks above the fixed RMS threshold of 110, grouped by utterance. This is an acoustic proxy with block-level resolution. The deadline uses the scheduled audio time, so playback scheduling delays count. End latency includes the wait for silence, final decoding, planning, revalidation, and receipt of the page's synchronous click-handler acknowledgement. Display repaint time, audio device buffers, browser startup and model initialization are outside that metric. Onset latency also includes speaking time.

The browser reloads before each run. Each configuration gets a 500 ms settling period. Run order rotates across repeats. The harness compares the actual browser event log with the expected sequence and checks each utterance for exactly one successful matching result. The fifth utterance is a correction. A premature Weekly click would make the sequence fail. The script preserves failed rows and calculates timing percentiles on correct trials.

### Comparison design

1. **Sequential.** Buffer audio until 480 ms of silence, decode the entire utterance, capture the current toolbar, run OCR, match the label, re-capture, and click.
2. **Concurrent, fixed.** Decode audio incrementally and maintain OCR independently. Wait for the same 480 ms of silence. Match against current OCR and perform the same final checks.
3. **Concurrent, adaptive.** Reduce the required silence to 320 ms when the partial transcript parses as a complete command. An incomplete phrase still gets 480 ms. Only a final recognized command can click.

All modes use the same acoustic model, grammar, OCR engine, target policy and browser adapter. The sequential path is a local baseline. No remote model or artificial network delay is used. The numbers do not compare against OpenAI or a hosted multimodal model.

## Frame pressure and safety

- In the adaptive runs the observer sampled **1,704 frames**, invoking OCR **27 times**. Reusing results avoided **98.4%** of scans relative to OCR on every observed frame. There were also 24 verification snapshots. The sequential mode made 24 planned OCR calls, so continuous observation used three extra OCR calls in total. There were zero external inference requests in all modes.
- The separate [stress harness](bench/pressure.py) published 90 different synthetic frame IDs at 30 Hz. A simulated consumer slept 500 ms per item. The worker started seven scans, skipped 83 intermediate frames, discarded six obsolete results and accepted frame 89, the newest. It drained 538 ms after the final publish. The sleep belongs only to this test.
- The [browser integration test](tests/test_agent.py) reverses the toolbar after planning. The old coordinates are rejected. A new plan finds Weekly at its new location. A second test starts new speech during verification and asserts zero clicks.
- The [video](demo/EchoLens-Demo.mp4) records a separate run with capture overhead. At 26 seconds the recorder injects a layout reversal for a ninth utterance. The event count remains eight. This deliberate rejection is outside the latency sample.

## Limits

Twenty-four trials reuse only eight clips from one voice and one interface. They measure repeatability on a controlled workload. They cannot estimate error rates across people, microphones, accents, background speech or programs. The threshold and grammar were developed with this fixture. A full evaluation would hold out speakers and test accidental activation, slow corrections, duplicate labels, scaling and continuous animation. No Windows hardware or physical microphone was available for these measurements.
