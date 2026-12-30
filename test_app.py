import unittest
import numpy as np
from app import youtube, rank


class TestClipper(unittest.TestCase):
    def test_import(self):
        self.assertEqual(
            youtube("https://youtu.be/BaW_jenozKc?t=30"),
            "https://www.youtube.com/watch?v=BaW_jenozKc",
        )
        for url in [
            "https://youtube.com.fake/watch?v=BaW_jenozKc",
            "file:///etc",
            "https://[",
        ]:
            self.assertFalse(youtube(url))

    def test_highlights(self):
        picks = rank([dict(start=40, end=41, word="why")], np.ones(90), 90, 15, 3)
        self.assertTrue(picks[0][1])
        times = sorted(t for t, _ in picks)
        self.assertEqual(len(times), 3)
        self.assertGreaterEqual(min(np.diff(times)), 15)

    def test_short_silent(self):
        self.assertEqual(rank([], np.array([]), 4, 30, 5), [(0, [])])


from unittest.mock import patch, Mock
from io import BytesIO
from source import resolve, seek
from app import app
import os


class TestOnline(unittest.TestCase):
    def test_access(self):
        with patch.dict(os.environ, BACCHI_PASSWORD="sample"):
            client = app.test_client()
            self.assertIn(b"App password", client.get("/").data)
            self.assertEqual(client.get("/youtube-status").status_code,401)
            self.assertEqual(client.post("/login",data={"password":"wrong"}).status_code,401)
            with client.post("/login",data={"password":"sample"},follow_redirects=True) as result:
                self.assertIn(b"Video source", result.data)
            client=app.test_client()
            with client.get("/", auth=("bacchi", "sample")) as response:
                self.assertEqual(response.status_code, 200)
            self.assertEqual(
                client.post("/jobs", auth=("bacchi", "sample")).status_code, 403
            )

    @patch("source.yt_dlp.YoutubeDL")
    def test_two_hours(self, mock):
        dl = mock.return_value.__enter__.return_value
        dl.extract_info.return_value = dict(
            duration=7200,
            requested_formats=[
                dict(url="https://a.googlevideo.com/video"),
                dict(url="https://a.googlevideo.com/audio"),
            ],
            subtitles={"en": [dict(ext="json3", url="caption")]},
        )
        dl.urlopen.return_value = BytesIO(
            b'{"events":[{"tStartMs":7040000,"dDurationMs":1500,"segs":[{"utf8":"Why this matters"}]}]}'
        )
        analyze = Mock()
        streams, duration, words, _ = resolve("link", {}, None, analyze)
        dl.extract_info.assert_called_once_with("link", download=False)
        dl.urlopen.assert_called_once_with("caption")
        analyze.assert_not_called()
        self.assertEqual(words[0]["start"], 7040)
        self.assertEqual(seek(streams, 7040).count("7040"), 2)

    @patch("source.yt_dlp.YoutubeDL")
    def test_audio_only(self, mock):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        dl = mock.return_value.__enter__.return_value
        track = dict(
            url="https://a.googlevideo.com/audio",
            protocol="https",
            vcodec="none",
            acodec="opus",
            abr=64,
        )
        dl.extract_info.return_value = dict(
            duration=3600, url="https://a.googlevideo.com/video", formats=[track]
        )
        dl.urlopen.return_value = BytesIO(b"audio")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "input"
            resolve("link", {}, path, lambda src: ([], np.ones(1)))
            self.assertEqual(path.read_bytes(), b"audio")
            dl.urlopen.assert_called_once_with(track["url"])

    def test_transcript(self):
        r = app.test_client().post(
            "/moments",
            headers={"X-Bacchi": "1"},
            data=dict(
                url="https://youtu.be/BaW_jenozKc",
                length=30,
                count=3,
                transcript="0:00\nIntro\n0:45\nWhy this matters\n1:30\nDone",
            ),
        )
        self.assertIn(r.json["moments"][0]["start"], (44, 45))

    def test_private_job_and_queue(self):
        from concurrent.futures import Future
        from app import jobs
        first, second = app.test_client(), app.test_client()
        pending = Future()
        args = dict(headers={"X-Bacchi": "1"}, data=dict(
            url="https://youtu.be/BaW_jenozKc", length=15, count=1, ratio="original"))
        with patch("app.pool.submit", return_value=pending):
            key = first.post("/jobs", **args).json["id"]
            try:
                self.assertEqual(first.post("/jobs", **args).status_code, 429)
                self.assertEqual(first.get("/jobs/"+key).json, {"status":"Queued"})
                self.assertEqual(second.get("/jobs/"+key).status_code, 404)
                self.assertEqual(second.get("/clips/"+key+"/bacchi-1.mp4").status_code, 404)
            finally:
                pending.set_result(None)
                jobs.pop(key)
                from app import media
                (media/key).rmdir()
