#!/usr/bin/env python3
"""Generate accurate self-hosted GitHub Analytics SVGs.

Combines:
  - GitHub GraphQL API (profile metadata, years, public repos, stars, PRs, issues, languages)
  - GitHub public contribution calendar (/users/<login>/contributions), which honors the
    user's "Include private contributions on my profile" setting even when run in Actions
    with the repo-scoped GITHUB_TOKEN.

Outputs (all #0d1117 dark theme with #58A6FF accent):
  - analytics-stats.svg  (All-time & 1-year stats card)
  - analytics-streak.svg (All-time total, current streak, longest streak)
  - analytics-graph.svg  (Last 31 days contribution activity graph)
  - analytics-langs.svg  (Most used languages across public owned repos)
"""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://api.github.com/graphql"
LOGIN = os.environ.get("GH_LOGIN", "Soumik-Dev-Ai")
OUT = Path(os.environ.get("OUT_DIR", Path(__file__).resolve().parent.parent))

LANG_COLORS = {
    "TypeScript": "#3178c6",
    "Python": "#3572A5",
    "HTML": "#e34c26",
    "JavaScript": "#f1e05a",
    "CSS": "#563d7c",
    "C++": "#f34b7d",
    "Shell": "#89e051",
    "PowerShell": "#012456",
    "Go": "#00ADD8",
    "Rust": "#dea584",
}


