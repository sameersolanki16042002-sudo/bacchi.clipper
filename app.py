import os, secrets, threading, shutil, time
import json, re, subprocess, uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, parse_qs
import numpy as np
import vosk
from source import resolve, seek, ImportFailure
from flask import (
    redirect,
    render_template_string,
    Flask,
    request,
    send_from_directory,
    abort,
    session,
)

app = Flask(__name__)
app.secret_key = secrets.token_bytes(32)
app.config.update(
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=bool(os.getenv("RENDER")),
)
app.config["MAX_CONTENT_LENGTH"] = 1024**3 + 65536
root = Path(__file__).resolve().parent
media = root / "media"
pool = ThreadPoolExecutor(1)
jobs = {}
vosk.SetLogLevel(-1)
model = vosk.Model(str(root / "model"))
hooks = set(
    "why how never secret mistake biggest shocking imagine truth stop what nobody first surprised actually".split()
)


def youtube(url):
    try:
        p = urlparse(url)
    except ValueError:
        return None
    parts = p.path.strip("/").split("/")
    if p.scheme != "https":
        return
    if p.hostname == "youtu.be":
        key = parts[0]
    elif p.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if parts == ["watch"]:
            key = parse_qs(p.query).get("v", [""])[0]
        elif len(parts) == 2 and parts[0] in ("shorts", "embed", "live"):
            key = parts[1]
        else:
            return
    else:
        return
    if re.fullmatch("[a-zA-Z0-9_-]{11}", key):
        return "https://www.youtube.com/watch?v=" + key


def analyze(src, speech=True, start=0, length=None):
    # Process one second at a time so memory use stays bounded on long recordings.
    rec = vosk.KaldiRecognizer(model, 16000)
    rec.SetWords(True)
    words = []
    levels = []
    with subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "mov,matroska,webm,avi,flv,mpegts,mpeg",
            *(["-ss", str(start)] if start else []),
            "-i",
            src,
            *(["-t", str(length)] if length else []),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "-",
        ],
        stdout=subprocess.PIPE,
    ) as proc:
        while chunk := proc.stdout.read(32000):
            levels.append(
                np.log1p(np.abs(np.frombuffer(chunk, dtype="<i2").astype(float)).mean())
            )
            if speech and rec.AcceptWaveform(chunk):
                words.extend(json.loads(rec.Result()).get("result", []))
    if speech:
        words.extend(json.loads(rec.FinalResult()).get("result", []))
    for word in words:
        word["start"] += start
        word["end"] += start
    return words, np.array(levels)


def rank(words, levels, duration, length, count):
    length = min(length, duration)
    starts = {0, max(0, duration - length)}
    starts.update(range(0, int(duration - length), 2))
    for i, w in enumerate(words):
        if not i or w["start"] - words[i - 1]["end"] > 0.28:
            starts.add(min(duration - length, max(0, w["start"] - 0.12)))
    candidates = []
    from bisect import bisect_left

    times = [w["start"] for w in words]
    for s in sorted(starts):
        e = s + length
        a, b = bisect_left(times, s), bisect_left(times, e)
        segment = words[a:b]
        energy = levels[int(s) : int(e + 0.999)]
        score = energy.mean() + energy.std() if energy.size else 0
        score += 2 * len(
            hooks.intersection(w["word"].lower().strip(".,!?") for w in segment[:9])
        )
        score += min(3, len(segment) / length)
        if segment:
            score -= min(5, segment[0]["start"] - s)
        if a and words[a - 1]["end"] > s:
            score -= 3
        if b and words[b - 1]["end"] > e:
            score -= 3
        candidates.append((score, s, segment))
    chosen = []
    for _, s, segment in sorted(candidates, key=lambda c: -c[0]):
        if all(abs(s - other) >= length - 0.01 for other, _ in chosen):
            chosen.append((s, segment))
            if len(chosen) == count:
                break
    if count == 2 and len(chosen) < 2 and duration >= 2 * length:
        first = next(
            c
            for c in sorted(candidates, key=lambda c: -c[0])
            if c[1] >= length or c[1] <= duration - 2 * length
        )
        other = max(
            (c for c in candidates if abs(c[1] - first[1]) >= length),
            key=lambda c: c[0],
        )
        return [(c[1], c[2]) for c in (first, other)]
    return chosen


