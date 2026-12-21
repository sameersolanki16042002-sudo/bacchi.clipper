import json, re, subprocess, uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, parse_qs
import numpy as np
import vosk, yt_dlp
from flask import Flask, request, send_from_directory, abort

app = Flask(__name__)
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


def analyze(src):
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
            "-i",
            src,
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
            if rec.AcceptWaveform(chunk):
                words.extend(json.loads(rec.Result()).get("result", []))
    words.extend(json.loads(rec.FinalResult()).get("result", []))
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
        score += 2 * len(hooks.intersection(w["word"] for w in segment[:9]))
        score += min(3, len(segment) / length)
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
    return chosen


def process(folder, url, length, count, ratio, captions):
    job = jobs[folder.name]
    src = folder / "input"
    try:
        if url:
            job["status"] = "Importing from YouTube"
            with yt_dlp.YoutubeDL(
                dict(
                    outtmpl=str(src),
                    format="best[height<=1080][vcodec!=none][acodec!=none]",
                    noplaylist=True,
                    max_filesize=1024**3,
                    match_filter=lambda info, **kw: (
                        "Live stream" if info.get("is_live") else None
                    ),
                    quiet=True,
                )
            ) as dl:
                dl.download([url])
            if not src.exists():
                raise ValueError()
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
        duration = float(probe["format"]["duration"])
        if not 1 <= duration <= 7200 or not any(
            x["codec_type"] == "video" for x in probe["streams"]
        ):
            raise ValueError()
        job["status"] = "Finding highlights"
        words, levels = analyze(src)
        picks = rank(words, levels, duration, length, count)
        clips = []
        for i, (s, segment) in enumerate(picks, 1):
            job["status"] = f"Rendering clip {i} of {len(picks)}"
            filters = {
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
                    "-protocol_whitelist",
                    "file",
                    "-format_whitelist",
                    "mov,matroska,webm,avi,flv,mpegts,mpeg",
                    "-ss",
                    str(s),
                    "-i",
                    src,
                    "-t",
                    str(length),
                    "-vf",
                    filters,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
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
    except Exception:
        app.logger.exception("Clip failed")
        job.update(
            error=(
                "YouTube import unavailable. Upload your original file instead."
                if job["status"].startswith("Import")
                else "Could not process this video. Try a playable MP4 between 1 second and 2 hours."
            )
        )
    finally:
        for path in folder.iterdir():
            if not path.name.startswith("bacchi-"):
                path.unlink()


@app.get("/")
def home():
    return send_from_directory(root, "index.html")


@app.post("/jobs")
def create():
    url = youtube(request.form.get("url", "").strip())
    file = request.files.get("file")
    if not file and not url:
        return {"error": "Choose a video or enter a valid HTTPS YouTube link."}, 400
    length = request.form.get("length", type=int)
    count = request.form.get("count", type=int)
    ratio = request.form.get("ratio")
    if (
        length not in (15, 30, 60, 90)
        or count not in (1, 3, 5, 10)
        or ratio not in ("original", "vertical", "square")
    ):
        abort(400)
    key = uuid.uuid4().hex
    folder = media / key
    folder.mkdir(parents=True)
    if file:
        file.save(folder / "input")
    jobs[key] = dict(status="Queued")
    pool.submit(
        process,
        folder,
        None if file else url,
        length,
        count,
        ratio,
        request.form.get("captions") == "on",
    )
    return {"id": key}


@app.get("/jobs/<key>")
def status(key):
    return jobs.get(key) or abort(404)


@app.get("/clips/<key>/<name>")
def clip(key, name):
    if not re.fullmatch("[a-f0-9]{32}", key) or not re.fullmatch(
        r"bacchi-\d+\.mp4", name
    ):
        abort(404)
    return send_from_directory(media / key, name)


if __name__ == "__main__":
    app.run(port=8000)