def gql(query: str, variables: dict, token: str) -> dict:
    body = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request(
        API,
        data=body,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Soumik-Dev-Ai-analytics",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read())
    if "errors" in payload:
        raise RuntimeError(payload["errors"])
    return payload["data"]["user"]


def fetch_calendar_html(login: str, year: int | None = None) -> tuple[int, dict[str, int]]:
    """Fetch GitHub's rendered contribution calendar (includes private counts when enabled)."""
    url = f"https://github.com/users/{login}/contributions"
    if year is not None:
        url += f"?from={year}-01-01&to={year}-12-31"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8", "ignore")

    id_to_date: dict[str, str] = {}
    for td in re.findall(r"<td\b[^>]*ContributionCalendar-day[^>]*>", html):
        dm = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', td)
        im = re.search(r'id="(contribution-day-component-\d+-\d+)"', td)
        if dm and im:
            id_to_date[im.group(1)] = dm.group(1)

    tips = re.findall(
        r'for="(contribution-day-component-\d+-\d+)"[^>]*>(\d+|No)\s+contribution',
        html,
    )
    days: dict[str, int] = {}
    for cid, val in tips:
        dt = id_to_date.get(cid)
        if dt:
            days[dt] = 0 if val == "No" else int(val)

    heading = re.search(
        r"([\d,]+)\s+contributions?\s+in\s+(?:the\s+last\s+year|\d{4})",
        html,
    )
    total = int(heading.group(1).replace(",", "")) if heading else sum(days.values())
    return total, days


def fetch_all_metrics(login: str, token: str) -> dict:
    meta = gql(
        """
        query($login: String!) {
          user(login: $login) {
            name
            createdAt
            contributionsCollection { contributionYears }
            repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
              nodes {
                name
                stargazerCount
                languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                  edges { size node { name } }
                }
              }
            }
          }
        }
        """,
        {"login": login},
        token,
    )

    today = datetime.now(timezone.utc).date()
    today_str = today.isoformat()
    created_date = datetime.fromisoformat(meta["createdAt"].replace("Z", "+00:00")).date()

    # Rolling last-year calendar (matches "X contributions in the last year" on GitHub profile)
    year_total, rolling_days = fetch_calendar_html(login, None)

    # Per-year calendars for exact all-time total & streaks (including private contributions)
    all_days: dict[str, int] = {}
    all_time_total = 0
    for yr in sorted(meta["contributionsCollection"]["contributionYears"]):
        yr_total, yr_days = fetch_calendar_html(login, yr)
        all_time_total += yr_total
        all_days.update(yr_days)
    all_days.update(rolling_days)

    # PRs & Issues via GraphQL across years
    pr_issue_query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          totalPullRequestContributions
          totalIssueContributions
        }
      }
    }
    """
    all_time_prs = 0
    all_time_issues = 0
    for yr in sorted(meta["contributionsCollection"]["contributionYears"]):
        d = gql(
            pr_issue_query,
            {"login": login, "from": f"{yr}-01-01T00:00:00Z", "to": f"{yr}-12-31T23:59:59Z"},
            token,
        )["contributionsCollection"]
        all_time_prs += d["totalPullRequestContributions"]
        all_time_issues += d["totalIssueContributions"]

    # Last 31 days from rolling calendar
    sorted_rolling = sorted((dt, cnt) for dt, cnt in rolling_days.items() if dt <= today_str)
    graph_days = sorted_rolling[-31:]
    active_days_year = sum(1 for _, cnt in sorted_rolling if cnt > 0)

    # Streaks up to today (if today has 0 commits so far, preserve yesterday's active streak)
    items = sorted((dt, cnt) for dt, cnt in all_days.items() if dt <= today_str)
    cur, c_start, c_end = 0, "", ""
    idx = len(items) - 1
    if idx >= 0 and items[idx][1] == 0:
        idx -= 1
    while idx >= 0 and items[idx][1] > 0:
        cur += 1
        c_start = items[idx][0]
        if not c_end:
            c_end = items[idx][0]
        idx -= 1

    longest, l_start, l_end, streak, s_start = 0, "", "", 0, ""
    for dt, cnt in items:
        if cnt > 0:
            streak += 1
            if streak == 1:
                s_start = dt
            if streak > longest:
                longest, l_start, l_end = streak, s_start, dt
        else:
            streak = 0

    lang_bytes: dict[str, int] = {}
    repos = meta["repositories"]["nodes"]
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            lang_bytes[name] = lang_bytes.get(name, 0) + edge["size"]

    return {
        "name": (meta.get("name") or login).strip(),
        "created": created_date,
        "today": today,
        "all_time_total": all_time_total,
        "year_total": year_total,
        "active_days_year": active_days_year,
        "prs": all_time_prs,
        "issues": all_time_issues,
        "repos": len(repos),
        "stars": sum(r["stargazerCount"] for r in repos),
        "current_streak": (cur, c_start, c_end),
        "longest_streak": (longest, l_start, l_end),
        "graph_days": graph_days,
        "lang_bytes": lang_bytes,
    }


def fmt_short(iso_str: str) -> str:
    if not iso_str:
        return "–"
    dt = datetime.strptime(iso_str, "%Y-%m-%d")
    return dt.strftime("%b %d").replace(" 0", " ")


def compute_rank(m: dict) -> tuple[str, float]:
    score = m["all_time_total"] * 1.0 + m["prs"] * 3.0 + m["issues"] * 1.5 + m["stars"] * 4.0 + m["repos"] * 2.0
    if score >= 500:
        return "S", 0.92
    if score >= 250:
        return "A+", 0.80
    if score >= 140:
        return "A", 0.68
    if score >= 60:
        return "B+", 0.55
    return "B", 0.40


def render_stats_svg(m: dict) -> str:
    rank, pct = compute_rank(m)
    r = 36
    circ = 2 * 3.14159 * r
    dash = circ * pct
    rows = [
        ("Total Contributions (All Time):", str(m["all_time_total"])),
        ("Contributions (Last Year):", str(m["year_total"])),
        ("Active Days (Last Year):", str(m["active_days_year"])),
        ("Pull Requests / Issues:", f"{m['prs']} / {m['issues']}"),
        ("Public Repos / Stars:", f"{m['repos']} / {m['stars']}"),
    ]
    row_svg = []
    for i, (label, val) in enumerate(rows):
        y = 70 + i * 22
        row_svg.append(
            f'<text x="24" y="{y}" font-size="13" fill="#c9d1d9" font-weight="600">{label}</text>'
            f'<text x="284" y="{y}" font-size="13" fill="#58A6FF" font-weight="700" text-anchor="end">{val}</text>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="430" height="182" viewBox="0 0 430 182" fill="none">
<style>text{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}}</style>
<rect width="430" height="182" rx="8" fill="#0d1117" stroke="#30363d" stroke-width="1"/>
<text x="24" y="34" font-size="16" font-weight="700" fill="#58A6FF">{m['name']}'s GitHub Stats</text>
{''.join(row_svg)}
<g transform="translate(360, 102)">
  <circle cx="0" cy="0" r="{r}" stroke="#21262d" stroke-width="7" fill="none"/>
  <circle cx="0" cy="0" r="{r}" stroke="#58A6FF" stroke-width="7" fill="none"
    stroke-linecap="round" stroke-dasharray="{dash:.1f} {circ:.1f}" transform="rotate(-90)"/>
  <text x="0" y="7" font-size="22" font-weight="800" fill="#c9d1d9" text-anchor="middle">{rank}</text>
</g>
</svg>"""


