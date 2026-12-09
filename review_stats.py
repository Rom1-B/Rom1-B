# Finds PRs reviewed by USERNAME via the GitHub Search API, then fetches each
# PR's review list concurrently to count actual review submissions (not
# deduplicated per PR, unlike GitHub's contribution graph), bucketed by ISO
# week. Only PRs updated since the previous run are searched; older reviews come
# from cache/reviews.json. Renders a bar chart in reviews_by_week.svg.

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

from stats_common import (
    EXCLUDED_REPOS,
    EXCLUDED_REPOS_QUERY,
    RETENTION,
    USERNAME,
    build_daily_counts,
    build_weekly_counts,
    fetch_json,
    generate_svg,
    load_cache,
    save_cache,
    search_all,
    utc_now,
)

MAX_WORKERS = 10


def process_pr(pr_url: str) -> dict[str, str]:
    reviews = fetch_json(f"{pr_url}/reviews?per_page=100")
    return {
        str(review['id']): review['submitted_at'][:10]
        for review in reviews
        if review.get('user', {}).get('login') == USERNAME and review.get('submitted_at')
    }


def fetch_reviews(run_started: datetime) -> dict[str, str]:
    """Returns submitted_at dates (YYYY-MM-DD) of reviews by USERNAME, keyed by review id."""
    reviews, since = load_cache('reviews')
    since_query = f"+updated:>={since}" if since else ''
    pr_urls = [
        item['pull_request']['url']
        for item in search_all('issues', f"is:pr+reviewed-by:{USERNAME}{EXCLUDED_REPOS_QUERY}{since_query}", 'updated')
        if item['repository_url'].removeprefix('https://api.github.com/repos/') not in EXCLUDED_REPOS
    ]
    print(f"  [{len(pr_urls)} reviewed PRs found, fetching review details...]")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(process_pr, url) for url in pr_urls]
        for i, future in enumerate(as_completed(futures), start=1):
            reviews.update(future.result())
            if i % 100 == 0:
                print(f"  [{i} PRs processed]")

    cutoff = (run_started - RETENTION).date().isoformat()
    return {review_id: date for review_id, date in reviews.items() if date >= cutoff}


def main() -> None:
    parser = argparse.ArgumentParser(description="Chart PR reviews per week from GitHub.")
    parser.add_argument("--from", dest="from_date", help="Start date (YYYY-MM-DD), default: 1 year ago")
    parser.add_argument("--to", dest="to_date", help="End date (YYYY-MM-DD), default: today")
    parser.add_argument("--output", default="reviews_by_week.svg", help="Output SVG path")
    args = parser.parse_args()

    to_dt = datetime.fromisoformat(args.to_date) if args.to_date else datetime.now(timezone.utc).replace(tzinfo=None)
    from_dt = (
        datetime.fromisoformat(args.from_date)
        if args.from_date
        else to_dt - timedelta(days=365)
    )

    print(f"Fetching PR reviews for {USERNAME} from {from_dt.date()} to {to_dt.date()}...")
    run_started = utc_now()
    reviews = fetch_reviews(run_started)
    dates = list(reviews.values())
    daily = build_daily_counts(dates, from_dt, to_dt)
    weekly = build_weekly_counts(daily)
    total = sum(count for _, count in daily)

    period_label = f"{from_dt.date()} to {to_dt.date()}"
    updated_at = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')
    svg_content = generate_svg(weekly, total, period_label, updated_at, metric_label="PR reviews")

    with open(args.output, "w") as f:
        f.write(svg_content)
    save_cache('reviews', reviews, run_started)

    print(f"✓ {total} reviews found")
    print(f"✓ {args.output} generated")
    busiest = max(weekly, key=lambda d: d[1], default=None)
    if busiest and busiest[1]:
        print(f"✓ Busiest week of {busiest[0]}: {busiest[1]} reviews")


if __name__ == "__main__":
    main()
