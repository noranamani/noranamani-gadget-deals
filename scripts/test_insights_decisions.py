"""Private weekly triage with synthetic counts and no network or ad requests."""
from datetime import date, timedelta
from io import StringIO
import unittest

from insights import decisions as d, feedback
from insights.topics import SITE

SUN = date(2027, 1, 10)
TODAY = SUN + timedelta(days=4)
SLUG = "product-selector"
TITLES = {SLUG: "selector", "index": "home", "guide-hub-display": "hub"}
E = {"date": "2026-12-23", "page": SLUG, "metric": "search"}
ENDS = ["2026-12-13", "2026-12-20", "2027-01-03", "2027-01-10"]
PAIRS = [(200, 0), (200, 1), (200, 23), (200, 24)]


def samples(pairs=PAIRS):
    return {(end, SLUG, "search"): pair for end, pair in zip(ENDS, pairs)}


def effect(pairs=PAIRS, end=SUN, rows=None):
    return d.evaluate(end, [E] if rows is None else rows, TITLES, samples(pairs), TODAY)[0]


def weekly(impressions=0, tools=(0, 0, 0, 0)):
    return [{"to": str(SUN-i*d.WEEK), "values": {"impressions": impressions, "product_selector_used": n}}
            for i, n in enumerate(tools)]


def page(audience, data, slug=SLUG, path=None, family="root-path"):
    return dict(start=str(SUN-timedelta(days=6)), end=str(SUN), page=slug, observedPath=path or "/"+slug,
                pathFamily=family, audience=audience, metrics=data)


def decide(weeks=(), lookup=None, rows=(), events=()):
    checks = feedback.review(SUN, TITLES, rows, lookup or {}, [])
    return d.plan(SUN, TITLES, rows, weeks, lookup or {}, checks, list(events), TODAY)