def render_streak_svg(m: dict) -> str:
    cur, c_start, c_end = m["current_streak"]
    lon, l_start, l_end = m["longest_streak"]
    since = m["created"].strftime("%b %d, %Y").replace(" 0", " ")
    cur_rng = f"{fmt_short(c_start)} - {fmt_short(c_end)}" if c_start else "No active streak"
    lon_rng = f"{fmt_short(l_start)} - {fmt_short(l_end)}" if l_start else "–"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="430" height="182" viewBox="0 0 430 182" fill="none">
<style>text{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}}</style>
<rect width="430" height="182" rx="8" fill="#0d1117" stroke="#30363d" stroke-width="1"/>
<line x1="143" y1="28" x2="143" y2="154" stroke="#30363d" stroke-width="1"/>
<line x1="287" y1="28" x2="287" y2="154" stroke="#30363d" stroke-width="1"/>

<text x="72" y="78" font-size="28" font-weight="700" fill="#c9d1d9" text-anchor="middle">{m['all_time_total']}</text>
<text x="72" y="106" font-size="12" font-weight="600" fill="#c9d1d9" text-anchor="middle">Total Contributions</text>
<text x="72" y="128" font-size="10" fill="#8b949e" text-anchor="middle">{since} - Present</text>

<circle cx="215" cy="70" r="32" stroke="#58A6FF" stroke-width="4" fill="none"/>
<text x="215" y="79" font-size="26" font-weight="800" fill="#c9d1d9" text-anchor="middle">{cur}</text>
<text x="215" y="122" font-size="12" font-weight="700" fill="#58A6FF" text-anchor="middle">Current Streak</text>
<text x="215" y="142" font-size="10" fill="#8b949e" text-anchor="middle">{cur_rng}</text>

<text x="358" y="78" font-size="28" font-weight="700" fill="#c9d1d9" text-anchor="middle">{lon}</text>
<text x="358" y="106" font-size="12" font-weight="600" fill="#c9d1d9" text-anchor="middle">Longest Streak</text>
<text x="358" y="128" font-size="10" fill="#8b949e" text-anchor="middle">{lon_rng}</text>
</svg>"""


def render_graph_svg(m: dict) -> str:
    days = m["graph_days"]
    w, h = 860, 270
    pl, pr, pt, pb = 54, 28, 56, 46
    pw = w - pl - pr
    ph = h - pt - pb
    max_v = max((c for _, c in days), default=1)
    y_top = max(5, ((max_v + 4) // 5) * 5)

    coords = []
    for i, (dt, cnt) in enumerate(days):
        x = pl + (i / max(len(days) - 1, 1)) * pw
        y = pt + ph - (cnt / y_top) * ph
        coords.append((x, y, dt, cnt))

    line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in coords)
    area_pts = f"{pl},{pt + ph} {line_pts} {pl + pw},{pt + ph}"

    grids = []
    for step in range(6):
        val = int(round(y_top * step / 5))
        gy = pt + ph - (step / 5) * ph
        grids.append(
            f'<line x1="{pl}" y1="{gy:.1f}" x2="{pl + pw}" y2="{gy:.1f}" stroke="#21262d" stroke-width="1"/>'
            f'<text x="{pl - 10}" y="{gy + 4:.1f}" font-size="11" fill="#8b949e" text-anchor="end">{val}</text>'
        )

    x_labels = []
    for i in range(0, len(coords), 5):
        x, _, dt, _ = coords[i]
        x_labels.append(f'<text x="{x:.1f}" y="{pt + ph + 20}" font-size="11" fill="#8b949e" text-anchor="middle">{fmt_short(dt)}</text>')
    if coords and (len(coords) - 1) % 5 != 0:
        x, _, dt, _ = coords[-1]
        x_labels.append(f'<text x="{x:.1f}" y="{pt + ph + 20}" font-size="11" fill="#8b949e" text-anchor="middle">{fmt_short(dt)}</text>')

    dots = []
    for x, y, dt, cnt in coords:
        if cnt > 0:
            dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#c9d1d9" stroke="#58A6FF" stroke-width="1.5"/>')
        else:
            dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2" fill="#58A6FF" opacity="0.6"/>')

    recent_sum = sum(c for _, c in days)
    updated_lbl = m["today"].strftime("%b %d, %Y").replace(" 0", " ")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none">
<defs>
  <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%" stop-color="#58A6FF" stop-opacity="0.38"/>
    <stop offset="100%" stop-color="#58A6FF" stop-opacity="0.02"/>
  </linearGradient>
</defs>
<style>text{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}}</style>
<rect width="{w}" height="{h}" rx="8" fill="#0d1117" stroke="#30363d" stroke-width="1"/>
<text x="{w / 2:.0f}" y="28" font-size="16" font-weight="700" fill="#58A6FF" text-anchor="middle">{m['name']}'s Contribution Graph (Last 31 Days)</text>
<text x="{w - 24}" y="28" font-size="11" fill="#8b949e" text-anchor="end">{recent_sum} contributions · updated {updated_lbl}</text>
{''.join(grids)}
{''.join(x_labels)}
<polygon points="{area_pts}" fill="url(#areaGrad)"/>
<polyline points="{line_pts}" fill="none" stroke="#58A6FF" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
{''.join(dots)}
</svg>"""


