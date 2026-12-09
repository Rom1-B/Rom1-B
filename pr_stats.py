# Finds every PR authored by USERNAME via the GitHub Search API, bucketed by
# ISO week using each PR's created_at date (no per-PR fetch needed). Only PRs
# created since the previous run are searched; older ones come from
# cache/prs.json. Renders a bar chart in prs_by_week.svg.

import argparse
from datetime import datetime, timedelta, timezone

from stats_common import (
    EXCLUDED_REPOS,
    EXCLUDED_REPOS_QUERY,
    RETENTION,
    USERNAME,
    build_daily_counts,
    build_weekly_counts,
    generate_svg,
    load_cache,
    save_cache,
    search_all,
    utc_now,
)


def collect_created_prs(run_started: datetime) -> dict[str, str]:
    """Returns created_at dates (YYYY-MM-DD) of PRs authored by USERNAME, keyed by API URL."""
    prs, since = load_cache('prs')
    since_query = f"+created:>={since}" if since else ''
    for item in search_all('issues', f"is:pr+author:{USERNAME}{EXCLUDED_REPOS_QUERY}{since_query}", 'created'):
        if item['repository_url'].removeprefix('https://api.github.com/repos/') not in EXCLUDED_REPOS:
            prs[item['url']] = item['created_at'][:10]
    cutoff = (run_started - RETENTION).date().isoformat()
    return {url: date for url, date in prs.items() if date >= cutoff}


def main() -> None:
    parser = argparse.ArgumentParser(description="Chart PRs created per week from GitHub.")
    parser.add_argument("--from", dest="from_date", help="Start date (YYYY-MM-DD), default: 1 year ago")
    parser.add_argument("--to", dest="to_date", help="End date (YYYY-MM-DD), default: today")
    parser.add_argument("--output", default="prs_by_week.svg", help="Output SVG path")
    args = parser.parse_args()

    to_dt = datetime.fromisoformat(args.to_date) if args.to_date else datetime.now(timezone.utc).replace(tzinfo=None)
    from_dt = (
        datetime.fromisoformat(args.from_date)
        if args.from_date
        else to_dt - timedelta(days=365)
    )

    print(f"Fetching PRs created by {USERNAME} from {from_dt.date()} to {to_dt.date()}...")
    run_started = utc_now()
    prs = collect_created_prs(run_started)
    dates = list(prs.values())
    daily = build_daily_counts(dates, from_dt, to_dt)
    weekly = build_weekly_counts(daily)
    total = sum(count for _, count in daily)

    period_label = f"{from_dt.date()} to {to_dt.date()}"
    updated_at = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')
    svg_content = generate_svg(weekly, total, period_label, updated_at, metric_label="PRs created")

    with open(args.output, "w") as f:
        f.write(svg_content)
    save_cache('prs', prs, run_started)

    print(f"✓ {total} PRs found")
    print(f"✓ {args.output} generated")
    busiest = max(weekly, key=lambda d: d[1], default=None)
    if busiest and busiest[1]:
        print(f"✓ Busiest week of {busiest[0]}: {busiest[1]} PRs")


if __name__ == "__main__":
    main()
