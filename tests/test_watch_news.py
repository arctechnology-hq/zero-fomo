"""Annual-event watch (annual_watch.py) and the local news reader
(inbox/news_bridge.py).

    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "inbox"))

import annual_watch as W  # noqa: E402
import confidence as C  # noqa: E402
import extract as X  # noqa: E402
import news_bridge as N  # noqa: E402


class Season(unittest.TestCase):
    def test_single_month_and_a_season_over_new_year(self):
        self.assertEqual(W.season([7], date(2026, 12, 15)), (date(2027, 7, 1), date(2027, 7, 31)))
        self.assertEqual(W.season([12, 1], date(2026, 12, 15)), (date(2026, 12, 1), date(2027, 1, 31)))
        self.assertEqual(W.season([12, 1], date(2027, 1, 20)), (date(2026, 12, 1), date(2027, 1, 31)))
        self.assertEqual(W.season([12, 1], date(2027, 2, 1)), (date(2027, 12, 1), date(2028, 1, 31)))

    def test_bad_months(self):
        self.assertIsNone(W.season([], date(2026, 1, 1)))
        self.assertIsNone(W.season([13], date(2026, 1, 1)))
        self.assertIsNone(W.season("soon", date(2026, 1, 1)))


class Watch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.feeds, self.reg = os.path.join(t, "feeds"), os.path.join(t, "registry")
        self.state = os.path.join(t, "feeds", "health", "state.json")
        self.report = os.path.join(t, "feeds", "health", "watch.json")
        os.makedirs(self.reg)
        with open(os.path.join(self.reg, "BS.json"), "w", encoding="utf-8") as fh:
            json.dump({"annual_events": [
                {"name": "Christmas Carnival", "months": [12, 1], "aliases": ["Christmas Carnival"]},
                {"name": "Crab Fest", "months": [6], "market": "bs-andros", "aliases": ["Crab Fest"]},
                {"name": "Beat Retreat", "aliases": ["Beat Retreat"]},
            ]}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def feed(self, market, names):
        os.makedirs(os.path.join(self.feeds, market), exist_ok=True)
        with open(os.path.join(self.feeds, market, "events.json"), "w", encoding="utf-8") as fh:
            json.dump({"events": [{"name": n, "date": "2026-12-20"} for n in names]}, fh)

    def check(self, day):
        return W.check(day, self.feeds, self.reg, self.state, self.report)

    def test_due_and_missing_then_listed(self):
        self.feed("bs-nassau", ["One Blood 30"])
        (row,) = self.check(date(2026, 11, 1))
        self.assertEqual((row["name"], row["status"], row["remind"]), ("Christmas Carnival", "missing", True))
        self.assertIn("starts in about 30 days", row["line"])
        self.feed("bs-nassau", ["One Blood 30", "McCafferty's Christmas Carnival"])
        (row,) = self.check(date(2026, 11, 2))
        self.assertEqual((row["status"], row["remind"]), ("listed", False))
        # Once seen this season it stays found after it leaves the feed
        self.feed("bs-nassau", [])
        self.assertEqual(self.check(date(2027, 1, 25))[0]["status"], "listed")
        # ...and the next season starts clean
        self.assertEqual(self.check(date(2027, 11, 1))[0]["status"], "missing")

    def test_not_asked_too_early_and_only_with_months(self):
        self.feed("bs-nassau", [])
        self.assertEqual(self.check(date(2026, 9, 1)), [])
        names = [r["name"] for r in self.check(date(2027, 5, 1))]
        self.assertEqual(names, ["Crab Fest"])           # Beat Retreat has no months
        self.assertEqual(self.check(date(2027, 5, 1))[0]["market"], "bs-andros")

    def test_any_feed_of_the_country_counts(self):
        self.feed("bs-nassau", [])
        self.feed("bs-freeport", ["Christmas Carnival at the park"])
        self.feed("jm-kingston", ["Crab Fest"])
        self.assertEqual(self.check(date(2026, 12, 1))[0]["status"], "listed")
        self.assertEqual(self.check(date(2027, 6, 2))[0]["status"], "missing")

    def test_reminders_weekly_then_quiet(self):
        self.feed("bs-nassau", [])
        (row,) = self.check(date(2026, 11, 1))
        W.mark_notified([row["key"]], date(2026, 11, 1), self.state)
        self.assertFalse(self.check(date(2026, 11, 5))[0]["remind"])
        self.assertTrue(self.check(date(2026, 11, 8))[0]["remind"])
        W.mark_notified([row["key"]], date(2026, 11, 8), self.state)
        # Well into the season it may already be over: no more repeats
        self.assertFalse(self.check(date(2026, 12, 20))[0]["remind"])
        self.assertEqual(self.check(date(2026, 12, 20))[0]["status"], "missing")

    def test_the_real_registry_loads(self):
        with tempfile.TemporaryDirectory() as t:
            rows = W.check(date(2026, 12, 15), self.feeds, C.REGISTRY_DIR,
                           os.path.join(t, "s.json"), os.path.join(t, "r.json"))
        self.assertIn("McCafferty's Christmas Carnival", [r["name"] for r in rows])


FEED = """<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>Paper</title>
<item><title>Red Cross Fair returns to Government House</title><link>https://paper.example/a1</link>
<guid>a1</guid><description>The fair is back.</description></item>
<item><title>Man charged after festival fight</title><link>https://paper.example/a2</link><guid>a2</guid>
<content:encoded><![CDATA[<p>A man was charged in court yesterday after a fight at a festival last month.</p>]]></content:encoded></item>
<item><title>Budget debate continues</title><link>https://paper.example/a3</link><guid>a3</guid>
<description>MPs spoke for nine hours.</description></item>
<item><title>No link</title><guid>a4</guid><description>x</description></item>
</channel></rss>"""
ARTICLE = ("<html><body><nav><p>" + "menu " * 20 + "</p></nav><article>"
           "<p>The Bahamas Red Cross Fair will be held on Saturday, March 6 at Government House grounds, "
           "organisers said yesterday.</p><p>Gates open at noon and admission is $5 for adults.</p>"
           "<p>short</p></article><script>var p = '<p>" + "x" * 80 + "</p>';</script></body></html>")


class NewsReader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pages = {"https://paper.example/feed": FEED, "https://paper.example/a1": ARTICLE,
                      "https://paper.example/a2": "<p>A man was charged in court yesterday after a "
                                                  "fight at a festival last month, police said.</p>"}
        self.fetched = []

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, url, limit, timeout=30):
        self.fetched.append(url)
        return self.pages[url]

    def run_source(self, seen=None, dry=False, permitted=lambda u: True):
        return N.read_source({"name": "The Paper", "feed": "https://paper.example/feed"},
                             "bs-nassau", self.tmp.name, list(seen or []), dry,
                             fetch=self.fetch, permitted=permitted, pause=0)

    def subs(self):
        out = []
        mdir = os.path.join(self.tmp.name, "bs-nassau")
        for sid in sorted(os.listdir(mdir)) if os.path.isdir(mdir) else []:
            with open(os.path.join(mdir, sid, "submission.json"), encoding="utf-8") as fh:
                out.append(json.load(fh))
        return out

    def test_parse_feed(self):
        items = N.parse_feed(FEED)
        self.assertEqual([i["id"] for i in items], ["a1", "a2", "a3"])
        self.assertIn("charged in court", items[1]["body"])
        self.assertEqual(N.parse_feed("<not xml"), [])

    def test_article_text_keeps_paragraphs_only(self):
        text = N.article_text(ARTICLE)
        self.assertIn("will be held on Saturday", text)
        self.assertNotIn("menu", text)
        self.assertNotIn("xxxx", text)
        self.assertNotIn("short", text)

    def test_announcement_filter(self):
        self.assertTrue(N.announces("The fair will be held on Saturday"))
        self.assertFalse(N.announces("A man was charged after a fight at a festival last month"))
        self.assertFalse(N.announces("The minister will be held to account next week"))

    def test_files_the_announcement_once(self):
        filed, seen = self.run_source()
        self.assertEqual(filed, 1)
        self.assertEqual(seen, ["a1", "a2", "a3"])
        (sub,) = self.subs()
        self.assertEqual((sub["kind"], sub["device"], sub["market"]), ("text", "news:the-paper", "bs-nassau"))
        self.assertEqual(sub["url"], "https://paper.example/a1")
        self.assertEqual(sub["source_hint"], "News: The Paper")
        self.assertTrue(sub["text"].startswith("Red Cross Fair returns"))
        self.assertIn("admission is $5", sub["text"])
        # Short summaries that name an event are read in full; the budget story is not,
        # and the court report is read but not filed
        self.assertEqual(self.fetched, ["https://paper.example/feed", "https://paper.example/a1",
                                        "https://paper.example/a2"])
        filed, _ = self.run_source(seen=seen)
        self.assertEqual((filed, len(self.subs())), (0, 1))

    def test_robots_and_dry_run(self):
        filed, _ = self.run_source(permitted=lambda u: False)
        self.assertEqual((filed, self.fetched), (0, []))
        # Feed allowed, article not: the article is never fetched
        self.run_source(permitted=lambda u: u.endswith("/feed"), dry=True)
        self.assertEqual(self.fetched, ["https://paper.example/feed"])
        filed, _ = self.run_source(dry=True)
        self.assertEqual((filed, self.subs()), (1, []))

    def test_listed_sources_are_well_formed(self):
        with open(N.SOURCES, encoding="utf-8") as fh:
            data = json.load(fh)
        for market, feeds in data.items():
            if market.startswith("_"):
                continue
            self.assertTrue(os.path.exists(os.path.join(ROOT, "markets", f"{market}.json")), market)
            for src in feeds:
                self.assertTrue(src["name"] and src["feed"].startswith("https://"))


class Wiring(unittest.TestCase):
    def test_market_lookup_survives_non_market_files(self):
        X.MARKET_NAMES.clear()
        self.assertEqual(X.market_meta("bs-nassau")[1], "America/Nassau")
        self.assertNotEqual(X.market_meta("us-miami")[1], "UTC")   # sorts after regions.json

    def test_a_news_report_scores_as_a_listing(self):
        self.assertEqual(C.source_class("news"), C.AGGREGATOR)
        self.assertEqual(C.source_class("community"), C.COMMUNITY)


if __name__ == "__main__":
    unittest.main()
