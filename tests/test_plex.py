"""Plex: titles as the page shows them, finding a TV's Plex app, and the stream the hub passes on."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["TVCOMMANDER_HOME"] = tempfile.mkdtemp(prefix="tvc-test-plex-")

from tvcommander import plex  # noqa: E402
from tvcommander.config import config_dir  # noqa: E402

LG = {"id": "lg-app", "name": "LG 55UA7500ZUA.BUSYLKR", "address": None}


class Items(unittest.TestCase):
    def test_episode_is_named_by_its_show(self):
        it = plex.item({"ratingKey": 4577, "type": "episode", "title": "Hospital", "grandparentTitle": "Bluey (2018)",
                        "parentIndex": 1, "index": 2, "grandparentThumb": "/show.jpg", "thumb": "/still.jpg",
                        "duration": 438000, "viewOffset": 270000})
        self.assertEqual(it["key"], "4577")
        self.assertEqual(it["title"], "Bluey (2018)")
        self.assertEqual(it["subtitle"], "S1 E2 · Hospital")
        self.assertEqual((it["poster"], it["still"]), ("/show.jpg", "/still.jpg"))
        self.assertFalse(it["watched"])

    def test_season_and_show(self):
        season = plex.item({"ratingKey": 1, "type": "season", "title": "Season 1", "parentTitle": "Bluey", "leafCount": 52})
        self.assertEqual(season["subtitle"], "Season 1 · 52 episodes")
        show = plex.item({"ratingKey": 2, "type": "show", "title": "Bluey", "childCount": 1, "year": 2018})
        self.assertEqual(show["subtitle"], "1 season · 2018")

    def test_show_is_watched_only_when_every_episode_is(self):
        self.assertFalse(plex.item({"ratingKey": 4, "type": "show", "title": "Bluey", "viewCount": 9,
                                    "leafCount": 52, "viewedLeafCount": 9})["watched"])
        self.assertTrue(plex.item({"ratingKey": 5, "type": "season", "title": "Season 1",
                                   "leafCount": 6, "viewedLeafCount": 6})["watched"])

    def test_watched_movie(self):
        self.assertTrue(plex.item({"ratingKey": 3, "type": "movie", "title": "2012", "viewCount": 1})["watched"])


class Players(unittest.TestCase):
    def test_model_number_in_both_names(self):
        tv = {"name": "LG webOS TV UA7500ZUA", "model": "55UA7500ZUA", "host": "192.168.1.65"}
        self.assertEqual(plex.player_for(tv, [LG]), LG)

    def test_address_wins(self):
        other = {"id": "x", "name": "Living room", "address": "192.168.1.40"}
        self.assertEqual(plex.player_for({"name": "VIZIOTV", "host": "192.168.1.40"}, [LG, other]), other)

    def test_no_match_for_a_vizio(self):
        tv = {"name": "VIZIOTV - Den", "model": "WHD32M-1031", "host": "192.168.1.40"}
        self.assertIsNone(plex.player_for(tv, [LG]))


class Streams(unittest.TestCase):
    def setUp(self):
        (config_dir() / "plex.json").unlink(missing_ok=True)
        (config_dir() / "box.json").write_text(json.dumps(
            {"client_id": "old-box", "plex": {"base": "http://192.168.1.10:32400", "token": "secret", "name": "Desktop"}}))
        self.px = plex.Plex(None)

    def tearDown(self):
        (config_dir() / "box.json").unlink(missing_ok=True)

    def test_old_box_sign_in_is_used(self):
        self.assertTrue(self.px.signed_in)
        self.assertEqual(self.px.status()["server"], "Desktop")
        self.assertEqual(json.loads((config_dir() / "plex.json").read_text())["client_id"], "old-box")

    def test_stream_path_has_no_token_and_starts_at_the_offset(self):
        sid, path = self.px.new_stream("2373", 95_000)
        self.assertNotIn("secret", path)
        q = parse_qs(urlparse("http://x/" + path).query)
        self.assertEqual(q["offset"], ["95"])
        self.assertEqual(q["path"], ["/library/metadata/2373"])
        tail, query = path.split("?", 1)
        self.assertTrue(self.px.stream_target(sid, tail, query).startswith("http://192.168.1.10:32400/video/"))

    def test_only_its_own_streams_are_passed_on(self):
        sid, _ = self.px.new_stream("1", 0)
        self.assertIsNone(self.px.stream_target("someone-else", "video/:/transcode/universal/start.m3u8", ""))
        self.assertIsNone(self.px.stream_target(sid, "library/sections", ""))
        self.assertIsNone(self.px.stream_target(sid, "video/:/transcode/universal/../../library", ""))
        self.px.sign_out()
        self.assertIsNone(self.px.stream_target(sid, "video/:/transcode/universal/start.m3u8", ""))


class Filters(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.px = plex.Plex(None)
        self.px.data.update(token="t", base="http://plex:32400", name="Desktop")
        self.asked = []

        async def get(path, timeout=10):
            self.asked.append(path)
            return {"totalSize": 0}
        self.px.get = get

    async def test_filters_reach_plex_and_junk_does_not(self):
        await self.px.library("1", 0, "audienceRating:desc",
                              {"genre": "10189", "contentRating": "18%2B", "decade": "2010&x=1", "unwatched": "1"}, "movie")
        path = self.asked[-1]
        self.assertIn("sort=audienceRating:desc", path)
        self.assertIn("&genre=10189", path)
        self.assertIn("&contentRating=18%2B", path)
        self.assertIn("&unwatched=1", path)
        self.assertNotIn("decade", path)

    async def test_unwatched_shows_and_unknown_sort(self):
        await self.px.library("2", 0, "drop table", {"unwatched": "1"}, "show")
        self.assertIn("sort=titleSort", self.asked[-1])
        self.assertIn("&unwatchedLeaves=1", self.asked[-1])


if __name__ == "__main__":
    unittest.main()
