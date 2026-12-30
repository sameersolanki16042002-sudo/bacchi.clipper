# Bacchi Clipper

Find highlights in long videos, add English captions and download MP4 clips. Paste a YouTube link or upload a video. Processing runs on the server. For authorized public YouTube videos up to two hours, Bacchi requests English captions first and falls back to audio-only transcription using Vosk. FFmpeg seeks to ranked segments using direct media streams. Network transfer depends on seek support and keyframe placement. YouTube restrictions, missing streams or network blocks can prevent processing.

The ranking uses opening phrases, speech density and word boundaries, plus volume changes when processing audio. Caption timing from transcripts is approximate. Check captions and framing before sharing. No view count is guaranteed.

## Password-protected online deployment

Build a Linux container with Docker. Set BACCHI_PASSWORD to a unique strong secret via your host's secret manager. The container refuses to start without it.

```sh
docker build -t bacchi-clipper .
docker run --rm -p 127.0.0.1:3000:3000 -e BACCHI_PASSWORD bacchi-clipper
```

Route HTTPS through a reverse proxy to port 3000. Set upload limits and timeouts appropriate to your host. Sign in as **bacchi**. Use a single always-on instance with outbound HTTPS, CPU and temporary disk for video rendering. Do not expose the development server. The container uses one Gunicorn worker with a four-job limit and serial rendering. Keep this shared workspace restricted to trusted users. Each browser session can submit one active job and access only its own job status and exports. Clearing cookies or restarting the worker invalidates access. This trial has no individual accounts, abuse protection or billing controls.

## Run locally

Use Python 3.12 on Linux with Node 22+ for YouTube extraction, FFmpeg and ffprobe on PATH. FFmpeg needs libx264, AAC and libass. Install curl and unzip for model setup.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
curl -fL https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip -o speech.zip
echo '30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498  speech.zip' | sha256sum -c - &&
  unzip -q speech.zip && mv vosk-model-small-en-us-0.15 model
python -m unittest
python app.py
```

Open http://127.0.0.1:8000. Local development has no password by default. Use the Docker setup for hosting.

## Storage

You can return in the same browser while processing continues. Jobs live in server memory and do not survive a server restart. Source files are removed after processing. The server checks every 15 minutes for job folders older than 24 hours. Exports can disappear earlier on ephemeral hosts. Recent links are stored in the browser. Download clips you want to keep.

The [Vosk English model](https://alphacephei.com/vosk/models) is downloaded separately under Apache 2.0. No weights, user videos or credentials ship in this repository.

## Render trial

The Blueprint uses one free web instance with a generated password. Free instances may sleep, lose temporary files, or run out of memory during rendering. This configuration is for testing. Check outbound YouTube access before relying on it for long jobs.

For an end-to-end test, set BACCHI_PASSWORD privately in the test environment and run
`python verify_export.py https://YOUR-SERVICE.onrender.com 'AUTHORIZED_YOUTUBE_URL'`.
The test requests one 15-second export and decodes the result with FFmpeg. A small local video path instead of the URL tests uploading only. The server retains the test clip under the same policy as other exports.

## Browser imports and fast scanning

If YouTube requires server sign-in, open an authorized video in desktop Chrome or Edge. Use the transcript panel to find a highlight or choose the start yourself. Pause at that time, choose the video tab with tab audio, then play after the countdown. The browser records the entire selected tab in real time, including visible overlays and ads. Use only content you have permission to record. Review locally before exporting. Each recording exports one clip. A direct HTTPS cloud file that permits cross-origin reads can also be loaded into the browser for processing.

Fast scan keeps transcript ranking when YouTube captions are available. Otherwise it ranks one-second audio levels and transcribes only selected clips when captions are enabled. Turn it off to analyze speech across the full source. Fast encoding may increase file sizes. No browser credentials are sent to YouTube by the server.
