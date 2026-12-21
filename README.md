# Bacchi Clipper

Find highlights in long videos, add English captions and download MP4 clips. The web interface runs on your machine. Local Vosk speech recognition supplies word timestamps. A heuristic ranks openings, speech density, volume changes and word boundaries. Review the results for meaning, transcription errors and framing. The ranking cannot predict views.

## Run locally

Use Python 3.12 on Linux with FFmpeg and ffprobe on PATH. FFmpeg needs libx264, AAC and libass. Install curl and unzip for model setup.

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

Open http://127.0.0.1:8000 and keep the tab open during processing. Choose a file up to 1 GB and two hours or paste an authorized public YouTube link. Import depends on network access and yt-dlp finding a combined audio/video stream. Some sources require an updated yt-dlp or a JavaScript runtime. Upload the original if import fails.

## Privacy and scope

This is a single-user development server. Keep it local. Public hosting requires authentication, isolation of media processing, quotas and retention controls. Job status lives in memory. Input files are removed after processing. Exports remain under media/ until manually deleted. Recent clip links live in browser local storage. Anyone with server access and a clip URL can read that clip.

The [Vosk English model](https://alphacephei.com/vosk/models) is downloaded separately under Apache 2.0. No weights, user videos or credentials ship in this repository.
