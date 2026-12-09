# Scans the last 1000 commits authored by USERNAME via the GitHub Search API,
# then fetches each new commit's file list concurrently and sums `additions` per
# file extension. Only commits since the previous run are searched; older ones
# come from cache/commits.json. Rendered as a segmented bar chart in languages.svg.

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from stats_common import (
    EXCLUDED_REPOS,
    EXCLUDED_REPOS_QUERY,
    GITHUB_SEARCH_LIMIT,
    USERNAME,
    fetch_json,
    load_cache,
    save_cache,
    search_all,
    utc_now,
)

MAX_WORKERS = 10

print(f"Generating stats for {USERNAME}...")

IGNORED_FILES = {
    'package-lock.json',
    'yarn.lock',
    'composer.lock',
    'Pipfile.lock',
    'poetry.lock',
    'pnpm-lock.yaml',
    'bun.lockb',
}

MD_EXCLUDED_REPO = f"{USERNAME}/private"

LANGUAGE_MAP = {
    '.php': 'PHP',
    '.py': 'Python',
    '.js': 'JavaScript',
    '.ts': 'TypeScript',
    '.go': 'Go',
    '.rs': 'Rust',
    '.java': 'Java',
    '.c': 'C',
    '.cpp': 'C++',
    '.cs': 'C#',
    '.rb': 'Ruby',
    '.sh': 'Shell',
    '.vue': 'Vue',
    '.css': 'CSS',
    '.scss': 'SCSS',
    '.html': 'HTML',
    '.twig': 'Twig',
    '.json': 'JSON',
    '.yaml': 'YAML',
    '.yml': 'YAML',
    '.sql': 'SQL',
    '.makefile': 'Makefile',
    '.md': 'Markdown',
}

# GitHub Linguist-inspired colors
LANGUAGE_COLORS: dict[str, str] = {
    'PHP':        '#4F5D95',
    'Python':     '#3572A5',
    'JavaScript': '#F1E05A',
    'TypeScript': '#3178C6',
    'Go':         '#00ADD8',
    'Rust':       '#DEA584',
    'Java':       '#B07219',
    'C':          '#555555',
    'C++':        '#F34B7D',
    'C#':         '#178600',
    'Ruby':       '#701516',
    'Shell':      '#89E051',
    'Vue':        '#41B883',
    'CSS':        '#563D7C',
    'SCSS':       '#C6538C',
    'HTML':       '#E34C26',
    'Twig':       '#C1D026',
    'JSON':       '#292929',
    'YAML':       '#CB171E',
    'SQL':        '#E38C00',
    'Makefile':   '#427819',
    'Markdown':   '#083FA1',
}

FALLBACK_COLORS = [
    '#6E4ADB', '#0D9E75', '#D85A30', '#BA7517',
    '#378ADD', '#639922', '#D4537E', '#888780',
]


def process_commit(commit_url: str, repo_full_name: str) -> dict[str, int]:
    data = fetch_json(commit_url)

    langs: dict[str, int] = defaultdict(int)
    for file in data.get('files', []):
        filename = file['filename']
        basename = filename.rsplit('/', 1)[-1]
        if basename in IGNORED_FILES:
            continue
        if filename.endswith('.md') and repo_full_name == MD_EXCLUDED_REPO:
            continue
        for ext, lang in LANGUAGE_MAP.items():
            if filename.endswith(ext):
                langs[lang] += file.get('additions', 0)
                break

    return dict(langs)


run_started = utc_now()
# Cached per-commit additions are already filtered, so changing LANGUAGE_MAP,
# IGNORED_FILES or MD_EXCLUDED_REPO requires deleting cache/commits.json.
commits, since = load_cache('commits')
since_query = f"+committer-date:>={since}" if since else ''

print(f"Searching last {GITHUB_SEARCH_LIMIT} commits...")
new_commits = {
    commit['url']: (repo, commit['commit']['committer']['date'])
    for commit in search_all('commits', f"author:{USERNAME}{EXCLUDED_REPOS_QUERY}{since_query}", 'committer-date')
    if (repo := commit.get('repository', {}).get('full_name', '')) not in EXCLUDED_REPOS
    and commit['url'] not in commits
}
print(f"  [{len(new_commits)} new commits, fetching details...]")

with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
    futures = {
        executor.submit(process_commit, url, repo): (url, date)
        for url, (repo, date) in new_commits.items()
    }
    for i, future in enumerate(as_completed(futures), start=1):
        url, date = futures[future]
        commits[url] = {'date': date, 'langs': future.result()}
        if i % 100 == 0:
            print(f"  [{i} commits processed]")

# Keep the newest GITHUB_SEARCH_LIMIT commits, matching the original "last 1000 commits" window
commits = dict(
    sorted(commits.items(), key=lambda kv: (kv[1]['date'], kv[0]), reverse=True)[:GITHUB_SEARCH_LIMIT]
)

languages: dict[str, int] = defaultdict(int)
for commit in commits.values():
    for lang, count in commit['langs'].items():
        languages[lang] += count
total_commits = len(commits)
oldest_commit_date = min((c['date'][:10] for c in commits.values()), default=None)

print(f"✓ {total_commits} commits analyzed")
print(f"✓ {sum(languages.values())} lines of code added")

total_lines = sum(languages.values())
sorted_langs = [
    (lang, count)
    for lang, count in sorted(languages.items(), key=lambda x: x[1], reverse=True)
    if count > 0 and count / total_lines * 100 >= 0.1
]