def render_langs_svg(m: dict) -> str:
    lb = m["lang_bytes"]
    total = sum(lb.values()) or 1
    top = sorted(lb.items(), key=lambda kv: -kv[1])[:8]
    w, h = 420, 178
    bar_w = w - 48
    segments = []
    cur_x = 24.0
    for lang, sz in top:
        seg_w = (sz / total) * bar_w
        color = LANG_COLORS.get(lang, "#58A6FF")
        segments.append(f'<rect x="{cur_x:.2f}" y="50" width="{max(seg_w, 1):.2f}" height="8" fill="{color}"/>')
        cur_x += seg_w

    items = []
    for idx, (lang, sz) in enumerate(top):
        col = idx % 2
        row = idx // 2
        lx = 24 + col * 195
        ly = 82 + row * 22
        pct = sz / total * 100
        color = LANG_COLORS.get(lang, "#58A6FF")
        items.append(
            f'<circle cx="{lx + 5}" cy="{ly - 4}" r="5" fill="{color}"/>'
            f'<text x="{lx + 16}" y="{ly}" font-size="12" fill="#c9d1d9">{lang} {pct:.2f}%</text>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none">
<style>text{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}}</style>
<defs><clipPath id="barClip"><rect x="24" y="50" width="{bar_w}" height="8" rx="4"/></clipPath></defs>
<rect width="{w}" height="{h}" rx="8" fill="#0d1117" stroke="#30363d" stroke-width="1"/>
<text x="24" y="34" font-size="15" font-weight="700" fill="#58A6FF">Most Used Languages</text>
<g clip-path="url(#barClip)">{''.join(segments)}</g>
{''.join(items)}
</svg>"""


def main() -> None:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        sys.exit("GITHUB_TOKEN is required")

    metrics = fetch_all_metrics(LOGIN, token)
    OUT.mkdir(parents=True, exist_ok=True)
    outputs = {
        "analytics-stats.svg": render_stats_svg(metrics),
        "analytics-streak.svg": render_streak_svg(metrics),
        "analytics-graph.svg": render_graph_svg(metrics),
        "analytics-langs.svg": render_langs_svg(metrics),
    }
    for fname, content in outputs.items():
        (OUT / fname).write_text(content, encoding="utf-8")
    print(
        f"Generated analytics for {LOGIN}: "
        f"all_time={metrics['all_time_total']}, year={metrics['year_total']}, "
        f"active_days={metrics['active_days_year']}, repos={metrics['repos']}, "
        f"streak={metrics['current_streak'][0]}/{metrics['longest_streak'][0]}"
    )


if __name__ == "__main__":
    main()
