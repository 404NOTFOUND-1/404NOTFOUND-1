#!/usr/bin/env python3
"""
Generate GitHub Primer-styled Contributions & Activity Overview SVGs (dark & light)
using only the Python standard library.

In GitHub Actions (with GITHUB_TOKEN), uses a single GitHub GraphQL query for exact
contribution calendar, 4-axis breakdown (Commits / Pull requests / Issues / Code review),
top contributed repositories, and recent commit history.
Without a token, gracefully falls back to GitHub's public contributions calendar page
and public repository Atom commit feeds (avoiding api.github.com rate limits).
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

USERNAME = os.environ.get("GITHUB_USERNAME") or os.environ.get("GITHUB_REPOSITORY_OWNER") or "404NOTFOUND-1"
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
OUT_DIR = Path(__file__).resolve().parent.parent / "assets"

BOT_COMMIT_PATTERNS = (
    "generated 3d contrib",
    "update activity overview",
    "auto-update activity overview",
    "update snake",
)

THEMES = {
    "dark": {
        "bg": "#0d1117",
        "border": "#30363d",
        "divider": "#21262d",
        "fg_default": "#e6edf3",
        "fg_muted": "#8b949e",
        "fg_subtle": "#6e7681",
        "link": "#58a6ff",
        "accent": "#39d353",
        "accent_stroke": "#2ea043",
        "accent_fill": "#2ea043",
        "dot_ring": "#0d1117",
        "cell_border": "#ffffff0d",
        "levels": ["#161b22", "#0e4429", "#006d32", "#26a641", "#39d353"],
    },
    "light": {
        "bg": "#ffffff",
        "border": "#d0d7de",
        "divider": "#d8dee4",
        "fg_default": "#1f2328",
        "fg_muted": "#656d76",
        "fg_subtle": "#6e7781",
        "link": "#0969da",
        "accent": "#2da44e",
        "accent_stroke": "#2da44e",
        "accent_fill": "#40c463",
        "dot_ring": "#ffffff",
        "cell_border": "#1b1f230f",
        "levels": ["#ebedf0", "#9be9a8", "#40c463", "#30a14e", "#216e39"],
    },
}

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def http_json(url: str, payload: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Any:
    req_headers = {"User-Agent": "github-profile-activity-overview"}
    if TOKEN:
        req_headers["Authorization"] = f"Bearer {TOKEN}"
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def is_bot_commit(message: str, author_name: str = "") -> bool:
    low_msg = (message or "").strip().lower()
    low_author = (author_name or "").strip().lower()
    if "github-actions" in low_author or "[bot]" in low_author:
        return True
    return any(pat in low_msg for pat in BOT_COMMIT_PATTERNS)


def display_width(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def truncate_display(text: str, max_cols: int) -> str:
    clean = " ".join((text or "").splitlines()[0].split())
    if display_width(clean) <= max_cols:
        return clean
    out = []
    width = 0
    for ch in clean:
        w = 2 if ord(ch) > 127 else 1
        if width + w > max_cols - 1:
            break
        out.append(ch)
        width += w
    return "".join(out).rstrip() + "…"


def level_str_to_int(level: str) -> int:
    mapping = {
        "NONE": 0,
        "FIRST_QUARTILE": 1,
        "SECOND_QUARTILE": 2,
        "THIRD_QUARTILE": 3,
        "FOURTH_QUARTILE": 4,
    }
    return mapping.get(level, 0)


def select_diverse_commits(per_repo: list[list[dict[str, str]]], limit: int = 4) -> list[dict[str, str]]:
    """Pick recent commits round-robin across active repositories for a clean overview."""
    non_empty = [lst for lst in per_repo if lst]
    for lst in non_empty:
        lst.sort(key=lambda c: c["date"], reverse=True)
    non_empty.sort(key=lambda lst: lst[0]["date"], reverse=True)

    selected: list[dict[str, str]] = []
    seen = set()
    round_idx = 0
    while len(selected) < limit:
        added = False
        for repo_commits in non_empty:
            if round_idx < len(repo_commits):
                c = repo_commits[round_idx]
                key = (c["full_name"], c["message"], c["date"])
                if key not in seen:
                    seen.add(key)
                    selected.append(c)
                    added = True
                    if len(selected) >= limit:
                        break
        if not added:
            break
        round_idx += 1

    selected.sort(key=lambda c: c["date"], reverse=True)
    return selected


def fetch_commits_from_atom(repo_names: list[str], limit: int = 4) -> list[dict[str, str]]:
    ns = {"a": "http://www.w3.org/2005/Atom"}
    per_repo: list[list[dict[str, str]]] = []
    for full_name in repo_names[:8]:
        try:
            xml_text = http_text(f"https://github.com/{full_name}/commits.atom")
            root = ET.fromstring(xml_text)
        except Exception:
            continue
        short_repo = full_name.split("/")[-1]
        repo_commits: list[dict[str, str]] = []
        for entry in root.findall("a:entry", ns)[:12]:
            raw_title = (entry.findtext("a:title", "", ns) or "").strip()
            msg = raw_title.splitlines()[0].strip() if raw_title else ""
            author_name = (entry.findtext("a:author/a:name", "", ns) or "").strip()
            date_str = (entry.findtext("a:updated", "", ns) or "")[:10]
            if not msg or is_bot_commit(msg, author_name):
                continue
            repo_commits.append(
                {
                    "repo": short_repo,
                    "full_name": full_name,
                    "message": msg,
                    "date": date_str,
                }
            )
        if repo_commits:
            per_repo.append(repo_commits)
    return select_diverse_commits(per_repo, limit=limit)


def fetch_data_graphql(username: str) -> dict[str, Any]:
    query = """
    query($login: String!) {
      user(login: $login) {
        repositories(
          first: 8
          privacy: PUBLIC
          isFork: false
          ownerAffiliations: OWNER
          orderBy: { field: PUSHED_AT, direction: DESC }
        ) {
          totalCount
          nodes {
            nameWithOwner
            name
            defaultBranchRef {
              target {
                ... on Commit {
                  history(first: 10) {
                    nodes {
                      messageHeadline
                      committedDate
                      author {
                        name
                      }
                    }
                  }
                }
              }
            }
          }
        }
        contributionsCollection {
          totalCommitContributions
          totalIssueContributions
          totalPullRequestContributions
          totalPullRequestReviewContributions
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
                contributionLevel
              }
            }
          }
          commitContributionsByRepository(maxRepositories: 10) {
            repository {
              nameWithOwner
              isPrivate
            }
            contributions {
              totalCount
            }
          }
        }
      }
    }
    """
    res = http_json("https://api.github.com/graphql", payload={"query": query, "variables": {"login": username}})
    if "errors" in res:
        raise RuntimeError(f"GraphQL error: {res['errors']}")
    user = res["data"]["user"]
    coll = user["contributionsCollection"]
    cal = coll["contributionCalendar"]

    weeks: list[list[dict[str, Any]]] = []
    active_days = 0
    for w in cal["weeks"]:
        days = []
        for d in w["contributionDays"]:
            cnt = int(d["contributionCount"])
            lvl = level_str_to_int(d["contributionLevel"])
            if cnt > 0 or lvl > 0:
                active_days += 1
            days.append({"date": d["date"], "count": cnt, "level": lvl})
        weeks.append(days)

    contributed_repos: list[str] = []
    for entry in coll.get("commitContributionsByRepository", []):
        repo = entry.get("repository") or {}
        if repo.get("isPrivate"):
            continue
        nwo = repo.get("nameWithOwner")
        if nwo and nwo not in contributed_repos:
            contributed_repos.append(nwo)

    per_repo_commits: list[list[dict[str, str]]] = []
    for repo_node in user["repositories"].get("nodes", []):
        nwo = repo_node.get("nameWithOwner", "")
        short_name = repo_node.get("name", nwo.split("/")[-1])
        if nwo and nwo not in contributed_repos:
            contributed_repos.append(nwo)
        branch = repo_node.get("defaultBranchRef") or {}
        target = branch.get("target") or {}
        history = (target.get("history") or {}).get("nodes", [])
        repo_list: list[dict[str, str]] = []
        for c in history:
            msg = (c.get("messageHeadline") or "").strip()
            author_name = ((c.get("author") or {}).get("name") or "").strip()
            date_str = (c.get("committedDate") or "")[:10]
            if not msg or is_bot_commit(msg, author_name):
                continue
            repo_list.append(
                {
                    "repo": short_name,
                    "full_name": nwo,
                    "message": msg,
                    "date": date_str,
                }
            )
        if repo_list:
            per_repo_commits.append(repo_list)

    recent_commits = select_diverse_commits(per_repo_commits, limit=4)

    return {
        "username": username,
        "total_contributions": int(cal["totalContributions"]),
        "active_days": active_days,
        "public_repos": int(user["repositories"]["totalCount"]),
        "weeks": weeks,
        "breakdown": {
            "commits": int(coll.get("totalCommitContributions", 0)),
            "pull_requests": int(coll.get("totalPullRequestContributions", 0)),
            "issues": int(coll.get("totalIssueContributions", 0)),
            "reviews": int(coll.get("totalPullRequestReviewContributions", 0)),
        },
        "contributed_repos": contributed_repos,
        "recent_commits": recent_commits,
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def fetch_public_repo_list(username: str) -> list[str]:
    """Fetch public non-fork repo names via REST API, falling back to public HTML tab."""
    try:
        repos = http_json(f"https://api.github.com/users/{username}/repos?sort=pushed&per_page=20")
        if isinstance(repos, list):
            return [r["full_name"] for r in repos if not r.get("fork") and r.get("full_name")]
    except Exception:
        pass

    # Fallback: parse public repositories page (no API rate limit)
    html_text = http_text(f"https://github.com/{username}?tab=repositories&type=source")
    pattern = rf'href="/({re.escape(username)}/[A-Za-z0-9_.-]+)"\s+itemprop="name codeRepository"'
    found: list[str] = []
    for m in re.finditer(pattern, html_text):
        nwo = m.group(1)
        if nwo not in found:
            found.append(nwo)
    return found


def fetch_data_public(username: str) -> dict[str, Any]:
    html_text = http_text(f"https://github.com/users/{username}/contributions")
    m_total = re.search(r"([\d,]+)\s+contributions?\s+in the last year", html_text)
    total_contributions = int(m_total.group(1).replace(",", "")) if m_total else 0

    day_matches = re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"', html_text)
    day_map = {d: int(lvl) for d, lvl in day_matches}

    if day_map:
        all_dates = sorted(dt.date.fromisoformat(d) for d in day_map)
        start_date = all_dates[0]
        end_date = all_dates[-1]
    else:
        end_date = dt.date.today()
        start_date = end_date - dt.timedelta(days=364)

    offset_to_sun = (start_date.weekday() + 1) % 7
    grid_start = start_date - dt.timedelta(days=offset_to_sun)

    weeks: list[list[dict[str, Any]]] = []
    cur = grid_start
    active_days = 0
    while cur <= end_date:
        week: list[dict[str, Any]] = []
        for _ in range(7):
            if cur <= end_date:
                iso = cur.isoformat()
                lvl = day_map.get(iso, 0)
                if lvl > 0:
                    active_days += 1
                week.append({"date": iso, "count": lvl, "level": lvl})
            cur += dt.timedelta(days=1)
        weeks.append(week)

    contributed_repos = fetch_public_repo_list(username)
    recent_commits = fetch_commits_from_atom(contributed_repos, limit=4)

    commits_cnt = 0
    prs_cnt = 0
    issues_cnt = 0
    reviews_cnt = 0
    try:
        events = http_json(f"https://api.github.com/users/{username}/events/public?per_page=50")
        if isinstance(events, list):
            for ev in events:
                etype = ev.get("type", "")
                if etype == "PushEvent":
                    commits_cnt += max(1, len(ev.get("payload", {}).get("commits", [])))
                elif etype == "PullRequestEvent":
                    prs_cnt += 1
                elif etype in ("IssuesEvent", "IssueCommentEvent"):
                    issues_cnt += 1
                elif etype == "PullRequestReviewEvent":
                    reviews_cnt += 1
    except Exception:
        pass

    if commits_cnt + prs_cnt + issues_cnt + reviews_cnt == 0:
        commits_cnt = max(1, total_contributions)

    return {
        "username": username,
        "total_contributions": total_contributions,
        "active_days": active_days,
        "public_repos": len(contributed_repos),
        "weeks": weeks[-53:],
        "breakdown": {
            "commits": commits_cnt,
            "pull_requests": prs_cnt,
            "issues": issues_cnt,
            "reviews": reviews_cnt,
        },
        "contributed_repos": contributed_repos,
        "recent_commits": recent_commits,
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def compute_percentages(breakdown: dict[str, int]) -> dict[str, int]:
    keys = ["commits", "pull_requests", "issues", "reviews"]
    total = sum(max(0, breakdown.get(k, 0)) for k in keys)
    if total == 0:
        return {"commits": 100, "pull_requests": 0, "issues": 0, "reviews": 0}
    raw = {k: (breakdown.get(k, 0) * 100.0) / total for k in keys}
    floored = {k: int(raw[k]) for k in keys}
    rem = 100 - sum(floored.values())
    for k in sorted(keys, key=lambda x: raw[x] - floored[x], reverse=True)[:rem]:
        floored[k] += 1
    return floored


def render_svg(data: dict[str, Any], theme_name: str) -> str:
    t = THEMES[theme_name]
    width = 840
    height = 442
    weeks = data["weeks"][-53:]

    box_x = 1
    box_y = 32
    box_w = width - 2
    box_h = height - box_y - 2

    grid_x = 50
    grid_y = 66
    cell = 11
    gap = 3
    step = cell + gap

    # Month labels
    month_svg: list[str] = []
    last_month = None
    last_label_x = -100
    for wi, week in enumerate(weeks):
        if not week:
            continue
        first_date = dt.date.fromisoformat(week[0]["date"])
        month_to_label = None
        for d in week:
            dd = dt.date.fromisoformat(d["date"])
            if dd.day == 1:
                month_to_label = dd.month
                break
        if wi == 0 and month_to_label is None:
            month_to_label = first_date.month
        if month_to_label is not None and month_to_label != last_month:
            lx = grid_x + wi * step
            if lx - last_label_x >= 32:
                month_svg.append(
                    f'<text x="{lx}" y="{grid_y - 8}" class="label-muted">{MONTH_NAMES[month_to_label - 1]}</text>'
                )
                last_label_x = lx
                last_month = month_to_label

    # Day labels
    day_labels_svg = []
    for row_idx, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ly = grid_y + row_idx * step + 9
        day_labels_svg.append(f'<text x="{grid_x - 8}" y="{ly}" text-anchor="end" class="label-muted">{label}</text>')

    # Heatmap cells
    cells_svg: list[str] = []
    for wi, week in enumerate(weeks):
        cx = grid_x + wi * step
        for di, day in enumerate(week):
            cy = grid_y + di * step
            lvl = max(0, min(4, int(day.get("level", 0))))
            fill = t["levels"][lvl]
            cells_svg.append(
                f'<rect x="{cx}" y="{cy}" width="{cell}" height="{cell}" rx="2" ry="2" '
                f'fill="{fill}" stroke="{t["cell_border"]}" stroke-width="1">'
                f'<title>{html.escape(day["date"])}: level {lvl}</title></rect>'
            )

    # Legend
    legend_y = grid_y + 7 * step + 14
    legend_x_start = grid_x + len(weeks) * step - 115
    legend_svg = [
        f'<text x="{legend_x_start - 8}" y="{legend_y + 9}" text-anchor="end" class="label-subtle">Less</text>'
    ]
    for i, color in enumerate(t["levels"]):
        lx = legend_x_start + i * 14
        legend_svg.append(
            f'<rect x="{lx}" y="{legend_y}" width="10" height="10" rx="2" ry="2" '
            f'fill="{color}" stroke="{t["cell_border"]}" stroke-width="1"/>'
        )
    legend_svg.append(
        f'<text x="{legend_x_start + 5 * 14 + 4}" y="{legend_y + 9}" class="label-subtle">More</text>'
    )

    split_y = legend_y + 24
    left_x = 24
    div_x = 478

    contributed = data.get("contributed_repos", [])
    top_repos = contributed[:3]
    extra_count = max(0, len(contributed) - len(top_repos))

    # Wrap contributed repositories strictly within left column (~48 ASCII cols max)
    contrib_lines_svg: list[str] = []
    if top_repos:
        tokens: list[tuple[str, bool]] = [("Contributed to ", False)]
        for i, repo_nwo in enumerate(top_repos):
            tokens.append((repo_nwo, True))
            if i < len(top_repos) - 1:
                tokens.append((", ", False))
        if extra_count > 0:
            noun_repo = "repository" if extra_count == 1 else "repositories"
            tokens.append((f" and {extra_count} other {noun_repo}", False))

        wrapped_lines: list[list[tuple[str, bool]]] = []
        cur_line: list[tuple[str, bool]] = []
        cur_w = 0
        max_line_w = 56
        for text_seg, is_link in tokens:
            seg_w = display_width(text_seg)
            if cur_line and cur_w + seg_w > max_line_w and text_seg.strip() != ",":
                wrapped_lines.append(cur_line)
                cleaned = text_seg.lstrip()
                cur_line = [(cleaned, is_link)]
                cur_w = display_width(cleaned)
            else:
                cur_line.append((text_seg, is_link))
                cur_w += seg_w
        if cur_line:
            wrapped_lines.append(cur_line)

        for li, line_segs in enumerate(wrapped_lines[:3]):
            tspans = []
            for seg_text, is_link in line_segs:
                escaped = html.escape(seg_text)
                if is_link:
                    tspans.append(f'<tspan class="link-text">{escaped}</tspan>')
                else:
                    tspans.append(escaped)
            contrib_lines_svg.append(
                f'<text x="{left_x + 22}" y="{split_y + 51 + li * 17}" class="body-muted">{"".join(tspans)}</text>'
            )
        timeline_top = split_y + 62 + max(2, len(wrapped_lines[:3])) * 17
    else:
        contrib_lines_svg.append(
            f'<text x="{left_x + 22}" y="{split_y + 51}" class="body-muted">No recent public repository contributions</text>'
        )
        timeline_top = split_y + 94

    # Recent commit history timeline
    recent_commits = data.get("recent_commits", [])[:4]
    timeline_svg: list[str] = [
        f'<text x="{left_x}" y="{timeline_top}" class="section-sub">Recent commit history</text>'
    ]
    if recent_commits:
        line_start_y = timeline_top + 20
        line_end_y = line_start_y + (len(recent_commits) - 1) * 23
        if len(recent_commits) > 1:
            timeline_svg.append(
                f'<line x1="{left_x + 5}" y1="{line_start_y}" x2="{left_x + 5}" y2="{line_end_y}" '
                f'stroke="{t["divider"]}" stroke-width="1.5"/>'
            )
        for idx, c in enumerate(recent_commits):
            ry = line_start_y + idx * 23
            repo_short = truncate_display(c["repo"], 16)
            msg_budget = max(16, 46 - display_width(repo_short))
            msg_short = truncate_display(c["message"], msg_budget)
            date_short = c["date"][5:] if len(c["date"]) == 10 else c["date"]
            timeline_svg.append(
                f'<circle cx="{left_x + 5}" cy="{ry - 3}" r="3.2" fill="{t["accent"]}" '
                f'stroke="{t["bg"]}" stroke-width="1.5"/>'
            )
            timeline_svg.append(
                f'<text x="{left_x + 17}" y="{ry}" class="commit-row">'
                f'<tspan class="link-text">{html.escape(repo_short)}</tspan>'
                f'<tspan class="label-subtle"> · </tspan>'
                f'<tspan class="commit-msg">{html.escape(msg_short)}</tspan>'
                f'</text>'
            )
            timeline_svg.append(
                f'<text x="{div_x - 16}" y="{ry}" text-anchor="end" class="label-subtle">{html.escape(date_short)}</text>'
            )
    else:
        timeline_svg.append(
            f'<text x="{left_x}" y="{timeline_top + 22}" class="body-muted">Push commits to populate recent activity.</text>'
        )

    # Right column: 4-axis green Activity Overview chart
    pct = compute_percentages(data["breakdown"])
    cx = 662
    cy = split_y + 116
    axis_r = 62

    def axis_len(p: int) -> float:
        if p <= 0:
            return 0.0
        return 12.0 + (axis_r - 18.0) * (p / 100.0)

    r_top = axis_len(pct["reviews"])
    r_right = axis_len(pct["issues"])
    r_bottom = axis_len(pct["pull_requests"])
    r_left = axis_len(pct["commits"])

    pt_top = (cx, cy - r_top)
    pt_right = (cx + r_right, cy)
    pt_bottom = (cx, cy + r_bottom)
    pt_left = (cx - r_left, cy)

    non_zero_axes = sum(1 for v in pct.values() if v > 0)
    chart_svg: list[str] = [
        f'<line x1="{cx}" y1="{cy - axis_r}" x2="{cx}" y2="{cy + axis_r}" stroke="{t["accent_stroke"]}" stroke-width="2" stroke-linecap="round"/>',
        f'<line x1="{cx - axis_r}" y1="{cy}" x2="{cx + axis_r}" y2="{cy}" stroke="{t["accent_stroke"]}" stroke-width="2" stroke-linecap="round"/>',
    ]

    if non_zero_axes >= 2:
        pts_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt_top, pt_right, pt_bottom, pt_left))
        chart_svg.append(
            f'<polygon points="{pts_str}" fill="{t["accent_fill"]}" fill-opacity="0.32" '
            f'stroke="{t["accent"]}" stroke-width="1.8"/>'
        )
    elif non_zero_axes == 1:
        active_pt = next(
            pt
            for pt, val in (
                (pt_top, pct["reviews"]),
                (pt_right, pct["issues"]),
                (pt_bottom, pct["pull_requests"]),
                (pt_left, pct["commits"]),
            )
            if val > 0
        )
        chart_svg.append(
            f'<line x1="{cx}" y1="{cy}" x2="{active_pt[0]:.1f}" y2="{active_pt[1]:.1f}" '
            f'stroke="{t["accent"]}" stroke-width="4" stroke-linecap="round"/>'
        )

    chart_svg.append(
        f'<circle cx="{cx}" cy="{cy}" r="3.5" fill="{t["bg"]}" stroke="{t["accent"]}" stroke-width="2"/>'
    )

    for (px, py), val in (
        (pt_top, pct["reviews"]),
        (pt_right, pct["issues"]),
        (pt_bottom, pct["pull_requests"]),
        (pt_left, pct["commits"]),
    ):
        if val > 0:
            chart_svg.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="{t["accent"]}" '
                f'stroke="{t["dot_ring"]}" stroke-width="2"/>'
            )

    if pct["reviews"] > 0:
        chart_svg.append(f'<text x="{cx}" y="{cy - axis_r - 22}" text-anchor="middle" class="axis-pct">{pct["reviews"]}%</text>')
    chart_svg.append(f'<text x="{cx}" y="{cy - axis_r - 9}" text-anchor="middle" class="axis-label">Code review</text>')

    chart_svg.append(f'<text x="{cx}" y="{cy + axis_r + 18}" text-anchor="middle" class="axis-label">Pull requests</text>')
    if pct["pull_requests"] > 0:
        chart_svg.append(f'<text x="{cx}" y="{cy + axis_r + 32}" text-anchor="middle" class="axis-pct">{pct["pull_requests"]}%</text>')

    if pct["commits"] > 0:
        chart_svg.append(f'<text x="{cx - axis_r - 12}" y="{cy - 3}" text-anchor="end" class="axis-pct">{pct["commits"]}%</text>')
        chart_svg.append(f'<text x="{cx - axis_r - 12}" y="{cy + 12}" text-anchor="end" class="axis-label">Commits</text>')
    else:
        chart_svg.append(f'<text x="{cx - axis_r - 12}" y="{cy + 4}" text-anchor="end" class="axis-label">Commits</text>')

    if pct["issues"] > 0:
        chart_svg.append(f'<text x="{cx + axis_r + 12}" y="{cy - 3}" text-anchor="start" class="axis-pct">{pct["issues"]}%</text>')
        chart_svg.append(f'<text x="{cx + axis_r + 12}" y="{cy + 12}" text-anchor="start" class="axis-label">Issues</text>')
    else:
        chart_svg.append(f'<text x="{cx + axis_r + 12}" y="{cy + 4}" text-anchor="start" class="axis-label">Issues</text>')

    total_str = f'{data["total_contributions"]:,}'
    noun = "contribution" if data["total_contributions"] == 1 else "contributions"
    header_left = f"{total_str} {noun} in the last year"
    header_right = f'{data["active_days"]} active days · Updated {data["updated_at"]}'
    bottom_left_note = f'@{data["username"]} · {data["public_repos"]} public repositories'

    repo_icon = (
        f'<g transform="translate({left_x}, {split_y + 39}) scale(0.95)">'
        f'<path fill="{t["fg_muted"]}" fill-rule="evenodd" '
        f'd="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8ZM5 12.25a.25.25 0 0 1 .25-.25h3.5a.25.25 0 0 1 .25.25v3.25a.25.25 0 0 1-.4.2l-1.45-1.087a.249.249 0 0 0-.3 0L5.4 15.7a.25.25 0 0 1-.4-.2Z"/>'
        f'</g>'
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(header_left)}">
  <title>{html.escape(header_left)} - {html.escape(data["username"])}</title>
  <style>
    text {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif;
    }}
    .header-title {{ font-size: 16px; font-weight: 500; fill: {t["fg_default"]}; }}
    .header-meta {{ font-size: 12px; font-weight: 400; fill: {t["fg_muted"]}; }}
    .section-title {{ font-size: 14px; font-weight: 600; fill: {t["fg_default"]}; }}
    .section-sub {{ font-size: 12px; font-weight: 600; fill: {t["fg_muted"]}; }}
    .label-muted {{ font-size: 11px; fill: {t["fg_muted"]}; }}
    .label-subtle {{ font-size: 11px; fill: {t["fg_subtle"]}; }}
    .body-muted {{ font-size: 12.5px; fill: {t["fg_muted"]}; }}
    .link-text {{ fill: {t["link"]}; font-weight: 500; }}
    .commit-row {{ font-size: 12px; fill: {t["fg_default"]}; }}
    .commit-msg {{ fill: {t["fg_default"]}; }}
    .axis-label {{ font-size: 12px; fill: {t["fg_muted"]}; }}
    .axis-pct {{ font-size: 12px; font-weight: 600; fill: {t["fg_default"]}; }}
  </style>

  <!-- Outer header matching GitHub profile -->
  <text x="2" y="20" class="header-title">{html.escape(header_left)}</text>
  <text x="{width - 2}" y="20" text-anchor="end" class="header-meta">{html.escape(header_right)}</text>

  <!-- Main GitHub Primer card -->
  <rect x="{box_x}" y="{box_y}" width="{box_w}" height="{box_h}" rx="6" ry="6" fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1"/>

  <!-- Contribution heatmap -->
  {"".join(month_svg)}
  {"".join(day_labels_svg)}
  {"".join(cells_svg)}

  <!-- Heatmap footer -->
  <text x="{grid_x}" y="{legend_y + 9}" class="label-subtle">{html.escape(bottom_left_note)}</text>
  {"".join(legend_svg)}

  <!-- Horizontal divider -->
  <line x1="{box_x}" y1="{split_y}" x2="{box_x + box_w}" y2="{split_y}" stroke="{t["divider"]}" stroke-width="1"/>

  <!-- Left column: Activity overview & recent commit history -->
  <text x="{left_x}" y="{split_y + 26}" class="section-title">Activity overview</text>
  {repo_icon}
  {"".join(contrib_lines_svg)}
  {"".join(timeline_svg)}

  <!-- Vertical divider -->
  <line x1="{div_x}" y1="{split_y + 18}" x2="{div_x}" y2="{height - 20}" stroke="{t["divider"]}" stroke-width="1"/>

  <!-- Right column: 4-axis green activity chart -->
  {"".join(chart_svg)}
</svg>
'''


def render_mobile_svg(data: dict[str, Any]) -> str:
    """Render a compact 420px-wide vertical GitHub Primer card with built-in light/dark CSS media query."""
    light = THEMES["light"]
    dark = THEMES["dark"]
    width = 420
    weeks = data["weeks"][-25:]

    box_x = 1
    box_y = 48
    box_w = width - 2

    grid_x = 52
    grid_y = 82
    cell = 11
    gap = 3
    step = cell + gap

    # Month labels
    month_svg: list[str] = []
    last_month = None
    last_label_x = -100
    for wi, week in enumerate(weeks):
        if not week:
            continue
        first_date = dt.date.fromisoformat(week[0]["date"])
        month_to_label = None
        for d in week:
            dd = dt.date.fromisoformat(d["date"])
            if dd.day == 1:
                month_to_label = dd.month
                break
        if wi == 0 and month_to_label is None:
            month_to_label = first_date.month
        if month_to_label is not None and month_to_label != last_month:
            lx = grid_x + wi * step
            if lx - last_label_x >= 32:
                month_svg.append(
                    f'<text x="{lx}" y="{grid_y - 8}" class="label-muted">{MONTH_NAMES[month_to_label - 1]}</text>'
                )
                last_label_x = lx
                last_month = month_to_label

    # Day labels
    day_labels_svg: list[str] = []
    for row_idx, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ly = grid_y + row_idx * step + 9
        day_labels_svg.append(
            f'<text x="{grid_x - 8}" y="{ly}" text-anchor="end" class="label-muted">{label}</text>'
        )

    # Heatmap cells (recent ~6 months)
    cells_svg: list[str] = []
    for wi, week in enumerate(weeks):
        cx_cell = grid_x + wi * step
        for di, day in enumerate(week):
            cy_cell = grid_y + di * step
            lvl = max(0, min(4, int(day.get("level", 0))))
            cells_svg.append(
                f'<rect x="{cx_cell}" y="{cy_cell}" width="{cell}" height="{cell}" rx="2" ry="2" '
                f'class="cell lvl-{lvl}">'
                f'<title>{html.escape(day["date"])}: level {lvl}</title></rect>'
            )

    # Heatmap footer & right-aligned legend
    legend_y = grid_y + 7 * step + 10
    grid_right_x = grid_x + max(0, len(weeks) - 1) * step + cell
    legend_box_start = grid_right_x - 32 - 5 * 14 + 4
    legend_svg = [
        f'<text x="{legend_box_start - 6}" y="{legend_y + 9}" text-anchor="end" class="label-subtle">Less</text>'
    ]
    for i in range(5):
        lx = legend_box_start + i * 14
        legend_svg.append(
            f'<rect x="{lx}" y="{legend_y}" width="10" height="10" rx="2" ry="2" class="cell lvl-{i}"/>'
        )
    legend_svg.append(
        f'<text x="{grid_right_x}" y="{legend_y + 9}" text-anchor="end" class="label-subtle">More</text>'
    )

    split1_y = legend_y + 24
    left_x = 20
    right_x = width - 20

    contributed = data.get("contributed_repos", [])
    top_repos = contributed[:3]
    extra_count = max(0, len(contributed) - len(top_repos))

    contrib_lines_svg: list[str] = []
    if top_repos:
        tokens: list[tuple[str, bool]] = [("Contributed to ", False)]
        for i, repo_nwo in enumerate(top_repos):
            tokens.append((repo_nwo, True))
            if i < len(top_repos) - 1:
                tokens.append((", ", False))
        if extra_count > 0:
            noun_repo = "repository" if extra_count == 1 else "repositories"
            tokens.append((f" and {extra_count} other {noun_repo}", False))

        wrapped_lines: list[list[tuple[str, bool]]] = []
        cur_line: list[tuple[str, bool]] = []
        cur_w = 0
        max_line_w = 48
        for text_seg, is_link in tokens:
            seg_w = display_width(text_seg)
            if cur_line and cur_w + seg_w > max_line_w and text_seg.strip() != ",":
                wrapped_lines.append(cur_line)
                cleaned = text_seg.lstrip()
                cur_line = [(cleaned, is_link)]
                cur_w = display_width(cleaned)
            else:
                cur_line.append((text_seg, is_link))
                cur_w += seg_w
        if cur_line:
            wrapped_lines.append(cur_line)

        shown_lines = wrapped_lines[:4]
        for li, line_segs in enumerate(shown_lines):
            tspans = []
            for seg_text, is_link in line_segs:
                escaped = html.escape(seg_text)
                if is_link:
                    tspans.append(f'<tspan class="link-text">{escaped}</tspan>')
                else:
                    tspans.append(escaped)
            contrib_lines_svg.append(
                f'<text x="{left_x + 22}" y="{split1_y + 51 + li * 18}" class="body-muted">{"".join(tspans)}</text>'
            )
        last_contrib_y = split1_y + 51 + (len(shown_lines) - 1) * 18
    else:
        contrib_lines_svg.append(
            f'<text x="{left_x + 22}" y="{split1_y + 51}" class="body-muted">No recent public repository contributions</text>'
        )
        last_contrib_y = split1_y + 51

    # Recent commit history timeline
    timeline_top = last_contrib_y + 28
    recent_commits = data.get("recent_commits", [])[:4]
    timeline_svg: list[str] = [
        f'<text x="{left_x}" y="{timeline_top}" class="section-sub">Recent commit history</text>'
    ]
    if recent_commits:
        line_start_y = timeline_top + 22
        row_step = 25
        line_end_y = line_start_y + (len(recent_commits) - 1) * row_step
        if len(recent_commits) > 1:
            timeline_svg.append(
                f'<line x1="{left_x + 5}" y1="{line_start_y}" x2="{left_x + 5}" y2="{line_end_y}" class="timeline-line"/>'
            )
        for idx, c in enumerate(recent_commits):
            ry = line_start_y + idx * row_step
            repo_short = truncate_display(c["repo"], 15)
            msg_budget = max(14, 42 - display_width(repo_short) - 3)
            msg_short = truncate_display(c["message"], msg_budget)
            date_short = c["date"][5:] if len(c["date"]) == 10 else c["date"]
            timeline_svg.append(
                f'<circle cx="{left_x + 5}" cy="{ry - 4}" r="3.5" class="commit-dot"/>'
            )
            timeline_svg.append(
                f'<text x="{left_x + 17}" y="{ry}" class="commit-row">'
                f'<tspan class="link-text">{html.escape(repo_short)}</tspan>'
                f'<tspan class="label-subtle"> · </tspan>'
                f'<tspan class="commit-msg">{html.escape(msg_short)}</tspan>'
                f'</text>'
            )
            timeline_svg.append(
                f'<text x="{right_x}" y="{ry}" text-anchor="end" class="label-subtle">{html.escape(date_short)}</text>'
            )
        split2_y = line_end_y + 20
    else:
        timeline_svg.append(
            f'<text x="{left_x}" y="{timeline_top + 22}" class="body-muted">Push commits to populate recent activity.</text>'
        )
        split2_y = timeline_top + 42

    # Bottom section: 4-axis green Activity Overview chart (centered full width)
    pct = compute_percentages(data["breakdown"])
    cx = width // 2
    cy = split2_y + 98
    axis_r = 56

    def axis_len(p: int) -> float:
        if p <= 0:
            return 0.0
        return 12.0 + (axis_r - 16.0) * (p / 100.0)

    r_top = axis_len(pct["reviews"])
    r_right = axis_len(pct["issues"])
    r_bottom = axis_len(pct["pull_requests"])
    r_left = axis_len(pct["commits"])

    pt_top = (cx, cy - r_top)
    pt_right = (cx + r_right, cy)
    pt_bottom = (cx, cy + r_bottom)
    pt_left = (cx - r_left, cy)

    non_zero_axes = sum(1 for v in pct.values() if v > 0)
    chart_svg: list[str] = [
        f'<line x1="{cx}" y1="{cy - axis_r}" x2="{cx}" y2="{cy + axis_r}" class="axis-line"/>',
        f'<line x1="{cx - axis_r}" y1="{cy}" x2="{cx + axis_r}" y2="{cy}" class="axis-line"/>',
    ]

    if non_zero_axes >= 2:
        pts_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt_top, pt_right, pt_bottom, pt_left))
        chart_svg.append(f'<polygon points="{pts_str}" class="axis-poly"/>')
    elif non_zero_axes == 1:
        active_pt = next(
            pt
            for pt, val in (
                (pt_top, pct["reviews"]),
                (pt_right, pct["issues"]),
                (pt_bottom, pct["pull_requests"]),
                (pt_left, pct["commits"]),
            )
            if val > 0
        )
        chart_svg.append(
            f'<line x1="{cx}" y1="{cy}" x2="{active_pt[0]:.1f}" y2="{active_pt[1]:.1f}" class="axis-bar"/>'
        )

    chart_svg.append(f'<circle cx="{cx}" cy="{cy}" r="3.5" class="axis-center"/>')

    for (px, py), val in (
        (pt_top, pct["reviews"]),
        (pt_right, pct["issues"]),
        (pt_bottom, pct["pull_requests"]),
        (pt_left, pct["commits"]),
    ):
        if val > 0:
            chart_svg.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" class="axis-point"/>')

    if pct["reviews"] > 0:
        chart_svg.append(f'<text x="{cx}" y="{cy - axis_r - 24}" text-anchor="middle" class="axis-pct">{pct["reviews"]}%</text>')
    chart_svg.append(f'<text x="{cx}" y="{cy - axis_r - 10}" text-anchor="middle" class="axis-label">Code review</text>')

    chart_svg.append(f'<text x="{cx}" y="{cy + axis_r + 18}" text-anchor="middle" class="axis-label">Pull requests</text>')
    if pct["pull_requests"] > 0:
        chart_svg.append(f'<text x="{cx}" y="{cy + axis_r + 33}" text-anchor="middle" class="axis-pct">{pct["pull_requests"]}%</text>')

    if pct["commits"] > 0:
        chart_svg.append(f'<text x="{cx - axis_r - 12}" y="{cy - 3}" text-anchor="end" class="axis-pct">{pct["commits"]}%</text>')
        chart_svg.append(f'<text x="{cx - axis_r - 12}" y="{cy + 13}" text-anchor="end" class="axis-label">Commits</text>')
    else:
        chart_svg.append(f'<text x="{cx - axis_r - 12}" y="{cy + 4}" text-anchor="end" class="axis-label">Commits</text>')

    if pct["issues"] > 0:
        chart_svg.append(f'<text x="{cx + axis_r + 12}" y="{cy - 3}" text-anchor="start" class="axis-pct">{pct["issues"]}%</text>')
        chart_svg.append(f'<text x="{cx + axis_r + 12}" y="{cy + 13}" text-anchor="start" class="axis-label">Issues</text>')
    else:
        chart_svg.append(f'<text x="{cx + axis_r + 12}" y="{cy + 4}" text-anchor="start" class="axis-label">Issues</text>')

    box_bottom = split2_y + (206 if pct["pull_requests"] > 0 else 194)
    height = box_bottom + 2
    box_h = box_bottom - box_y

    total_str = f'{data["total_contributions"]:,}'
    noun = "contribution" if data["total_contributions"] == 1 else "contributions"
    header_left = f"{total_str} {noun} in the last year"
    header_right = f'{data["active_days"]} active days · Updated {data["updated_at"]}'
    bottom_left_note = f'Last 6 months · {data["public_repos"]} public repos'

    repo_icon = (
        f'<g transform="translate({left_x}, {split1_y + 39}) scale(0.95)">'
        f'<path class="repo-icon" fill-rule="evenodd" '
        f'd="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8ZM5 12.25a.25.25 0 0 1 .25-.25h3.5a.25.25 0 0 1 .25.25v3.25a.25.25 0 0 1-.4.2l-1.45-1.087a.249.249 0 0 0-.3 0L5.4 15.7a.25.25 0 0 1-.4-.2Z"/>'
        f'</g>'
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(header_left)}">
  <title>{html.escape(header_left)} - {html.escape(data["username"])}</title>
  <style>
    :root {{
      --bg: {light["bg"]};
      --border: {light["border"]};
      --divider: {light["divider"]};
      --fg-default: {light["fg_default"]};
      --fg-muted: {light["fg_muted"]};
      --fg-subtle: {light["fg_subtle"]};
      --link: {light["link"]};
      --accent: {light["accent"]};
      --accent-stroke: {light["accent_stroke"]};
      --accent-fill: {light["accent_fill"]};
      --dot-ring: {light["dot_ring"]};
      --cell-border: {light["cell_border"]};
      --lvl-0: {light["levels"][0]};
      --lvl-1: {light["levels"][1]};
      --lvl-2: {light["levels"][2]};
      --lvl-3: {light["levels"][3]};
      --lvl-4: {light["levels"][4]};
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: {dark["bg"]};
        --border: {dark["border"]};
        --divider: {dark["divider"]};
        --fg-default: {dark["fg_default"]};
        --fg-muted: {dark["fg_muted"]};
        --fg-subtle: {dark["fg_subtle"]};
        --link: {dark["link"]};
        --accent: {dark["accent"]};
        --accent-stroke: {dark["accent_stroke"]};
        --accent-fill: {dark["accent_fill"]};
        --dot-ring: {dark["dot_ring"]};
        --cell-border: {dark["cell_border"]};
        --lvl-0: {dark["levels"][0]};
        --lvl-1: {dark["levels"][1]};
        --lvl-2: {dark["levels"][2]};
        --lvl-3: {dark["levels"][3]};
        --lvl-4: {dark["levels"][4]};
      }}
    }}
    text {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif;
    }}
    .card-bg {{ fill: var(--bg); stroke: var(--border); stroke-width: 1; }}
    .divider {{ stroke: var(--divider); stroke-width: 1; }}
    .timeline-line {{ stroke: var(--divider); stroke-width: 1.5; }}
    .commit-dot {{ fill: var(--accent); stroke: var(--bg); stroke-width: 1.5; }}
    .repo-icon {{ fill: var(--fg-muted); }}
    .cell {{ stroke: var(--cell-border); stroke-width: 1; }}
    .lvl-0 {{ fill: var(--lvl-0); }}
    .lvl-1 {{ fill: var(--lvl-1); }}
    .lvl-2 {{ fill: var(--lvl-2); }}
    .lvl-3 {{ fill: var(--lvl-3); }}
    .lvl-4 {{ fill: var(--lvl-4); }}
    .axis-line {{ stroke: var(--accent-stroke); stroke-width: 2; stroke-linecap: round; }}
    .axis-poly {{ fill: var(--accent-fill); fill-opacity: 0.32; stroke: var(--accent); stroke-width: 1.8; }}
    .axis-bar {{ stroke: var(--accent); stroke-width: 4; stroke-linecap: round; }}
    .axis-center {{ fill: var(--bg); stroke: var(--accent); stroke-width: 2; }}
    .axis-point {{ fill: var(--accent); stroke: var(--dot-ring); stroke-width: 2; }}
    .header-title {{ font-size: 16px; font-weight: 600; fill: var(--fg-default); }}
    .header-meta {{ font-size: 12px; font-weight: 400; fill: var(--fg-muted); }}
    .section-title {{ font-size: 14px; font-weight: 600; fill: var(--fg-default); }}
    .section-sub {{ font-size: 12.5px; font-weight: 600; fill: var(--fg-muted); }}
    .label-muted {{ font-size: 11px; fill: var(--fg-muted); }}
    .label-subtle {{ font-size: 11px; fill: var(--fg-subtle); }}
    .body-muted {{ font-size: 12.5px; fill: var(--fg-muted); }}
    .link-text {{ fill: var(--link); font-weight: 500; }}
    .commit-row {{ font-size: 12px; fill: var(--fg-default); }}
    .commit-msg {{ fill: var(--fg-default); }}
    .axis-label {{ font-size: 12.5px; fill: var(--fg-muted); }}
    .axis-pct {{ font-size: 12.5px; font-weight: 600; fill: var(--fg-default); }}
  </style>

  <!-- Outer header matching GitHub profile (stacked for mobile) -->
  <text x="2" y="20" class="header-title">{html.escape(header_left)}</text>
  <text x="2" y="38" class="header-meta">{html.escape(header_right)}</text>

  <!-- Main GitHub Primer card -->
  <rect x="{box_x}" y="{box_y}" width="{box_w}" height="{box_h}" rx="6" ry="6" class="card-bg"/>

  <!-- Contribution heatmap (last 6 months) -->
  {"".join(month_svg)}
  {"".join(day_labels_svg)}
  {"".join(cells_svg)}

  <!-- Heatmap footer -->
  <text x="{left_x}" y="{legend_y + 9}" class="label-subtle">{html.escape(bottom_left_note)}</text>
  {"".join(legend_svg)}

  <!-- Horizontal divider 1 -->
  <line x1="{box_x}" y1="{split1_y}" x2="{box_x + box_w}" y2="{split1_y}" class="divider"/>

  <!-- Activity overview & recent commit history -->
  <text x="{left_x}" y="{split1_y + 26}" class="section-title">Activity overview</text>
  {repo_icon}
  {"".join(contrib_lines_svg)}
  {"".join(timeline_svg)}

  <!-- Horizontal divider 2 -->
  <line x1="{box_x}" y1="{split2_y}" x2="{box_x + box_w}" y2="{split2_y}" class="divider"/>

  <!-- 4-axis green activity chart -->
  {"".join(chart_svg)}
</svg>
'''


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if TOKEN:
        try:
            data = fetch_data_graphql(USERNAME)
            mode = "graphql"
        except Exception as exc:
            print(f"[warn] GraphQL fetch failed ({exc}), falling back to public endpoint.", file=sys.stderr)
            data = fetch_data_public(USERNAME)
            mode = "public-fallback"
    else:
        data = fetch_data_public(USERNAME)
        mode = "public"

    for theme_name in ("dark", "light"):
        svg = render_svg(data, theme_name)
        out_path = OUT_DIR / f"activity-overview-{theme_name}.svg"
        out_path.write_text(svg, encoding="utf-8")
        print(f"[ok] wrote {out_path} ({len(svg)} bytes, mode={mode})")

    mobile_svg = render_mobile_svg(data)
    mobile_path = OUT_DIR / "activity-overview-mobile.svg"
    mobile_path.write_text(mobile_svg, encoding="utf-8")
    print(f"[ok] wrote {mobile_path} ({len(mobile_svg)} bytes, mode={mode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
