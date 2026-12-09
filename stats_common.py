# Shared building blocks for the stats scripts: HTTP fetch, paginated search and
# incremental JSON cache (all scripts), plus daily/weekly bucketing and SVG
# rendering for the weekly-bar-chart scripts (review_stats.py, pr_stats.py).

import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

GITHUB_TOKEN = os.getenv('GITHUB_TOKEN')
USERNAME = os.getenv('GITHUB_ACTOR')

GITHUB_SEARCH_LIMIT = 1000

EXCLUDED_REPOS = {'glpi-network/features-request'}
EXCLUDED_REPOS_QUERY = ''.join(f'+-repo:{repo}' for repo in sorted(EXCLUDED_REPOS))

# Each script only searches for what changed since its previous run; the
# overlap absorbs search index lag. Delete a cache file to force a full rebuild.
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')
CACHE_OVERLAP = timedelta(days=1)
# Weekly charts cover one year; older cache entries are dropped.
RETENTION = timedelta(days=366)

headers = {"Authorization": f"token {GITHUB_TOKEN}"}


def fetch_json(url: str) -> dict | list:
    """Exits on any non-200 response so the workflow step fails and no partial SVG gets committed."""
    response = requests.get(url, headers=headers, timeout=30)
    if response.status_code != 200:
        print(f"::error title=GitHub API::HTTP {response.status_code} for {url}: {response.text[:200]}")
        sys.exit(1)
    return response.json()


def search_all(endpoint: str, query: str, sort: str) -> list[dict]:
    """Returns up to GITHUB_SEARCH_LIMIT items of a Search API query, newest first."""
    items: list[dict] = []
    page = 1
    while len(items) < GITHUB_SEARCH_LIMIT:
        data = fetch_json(
            f"https://api.github.com/search/{endpoint}"
            f"?q={query}&sort={sort}&order=desc&per_page=100&page={page}"
        )
        page_items = data.get('items', [])
        items.extend(page_items)
        if not page_items or page * 100 >= data.get('total_count', 0):
            break
        page += 1
    if len(items) >= GITHUB_SEARCH_LIMIT:
        print(f"  [GitHub Search API limit reached at {GITHUB_SEARCH_LIMIT} results]")
    return items[:GITHUB_SEARCH_LIMIT]


def load_cache(name: str) -> tuple[dict, str]:
    """Returns cached items and the YYYY-MM-DD lower bound for the next search ('' on first run)."""
    path = os.path.join(CACHE_DIR, f'{name}.json')
    if not os.path.exists(path):
        print(f"  [No {name} cache, full fetch]")
        return {}, ''
    with open(path) as f:
        cache = json.load(f)
    since = (datetime.fromisoformat(cache['last_run']) - CACHE_OVERLAP).date().isoformat()
    print(f"  [{len(cache['items'])} cached {name}, searching since {since}]")
    return cache['items'], since


def save_cache(name: str, items: dict, run_started: datetime) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(CACHE_DIR, f'{name}.json'), 'w') as f:
        json.dump({'last_run': run_started.isoformat(timespec='seconds'), 'items': items}, f, indent=0, sort_keys=True)
        f.write('\n')


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def build_daily_counts(dates: list[str], from_dt: datetime, to_dt: datetime) -> list[tuple[str, int]]:
    from_key, to_key = from_dt.date().isoformat(), to_dt.date().isoformat()
    counts = Counter(d for d in dates if from_key <= d <= to_key)
    days = []
    cursor = from_dt.date()
    end = to_dt.date()
    while cursor <= end:
        key = cursor.isoformat()
        days.append((key, counts.get(key, 0)))
        cursor += timedelta(days=1)
    return days