def process(folder, url, length, count, ratio, captions, fast=False, recorded=False):
    job = jobs[folder.name]
    src = folder / "input"
    try:

        def scan(path):
            return analyze(path, speech=not fast)

        if url:
            streams, duration, words, levels = resolve(url, job, src, scan)
        else:
            job["status"] = "Reading video"
            probe = json.loads(
                subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "file",
                        "-format_whitelist",
                        "mov,matroska,webm,avi,flv,mpegts,mpeg",
                        "-show_format",
                        "-show_streams",
                        "-of",
                        "json",
                        src,
                    ]
                )
            )
            duration = float(probe["format"].get("duration", length if recorded else 0))
            if not 1 <= duration <= 7200 or not any(
                x["codec_type"] == "video" for x in probe["streams"]
            ):
                raise ValueError()
            job["status"] = "Finding highlights"
            words, levels = ([], np.array([])) if recorded else scan(src)
        picks = rank(words, levels, duration, length, count)
        if recorded:
            picks = [(0, [])]
        clips = []
        for i, (s, segment) in enumerate(picks, 1):
            job["status"] = f"Rendering clip {i} of {len(picks)}"
            if captions and not segment and (fast or recorded) and src.exists():
                job["status"] = f"Captioning clip {i} of {len(picks)}"
                segment, _ = analyze(src, start=s, length=length)
                job["status"] = f"Rendering clip {i} of {len(picks)}"
            filters = {
                "fullhd": "scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1",
                "original": "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "vertical": "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280",
                "square": "scale=720:720:force_original_aspect_ratio=increase,crop=720:720",
            }[ratio]
            if captions and segment:

                def stamp(t):
                    ms = round((t - s) * 1000)
                    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"

                with (folder / "sub.srt").open("w") as f:
                    for j in range(0, len(segment), 5):
                        group = segment[j : j + 5]
                        print(
                            j // 5 + 1,
                            stamp(group[0]["start"])
                            + " --> "
                            + stamp(group[-1]["end"]),
                            " ".join(w["word"] for w in group),
                            "",
                            sep="\n",
                            file=f,
                        )
                filters += (
                    ",subtitles=sub.srt:force_style='Bold=1,MarginV=28,Fontsize=15'"
                )
            name = f"bacchi-{i}.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    *(
                        seek(streams, s)
                        if url
                        else [
                            "-protocol_whitelist",
                            "file",
                            "-format_whitelist",
                            "mov,matroska,webm,avi,flv,mpegts,mpeg",
                            "-ss",
                            str(s),
                            "-i",
                            src,
                        ]
                    ),
                    "-t",
                    str(length),
                    "-vf",
                    filters,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "superfast" if fast else "veryfast",
                    "-threads",
                    "2",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    name,
                ],
                cwd=folder,
                check=True,
            )
            clips.append(
                dict(
                    file=f"/clips/{folder.name}/{name}",
                    start=round(s, 1),
                    text=" ".join(w["word"] for w in segment[:10]),
                )
            )
        job.update(status="Done", clips=clips)
    except ImportFailure as error:
        job.update(error=str(error))
    except Exception as exc:
        if url:
            detail = str(exc).lower()
            message = "Bacchi could not read this YouTube video. Try the timestamped transcript below."
            if "network is unreachable" in detail:
                message = "This server cannot reach YouTube. Link-to-MP4 export is offline. Upload a file for MP4 clips or paste a transcript for timestamps."
            elif "tunnel connection failed: 403" in detail:
                message = "This server’s network blocked YouTube (HTTP 403). Retrying here won’t help. Use the transcript below for timestamp links or upload a file for MP4 export."
            elif "timed out" in detail or "timeout" in detail:
                message = "The server timed out connecting to YouTube. Use the transcript below to find highlights."
            elif "403" in detail:
                message = "The server received HTTP 403 while requesting YouTube data. Use the transcript below to find highlights."
            elif "sign in" in detail or "private video" in detail:
                message = "YouTube asked this server to sign in. For authorized videos, record the selected section in your browser below or use a cloud file."
            elif "format is not available" in detail:
                message = "YouTube did not offer a compatible direct video stream."
            elif isinstance(exc, subprocess.CalledProcessError):
                message = (
                    "Bacchi found the video but could not render the selected segment."
                )
            job.update(error=message, transcript=True)
        else:
            app.logger.exception("Clip failed")
            job.update(
                error="Could not process this video. Try a playable MP4 between 1 second and 2 hours."
            )
    finally:
        for path in folder.iterdir():
            if not path.name.startswith("bacchi-"):
                path.unlink()


slots = threading.BoundedSemaphore(4)
active = set()
queue_lock = threading.Lock()


def release_slot(owner):
    with queue_lock:
        active.discard(owner)
        slots.release()


def owned_job(key):
    job = jobs.get(key)
    if not job or job.get("owner") != session.get("owner") or not session.get("owner"):
        abort(404)
    return job


@app.after_request
def private_media(response):
    if request.path.startswith(("/jobs", "/clips/")):
        response.headers["Cache-Control"] = "private, no-store"
    return response


