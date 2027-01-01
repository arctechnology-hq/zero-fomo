"""Multi-day runs (end_date) and the season-page reader.

    python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import confidence as C  # noqa: E402
import comprehensive_bahamas_scraper as S  # noqa: E402

CARNIVAL_PAGE = """<html><head><title>McCafferty’s Christmas Carnival | Nassau, The Bahamas</title>
<meta name="description" content="Rides, games and food at Clifford Park."></head><body>
<script>var x = "Jan 1 2020 - Jan 2 2020";</script>
<h1>THE MAGIC IS BACK</h1><p>Dec 4 2026</p><p>– through</p><p>Jan 17 2027</p>
<p>When December 4, 2026 – January 17, 2027 Where Clifford Park West Bay Street</p></body></html>"""


class RunEnd(unittest.TestCase):
    def test_a_run_of_several_days(self):
        self.assertEqual(S.run_end("2026-12-04", "2027-01-17"), "2027-01-17")
        self.assertEqual(S.run_end("2026-12-04", "2026-12-05", 22), "2026-12-05")

    def test_a_party_past_midnight_is_one_night(self):
        self.assertEqual(S.run_end("2026-12-19", "2026-12-20", 2), "")
        self.assertEqual(S.run_end("2026-12-19", "2026-12-19", 23), "")

    def test_standing_attractions_and_bad_input_are_not_runs(self):
        self.assertEqual(S.run_end("2026-01-01", "2026-12-31"), "")
        self.assertEqual(S.run_end("2026-12-04", "2026-12-01"), "")
        self.assertEqual(S.run_end("2026-12-04", ""), "")
        self.assertEqual(S.run_end("", "2026-12-05"), "")


class SeasonRange(unittest.TestCase):
    def test_years_on_both_ends(self):
        self.assertEqual(S.season_range("Dec 4 2026 – through Jan 17 2027", "2026-12-15")[:2],
                         ("2026-12-04", "2027-01-17"))
        self.assertEqual(S.season_range("When December 4, 2026 - January 17, 2027", "2026-12-15")[:2],
                         ("2026-12-04", "2027-01-17"))

    def test_a_missing_year_comes_from_the_other_end(self):
        self.assertEqual(S.season_range("Open Nov 28 to Jan 3, 2027", "2026-12-15")[:2],
                         ("2026-11-28", "2027-01-03"))
        self.assertEqual(S.season_range("June 3rd through June 7th, 2027", "2026-12-15")[:2],
                         ("2027-06-03", "2027-06-07"))

    def test_no_year_at_all(self):
        self.assertEqual(S.season_range("December 1st - January 14th", "2026-12-15")[:2],
                         ("2026-12-01", "2027-01-14"))
        # Last season's dates still on the page in March: next season
        self.assertEqual(S.season_range("March 1 - March 10", "2026-03-20")[:2],
                         ("2027-03-01", "2027-03-10"))

    def test_nothing_to_read(self):
        self.assertEqual(S.season_range("See you next season!", "2026-12-15"), ("", "", ""))
        self.assertEqual(S.season_range("Opens December 4, 2026", "2026-12-15"), ("", "", ""))


class _Engine:
    def soup(self, url, referer=None):
        return S.make_soup(CARNIVAL_PAGE)


class SeasonPage(unittest.TestCase):
    def setUp(self):
        self.market = S.load_market("bs-nassau")
        self._now = S.market_now
        S.market_now = lambda: S.datetime(2026, 12, 15, 10, 0)

    def tearDown(self):
        S.market_now = self._now

    def reader(self, **params):
        return S.build_scraper("season-page#test", _Engine(), self.market, params=params)

    def test_reads_the_run_from_the_page(self):
        (ev,) = self.reader(url="https://nassaucarnival.com/", venue="Clifford Park, Nassau").scrape()
        self.assertEqual((ev.date, ev.end_date), ("2026-12-04", "2027-01-17"))
        self.assertEqual(ev.name, "McCafferty’s Christmas Carnival")
        self.assertEqual(ev.description, "Rides, games and food at Clifford Park.")
        self.assertEqual(ev.source_name, "season-page#test")

    def test_config_overrides_and_a_finished_season(self):
        (ev,) = self.reader(url="https://x.example/", name="Christmas Carnival",
                            category="Fair / Popup", organiser="McCafferty Enterprises").scrape()
        self.assertEqual((ev.name, ev.category, ev.organiser),
                         ("Christmas Carnival", "Fair / Popup", "McCafferty Enterprises"))
        S.market_now = lambda: S.datetime(2027, 2, 1, 10, 0)
        reader = self.reader(url="https://x.example/")
        self.assertEqual(reader.scrape(), [])
        self.assertIn("season over", reader.status.note)

    def test_url_is_required(self):
        reader = self.reader(name="x")
        self.assertEqual(reader.scrape(), [])


class RunsInTheFeed(unittest.TestCase):
    def setUp(self):
        self.engine = S.TransformEngine(S.HORIZON_DAYS, False, market=S.load_market("bs-nassau"))
        self.engine.history = C.History("")
        self.today = self.engine.window_start

    def day(self, offset):
        return (S.datetime.strptime(self.today, "%Y-%m-%d") + S.timedelta(days=offset)).strftime("%Y-%m-%d")

    def record(self, start, end):
        ev = S.Event(name="Christmas Carnival", date=start, end_date=end, venue="Clifford Park, Nassau",
                     source_url="https://nassaucarnival.com/", description="Rides and games.",
                     source_name="season-page#christmascarnival")
        master, review = self.engine.build_frames([(ev, [f"{ev.source_name}: {ev.source_url}"], 1)])
        rows = master.to_dict(orient="records")
        return (S._feed_record(rows[0]) if rows else None), review

    def test_a_run_under_way_is_listed_today_with_a_stable_id(self):
        rec, _ = self.record(self.day(-11), self.day(33))
        self.assertEqual(rec["date"], self.today)
        self.assertEqual((rec["date_start"], rec["date_end"]), (self.day(-11), self.day(33)))
        self.assertTrue(rec["description"].startswith("Runs "))
        self.assertTrue(rec["description"].endswith("Rides and games."))
        expected = S.hashlib.sha1(
            f"{S.normalize_title('Christmas Carnival')}|{self.day(-11)}".encode()).hexdigest()[:12]
        self.assertEqual(rec["id"], expected)

    def test_a_run_that_has_not_opened_is_listed_on_its_opening_day(self):
        rec, _ = self.record(self.day(5), self.day(20))
        self.assertEqual(rec["date"], self.day(5))
        self.assertEqual(rec["date_end"], self.day(20))

    def test_a_run_that_ended_and_a_past_one_day_event_are_parked(self):
        rec, review = self.record(self.day(-20), self.day(-1))
        self.assertIsNone(rec)
        self.assertEqual(len(review), 1)
        rec, review = self.record(self.day(-1), "")
        self.assertIsNone(rec)

    def test_one_day_events_are_unchanged(self):
        rec, _ = self.record(self.day(3), "")
        self.assertEqual(rec["date"], self.day(3))
        self.assertIsNone(rec["date_start"])
        self.assertIsNone(rec["date_end"])
        self.assertEqual(rec["description"], "Rides and games.")
        expected = S.hashlib.sha1(
            f"{S.normalize_title('Christmas Carnival')}|{self.day(3)}".encode()).hexdigest()[:12]
        self.assertEqual(rec["id"], expected)


class SourcesWithEndDates(unittest.TestCase):
    def test_json_ld_end_date(self):
        node = {"name": "Art Week", "startDate": "2027-03-01", "endDate": "2027-03-07"}
        self.assertEqual(S.event_from_json_ld(node, "jsonld", "https://x.example/").end_date, "2027-03-07")
        night = {"name": "Fete", "startDate": "2027-03-01T22:00:00", "endDate": "2027-03-02T03:00:00"}
        self.assertEqual(S.event_from_json_ld(night, "jsonld", "https://x.example/").end_date, "")

    def test_all_day_ics_end_is_exclusive(self):
        props = {"SUMMARY": ("", "Regatta"), "DTSTART": ("VALUE=DATE", "20270410"),
                 "DTEND": ("VALUE=DATE", "20270413")}
        ev = S._ics_to_event(props, "ics", "https://x.example/", "America/Nassau")
        self.assertEqual((ev.date, ev.end_date), ("2027-04-10", "2027-04-12"))
        one_day = dict(props, DTEND=("VALUE=DATE", "20270411"))
        self.assertEqual(S._ics_to_event(one_day, "ics", "https://x.example/", "America/Nassau").end_date, "")


if __name__ == "__main__":
    unittest.main()
