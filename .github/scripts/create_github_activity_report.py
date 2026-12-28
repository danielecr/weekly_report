import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[2]
API = "https://api.github.com"
COMMIT_PATTERN = re.compile(r"^(?P<type>[a-zA-Z]+)(?:\([^)]+\))?!?:\s*(?P<desc>.+)$")
COMMIT_CATEGORIES = {
    "feat": "Features",
    "fix": "Bug Fixes",
    "ci": "CI/CD",
    "docs": "Documentation",
    "refactor": "Refactoring",
    "test": "Tests",
    "chore": "Chores",
    "perf": "Performance",
    "build": "Build",
    "style": "Styling",
    "revert": "Reverts",
}


def categorize_commit(message):
    match = COMMIT_PATTERN.fullmatch(message)
    if not match:
        return "other", "Other"
    commit_type = match.group("type").lower()
    return commit_type, COMMIT_CATEGORIES.get(commit_type, "Other")


def render_bar_chart(values, show_percent=False):
    if not values or not any(values.values()):
        return "```text\nNo activity to chart.\n```"
    label_width = max(len(label) for label in values)
    maximum = max(values.values())
    total = sum(values.values())
    lines = []
    for label, count in sorted(values.items(), key=lambda item: (-item[1], item[0].lower())):
        bar = "█" * max(1, round(count / maximum * 24)) if count else ""
        suffix = f"  {count}"
        if show_percent:
            suffix += f" ({count / total * 100:.1f}%)"
        lines.append(f"{label.ljust(label_width)} | {bar}{suffix}")
    return "```text\n" + "\n".join(lines) + "\n```"


def weekly_summary(commits, releases, opened, closed, repositories, category_counts, repository_commit_counts):
    activity_chart = render_bar_chart({
        "Commits": commits,
        "Releases": releases,
        "Opened Issues": opened,
        "Closed Issues": closed,
        "New Repos": len(repositories),
    })
    repo_links = ", ".join(
        f"[{repo}]({url})" for repo, url in sorted(repositories.items(), key=lambda item: item[0].lower())
    )
    repository_summary = f"- New repositories created: {len(repositories)}"
    if repo_links:
        repository_summary += f" ({repo_links})"
    return "\n".join([
        repository_summary,
        f"- Total opened issues: {opened}",
        f"- Total closed issues: {closed}",
        f"- Total commits: {commits}",
        f"- Total releases: {releases}",
        "",
        "### Activity Overview",
        "",
        activity_chart,
        "",
        "### Commits by Category",
        "",
        render_bar_chart(category_counts, show_percent=True),
        "",
        "### Commits by Repository",
        "",
        render_bar_chart(repository_commit_counts),
    ])


def request_json(url, token, payload=None):
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token,
        "User-Agent": "weekly-github-activity-report",
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, headers=headers, data=json.dumps(payload).encode() if payload is not None else None)
    for attempt in range(3):
        try:
            with urlopen(request, timeout=60) as response:
                return json.load(response)
        except HTTPError as error:
            if payload is not None or attempt == 2:
                raise
            retry_after = error.headers.get("Retry-After")
            reset = error.headers.get("X-RateLimit-Reset")
            body_limited = error.code in (403, 429) and b"rate limit" in error.read().lower()
            limited = error.code == 429 or (error.code == 403 and (
                retry_after or error.headers.get("X-RateLimit-Remaining") == "0" or body_limited
            ))
            if not limited:
                raise
            delay = (int(retry_after) if retry_after else
                     15 * 2 ** attempt if body_limited else
                     max(1, int(reset) - int(time.time()) + 1) if reset else 60)
            if delay > 300:
                raise
            print(f"GitHub API rate limit reached; retrying in {delay} seconds.", file=sys.stderr)
            time.sleep(delay)


def pages(path, token, params=None):
    page = 1
    while True:
        query = urlencode({**(params or {}), "per_page": 100, "page": page})
        items = request_json(f"{API}{path}?{query}", token)
        yield from items
        if len(items) < 100:
            break
        page += 1


