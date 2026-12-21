"""Verify an authorized YouTube export or a local fixture on a deployed service."""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse
import requests


def check(base, source):
    base = base.rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("Use HTTPS for remote deployments")
    session = requests.Session()
    if password := os.getenv("BACCHI_PASSWORD"):
        session.auth = ("bacchi", password)
    session.headers["X-Bacchi"] = "1"
    data = dict(length=15, count=1, ratio="original", captions="on")
    if source.startswith("https://"):
        data["url"] = source
        result = session.post(base + "/jobs", data=data, timeout=30)
    else:
        with open(source, "rb") as fixture:
            result = session.post(
                base + "/jobs", data=data, files={"file": fixture}, timeout=90
            )
    result.raise_for_status()
    key = result.json()["id"]
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        result = session.get(base + "/jobs/" + key, timeout=20)
        result.raise_for_status()
        state = result.json()
        if "error" in state:
            raise RuntimeError(state["error"])
        if state.get("clips"):
            break
        time.sleep(2)
    else:
        raise TimeoutError("Export exceeded ten minutes")
    path = state["clips"][0]["file"]
    if not path.startswith("/clips/" + key + "/"):
        raise ValueError("Unexpected clip path")
    with tempfile.TemporaryDirectory() as folder:
        clip = Path(folder) / "sample.mp4"
        with session.get(base + path, stream=True, timeout=60) as response:
            response.raise_for_status()
            with clip.open("wb") as output:
                for block in response.iter_content(65536):
                    output.write(block)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-xerror",
                "-i",
                str(clip),
                "-map",
                "0:v:0",
                "-f",
                "null",
                "-",
            ],
            check=True,
        )
        print("Decoded exported video successfully")


if __name__ == "__main__":
    check(*sys.argv[1:])
