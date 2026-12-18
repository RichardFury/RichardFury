#!/usr/bin/env python3
"""Generate the RichardFury GitHub contribution overview SVGs (stdio, stdlib only)."""

from __future__ import annotations

import argparse
import calendar
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

LOGIN = "RichardFury"
DISPLAY_NAME = "Richard Fury"
START_YEAR = 2018
CONTRIBUTIONS_URL = "https://github.com/users/{login}/contributions?from={start}&to={end}"
GRAPHQL_URL = "https://api.github.com/graphql"
USER_AGENT = "Mozilla/5.0 (compatible; RichardFury-contribution-card/1.0)"

PALETTES = {
    "light": {
        "bg": "#FFFFFF",
        "border": "#D0D7DE",
        "ink": "#1F2328",
        "muted": "#57606A",
        "accent": "#1A7F37",
        "heat": ["#EBEDF0", "#9BE9A8", "#40C463", "#30A14E", "#216E39"],
    },
    "dark": {
        "bg": "#0D1117",
        "border": "#30363D",
        "ink": "#E6EDF3",
        "muted": "#8B949E",
        "accent": "#3FB950",
        "heat": ["#161B22", "#0E4429", "#006D32", "#26A641", "#39D353"],
    },
}

FONT_STACK = (
    "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif"
)


def parse_public_page(html: str) -> tuple[int, dict[str, int]]:
    """Parse a GitHub public contributions page for one year.

    Returns (year_total, {YYYY-MM-DD: count}). Raises ValueError when the
    page does not contain the expected year-total sentence.
    """
    m = re.search(r"([\d,]+)\s+contributions?\s+in\s+(\d{4})", html)
    if not m:
        raise ValueError("could not find '[N] contributions in YYYY' in page")
    total = int(m.group(1).replace(",", ""))

    date_by_id: dict[str, str] = {}
    for tag in re.finditer(r"<td\b[^>]*>", html):
        tag_html = tag.group(0)
        dm = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', tag_html)
        if not dm:
            continue
        im = re.search(r'\bid="([^"]+)"', tag_html)
        if im:
            date_by_id[im.group(1)] = dm.group(1)

    days: dict[str, int] = {}
    for tm in re.finditer(
        r'<tool-tip\b[^>]*\bfor="([^"]+)"[^>]*>(.*?)</tool-tip>', html, re.S
    ):
        date_str = date_by_id.get(tm.group(1))
        if not date_str:
            continue
        nm = re.search(r"([\d,]+)\s+contributions?", tm.group(2))
        days[date_str] = int(nm.group(1).replace(",", "")) if nm else 0
    for d in date_by_id.values():
        days.setdefault(d, 0)
    if not days:
        raise ValueError("no contribution days parsed from page")
    return total, days


def fetch_public_year(login: str, year: int) -> str:
    """Fetch the logged-out GitHub contributions page for one calendar year."""
    url = CONTRIBUTIONS_URL.format(
        login=login, start=f"{year}-01-01", end=f"{year}-12-31"
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", "replace")


def build_heatmap(days: dict[str, int], today: date) -> list[list[int]]:
    """Return a Sunday-first heatmap grid as columns of 7 counts (padded)."""
    start = today - timedelta(days=365)
    sunday = start - timedelta(days=(start.weekday() + 1) % 7)
    saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    ncols = (saturday - sunday).days // 7 + 1
    cols: list[list[int]] = []
    for c in range(ncols):
        col = []
        for r in range(7):
            d = sunday + timedelta(days=c * 7 + r)
            col.append(days.get(d.isoformat(), 0) if start <= d <= today else 0)
        cols.append(col)
    return cols


def heatmap_anchor(days: dict[str, int], today: date) -> date:
    """Anchor the 12-month window to the latest day with activity.

    Using today instead would shift the window every day and make
    "data unchanged" produce a new SVG each day.
    """
    active = [date.fromisoformat(d) for d, c in days.items() if c > 0]
    return max(active) if active else today


def validate_year_page(year: int, total: int, days: dict[str, int]) -> None:
    """Fail loudly if the HTML structure changed and days went missing."""
    expected = 366 if calendar.isleap(year) else 365
    if len(days) != expected:
        raise ValueError(f"incomplete day coverage for {year}: {len(days)} != {expected}")
    if sum(days.values()) != total:
        raise ValueError(
            f"daily counts for {year} sum to {sum(days.values())} != total {total}"
        )


def display_repo_name(full_name: str) -> str:
    """Show `name` for RichardFury repos, `owner/name` for everybody else."""
    owner, sep, name = full_name.partition("/")
    if sep and owner.lower() == LOGIN.lower():
        return name
    return full_name


def aggregate_top(rows: list[dict]) -> list[dict]:
    """Aggregate commit contributions by repo, drop private ones, top 8."""
    totals: dict[str, int] = {}
    for row in rows:
        repo = row.get("repository") or {}
        if repo.get("isPrivate"):
            continue
        name = repo.get("nameWithOwner") or ""
        if not name:
            continue
        total = int((row.get("contributions") or {}).get("totalCount") or 0)
        totals[name] = totals.get(name, 0) + total
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:8]
    return [{"name": display_repo_name(name), "count": count} for name, count in ranked]