def search_issues(query, start, end, token, date_field="closed"):
    dates = f"{start:%Y-%m-%dT%H:%M:%SZ}..{end:%Y-%m-%dT%H:%M:%SZ}"
    params = {"q": f"{query} {date_field}:{dates}", "per_page": 100}
    page = 1
    while True:
        params["page"] = page
        result = request_json(f"{API}/search/issues?{urlencode(params)}", token)
        if result["incomplete_results"]:
            raise RuntimeError("GitHub returned incomplete issues search results; retry later")
        if result["total_count"] > 1000:
            if start == end:
                raise RuntimeError("Too many issues search results in one second")
            middle = start + timedelta(seconds=int((end - start).total_seconds()) // 2)
            yield from search_issues(query, start, middle, token, date_field)
            yield from search_issues(query, middle + timedelta(seconds=1), end, token, date_field)
            return
        yield from result["items"]
        if len(result["items"]) < 100 or page * 100 >= result["total_count"]:
            break
        page += 1


def target_mondays(weeks, year, today):
    if not weeks:
        return [today - timedelta(days=today.weekday() + 7)]
    if not re.fullmatch(r"\d{1,2}(?:-\d{1,2})?", weeks):
        raise ValueError("TARGET_WEEKS must be a week number or an inclusive range, such as 44-52")
    if year and not re.fullmatch(r"\d{4}", year):
        raise ValueError("TARGET_YEAR must be a four-digit ISO year")
    iso_year = int(year) if year else today.isocalendar().year
    bounds = [int(value) for value in weeks.split("-")]
    first, last = bounds[0], bounds[-1]
    if first > last:
        raise ValueError("TARGET_WEEKS range must be ascending within one ISO year")
    return [date.fromisocalendar(iso_year, week, 1) for week in range(first, last + 1)]


def utc_date(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).date()


def collect_activity(monday, login, token):
    start = datetime.combine(monday, datetime_time.min, tzinfo=timezone.utc)
    end = start + timedelta(days=7, seconds=-1)
    activity = defaultdict(lambda: defaultdict(list))
    commits = set()
    issues = set()
    opened_issues = set()
    new_repositories = {}
    releases = set()
    category_counts = defaultdict(int)
    repository_commit_counts = defaultdict(int)
    orgs = [org["login"] for org in pages("/user/orgs", token)]
    org_names = {org.lower() for org in orgs}

    repo_params = {
        "affiliation": "owner,collaborator,organization_member",
        "sort": "pushed",
        "direction": "desc",
    }
    for repository in pages("/user/repos", token, repo_params):
        repo = repository["full_name"]
        owner = repository.get("owner", {})
        created_at = repository.get("created_at")
        if created_at and (owner.get("login", "").lower() == login.lower() or
                           (owner.get("type") == "Organization" and owner.get("login", "").lower() in org_names)):
            created = datetime.fromisoformat(created_at.replace("Z", "+00:00")).astimezone(timezone.utc)
            if start <= created <= end:
                new_repositories[repo] = repository["html_url"]
                activity[created.date()][repo].append(f"- Created repository [{repo}]({repository['html_url']})")
        pushed_at = repository.get("pushed_at")
        is_active = bool(
            (pushed_at and datetime.fromisoformat(pushed_at.replace("Z", "+00:00")).astimezone(timezone.utc) >= start)
            or (created_at and datetime.fromisoformat(created_at.replace("Z", "+00:00")).astimezone(timezone.utc) >= start)
        )
        if is_active:
            for item in pages(f"/repos/{quote(repo, safe='/')}/releases", token):
                if item.get("draft"):
                    continue
                published = item.get("published_at") or item.get("created_at")
                if not published:
                    continue
                published_at = datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(timezone.utc)
                if not start <= published_at <= end:
                    continue
                release_key = item.get("id", (repo.lower(), item.get("tag_name"), published))
                if release_key in releases:
                    continue
                releases.add(release_key)
                tag = item.get("tag_name") or ""
                name = item.get("name") or tag
                activity[published_at.date()][repo].append(
                    f"- Release [`{tag}`]({item['html_url']}): {name}"
                )
        if not pushed_at or datetime.fromisoformat(pushed_at.replace("Z", "+00:00")).astimezone(timezone.utc) < start:
            continue
        commit_params = {
            "author": login,
            "since": start.isoformat().replace("+00:00", "Z"),
            "until": end.isoformat().replace("+00:00", "Z"),
        }
        try:
            for item in pages(f"/repos/{quote(repo, safe='/')}/commits", token, commit_params):
                key = item["sha"]
                day = utc_date(item["commit"]["committer"]["date"])
                if monday <= day <= monday + timedelta(days=6) and key not in commits:
                    commits.add(key)
                    message = item["commit"]["message"].splitlines()[0]
                    commit_type, category = categorize_commit(message)
                    category_counts[category] += 1
                    repository_commit_counts[repo] += 1
                    activity[day][repo].append(
                        f"- [{commit_type}] Commit [`{key[:7]}`]({item['html_url']}): {message}"
                    )
        except HTTPError as error:
            if error.code != 409:
                raise

    issue_query = f"is:issue is:closed involves:{login}"
    for org in [None, *orgs]:
        query = f"{issue_query} org:{org}" if org else issue_query
        for item in search_issues(query, start, end, token):
            repo = item["repository_url"].removeprefix(f"{API}/repos/")
            key = (repo.lower(), item["number"])
            day = utc_date(item["closed_at"])
            if key in issues or not monday <= day <= monday + timedelta(days=6):
                continue
            issues.add(key)
            title = " ".join(item["title"].splitlines())
            activity[day][repo].append(f"- Closed issue [#{item['number']}]({item['html_url']}): {title}")
    for item in search_issues(f"is:issue author:{login}", start, end, token, "created"):
        repo = item["repository_url"].removeprefix(f"{API}/repos/")
        key = (repo.lower(), item["number"])
        day = utc_date(item["created_at"])
        if key in opened_issues or not monday <= day <= monday + timedelta(days=6):
            continue
        opened_issues.add(key)
        title = " ".join(item["title"].splitlines())
        activity[day][repo].append(f"- Opened issue [#{item['number']}]({item['html_url']}): {title}")
    return (activity, len(commits), len(issues), len(opened_issues), new_repositories,
            len(releases), dict(category_counts), dict(repository_commit_counts))


def daily_breakdown(monday, activity):
    priorities = ("- Created repository ", "- Release ", "- Opened issue ", "- Closed issue ", "- [")

    def entry_key(entry):
        return next((index for index, prefix in enumerate(priorities) if entry.startswith(prefix)), len(priorities)), entry

    lines = []
    for offset in range(7):
        day = monday + timedelta(days=offset)
        lines.extend([f"### {day:%A, %Y-%m-%d}", ""])
        if not activity.get(day):
            lines.extend(["No activity.", ""])
        for repo, entries in sorted(activity.get(day, {}).items(), key=lambda item: item[0].lower()):
            lines.extend([f"#### {repo}", "", *sorted(entries, key=entry_key), ""])
    return "\n".join(lines).rstrip()


def main():
    weeks = os.environ.get("TARGET_WEEKS", "").strip()
    year = os.environ.get("TARGET_YEAR", "").strip()
    mondays = target_mondays(weeks, year, datetime.now(timezone.utc).date())
    pending = []
    for monday in mondays:
        sunday = monday + timedelta(days=6)
        report = ROOT / "reports" / f"github_week_{monday.isocalendar().week}_{monday:%Y-%m-%d}_{sunday:%d}.md"
        if report.exists():
            print(f"Report already exists: {report}")
        else:
            pending.append((monday, sunday, report))
    if not pending:
        return
    token = os.environ.get("GH_ACTIVITY_PAT", "").strip()
    if not token:
        raise ValueError("GH_ACTIVITY_PAT is required")
    login = request_json(f"{API}/user", token)["login"]
    template = (ROOT / "templates" / "github-activity-tmpl.md").read_text(encoding="utf-8")
    created = 0
    failures = 0
    for index, (monday, sunday, report) in enumerate(pending):
        if index:
            time.sleep(6)
        try:
            (activity, commits, issues, opened, repositories, releases,
             category_counts, repository_commit_counts) = collect_activity(monday, login, token)
            breakdown = daily_breakdown(monday, activity)
            replacements = {
                "{{w}}": str(monday.isocalendar().week),
                "{{start_date}}": monday.isoformat(),
                "{{end_date}}": sunday.isoformat(),
                "{{summary}}": weekly_summary(
                    commits, releases, opened, issues, repositories, category_counts, repository_commit_counts
                ),
                "{{daily_breakdown}}": breakdown,
            }
            content = template
            for placeholder, value in replacements.items():
                content = content.replace(placeholder, value)
            try:
                with report.open("x", encoding="utf-8") as file:
                    file.write(content)
            except FileExistsError:
                print(f"Report already exists: {report}")
            else:
                created += 1
                print(f"Created report: {report}")
        except Exception as error:
            failures += 1
            week = monday.isocalendar().week
            print(f"Error processing week {week}: {error}", file=sys.stderr)
    if failures and not created:
        raise RuntimeError("No reports were created")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, HTTPError, URLError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
