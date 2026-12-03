# Capture service

The Rust capture service records what you see and hear on this Mac: screen text (accessibility tree and OCR), and meeting
and microphone audio with transcription. It serves the results on a local search API that `memoryd` ingests.
Agents never talk to it directly; `memoryd` is their only way in.

## What is in git and what is not

The service is built from source at a pinned commit. The source's licence allows research use and modification but not
redistribution, so this repository keeps only our build and run scripts. These stay out of git:

| Path | What it is |
| --- | --- |
| `capture/upstream.env` | where the source comes from, the pinned commit, the binary name and its environment variable names |
| `capture/upstream/` | the source checkout |
| `capture/bin/` | the build |
| `capture/logs/` | build logs |

To set up a new machine, copy `upstream.env` from a teammate.

## Build

```bash
capture/build.sh          # clones or updates capture/upstream at the pinned commit; release build with Metal
```

The first build pulls the source's own pinned Rust toolchain and compiles speech-to-text and ML runtimes. It takes a while
and needs roughly 15–25 GB of free disk (estimate). The result is `capture/bin/capture-service`.

Prerequisites: Xcode command-line tools, `rustup`, `cmake` and `pkg-config` (Homebrew).

## Run

```bash
capture/run.sh            # 127.0.0.1:3030, data in ~/.memorylayer/capture
uv run memoryd doctor     # checks it is reachable and rejects requests without the key
uv run memoryd serve      # ingests from it every 10 s
```

`run.sh` starts the service locked down:
- **Network:** loopback only, and every request needs the API key. The key is generated once into `~/.memorylayer/capture.key` (mode 0600), and `memoryd` reads the same file.
- **Nothing leaves the machine:** telemetry is off, and the service never offers to connect AI agents to itself.
- **Never recorded:** typing, the clipboard, private and incognito windows, and every app, window and site in
  `policy.yaml`'s `ingest.exclude`. That list holds password managers, webmail and a starting list of banks.
  `run.sh` turns it into the service's own ignore flags (`uv run memoryd capture-args`). It refuses to start if it can't
  read the list, and `memoryd` re-checks the same list at ingest.
- **Pause:** pausing Memory Layer (menu bar, console or `memoryd pause`) also stops the screen and audio recording.
  Resuming, or a timed pause running out, restarts it. `memoryd` checks every 5 seconds, so a capture service
  restarted mid-pause is paused again.
- **Microphone:** the built-in mic is recorded all the time (see below).
- **Retention:** raw screenshots and audio are kept for 14 days (`CAPTURE_RETENTION_DAYS`). The text `memoryd` indexed stays in `memory.sqlite`.

The microphone is the Mac's built-in one, recorded all the time, plus system audio. If the system default were used
instead, a Bluetooth headset such as AirPods would be picked, and the service records those only during meetings. `CAPTURE_MIC=default` restores
that behaviour; `CAPTURE_MIC="<name> (input)"` picks another device (`capture/bin/capture-service audio list`).

Extra flags after `run.sh` go to the service, for example `capture/run.sh --disable-audio`.

**macOS permissions.** The first run asks for Screen Recording, Microphone and Accessibility. Grant them in System
Settings → Privacy & Security, then restart `run.sh`.