TOP_REPOS_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      commitContributionsByRepository(maxRepositories: 100) {
        repository { nameWithOwner isPrivate }
        contributions { totalCount }
      }
    }
  }
}
"""


def _graphql(token: str, query: str, variables: dict) -> dict:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_top_repos(login: str, token: str, years: list[int]) -> list[dict] | None:
    """Return top public repos by commit contributions, or None on any failure."""
    if not token:
        return None
    rows: list[dict] = []
    try:
        for year in years:
            data = _graphql(
                token,
                TOP_REPOS_QUERY,
                {
                    "login": login,
                    "from": f"{year}-01-01T00:00:00Z",
                    "to": f"{year}-12-31T23:59:59Z",
                },
            )
            if data.get("errors"):
                raise RuntimeError(str(data["errors"])[:200])
            user = (data.get("data") or {}).get("user") or {}
            collection = user.get("contributionsCollection")
            if collection is None:
                raise RuntimeError("no contributionsCollection in response")
            rows.extend(collection.get("commitContributionsByRepository") or [])
    except Exception as exc:  # noqa: BLE001 - fall back to a card without the top block
        print(f"warning: top repositories unavailable: {exc}", file=sys.stderr)
        return None
    return aggregate_top(rows)


def build_model(
    year_totals: dict[int, int],
    all_days: dict[str, int],
    heatmap: list[list[int]],
    top_repos: list[dict] | None,
    today: date,
) -> dict:
    years = [{"year": int(y), "count": int(c)} for y, c in sorted(year_totals.items())]
    return {
        "login": LOGIN,
        "total": sum(item["count"] for item in years),
        "years": years,
        "heatmap": heatmap,
        "top_repos": top_repos,
    }


def heat_level(count: int) -> int:
    if count <= 0:
        return 0
    if count <= 2:
        return 1
    if count <= 5:
        return 2
    if count <= 9:
        return 3
    return 4


def render_svg(model: dict, theme: str) -> str:
    """Render the 880x480 contribution overview as a standalone SVG string."""
    p = PALETTES[theme]
    years = model.get("years") or []
    top_repos = model.get("top_repos")
    total = int(model.get("total", 0))
    first_year = years[0]["year"] if years else ""

    year_bits = ", ".join(f"{item['year']} {item['count']}" for item in years)
    desc = f"{total} public contributions since {first_year}. Yearly totals: {year_bits}."
    if top_repos:
        desc += " Top repositories: " + "; ".join(
            f"{item['name']} {item['count']}" for item in top_repos[:3]
        ) + "."

    out: list[str] = []
    add = out.append
    add(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 480" '
        'width="880" height="480" role="img" '
        'aria-labelledby="contrib-title contrib-desc" '
        f'font-family="{FONT_STACK}">'
    )
    add(f'<title id="contrib-title">{escape(DISPLAY_NAME)} — GitHub contribution overview</title>')
    add(f'<desc id="contrib-desc">{escape(desc)}</desc>')
    add(
        f'<rect x="0.5" y="0.5" width="879" height="479" rx="18" '
        f'fill="{p["bg"]}" stroke="{p["border"]}" stroke-width="1"/>'
    )

    # Top strip.
    add(
        f'<text x="32" y="40" font-size="11" font-weight="600" letter-spacing="1.4" '
        f'fill="{p["muted"]}">CONTRIBUTIONS · {escape(DISPLAY_NAME.upper())}</text>'
    )
    add(
        f'<text x="848" y="40" text-anchor="end" font-size="11" font-weight="600" '
        f'letter-spacing="1.4" fill="{p["muted"]}">GITHUB.COM/{escape(str(model.get("login", LOGIN)).upper())}</text>'
    )

    # Hero.
    add(
        f'<text x="32" y="104" font-size="64" font-weight="700" letter-spacing="-1.5" '
        f'fill="{p["ink"]}">{total}</text>'
    )
    add(
        f'<text x="32" y="128" font-size="14" fill="{p["muted"]}">'
        f'public contributions since {escape(str(first_year))}</text>'
    )
    add(f'<line x1="32" y1="146" x2="848" y2="146" stroke="{p["border"]}" stroke-width="1"/>')

    # By year bars.
    add(
        f'<text x="32" y="170" font-size="11" font-weight="600" letter-spacing="1.4" '
        f'fill="{p["muted"]}">BY YEAR</text>'
    )
    if years:
        max_count = max(item["count"] for item in years) or 1
        slot = 470 / len(years)
        for i, item in enumerate(years):
            cx = 32 + slot * (i + 0.5)
            h = max(2, round(item["count"] / max_count * 96)) if item["count"] else 0
            if h:
                add(
                    f'<rect x="{cx - 14:.1f}" y="{314 - h}" width="28" height="{h}" rx="4" '
                    f'fill="{p["accent"]}"/>'
                )
                add(
                    f'<text x="{cx:.1f}" y="{314 - h - 7}" text-anchor="middle" font-size="11" '
                    f'font-weight="600" fill="{p["muted"]}">{item["count"]}</text>'
                )
            else:
                add(
                    f'<rect x="{cx - 14:.1f}" y="312" width="28" height="2" rx="1" '
                    f'fill="{p["border"]}"/>'
                )
            add(
                f'<text x="{cx:.1f}" y="334" text-anchor="middle" font-size="11" '
                f'fill="{p["muted"]}">{item["year"]}</text>'
            )
        add(f'<line x1="32" y1="314" x2="502" y2="314" stroke="{p["border"]}" stroke-width="1"/>')

    # Top repositories (omitted when the token couldn't read them).
    if top_repos:
        add(
            f'<text x="548" y="170" font-size="11" font-weight="600" letter-spacing="1.4" '
            f'fill="{p["muted"]}">TOP REPOSITORIES · COMMITS</text>'
        )
        for i, item in enumerate(top_repos[:8]):
            y = 192 + i * 17
            add(
                f'<text x="548" y="{y}" font-size="10" font-weight="600" fill="{p["muted"]}">'
                f'{i + 1:02d}</text>'
            )
            add(f'<text x="574" y="{y}" font-size="12.5" fill="{p["ink"]}">{escape(item["name"])}</text>')
            add(
                f'<text x="848" y="{y}" text-anchor="end" font-size="12" font-weight="600" '
                f'fill="{p["ink"]}">{item["count"]}</text>'
            )

    # Heatmap.
    add(
        f'<text x="32" y="356" font-size="11" font-weight="600" letter-spacing="1.4" '
        f'fill="{p["muted"]}">LAST 12 MONTHS</text>'
    )
    add(f'<text x="742" y="356" text-anchor="end" font-size="10" fill="{p["muted"]}">less</text>')
    for i in range(5):
        add(
            f'<rect x="{756 + i * 12}" y="347" width="10" height="10" rx="2" '
            f'fill="{p["heat"][i]}"/>'
        )
    add(f'<text x="848" y="356" text-anchor="end" font-size="10" fill="{p["muted"]}">more</text>')
    for c, column in enumerate(model.get("heatmap") or []):
        for r in range(7):
            count = column[r] if r < len(column) else 0
            add(
                f'<rect x="{32 + c * 12}" y="{366 + r * 12}" width="10" height="10" rx="2" '
                f'fill="{p["heat"][heat_level(count)]}"/>'
            )

    add(
        f'<text x="32" y="466" font-size="10" fill="{p["muted"]}">'
        f'Public contributions only · GitHub</text>'
    )
    add('</svg>')
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Render the RichardFury contribution card")
    parser.add_argument("--out", default="assets", help="directory for the two SVG files")
    parser.add_argument("--login", default=LOGIN)
    parser.add_argument("--today", default=None, help="YYYY-MM-DD (default: today UTC)")
    args = parser.parse_args(argv)

    today = date.fromisoformat(args.today) if args.today else datetime.now(timezone.utc).date()
    years = list(range(START_YEAR, today.year + 1))

    year_totals: dict[int, int] = {}
    all_days: dict[str, int] = {}
    for year in years:
        total, days = parse_public_page(fetch_public_year(args.login, year))
        validate_year_page(year, total, days)
        year_totals[year] = total
        all_days.update(days)

    heatmap = build_heatmap(all_days, heatmap_anchor(all_days, today))
    token = os.environ.get("GITHUB_TOKEN") or ""
    top_repos = fetch_top_repos(args.login, token, years) if token else None
    model = build_model(year_totals, all_days, heatmap, top_repos, today)

    rendered = {theme: render_svg(model, theme) for theme in ("light", "dark")}
    for svg in rendered.values():
        ET.fromstring(svg)

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    for theme, svg in rendered.items():
        tmp = outdir / f".contributions-{theme}.svg.tmp"
        tmp.write_text(svg, encoding="utf-8")
        os.replace(tmp, outdir / f"contributions-{theme}.svg")

    print(f"total={model['total']} years={len(model['years'])} repos={len(top_repos or [])}")


if __name__ == "__main__":
    main()