if oldest_commit_date is not None:
    period_label = f"Last {total_commits} commits · since {oldest_commit_date}"
else:
    period_label = f"Last {total_commits} commits"


def lang_color(lang: str, index: int) -> str:
    return LANGUAGE_COLORS.get(lang, FALLBACK_COLORS[index % len(FALLBACK_COLORS)])


def generate_svg(
    langs: list[tuple[str, int]],
    total: int,
    period: str,
    updated_at: str,
) -> str:
    width = 500
    pad_x = 24
    inner_w = width - pad_x * 2

    bar_y = 52
    bar_h = 10
    bar_r = 5
    gap = 2

    legend_cols = 3
    legend_row_h = 24
    legend_rows = -(-len(langs) // legend_cols)
    legend_top = bar_y + bar_h + 20

    footer_y = legend_top + legend_rows * legend_row_h + 18
    height = footer_y + 22

    lines: list[str] = []
    lines.append(
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="GitHub language stats: {period}">'
    )

    lines.append(
        f'<rect width="{width}" height="{height}" rx="12" '
        f'fill="#ffffff" stroke="#e1e4e8" stroke-width="1"/>'
    )

    lines.append('<style>')
    lines.append('@media (prefers-color-scheme: dark) {')
    lines.append('  .bg { fill: #161b22; stroke: #30363d; }')
    lines.append('  .title { fill: #e6edf3; }')
    lines.append('  .legend-name { fill: #e6edf3; }')
    lines.append('  .legend-pct { fill: #8b949e; }')
    lines.append('  .footer { fill: #8b949e; }')
    lines.append('  .track { fill: #21262d; }')
    lines.append('}')
    lines.append('</style>')

    lines.append(
        f'<rect class="bg" width="{width}" height="{height}" rx="12" '
        f'fill="#ffffff" stroke="#e1e4e8" stroke-width="1"/>'
    )

    lines.append(
        f'<text x="{pad_x}" y="30" font-family="\'Segoe UI\',system-ui,sans-serif" '
        f'font-size="13" font-weight="500" fill="#57606a" class="title">'
        f'📊 GitHub Stats · {period}</text>'
    )

    lines.append(
        f'<rect class="track" x="{pad_x}" y="{bar_y}" width="{inner_w}" height="{bar_h}" '
        f'rx="{bar_r}" fill="#eaeef2"/>'
    )

    cursor_x = pad_x
    for i, (lang, count) in enumerate(langs):
        pct = count / total
        seg_w = round(pct * inner_w)
        if seg_w < 2:
            seg_w = 2
        color = lang_color(lang, i)

        if i == 0:
            lines.append(
                f'<rect x="{cursor_x}" y="{bar_y}" width="{seg_w}" height="{bar_h}" '
                f'rx="{bar_r}" fill="{color}"/>'
                f'<rect x="{cursor_x + bar_r}" y="{bar_y}" '
                f'width="{seg_w - bar_r}" height="{bar_h}" fill="{color}"/>'
            )
        elif i == len(langs) - 1:
            sq_w = max(0, seg_w - bar_r)
            lines.append(
                f'<rect x="{cursor_x}" y="{bar_y}" width="{seg_w}" height="{bar_h}" '
                f'rx="{bar_r}" fill="{color}"/>'
            )
            if sq_w > 0:
                lines.append(
                    f'<rect x="{cursor_x}" y="{bar_y}" '
                    f'width="{sq_w}" height="{bar_h}" fill="{color}"/>'
                )
        else:
            lines.append(
                f'<rect x="{cursor_x}" y="{bar_y}" width="{seg_w}" height="{bar_h}" '
                f'fill="{color}"/>'
            )

        cursor_x += seg_w + gap

    col_w = inner_w // legend_cols
    for i, (lang, count) in enumerate(langs):
        col = i % legend_cols
        row = i // legend_cols
        x = pad_x + col * col_w
        y = legend_top + row * legend_row_h
        color = lang_color(lang, i)
        pct = count / total * 100

        lines.append(f'<circle cx="{x + 5}" cy="{y + 8}" r="4" fill="{color}"/>')
        lines.append(
            f'<text x="{x + 14}" y="{y + 13}" '
            f'font-family="\'Segoe UI\',system-ui,sans-serif" '
            f'font-size="12" fill="#24292f" class="legend-name">{lang}</text>'
        )
        lines.append(
            f'<text x="{x + col_w - 8}" y="{y + 13}" text-anchor="end" '
            f'font-family="\'Segoe UI\',system-ui,sans-serif" '
            f'font-size="12" fill="#57606a" class="legend-pct">{pct:.1f}%</text>'
        )

    lines.append(
        f'<text x="{pad_x}" y="{footer_y}" '
        f'font-family="\'Segoe UI\',system-ui,sans-serif" '
        f'font-size="11" fill="#8c959f" class="footer">'
        f'Updated {updated_at} UTC</text>'
    )

    lines.append('</svg>')
    return '\n'.join(lines)


updated_at = datetime.now().strftime('%Y-%m-%d %H:%M')
svg_content = generate_svg(sorted_langs, total_lines, period_label, updated_at)

with open("languages.svg", "w") as f:
    f.write(svg_content)
save_cache('commits', commits, run_started)

print("✓ languages.svg generated")
print(f"\nTop languages ({period_label}):")
for lang, count in sorted_langs[:5]:
    print(f"  {lang}: {count:,} lines")
