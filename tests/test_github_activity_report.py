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
            if parsed.path.endswith("/commits"):
                repo = parsed.path.removeprefix("/repos/").removesuffix("/commits")
                return [commits[repos.index(repo)]]
            if parsed.path == "/search/issues":
                return {"total_count": len(issues), "incomplete_results": False, "items": issues}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            activity, commit_count, issue_count = report.collect_activity(date(2026, 1, 5), "me", "token")
        self.assertEqual((commit_count, issue_count), (3, 3))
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
        ])
        breakdown = report.daily_breakdown(date(2026, 1, 5), activity)
        tuesday = breakdown.split("### Tuesday, 2026-01-06\n\n")[1].split("### Wednesday")[0]
        wednesday = breakdown.split("### Wednesday, 2026-01-07\n\n")[1].split("### Thursday")[0]
        for number, repo in enumerate(repos, 1):
            self.assertIn(f"#### {repo}\n\n- Commit [`{number}234567`](https://github.com/{repo}/commit/{number}23456789): Commit {number}", tuesday)
            self.assertIn(f"#### {repo}\n\n- Closed issue [#2](https://github.com/{repo}/issues/2): Issue {number}", wednesday)
        self.assertEqual(breakdown.count("- Commit "), 3)
        self.assertEqual(breakdown.count("- Closed issue "), 3)
        self.assertEqual(breakdown.count("### Sunday"), 1)

    def test_active_repository_pagination_stops_at_stale_push(self):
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
                return repositories if params["page"] == ["1"] else self.fail("Requested a later repository page")
            if parsed.path == "/user/orgs":
                return []
            if parsed.path == "/repos/me/active/commits":
                return []
            if parsed.path == "/search/issues":
                return {"total_count": 0, "incomplete_results": False, "items": []}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            activity, commit_count, issue_count = report.collect_activity(date(2026, 1, 5), "me", "token")
        self.assertEqual((activity, commit_count, issue_count), ({}, 0, 0))
        self.assertEqual([path for path, _ in calls if path == "/user/repos"], ["/user/repos"])
        self.assertEqual([path for path, _ in calls if path.endswith("/commits")], ["/repos/me/active/commits"])

    def test_empty_repository_is_skipped(self):
        def fake_request(url, token):
            path = urlparse(url).path
            if path == "/user/repos":
                return [{"full_name": "me/empty", "pushed_at": "2026-01-05T00:00:00Z"}]
            if path == "/user/orgs":
                return []
            if path == "/repos/me/empty/commits":
                raise HTTPError(url, 409, "Git Repository is empty", {}, None)
            if path == "/search/issues":
                return {"total_count": 0, "incomplete_results": False, "items": []}
            self.fail(f"Unexpected request: {url}")

        with patch.object(report, "request_json", side_effect=fake_request):
            self.assertEqual(report.collect_activity(date(2026, 1, 5), "me", "token"), ({}, 0, 0))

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
                 patch.object(report, "collect_activity", return_value=({}, 0, 0)) as collect:
                report.main()
            self.assertEqual(existing.read_text(encoding="utf-8"), "unchanged")
            self.assertEqual(collect.call_count, 1)
            content = (root / "reports" / "github_week_2_2026-01-05_11.md").read_text(encoding="utf-8")
            self.assertIn("# GitHub Activity - Week 2 (2026-01-05 to 2026-01-11)", content)
            self.assertIn("- Total commits: 0\n- Total closed issues: 0", content)
            self.assertIn("### Sunday, 2026-01-11", content)

    def test_main_continues_after_failure_and_fails_if_nothing_created(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "templates").mkdir()
            (root / "reports").mkdir()
            (root / "templates" / "github-activity-tmpl.md").write_text("{{w}}", encoding="utf-8")
            env = {"TARGET_WEEKS": "1-3", "TARGET_YEAR": "2026", "GH_ACTIVITY_PAT": "token"}
            with patch.object(report, "ROOT", root), patch.dict(report.os.environ, env, clear=True), \
                 patch.object(report, "request_json", return_value={"login": "me"}), \
                 patch.object(report, "collect_activity", side_effect=[({}, 0, 0), RuntimeError("limited"), ({}, 0, 0)]) as collect, \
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
