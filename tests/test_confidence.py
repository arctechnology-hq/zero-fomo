"""Event confidence (confidence.py): the owner's examples and the hard caps.

    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import confidence as C  # noqa: E402

REG = C.Registry({
    "place_words": ["Nassau", "New Providence", "Bahamas"],
    "organisers": [
        {"name": "Rotary Clubs of The Bahamas", "aliases": ["Rotary Club"], "hosts": ["rotarybahamas.org"]},
        {"name": "St. Agnes Anglican Church", "aliases": ["St Agnes Anglican Church"], "hosts": ["stagnes.example"]},
    ],
    "venues": [{"name": "Thomas A. Robinson National Stadium", "aliases": ["National Stadium"]}],
    "annual_events": [{"name": "Junkanoo parades", "aliases": ["Boxing Day Junkanoo"]}],
})
TODAY = "2026-12-15"


def score(**kw):
    kw.setdefault("registry", REG)
    kw.setdefault("today", TODAY)
    kw.setdefault("date_iso", "2027-02-01")
    return C.score(**kw)


class OwnerExamples(unittest.TestCase):
    def test_paid_undisclosed_location_unknown_promoter_is_low(self):
        r = score(name="SECRET SOIREE", price_label="$60.00", time_label="10:00 PM",
                  venue="", description="Location revealed 24 hours before. DM for tickets, cash app only. "
                                        "The biggest night of the season, do not miss it.",
                  source_classes=[C.COMMUNITY], source_names=["community"])
        self.assertEqual((r["track"], r["level"]), (C.PAID, C.LOW))
        for code in ("venue_undisclosed", "pay_direct", "organiser_unknown"):
            self.assertIn(code, r["reasons"])

    def test_annual_national_festival_is_high(self):
        r = score(name="Boxing Day Junkanoo Parade", date_iso="2026-12-26", price_label="$25.00",
                  time_label="2:00 AM", venue="Bay Street, Nassau",
                  description="The annual Boxing Day Junkanoo parade returns to Bay Street with the major groups.",
                  source_url="https://www.bahamas.com/events/junkanoo",
                  source_classes=[C.OFFICIAL, C.AGGREGATOR], source_names=["bahamas.com", "allevents.in"])
        self.assertEqual((r["track"], r["level"]), (C.PAID, C.HIGH))
        self.assertIn("annual_known", r["reasons"])
        self.assertIn("src_official", r["reasons"])

    def test_annual_church_retreat_is_high(self):
        r = score(name="27th Annual Parish Retreat", price_label="Free", time_label="9:00 AM",
                  venue="St. Agnes Parish Hall, Baillou Hill Road",
                  description="Our annual parish retreat. All are welcome; lunch is provided for everyone attending.",
                  source_url="https://stagnes.example/events/retreat",
                  source_classes=[C.ORGANISATION], source_names=["tribe#stagnes"])
        self.assertEqual((r["track"], r["level"]), (C.FREE, C.HIGH))
        self.assertIn("organiser_known", r["reasons"])
        self.assertEqual(r["organiser"], "St. Agnes Anglican Church")

    def test_first_time_free_yoga_from_a_forwarded_post_is_low(self):
        r = score(name="Free Yoga in the Park", price_label="Free", time_label="7:00 AM",
                  venue="Goodman's Bay", description="First ever sunrise yoga, bring a mat.",
                  source_classes=[C.COMMUNITY], source_names=["community"])
        self.assertEqual((r["track"], r["level"]), (C.FREE, C.LOW))
        self.assertIn("first_edition", r["reasons"])

    def test_retreat_outranks_yoga(self):
        retreat = score(name="Annual Parish Retreat", price_label="Free", venue="St. Agnes Parish Hall",
                        source_url="https://stagnes.example/e", source_classes=[C.ORGANISATION],
                        source_names=["tribe#stagnes"])
        yoga = score(name="Free Yoga in the Park", price_label="Free", venue="Goodman's Bay",
                     source_classes=[C.COMMUNITY], source_names=["community"])
        self.assertGreater(retreat["score"], yoga["score"])


class Tracks(unittest.TestCase):
    def test_price_decides_the_track(self):
        self.assertEqual(C.price_track("$20.00", "", ""), C.PAID)
        self.assertEqual(C.price_track("Free", "", ""), C.FREE)
        self.assertEqual(C.price_track("", "Gala night", ""), C.UNKNOWN)
        self.assertEqual(C.price_track("", "Tickets on sale now", ""), C.PAID)
        self.assertEqual(C.price_track("", "Free entry all night", ""), C.FREE)
        self.assertEqual(C.price_track("", "Free entry before 10, $20 after", ""), C.PAID)
        self.assertEqual(C.price_track("", "", "https://www.eventbrite.com/e/1"), C.PAID)

    def test_unknown_price_is_scored_on_the_paid_rules(self):
        r = score(name="Mystery Night", venue="", description="Secret location, details soon.",
                  source_classes=[C.AGGREGATOR], source_names=["allevents.in"])
        self.assertEqual((r["track"], r["level"]), (C.UNKNOWN, C.LOW))
        self.assertIn("price_unknown", r["reasons"])


class Caps(unittest.TestCase):
    def test_self_serve_ticketing_alone_stops_at_medium(self):
        r = score(name="The Soiree", price_label="$40.00", time_label="9:00 PM",
                  venue="Thomas A Robinson National Stadium",
                  description="An evening of music, food and fashion under the stars with the island's best DJs.",
                  source_classes=[C.TICKETING], source_names=["eventbrite"])
        self.assertGreaterEqual(r["score"], C.HIGH_MIN)
        self.assertEqual(r["level"], C.MEDIUM)

    def test_two_independent_solid_sources_reach_high(self):
        r = score(name="The Soiree", price_label="$40.00", time_label="9:00 PM",
                  venue="Thomas A Robinson National Stadium",
                  description="An evening of music, food and fashion under the stars with the island's best DJs.",
                  source_classes=[C.TICKETING, C.TICKETING], source_names=["eventbrite", "ticket-flare"])
        self.assertEqual(r["level"], C.HIGH)
        self.assertIn("multi_source", r["reasons"])

    def test_listing_sites_agreeing_with_each_other_count_little(self):
        one = score(name="Beach Bash", venue="Junkanoo Beach", source_classes=[C.AGGREGATOR],
                    source_names=["allevents.in"])
        two = score(name="Beach Bash", venue="Junkanoo Beach", source_classes=[C.AGGREGATOR, C.AGGREGATOR],
                    source_names=["allevents.in", "jsonld#stayhappening"])
        self.assertEqual(two["score"] - one["score"], C.POINTS["multi_source_weak"][0])

    def test_borrowed_organiser_name_does_not_lift_a_paid_forwarded_post(self):
        r = score(name="Rotary Club Boat Cruise", price_label="$100", organiser="Rotary Club of Nassau",
                  venue="", description="Cash App to reserve. Location sent after payment.",
                  source_classes=[C.COMMUNITY], source_names=["community"])
        self.assertEqual(r["level"], C.LOW)
        self.assertNotIn("organiser_known", r["reasons"])
        self.assertIn("organiser_named", r["reasons"])
        self.assertNotIn("organiser_unknown", r["reasons"])

    def test_a_stated_organiser_we_do_not_know_earns_a_little(self):
        kw = dict(name="Women of Influence Talk", venue="Gladstone Road Hall",
                  source_classes=[C.AGGREGATOR], source_names=["jsonld#stayhappening"])
        bare, named = score(**kw), score(organiser="Esther Foundation", **kw)
        self.assertEqual(named["score"] - bare["score"], C.POINTS["organiser_named"][0])
        self.assertIn("organiser_unknown", bare["reasons"])
        self.assertEqual((bare["level"], named["level"]), (C.LOW, C.MEDIUM))
        self.assertEqual(named["organiser"], "Esther Foundation")

    def test_borrowed_festival_name_does_not_lift_a_paid_forwarded_post(self):
        r = score(name="Boxing Day Junkanoo After Party", price_label="$50", venue="Club Luna, Bay Street",
                  source_classes=[C.COMMUNITY], source_names=["community"])
        self.assertNotIn("annual_known", r["reasons"])
        self.assertNotEqual(r["level"], C.HIGH)

    def test_free_forwarded_post_with_a_known_name_stops_at_medium(self):
        r = score(name="Rotary Club Health Fair", price_label="Free", time_label="10:00 AM",
                  venue="National Stadium", organiser="Rotary Club of East Nassau",
                  description="Free screenings, blood pressure checks and family activities for the whole community.",
                  source_classes=[C.COMMUNITY], source_names=["community"])
        self.assertIn("organiser_known", r["reasons"])
        self.assertEqual(r["level"], C.MEDIUM)

    def test_organisers_own_site_is_exempt_from_the_caps(self):
        r = score(name="Rotary Fun Run", price_label="$20", venue="",
                  source_url="https://rotarybahamas.org/event/fun-run",
                  source_classes=[C.ORGANISATION], source_names=["tribe#rotarybahamas"])
        self.assertIn("organiser_known", r["reasons"])
        self.assertIn("venue_missing", r["reasons"])
        self.assertNotEqual(r["level"], C.LOW)

    def test_town_only_venue_counts_as_missing(self):
        self.assertEqual(C.venue_state("Nassau, New Providence", "", REG.place_words), "missing")
        self.assertEqual(C.venue_state("TBA", "", set()), "missing")
        self.assertEqual(C.venue_state("Fort Charlotte, Nassau", "", REG.place_words), "named")
        self.assertEqual(C.venue_state("Fort Charlotte", "Location to be announced", set()), "undisclosed")


class TrackRecord(unittest.TestCase):
    def test_history_needs_a_past_edition_300_days_earlier(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "seen", "bs-nassau.json")
            h = C.History(path)
            h.record("fete rum", "2026-01-10")
            h.record("fete rum", "2026-03-01")           # later date never replaces the first
            h.record("new thing", "2027-01-05")
            h.save()
            h = C.History(path)
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["first"]["fete rum"], "2026-01-10")
            self.assertTrue(h.has_track_record("fete rum", "2027-01-09", TODAY))
            self.assertFalse(h.has_track_record("fete rum", "2026-06-01", TODAY))    # same season
            # Two future editions of something that has never happened yet
            self.assertFalse(h.has_track_record("new thing", "2028-01-05", TODAY))
            self.assertFalse(h.has_track_record("never seen", "2027-01-09", TODAY))

    def test_track_record_makes_a_ticketed_event_accountable(self):
        h = C.History("")
        h.record("fete rum", "2026-01-10")
        kw = dict(name="Rum Fete", date_iso="2027-01-09", price_label="$40.00", time_label="9:00 PM",
                  venue="Fort Charlotte", norm_title="fete rum",
                  description="The rum fete is back for another year with live bands and a premium bar.",
                  source_classes=[C.TICKETING], source_names=["ticket-flare"])
        self.assertEqual(score(**kw)["level"], C.MEDIUM)
        with_history = score(history=h, **kw)
        self.assertEqual(with_history["level"], C.HIGH)
        self.assertIn("track_record", with_history["reasons"])

    def test_inaugural_is_flagged_and_earns_nothing(self):
        r = score(name="1st Annual Conch Derby", venue="Arawak Cay", source_classes=[C.AGGREGATOR],
                  source_names=["allevents.in"])
        self.assertIn("first_edition", r["reasons"])
        self.assertNotIn("annual_claimed", r["reasons"])


class Contract(unittest.TestCase):
    def test_only_documented_codes_and_levels(self):
        for cls in C.ALL_CLASSES:
            for price in ("$10", "Free", ""):
                r = score(name="X event", price_label=price, venue="Somewhere Hall",
                          source_classes=[cls], source_names=[cls])
                self.assertIn(r["level"], (C.HIGH, C.MEDIUM, C.LOW))
                self.assertIn(r["track"], (C.PAID, C.FREE, C.UNKNOWN))
                self.assertTrue(set(r["reasons"]) <= set(C.REASON_CODES), r["reasons"])
                self.assertEqual(len(r["reasons"]), len(set(r["reasons"])))

    def test_source_class_lookup_and_override(self):
        self.assertEqual(C.source_class("tribe#rotarybahamas"), C.ORGANISATION)
        self.assertEqual(C.source_class("ticketmaster"), C.MAJOR_TICKETING)
        self.assertEqual(C.source_class("jsonld#x", {"class": "official"}), C.OFFICIAL)
        self.assertEqual(C.source_class("something-new"), C.AGGREGATOR)

    def test_every_reader_in_the_pipeline_has_a_class(self):
        import comprehensive_bahamas_scraper as S
        missing = [k for k in S.SCRAPER_REGISTRY if k not in C.SOURCE_CLASS]
        self.assertEqual(missing, [])

    def test_shipped_registries_load(self):
        for fn in os.listdir(C.REGISTRY_DIR):
            if fn.endswith(".json"):
                reg = C.load_registry(fn[:-5])
                self.assertTrue(reg.organisers and reg.venues and reg.annual_events, fn)


class FeedRecord(unittest.TestCase):
    def test_feed_carries_confidence_and_history_is_written_after_scoring(self):
        import comprehensive_bahamas_scraper as S
        market = S.load_market("bs-nassau")
        engine = S.TransformEngine(S.HORIZON_DAYS, False, market=market)
        engine.history = C.History("")          # never touch the real file
        ev = S.Event(name="Rotary Fun Run", date=engine.window_start, time="6:00 AM",
                     venue="Fort Charlotte, Nassau", price="$20.00",
                     source_url="https://rotarybahamas.org/event/fun-run",
                     description="Run or walk with the Rotary Clubs of The Bahamas.",
                     source_name="tribe#rotarybahamas")
        master, _ = engine.build_frames([(ev, [f"{ev.source_name}: {ev.source_url}"], 1)])
        rec = S._feed_record(master.to_dict(orient="records")[0])
        self.assertEqual(rec["confidence"]["level"], C.HIGH)
        self.assertEqual(rec["confidence"]["track"], C.PAID)
        self.assertIn("organiser_known", rec["confidence"]["reasons"])
        self.assertEqual(rec["organiser"], "Rotary Clubs of The Bahamas")
        self.assertIn(S.normalize_title(ev.name), engine.history.first)
        # A row from before the feature (no columns) still exports
        old = S._feed_record({"Event Name": "Old", "Date": "2027-01-01"})
        self.assertIsNone(old["confidence"])
        self.assertEqual(old["organiser"], "")


if __name__ == "__main__":
    unittest.main()