def build_weekly_counts(daily: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Buckets daily counts into ISO weeks (Monday start), preserving order."""
    weekly: dict[str, int] = {}
    for day_str, count in daily:
        d = datetime.fromisoformat(day_str).date()
        week_start = (d - timedelta(days=d.weekday())).isoformat()
        weekly[week_start] = weekly.get(week_start, 0) + count
    return list(weekly.items())


def generate_svg(daily: list[tuple[str, int]], total: int, period: str, updated_at: str, metric_label: str) -> str:
    pad_x = 24
    pad_top = 50
    bar_area_h = 120
    axis_y = pad_top + bar_area_h
    height = axis_y + 34

    max_count = max((c for _, c in daily), default=0)
    n = len(daily)

    # Fixed to fit a 3-digit label at font-size 10, regardless of this
    # chart's own max_count, so prs_by_week.svg and reviews_by_week.svg
    # share the same aspect ratio when displayed side by side at width:100%.
    bar_w = 3 * 6 + 4
    inner_w = bar_w * n
    width = pad_x * 2 + inner_w
    max_count = max_count or 1

    lines: list[str] = []
    lines.append(
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="{metric_label} per week: {period}">'
    )

    lines.append('<style>')
    lines.append('.bg { fill: #fcfcfb; stroke: rgba(11,11,11,0.10); }')
    lines.append('.title { fill: #0b0b0b; }')
    lines.append('.axis-label { fill: #898781; }')
    lines.append('.baseline { stroke: #c3c2b7; }')
    lines.append('.bar { fill: #2a78d6; }')
    lines.append('.bar-label { fill: #52514e; }')
    lines.append('.footer { fill: #898781; }')
    lines.append('@media (prefers-color-scheme: dark) {')
    lines.append('  .bg { fill: #1a1a19; stroke: rgba(255,255,255,0.10); }')
    lines.append('  .title { fill: #ffffff; }')
    lines.append('  .axis-label { fill: #c3c2b7; }')
    lines.append('  .baseline { stroke: #383835; }')
    lines.append('  .bar { fill: #3987e5; }')
    lines.append('  .bar-label { fill: #c3c2b7; }')
    lines.append('  .footer { fill: #c3c2b7; }')
    lines.append('}')
    lines.append('</style>')

    lines.append(f'<rect class="bg" width="{width}" height="{height}" rx="12" stroke-width="1"/>')

    lines.append(
        f'<text x="{pad_x}" y="26" font-family="system-ui,-apple-system,\'Segoe UI\',sans-serif" '
        f'font-size="13" font-weight="500" class="title">'
        f'{metric_label} per week · {total} total · {period}</text>'
    )

    for i, (day, count) in enumerate(daily):
        bar_h = (count / max_count) * bar_area_h if count else 0
        x = pad_x + i * bar_w
        y = axis_y - bar_h
        w = max(bar_w - 2, 1)
        if count:
            lines.append(f'<rect class="bar" x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{bar_h:.2f}"/>')
            lx = x + bar_w / 2
            ly = y - 6
            lines.append(
                f'<text x="{lx:.2f}" y="{ly:.2f}" text-anchor="middle" '
                f'font-family="system-ui,-apple-system,\'Segoe UI\',sans-serif" '
                f'font-size="10" class="bar-label">{count}</text>'
            )

    lines.append(f'<line class="baseline" x1="{pad_x}" y1="{axis_y}" x2="{width - pad_x}" y2="{axis_y}"/>')

    last_month: str | None = None
    for i, (day, _count) in enumerate(daily):
        month_key = day[:7]
        if month_key != last_month:
            last_month = month_key
            x = pad_x + i * bar_w
            label = datetime.fromisoformat(day).strftime('%b')
            lines.append(
                f'<text x="{x:.2f}" y="{axis_y + 14}" '
                f'font-family="system-ui,-apple-system,\'Segoe UI\',sans-serif" '
                f'font-size="10" class="axis-label">{label}</text>'
            )

    lines.append(
        f'<text x="{pad_x}" y="{height - 8}" '
        f'font-family="system-ui,-apple-system,\'Segoe UI\',sans-serif" '
        f'font-size="10" class="footer">Updated {updated_at} UTC</text>'
    )

    lines.append('</svg>')
    return '\n'.join(lines)
