"""Resolve authorized YouTube links once and seek directly into media streams."""

import json
from urllib.parse import urlparse
import yt_dlp
import numpy as np


class ImportFailure(Exception):
    pass


def transcript(dl, info):
    for tracks in (info.get("subtitles") or {}, info.get("automatic_captions") or {}):
        for lang in ("en-orig", "en", "en-US", "en-GB"):
            for track in tracks.get(lang, []):
                if track.get("ext") != "json3":
                    continue
                try:
                    with dl.urlopen(track["url"]) as response:
                        events = json.loads(response.read(16000000))["events"]
                    words = []
                    for event in events:
                        tokens = "".join(
                            seg.get("utf8", "") for seg in event.get("segs", [])
                        ).split()
                        if not tokens or not event.get("dDurationMs"):
                            continue
                        start = event["tStartMs"] / 1000
                        step = min(0.65, event["dDurationMs"] / 1000 / len(tokens))
                        for j, token in enumerate(tokens):
                            words.append(
                                dict(
                                    start=start + j * step,
                                    end=start + (j + 1) * step,
                                    word=token,
                                )
                            )
                    if words:
                        return sorted(words, key=lambda w: w["start"])
                except Exception:
                    continue
    return []


def resolve(url, job, src, analyze):
    job["status"] = "Checking YouTube streams"
    opts = dict(
        noplaylist=True,
        quiet=True,
        socket_timeout=15,
        extractor_retries=1,
        js_runtimes={"node": {}, "deno": {}},
        format="bv[height<=1080][protocol=https]+ba[protocol=https]/b[height<=1080][protocol=https]",
    )
    with yt_dlp.YoutubeDL(opts) as dl:
        info = dl.extract_info(url, download=False)
        duration = info.get("duration") or 0
        if info.get("is_live") or not 1 <= duration <= 7200:
            raise ImportFailure("Choose a completed video up to two hours long.")
        streams = info.get("requested_formats") or [info]
        for stream in streams:
            parsed = urlparse(stream["url"])
            if parsed.scheme != "https" or not (parsed.hostname or "").endswith(
                ".googlevideo.com"
            ):
                raise ImportFailure("This video has no supported direct stream.")
        job["status"] = "Scanning English captions"
        words = transcript(dl, info)
        levels = np.array([])
        if not words:
            audio = next(
                (
                    f
                    for f in reversed(info["formats"])
                    if f.get("protocol") == "https"
                    and f.get("vcodec") == "none"
                    and f.get("acodec") not in (None, "none")
                    and (f.get("abr") or 0) <= 96
                ),
                None,
            )
            if not audio:
                audio = next((f for f in streams if f.get("vcodec") == "none"), None)
            if not audio:
                raise ImportFailure(
                    "No English transcript or separate audio stream was available."
                )
            job["status"] = "Fetching audio only"
            with dl.urlopen(audio["url"]) as response, src.open("wb") as output:
                while chunk := response.read(256 * 1024):
                    output.write(chunk)
                    if output.tell() > 256 * 1024**2:
                        raise ImportFailure("Audio exceeds 256 MB.")
            job["status"] = "Finding highlights in audio"
            words, levels = analyze(src)
            if not levels.size:
                raise ImportFailure("Could not decode YouTube audio.")
    return streams, duration, words, levels


def seek(streams, start):
    args = []
    for stream in streams:
        headers = stream.get("http_headers", {})
        args.extend(
            [
                "-protocol_whitelist",
                "https,tls,tcp",
                "-rw_timeout",
                "20000000",
                "-user_agent",
                headers.get("User-Agent", "Mozilla/5.0"),
                "-ss",
                str(start),
                "-i",
                stream["url"],
            ]
        )
    return args + ["-map", "0:v:0", "-map", f"{len(streams)-1}:a:0"]