def login_page(failed=False):
    service = os.getenv("RENDER_SERVICE_ID")
    dashboard = f"https://dashboard.render.com/web/{service}/env" if service else None
    html = render_template_string(
        (root / "login.html").read_text(), failed=failed, dashboard=dashboard
    )
    return (
        html,
        401 if failed else 200,
        {"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


@app.post("/login")
def login():
    if request.content_length is None or request.content_length > 2048:
        abort(413)
    password = os.getenv("BACCHI_PASSWORD")
    if password and not secrets.compare_digest(
        request.form.get("password", "").encode(), password.encode()
    ):
        return login_page(True)
    session["authenticated"] = True
    return redirect("/", code=303)


@app.before_request
def protect():
    password = os.environ.get("BACCHI_PASSWORD")
    auth = request.authorization
    if request.endpoint == "login":
        return
    if (
        password
        and not session.get("authenticated")
        and not (
            auth
            and auth.type == "basic"
            and auth.username == "bacchi"
            and secrets.compare_digest(
                (auth.password or "").encode(), password.encode()
            )
        )
    ):
        if request.endpoint == "home":
            return login_page()
        return {"error": "Session expired. Refresh to sign in."}, 401
    if request.method == "POST" and request.headers.get("X-Bacchi") != "1":
        abort(403)


def expire():
    while True:
        if media.exists():
            for folder in media.iterdir():
                job = jobs.get(folder.name)
                if job and not ("error" in job or "clips" in job):
                    continue
                if (
                    re.fullmatch("[a-f0-9]{32}", folder.name)
                    and time.time() - folder.stat().st_mtime > 86400
                ):
                    shutil.rmtree(folder, ignore_errors=True)
                    jobs.pop(folder.name, None)
        time.sleep(900)


threading.Thread(target=expire, daemon=True).start()


@app.get("/")
def home():
    session.setdefault("owner", secrets.token_hex(24))
    return send_from_directory(root, "index.html")


@app.post("/moments")
def moments():
    url = youtube(request.form.get("url", "").strip())
    length = request.form.get("length", type=int)
    count = request.form.get("count", type=int)
    if not url or length not in (15, 30, 45, 60, 90) or count not in (1, 2, 3, 5, 10):
        return {"error": "Enter a YouTube link and choose clip settings."}, 400
    text = request.form.get("transcript", "")
    if len(text) > 300000:
        return {"error": "Use up to 300,000 characters."}, 400
    words = []
    for match in re.finditer(
        r"(?m)^[ \t]*(?:(\d{1,2}):)?(\d{1,2}):([0-5]\d)\s+([^\n]+)", text
    ):
        h, m, s, line = match.groups()
        t = int(h or 0) * 3600 + int(m) * 60 + int(s)
        if t > 7200 or (words and t < words[-1]["start"]):
            continue
        words.extend(dict(start=t, end=t + 0.1, word=w) for w in line.split()[:60])
    if not words or words[-1]["start"] <= words[0]["start"]:
        return {
            "error": "Include at least two increasing timestamps, like 0:00 and 0:15, each followed by speech."
        }, 400
    picks = rank(words, np.array([]), words[-1]["start"] + 3, length, count)
    return {
        "moments": [
            dict(
                start=int(t),
                end=min(int(t) + length, words[-1]["start"] + 3),
                link=url + "&t=" + str(int(t)) + "s",
                quote=" ".join(w["word"] for w in segment[:14]),
            )
            for t, segment in picks
            if segment
        ]
    }


@app.get("/youtube-status")
def youtube_status():
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError

    try:
        with urlopen(Request("https://www.youtube.com/", method="HEAD"), timeout=4):
            return {"offline": False}
    except HTTPError:
        # A response to HEAD doesn't establish whether extraction will work.
        return {"offline": False}
    except OSError as exc:
        detail = str(exc).lower()
        return {
            "offline": any(
                x in detail
                for x in ("network is unreachable", "tunnel connection failed: 403")
            )
        }


@app.post("/jobs")
def create():
    owner = session.setdefault("owner", secrets.token_hex(24))
    with queue_lock:
        if owner in active:
            return {
                "error": "You already have a video processing. Wait for it to finish."
            }, 429
        if not slots.acquire(False):
            return {"error": "The free queue is full. Try again shortly."}, 429
        active.add(owner)
    try:
        response = enqueue(owner)
    except Exception:
        release_slot(owner)
        raise
    if isinstance(response, tuple):
        release_slot(owner)
    return response


def enqueue(owner):
    url = youtube(request.form.get("url", "").strip())
    file = request.files.get("file")
    if not file and not url:
        return {"error": "Choose a video or enter a valid HTTPS YouTube link."}, 400
    length = request.form.get("length", type=int)
    count = request.form.get("count", type=int)
    ratio = request.form.get("ratio")
    if (
        length not in (15, 30, 45, 60, 90)
        or count not in (1, 2, 3, 5, 10)
        or ratio not in ("original", "vertical", "square", "fullhd")
    ):
        abort(400)
    key = uuid.uuid4().hex
    folder = media / key
    folder.mkdir(parents=True)
    if file:
        file.save(folder / "input")
    jobs[key] = dict(status="Queued", owner=owner)
    future = pool.submit(
        process,
        folder,
        None if file else url,
        length,
        count,
        ratio,
        request.form.get("captions") == "on",
        request.form.get("fast") == "on",
        bool(file and request.form.get("recorded") == "1"),
    )
    future.add_done_callback(lambda _: release_slot(owner))
    return {"id": key}


@app.get("/jobs/<key>")
def status(key):
    return {k: v for k, v in owned_job(key).items() if k != "owner"}


@app.get("/clips/<key>/<name>")
def clip(key, name):
    owned_job(key)
    if not re.fullmatch("[a-f0-9]{32}", key) or not re.fullmatch(
        r"bacchi-\d+\.mp4", name
    ):
        abort(404)
    return send_from_directory(media / key, name)


if __name__ == "__main__":
    app.run(port=8000)
