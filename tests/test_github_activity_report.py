import importlib.util
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "activity_report", ROOT / ".github" / "scripts" / "create_github_activity_report.py"
)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


class ActivityReportTests(unittest.TestCase):
    def test_conventional_commit_categorization(self):
        self.assertEqual(report.categorize_commit("feat(api)!: add endpoint"), ("feat", "Features"))
        self.assertEqual(report.categorize_commit("FIX: resolve crash"), ("fix", "Bug Fixes"))
        self.assertEqual(report.categorize_commit("docs: update guide"), ("docs", "Documentation"))
        self.assertEqual(report.categorize_commit("custom: add behavior"), ("custom", "Other"))
        self.assertEqual(report.categorize_commit("A commit without a type"), ("other", "Other"))

    def test_horizontal_bar_charts_and_zero_activity(self):
        chart = report.render_bar_chart({"Features": 3, "Bug Fixes": 1}, show_percent=True)
        self.assertIn("Features  |", chart)
        self.assertIn("75.0%", chart)
        self.assertIn("25.0%", chart)
        self.assertIn("█", chart)
        self.assertEqual(report.render_bar_chart({}), "```text\nNo activity to chart.\n```")
        self.assertEqual(report.render_bar_chart({"Commits": 0}), "```text\nNo activity to chart.\n```")

    def test_release_collection_filters_week_and_drafts(self):
        repository = {
            "full_name": "me/new",
            "owner": {"login": "me", "type": "User"},
            "created_at": "2026-01-05T00:00:00Z",
            "pushed_at": None,
            "html_url": "https://github.com/me/new",
        }
        releases = [
            {"id": 1, "tag_name": "v1.0", "name": "", "published_at": "2026-01-05T00:00:00Z",
             "html_url": "https://github.com/me/new/releases/tag/v1.0", "draft": False},
            {"id": 2, "tag_name": "v2.0", "name": "Second", "published_at": None,
             "created_at": "2026-01-11T23:59:59Z", "html_url": "https://github.com/me/new/releases/tag/v2.0",
             "draft": False},
            {"id": 3, "tag_name": "draft", "published_at": "2026-01-06T00:00:00Z", "draft": True},
            {"id": 4, "tag_name": "old", "published_at": "2026-01-04T23:59:59Z", "draft": False},
            {"id": 5, "tag_name": "future", "published_at": "2026-01-12T00:00:00Z", "draft": False},
        ]
        release_requests = []

        def fake_request(url, token):
            parsed = urlparse(url)
            if parsed.path == "/user/repos":
                return [repository]
            if parsed.path == "/user/orgs":
                return []
            if parsed.path == "/repos/me/new/releases":
                release_requests.append(parse_qs(parsed.query))
                return releases
            if parsed.path == "/search/issues":
                return {"total_count": 0, "incomplete_results": False, "items": []}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            activity, commits, closed, opened, repositories, release_count, *_ = report.collect_activity(
                date(2026, 1, 5), "me", "token"
            )
        self.assertEqual((commits, closed, opened, release_count), (0, 0, 0, 2))
        self.assertEqual(len(release_requests), 1)
        self.assertEqual(release_requests[0]["per_page"], ["100"])
        self.assertEqual(len(activity[date(2026, 1, 5)]["me/new"]), 2)
        self.assertIn("- Release [`v1.0`](https://github.com/me/new/releases/tag/v1.0): v1.0",
                      activity[date(2026, 1, 5)]["me/new"])
        self.assertIn("- Release [`v2.0`](https://github.com/me/new/releases/tag/v2.0): Second",
                      activity[date(2026, 1, 11)]["me/new"])
        self.assertEqual(repositories, {"me/new": "https://github.com/me/new"})

    def test_iso_weeks_and_invalid_inputs(self):
        today = date(2021, 1, 4)
        self.assertEqual(report.target_mondays("", "", today), [date(2020, 12, 28)])
        self.assertEqual(report.target_mondays("53", "", date(2021, 1, 1)), [date(2020, 12, 28)])
        self.assertEqual(report.target_mondays("52-53", "2020", today), [date(2020, 12, 21), date(2020, 12, 28)])
        for weeks, year in [("53", "2021"), ("52-44", "2020"), ("1-2-3", "2020"), ("1", "abc")]:
            with self.subTest(weeks=weeks, year=year), self.assertRaises(ValueError):
                report.target_mondays(weeks, year, today)

    def test_search_pagination_and_incomplete_results(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        calls = []

        def fake_request(url, token):
            page = int(parse_qs(urlparse(url).query)["page"][0])
            calls.append(page)
            return {"total_count": 101, "incomplete_results": False, "items": list(range(100)) if page == 1 else [100]}

        with patch.object(report, "request_json", side_effect=fake_request):
            self.assertEqual(len(list(report.search_issues("is:issue", start, start, "token"))), 101)
        self.assertEqual(calls, [1, 2])
        with patch.object(report, "request_json", return_value={"total_count": 1, "incomplete_results": True, "items": []}):
            with self.assertRaises(RuntimeError):
                list(report.search_issues("is:issue", start, start, "token"))

    def test_search_splits_oversized_results(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end = datetime(2026, 1, 1, 0, 0, 1, tzinfo=timezone.utc)

        def fake_request(url, token):
            query = parse_qs(urlparse(url).query)["q"][0]
            low, high = query.split("closed:")[1].split("..")
            return {"total_count": 1001 if low != high else 1, "incomplete_results": False, "items": [low]}

        with patch.object(report, "request_json", side_effect=fake_request):
            result = list(report.search_issues("is:issue", start, end, "token"))
        self.assertEqual(result, ["2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z"])

    def test_opened_issue_search_splits_oversized_results(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end = datetime(2026, 1, 1, 0, 0, 1, tzinfo=timezone.utc)

        def fake_request(url, token):
            query = parse_qs(urlparse(url).query)["q"][0]
            low, high = query.split("created:")[1].split("..")
            return {"total_count": 1001 if low != high else 1, "incomplete_results": False, "items": [low]}

        with patch.object(report, "request_json", side_effect=fake_request):
            result = list(report.search_issues("is:issue author:me", start, end, "token", "created"))
        self.assertEqual(result, ["2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z"])

    def test_collection_groups_private_org_commits_and_skips_stale_repositories(self):
        repos = ["me/personal", "my-org/wp-site", "other/collaborator"]
        repositories = [
            {"full_name": "me/personal", "pushed_at": "2026-01-05T10:00:00Z"},
            {"full_name": "my-org/wp-site", "pushed_at": "2026-01-06T10:00:00Z"},
            {"full_name": "other/collaborator", "pushed_at": "2026-01-05T11:00:00Z"},
            {"full_name": "me/old", "pushed_at": "2026-01-04T23:59:59Z"},
        ]
        commits = [
            {"sha": f"{number}23456789",
             "commit": {"committer": {"date": "2026-01-06T01:30:00Z"}, "message": f"Commit {number}\nbody"},
             "html_url": f"https://github.com/{repo}/commit/{number}23456789"}
            for number, repo in enumerate(repos, 1)
        ]
        issues = [
            {"number": 2, "repository_url": f"https://api.github.com/repos/{repo}",
             "closed_at": "2026-01-07T10:00:00Z", "assignees": [],
             "title": f"Issue {number}", "html_url": f"https://github.com/{repo}/issues/2"}
            for number, repo in enumerate(repos, 1)
        ]
        calls = []

        def fake_request(url, token):
            parsed = urlparse(url)
            params = parse_qs(parsed.query)
            calls.append((parsed.path, params))
            if parsed.path == "/user/repos":
                return repositories
            if parsed.path == "/user/orgs":
                return [{"login": "my-org"}]
            if parsed.path.endswith("/releases"):
                return []
            if parsed.path.endswith("/commits"):
                repo = parsed.path.removeprefix("/repos/").removesuffix("/commits")
                return [commits[repos.index(repo)]]
            if parsed.path == "/search/issues":
                if " created:" in params["q"][0]:
                    return {"total_count": 0, "incomplete_results": False, "items": []}
                return {"total_count": len(issues), "incomplete_results": False, "items": issues}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            (activity, commit_count, issue_count, opened_count, new_repos, release_count,
             category_counts, repository_counts) = report.collect_activity(date(2026, 1, 5), "me", "token")
        self.assertEqual((commit_count, issue_count, opened_count, new_repos, release_count), (3, 3, 0, {}, 0))
        self.assertEqual(category_counts, {"Other": 3})
        self.assertEqual(repository_counts, dict.fromkeys(repos, 1))
        repo_request = next(params for path, params in calls if path == "/user/repos")
        self.assertEqual(repo_request["affiliation"], ["owner,collaborator,organization_member"])
        self.assertEqual(repo_request["sort"], ["pushed"])
        self.assertEqual(repo_request["direction"], ["desc"])
        commit_requests = [(path, params) for path, params in calls if path.endswith("/commits")]
        self.assertEqual([path for path, _ in commit_requests], [
            "/repos/me/personal/commits", "/repos/my-org/wp-site/commits",
            "/repos/other/collaborator/commits",
        ])
        for _, params in commit_requests:
            self.assertEqual(params["author"], ["me"])
            self.assertEqual(params["since"], ["2026-01-05T00:00:00Z"])
            self.assertEqual(params["until"], ["2026-01-11T23:59:59Z"])
            self.assertEqual(params["per_page"], ["100"])
        issue_queries = [params["q"][0] for path, params in calls if path == "/search/issues"]
        self.assertEqual(issue_queries, [
            "is:issue is:closed involves:me closed:2026-01-05T00:00:00Z..2026-01-11T23:59:59Z",
            "is:issue is:closed involves:me org:my-org closed:2026-01-05T00:00:00Z..2026-01-11T23:59:59Z",
            "is:issue author:me created:2026-01-05T00:00:00Z..2026-01-11T23:59:59Z",
        ])
        breakdown = report.daily_breakdown(date(2026, 1, 5), activity)
        tuesday = breakdown.split("### Tuesday, 2026-01-06\n\n")[1].split("### Wednesday")[0]
        wednesday = breakdown.split("### Wednesday, 2026-01-07\n\n")[1].split("### Thursday")[0]
        for number, repo in enumerate(repos, 1):
            self.assertIn(f"#### {repo}\n\n- [other] Commit [`{number}234567`](https://github.com/{repo}/commit/{number}23456789): Commit {number}", tuesday)
            self.assertIn(f"#### {repo}\n\n- Closed issue [#2](https://github.com/{repo}/issues/2): Issue {number}", wednesday)
        self.assertEqual(breakdown.count("] Commit "), 3)
        self.assertEqual(breakdown.count("- Closed issue "), 3)
        self.assertEqual(breakdown.count("### Sunday"), 1)

    def test_repository_pagination_continues_after_stale_push(self):
        repositories = [
            {"full_name": "me/active", "pushed_at": "2026-01-05T00:00:00Z"},
            {"full_name": "me/stale", "pushed_at": "2026-01-04T23:59:59Z"},
            *({"full_name": f"me/repo-{index}", "pushed_at": "2026-01-07T00:00:00Z"} for index in range(98)),
        ]
        calls = []

        def fake_request(url, token):
            parsed = urlparse(url)
            params = parse_qs(parsed.query)
            calls.append((parsed.path, params))
            if parsed.path == "/user/repos":
                return repositories if params["page"] == ["1"] else []
            if parsed.path == "/user/orgs":
                return []
            if parsed.path.endswith("/releases"):
                return []
            if parsed.path.endswith("/commits"):
                return []
            if parsed.path == "/search/issues":
                return {"total_count": 0, "incomplete_results": False, "items": []}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            result = report.collect_activity(date(2026, 1, 5), "me", "token")
        self.assertEqual(result, ({}, 0, 0, 0, {}, 0, {}, {}))
        self.assertEqual(len([path for path, _ in calls if path == "/user/repos"]), 2)
        self.assertNotIn("/repos/me/stale/commits", [path for path, _ in calls])

    def test_empty_repository_is_skipped(self):
        def fake_request(url, token):
            path = urlparse(url).path
            if path == "/user/repos":
                return [{"full_name": "me/empty", "pushed_at": "2026-01-05T00:00:00Z"}]
            if path == "/user/orgs":
                return []
            if path.endswith("/releases"):
                return []
            if path == "/repos/me/empty/commits":
                raise HTTPError(url, 409, "Git Repository is empty", {}, None)
            if path == "/search/issues":
                return {"total_count": 0, "incomplete_results": False, "items": []}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            self.assertEqual(report.collect_activity(date(2026, 1, 5), "me", "token"), ({}, 0, 0, 0, {}, 0, {}, {}))

    def test_created_repositories_and_opened_closed_issue(self):
        monday = date(2026, 1, 5)
        repositories = [
            {"full_name": "me/new", "owner": {"login": "ME", "type": "User"},
             "created_at": "2026-01-05T00:00:00Z", "pushed_at": "2026-01-05T01:00:00Z",
             "html_url": "https://github.com/me/new"},
            {"full_name": "org/empty", "owner": {"login": "org", "type": "Organization"},
             "created_at": "2026-01-11T23:59:59Z", "pushed_at": None,
             "html_url": "https://github.com/org/empty"},
            {"full_name": "other/collab", "owner": {"login": "other", "type": "User"},
             "created_at": "2026-01-06T00:00:00Z", "pushed_at": None,
             "html_url": "https://github.com/other/collab"},
            {"full_name": "me/outside", "owner": {"login": "me", "type": "User"},
             "created_at": "2026-01-12T00:00:00Z", "pushed_at": None,
             "html_url": "https://github.com/me/outside"},
        ]
        issue = {"number": 7, "repository_url": "https://api.github.com/repos/me/new",
                 "created_at": "2026-01-05T02:00:00Z", "closed_at": "2026-01-05T03:00:00Z",
                 "title": "Issue\ntitle", "html_url": "https://github.com/me/new/issues/7"}
        commit = {"sha": "123456789", "commit": {"committer": {"date": "2026-01-05T04:00:00Z"},
                  "message": "Commit"}, "html_url": "https://github.com/me/new/commit/123456789"}

        def fake_request(url, token):
            parsed = urlparse(url)
            if parsed.path == "/user/repos":
                return repositories
            if parsed.path == "/user/orgs":
                return [{"login": "org"}]
            if parsed.path.endswith("/releases"):
                return []
            if parsed.path == "/repos/me/new/commits":
                return [commit]
            if parsed.path == "/search/issues":
                return {"total_count": 2, "incomplete_results": False, "items": [issue, issue]}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            (activity, commits, closed, opened, new_repos, releases,
             categories, repositories_by_commit) = report.collect_activity(monday, "me", "token")
        self.assertEqual((commits, closed, opened, releases), (1, 1, 1, 0))
        self.assertEqual(categories, {"Other": 1})
        self.assertEqual(repositories_by_commit, {"me/new": 1})
        self.assertEqual(new_repos, {"me/new": "https://github.com/me/new",
                                     "org/empty": "https://github.com/org/empty"})
        breakdown = report.daily_breakdown(monday, activity)
        self.assertIn(
            "#### me/new\n\n"
            "- Created repository [me/new](https://github.com/me/new)\n"
            "- Opened issue [#7](https://github.com/me/new/issues/7): Issue title\n"
            "- Closed issue [#7](https://github.com/me/new/issues/7): Issue title\n"
            "- [other] Commit [`1234567`](https://github.com/me/new/commit/123456789): Commit",
            breakdown,
        )
        self.assertIn("### Sunday, 2026-01-11\n\n#### org/empty\n\n"
                      "- Created repository [org/empty](https://github.com/org/empty)", breakdown)

    def test_opened_and_closed_issue_on_different_utc_days(self):
        issue = {"number": 7, "repository_url": "https://api.github.com/repos/me/new",
                 "created_at": "2026-01-05T23:30:00-02:00", "closed_at": "2026-01-08T01:00:00Z",
                 "title": "Issue", "html_url": "https://github.com/me/new/issues/7"}

        def fake_request(url, token):
            parsed = urlparse(url)
            if parsed.path in ("/user/repos", "/user/orgs"):
                return []
            if parsed.path.endswith("/releases"):
                return []
            if parsed.path == "/search/issues":
                return {"total_count": 1, "incomplete_results": False, "items": [issue]}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            activity, _, closed, opened, *_ = report.collect_activity(date(2026, 1, 5), "me", "token")
        self.assertEqual((closed, opened), (1, 1))
        self.assertIn("- Opened issue [#7]", activity[date(2026, 1, 6)]["me/new"][0])
        self.assertIn("- Closed issue [#7]", activity[date(2026, 1, 8)]["me/new"][0])

    def test_request_authentication(self):
        response = io.BytesIO(json.dumps({"choices": []}).encode())
        with patch.object(report, "urlopen", return_value=response) as urlopen:
            self.assertEqual(report.request_json(report.API + "/user", "example-token"), {"choices": []})
            self.assertEqual(urlopen.call_args.args[0].get_header("Authorization"), "Bearer " + "example-token")
            self.assertEqual(urlopen.call_args.args[0].get_header("Accept"), "application/vnd.github+json")

    def test_api_rate_limit_retry_and_payload_fail_fast(self):
        limited = HTTPError("url", 429, "rate limit", {"Retry-After": "2"}, None)
        with patch.object(report, "urlopen", side_effect=[limited, io.BytesIO(b"{}")]), \
             patch.object(report.time, "sleep") as sleep:
            self.assertEqual(report.request_json(report.API + "/user", "token"), {})
            sleep.assert_called_once_with(2)
        with patch.object(report, "urlopen", side_effect=limited), patch.object(report.time, "sleep") as sleep:
            with self.assertRaises(HTTPError):
                report.request_json(report.API + "/user", "token", {})
            sleep.assert_not_called()

    def test_secondary_rate_limit_body_retries_and_other_403_fails(self):
        def error(body):
            return HTTPError("url", 403, "Forbidden", {"X-RateLimit-Reset": "9999999999"},
                             io.BytesIO(body))

        with patch.object(report, "urlopen", side_effect=[
            error(b'{"message":"Secondary RATE LIMIT"}'),
            error(b'{"message":"secondary rate limit"}'),
            io.BytesIO(b"{}"),
        ]) as urlopen, patch.object(report.time, "sleep") as sleep:
            self.assertEqual(report.request_json(report.API + "/search/issues", "token"), {})
            self.assertEqual(urlopen.call_count, 3)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [15, 30])
        with patch.object(report, "urlopen", side_effect=error(b'{"message":"Forbidden"}')), \
             patch.object(report.time, "sleep") as sleep:
            with self.assertRaises(HTTPError):
                report.request_json(report.API + "/search/issues", "token")
            sleep.assert_not_called()

    def test_main_backfill_preserves_existing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "templates").mkdir()
            (root / "reports").mkdir()
            (root / "templates" / "github-activity-tmpl.md").write_text(
                (ROOT / "templates" / "github-activity-tmpl.md").read_text(encoding="utf-8"), encoding="utf-8"
            )
            existing = root / "reports" / "github_week_1_2025-12-29_04.md"
            existing.write_text("unchanged", encoding="utf-8")
            env = {"TARGET_WEEKS": "1-2", "TARGET_YEAR": "2026", "GH_ACTIVITY_PAT": "example-token"}
            with patch.object(report, "ROOT", root), patch.dict(report.os.environ, env, clear=True), \
                 patch.object(report, "request_json", return_value={"login": "me"}), \
                 patch.object(report, "collect_activity", return_value=({}, 0, 0, 0, {"me/new": "https://github.com/me/new"}, 0, {}, {})) as collect:
                report.main()
            self.assertEqual(existing.read_text(encoding="utf-8"), "unchanged")
            self.assertEqual(collect.call_count, 1)
            content = (root / "reports" / "github_week_2_2026-01-05_11.md").read_text(encoding="utf-8")
            self.assertIn("# GitHub Activity - Week 2 (2026-01-05 to 2026-01-11)", content)
            self.assertIn("- New repositories created: 1 ([me/new](https://github.com/me/new))\n"
                          "- Total opened issues: 0\n- Total closed issues: 0\n- Total commits: 0\n- Total releases: 0", content)
            self.assertIn("### Sunday, 2026-01-11", content)

    def test_main_writes_collected_milestones(self):
        repository = {"full_name": "me/new", "owner": {"login": "me", "type": "User"},
                      "created_at": "2026-01-05T00:00:00Z", "pushed_at": None,
                      "html_url": "https://github.com/me/new"}
        issue = {"number": 7, "repository_url": "https://api.github.com/repos/me/new",
                 "created_at": "2026-01-06T00:00:00Z", "closed_at": "2026-01-07T00:00:00Z",
                 "title": "Issue", "html_url": "https://github.com/me/new/issues/7"}

        def fake_request(url, token):
            path = urlparse(url).path
            if path == "/user":
                return {"login": "me"}
            if path == "/user/repos":
                return [repository]
            if path == "/user/orgs":
                return []
            if path.endswith("/releases"):
                return []
            if path == "/search/issues":
                return {"total_count": 1, "incomplete_results": False, "items": [issue]}
            self.fail(f"Unexpected request: {url}")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "templates").mkdir()
            (root / "reports").mkdir()
            (root / "templates" / "github-activity-tmpl.md").write_text(
                (ROOT / "templates" / "github-activity-tmpl.md").read_text(encoding="utf-8"), encoding="utf-8"
            )
            env = {"TARGET_WEEKS": "2", "TARGET_YEAR": "2026", "GH_ACTIVITY_PAT": "token"}
            with patch.object(report, "ROOT", root), patch.dict(report.os.environ, env, clear=True), \
                 patch.object(report, "request_json", side_effect=fake_request):
                report.main()
            content = (root / "reports" / "github_week_2_2026-01-05_11.md").read_text(encoding="utf-8")
        self.assertIn("- New repositories created: 1 ([me/new](https://github.com/me/new))\n"
                      "- Total opened issues: 1\n- Total closed issues: 1\n- Total commits: 0\n- Total releases: 0", content)
        self.assertIn("### Activity Overview\n\n```text", content)
        self.assertIn("Commits       |   0", content)
        self.assertIn("### Commits by Category\n\n```text\nNo activity to chart.\n```", content)
        self.assertIn("### Commits by Repository\n\n```text\nNo activity to chart.\n```", content)
        self.assertIn("### Monday, 2026-01-05\n\n#### me/new\n\n"
                      "- Created repository [me/new](https://github.com/me/new)", content)
        self.assertIn("### Tuesday, 2026-01-06\n\n#### me/new\n\n"
                      "- Opened issue [#7](https://github.com/me/new/issues/7): Issue", content)
        self.assertIn("### Wednesday, 2026-01-07\n\n#### me/new\n\n"
                      "- Closed issue [#7](https://github.com/me/new/issues/7): Issue", content)

    def test_main_continues_after_failure_and_fails_if_nothing_created(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "templates").mkdir()
            (root / "reports").mkdir()
            (root / "templates" / "github-activity-tmpl.md").write_text("{{w}}", encoding="utf-8")
            env = {"TARGET_WEEKS": "1-3", "TARGET_YEAR": "2026", "GH_ACTIVITY_PAT": "token"}
            with patch.object(report, "ROOT", root), patch.dict(report.os.environ, env, clear=True), \
                 patch.object(report, "request_json", return_value={"login": "me"}), \
                 patch.object(report, "collect_activity", side_effect=[({}, 0, 0, 0, {}, 0, {}, {}), RuntimeError("limited"), ({}, 0, 0, 0, {}, 0, {}, {})]) as collect, \
                 patch.object(report.time, "sleep") as sleep, patch("sys.stderr", new_callable=io.StringIO) as stderr:
                report.main()
            self.assertEqual(collect.call_count, 3)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [6, 6])
            self.assertIn("Error processing week 2: limited", stderr.getvalue())
            self.assertEqual(sorted(path.read_text(encoding="utf-8") for path in (root / "reports").iterdir()), ["1", "3"])

            env["TARGET_WEEKS"] = "2"
            with patch.object(report, "ROOT", root), patch.dict(report.os.environ, env, clear=True), \
                 patch.object(report, "request_json", return_value={"login": "me"}), \
                 patch.object(report, "collect_activity", side_effect=RuntimeError("limited")), \
                 patch.object(report.time, "sleep") as sleep:
                with self.assertRaisesRegex(RuntimeError, "No reports were created"):
                    report.main()
                sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
