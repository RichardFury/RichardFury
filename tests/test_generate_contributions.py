import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import generate_contributions as gc  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "public_page_2026.html"


class TestParsePublicPage(unittest.TestCase):
    def test_year_total_across_newlines(self):
        total, days = gc.parse_public_page(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(total, 13)

    def test_dates_and_counts(self):
        total, days = gc.parse_public_page(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(days["2026-01-21"], 4)
        self.assertEqual(days["2026-01-20"], 0)
        self.assertEqual(days["2026-01-14"], 0)

    def test_returns_plain_int_counts(self):
        _, days = gc.parse_public_page(FIXTURE.read_text(encoding="utf-8"))
        self.assertTrue(all(isinstance(v, int) for v in days.values()))


class TestHeatmap(unittest.TestCase):
    def test_heatmap_is_7_rows_and_pads_boundary_weeks(self):
        days = {"2025-12-18": 1, "2026-12-18": 2}
        cols = gc.build_heatmap(days, date(2026, 12, 18))
        self.assertTrue(all(len(c) == 7 for c in cols))
        self.assertEqual(sum(sum(c) for c in cols), 3)
        # 2025-12-18 is a Thursday -> column 0, row 4 (Sunday = row 0)
        self.assertEqual(cols[0][4], 1)
        # 2026-12-18 is a Friday -> last column, row 5
        self.assertEqual(cols[-1][5], 2)

    def test_days_outside_the_window_are_ignored(self):
        days = {"2020-01-01": 99, "2026-12-18": 2}
        cols = gc.build_heatmap(days, date(2026, 12, 18))
        self.assertEqual(sum(sum(c) for c in cols), 2)

    def test_the_window_covers_365_days_back_to_today(self):
        cols = gc.build_heatmap({}, date(2026, 12, 18))
        self.assertGreaterEqual(len(cols) * 7, 366)
        self.assertLessEqual(len(cols), 54)


def sample_model(top_repos="default"):
    years = [
        {"year": 2018, "count": 1},
        {"year": 2019, "count": 0},
        {"year": 2020, "count": 22},
        {"year": 2021, "count": 5},
        {"year": 2022, "count": 45},
        {"year": 2023, "count": 4},
        {"year": 2024, "count": 12},
        {"year": 2025, "count": 22},
        {"year": 2026, "count": 13},
    ]
    if top_repos == "default":
        top_repos = [
            {"name": "richardfury.github.io", "count": 27},
            {"name": "power-spectrum", "count": 17},
        ]
    return {
        "login": "RichardFury",
        "total": 124,
        "years": years,
        "heatmap": [[0] * 7 for _ in range(53)],
        "top_repos": top_repos,
    }


class TestAggregateTop(unittest.TestCase):
    def test_aggregate_top_filters_private_and_sorts(self):
        rows = [
            {"repository": {"nameWithOwner": "RichardFury/b", "isPrivate": False},
             "contributions": {"totalCount": 2}},
            {"repository": {"nameWithOwner": "RichardFury/secret", "isPrivate": True},
             "contributions": {"totalCount": 99}},
            {"repository": {"nameWithOwner": "RichardFury/a", "isPrivate": False},
             "contributions": {"totalCount": 3}},
            {"repository": {"nameWithOwner": "RichardFury/a", "isPrivate": False},
             "contributions": {"totalCount": 4}},
            {"repository": {"nameWithOwner": "OtherCo/c", "isPrivate": False},
             "contributions": {"totalCount": 5}},
        ]
        out = gc.aggregate_top(rows)
        self.assertEqual(out[0], {"name": "a", "count": 7})
        self.assertEqual(out[1], {"name": "OtherCo/c", "count": 5})
        self.assertEqual(out[2], {"name": "b", "count": 2})
        self.assertNotIn("secret", str(out))

    def test_aggregate_top_caps_at_eight(self):
        rows = [{"repository": {"nameWithOwner": f"RichardFury/r{i}", "isPrivate": False},
                 "contributions": {"totalCount": i}} for i in range(1, 12)]
        out = gc.aggregate_top(rows)
        self.assertEqual(len(out), 8)
        self.assertEqual(out[0]["count"], 11)

    def test_top_repo_short_names(self):
        self.assertEqual(gc.display_repo_name("RichardFury/x"), "x")
        self.assertEqual(gc.display_repo_name("OtherCo/x"), "OtherCo/x")


class TestRender(unittest.TestCase):
    def test_render_svg_is_valid_xml_and_both_themes(self):
        light = gc.render_svg(sample_model(), "light")
        dark = gc.render_svg(sample_model(), "dark")
        root = ET.fromstring(light)
        self.assertEqual(root.attrib["viewBox"], "0 0 880 480")
        self.assertEqual(root.attrib["role"], "img")
        self.assertIn("contrib-title", root.attrib["aria-labelledby"])
        self.assertIn("<title", light)
        self.assertIn("<desc", light)
        self.assertNotEqual(light, dark)
        self.assertIn("#0D1117", dark)
        self.assertIn("#FFFFFF", light)
        self.assertNotIn("<script", light)

    def test_render_has_no_private_names(self):
        svg = gc.render_svg(sample_model(), "light")
        self.assertNotIn("DNA", svg)
        self.assertNotIn("QuantPlatform", svg)

    def test_render_contains_number_and_year_counts(self):
        root = ET.fromstring(gc.render_svg(sample_model(), "light"))
        text = " ".join(root.itertext())
        self.assertIn("124", text)
        for y in (2018, 2019, 2022, 2026):
            self.assertIn(str(y), text)
        self.assertIn("45", text)

    def test_zero_year_still_has_a_slot(self):
        root = ET.fromstring(gc.render_svg(sample_model(), "light"))
        self.assertIn("2019", " ".join(root.itertext()))

    def test_render_deterministic(self):
        a = gc.render_svg(sample_model(), "dark")
        b = gc.render_svg(sample_model(), "dark")
        self.assertEqual(a, b)
        self.assertNotIn("2026-12-18", a)

    def test_no_top_repos_still_renders(self):
        svg = gc.render_svg(sample_model(top_repos=None), "light")
        ET.fromstring(svg)
        self.assertNotIn("TOP REPOSITORIES", svg)

    def test_render_escapes_dynamic_text(self):
        model = sample_model(top_repos=[{"name": "a&b<c>", "count": 1}])
        ET.fromstring(gc.render_svg(model, "light"))


class TestBuildModel(unittest.TestCase):
    def test_build_model_sums_year_totals(self):
        m = gc.build_model(
            {2018: 1, 2019: 0, 2020: 22}, {}, [[0] * 7], None, date(2026, 12, 18)
        )
        self.assertEqual(m["total"], 23)
        self.assertEqual(m["years"][0], {"year": 2018, "count": 1})
        self.assertIsNone(m["top_repos"])


if __name__ == "__main__":
    unittest.main()