class Decisions(unittest.TestCase):
    def test_two_complete_weeks_each_side(self):
        result = effect()
        self.assertEqual(result["checkOn"], "2027-01-14")
        self.assertEqual(result["ends"], ENDS)
        self.assertEqual(result["weeklyPairs"], PAIRS)
        self.assertEqual(result["state"], "expand_review")
        self.assertEqual(effect(PAIRS[::-1])["state"], "rollback_review")
        self.assertEqual(effect(PAIRS[:-1])["state"], "missing")
        self.assertEqual(effect(PAIRS[:-1]+[(99, 33)])["state"], "small")
        self.assertEqual(effect(PAIRS[:-1]+[(400, 0)])["state"], "mixed")
        self.assertEqual(effect([(100, 1)]*2+[(100, 2)]*2)["state"], "mixed")
        self.assertEqual(effect(end=SUN-d.WEEK)["state"], "cooldown")
        self.assertEqual(effect(rows=[dict(E, date="2026-09-11")])["state"], "archived")
        self.assertEqual(effect(rows=[dict(E, page="guide-hub-display")])["state"], "new_page")

    def test_overlap_and_cooldown_across_metrics(self):
        a = dict(E, date="2026-12-30", metric="shop")
        self.assertEqual(effect(rows=[a, E])["state"], "overlap")
        self.assertEqual(effect(rows=[dict(E, metric="shop"), E])["state"], "missing")
        result = decide(weekly(201), {(str(SUN), SLUG): (201, 1, 5)}, events=[a, E])
        self.assertEqual(result["hold"], [SLUG])
        self.assertTrue(result["backlog"])
        self.assertEqual(result["nextReview"], None)
        self.assertFalse(result["publishable"])

    def test_validation(self):
        for bad in [[E, E], [dict(E, extra=True)], [dict(E, page="../")],
                    [dict(E, metric="total")], [dict(E, date="2027-01-18")], [dict(E, date="20261223")]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                effect(rows=bad)
        with self.assertRaises(ValueError):
            effect([(100, 101)]*4)
        with self.assertRaises(ValueError):
            decide(weekly()+weekly())
        invalid = weekly()
        invalid[0]["values"]["searchClicks"] = 1
        with self.assertRaises(ValueError):
            decide(invalid)

    def test_events_are_not_probabilities(self):
        self.assertEqual(d.screen([(50, 3)]*2+[(50, 80)]*2, "shop"), "expand_review")
        self.assertEqual(d.screen([(30, 3)]*2+[(30, 0)]*2, "orders"), "rollback_review")
        self.assertEqual(d.screen([(30, 6)]*2+[(30, 5)]*2, "orders"), "mixed")
        self.assertEqual(d.screen([(30, 3)]*2+[(29, 0)]*2, "orders"), "small")
        self.assertEqual(d.screen([(200, 1)]*2+[(200, 3)]*2, "orders"), "mixed")

    def test_zero_requires_complete_measurement(self):
        blank = decide()
        self.assertIn("未着", blank["nextReview"]["signal"])
        self.assertIsNone(blank["tools"][SLUG]["events"])
        zero = decide(weekly())
        self.assertIn("表示0", zero["nextReview"]["signal"])
        self.assertEqual(zero["tools"][SLUG]["events"], 0)
        self.assertEqual(zero["backlog"][1]["page"], SLUG)
        for weeks in [weekly(4, (1, 0, 0)), weekly(4, (0, None, 0, 0)), weekly(4)[1:]]:
            result = decide(weeks)
            self.assertIsNone(result["tools"][SLUG]["events"])
            self.assertFalse(any(row["page"] == SLUG for row in result["backlog"]))
            if weeks[0]["to"] != str(SUN):
                self.assertIn("未着", result["nextReview"]["signal"])
            else:
                self.assertIsNone(result["nextReview"])

    def test_exact_week_canonical_and_proven_merchant_only(self):
        m = {"views": 500, "affiliate_click": 0}
        for row in [page("unknown", m), page("owner", m), page("owner-excluded", m, path="/alias"),
                    page("owner-excluded", m, family="legacy-path"), page("owner-excluded", {"views": 500}),
                    page("rakuten", {"rakutenClicks": 50, "orders": 0}, "account"),
                    dict(page("owner-excluded", m), start="2026-12-21")]:
            self.assertEqual(d.observations(SUN, TITLES, [row], {}), {})
        rows = [page("owner-excluded", m), page("rakuten", {"rakutenClicks": 50, "orders": 1}, "id-mapped/"+SLUG)]
        self.assertEqual(d.observations(SUN, TITLES, rows, {}),
                         {(str(SUN), SLUG, "shop"): (500, 0), (str(SUN), SLUG, "orders"): (50, 1)})
        self.assertEqual(len(decide(weekly(50), rows=rows)["backlog"]), 3)

    def test_same_scope_disagreement_and_position(self):
        pos = {(str(SUN), SLUG): (200, 7, 5), (str(SUN-d.WEEK), SLUG): (200, 4, 8)}
        rows = [page("unknown", {"impressions": 200, "searchClicks": 8})]
        with self.assertRaises(ValueError):
            decide(weekly(400), pos, rows)
        self.assertIn("上昇", decide(weekly(400, (1, 0, 0, 1)), pos)["nextReview"]["signal"])
        text = "実行ID,サイト,開始日,終了日,種類,順,対象,クリック,表示,CTR,順位\n"
        text += f"x,ガジェット,2026-12-07,2026-12-13,page,1,{SITE}/{SLUG},1,200,,8.1\n"
        self.assertEqual(feedback.positions(StringIO(text), TITLES, SUN), {})
        full = feedback.positions(StringIO(text), TITLES, SUN, weeks=8)
        self.assertEqual(full[(ENDS[0], SLUG)], (200, 1, 8.1))
        with self.assertRaises(ValueError):
            feedback.positions(StringIO(text), TITLES, SUN, weeks=9)
