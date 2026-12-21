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
