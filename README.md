# Weekly Report Automation

A lightweight, zero-dependency automation that generates Markdown weekly reports using **Python** and **GitHub Actions**.

Scheduled triggers are commented out by default in this template repository; both workflows can still be run manually. After creating a repository from the template, enable either schedule by removing the `#` from its `schedule:` and `- cron:` lines in `.github/workflows/create-weekly-report.yml` or `.github/workflows/create-github-activity-report.yml`, then commit the change to the default branch.

## How It Works

1. **Trigger:** Run the workflow manually via `workflow_dispatch`, or enable its schedule to run every Monday at `00:00 UTC`.
2. **Generation:** A standalone Python script reads `templates/week-report-tmpl.md`, calculates the current ISO week number and exact dates (Monday to Sunday), and populates the placeholders.
3. **Commit:** The generated file is saved under `reports/week_XX_YYYY-MM-DD_DD.md` and automatically committed to the repository. Existing files are never overwritten.

## Project Structure

```text
├── .github/
│   ├── scripts/
│   │   ├── create_weekly_report.py   # Planning report
│   │   └── create_github_activity_report.py # Retrospective report
│   └── workflows/
│       ├── create-weekly-report.yml  # Planning workflow
│       └── create-github-activity-report.yml # Activity workflow
├── reports/                          # Generated weekly reports live here
└── templates/
    ├── week-report-tmpl.md           # Planning template
    └── github-activity-tmpl.md       # Activity template
```

## Quick Start

1. **Fork or Clone** this repository (or click **Use this template** if enabled).
2. **Customize the template:** Edit `templates/week-report-tmpl.md` to match your personal workflow. Available placeholders:
   - `{{w}}` — ISO week number
   - `{{d0}}` to `{{d6}}` — Day of the month from Monday (`{{d0}}`) to Sunday (`{{d6}}`)
3. **Verify Workflow Permissions:** Go to **Settings → Actions → General → Workflow permissions** and make sure **Read and write permissions** is selected so the bot can commit the new report.
4. **Test it manually:** Go to the **Actions** tab, select **Create weekly report**, and click **Run workflow**.

## GitHub Activity Report

The **Create GitHub activity report** workflow can be run manually or, if its schedule is enabled, Mondays at 01:00 UTC. By default it reports the previous completed ISO week (Monday through Sunday, UTC). It groups authored commits and issues closed by or currently assigned to the authenticated user by day and repository, with totals and an optional AI summary. Reports are saved as `reports/github_week_<week>_<Monday YYYY-MM-DD>_<Sunday DD>.md`; existing files are never overwritten.

1. Create a personal access token for the account whose activity you want to report. Grant read access to repository contents and issues across the relevant public and private repositories (for a classic token, `repo` covers private repositories; authorize it for organizations using SSO where required).
2. Add it under **Settings → Secrets and variables → Actions → New repository secret** as `GH_ACTIVITY_PAT`. The workflow also needs Actions write permissions as described above. GitHub Models uses the workflow's `GITHUB_TOKEN` with `models: read`; if unavailable, the report still includes the totals and breakdown.
3. To backfill, open **Actions → Create GitHub activity report → Run workflow**. Enter `48` for one ISO week or `44-52` for an inclusive range. Optionally enter the ISO year (for example `2026`); otherwise the current ISO year is used. Leave weeks blank for the previous completed week, including across year boundaries. Ranges must be within one ISO year; invalid weeks fail rather than producing a report.

The report is committed to this repository, so private repository names, commit messages and issue titles become visible to its readers. The optional GitHub Models request also sends that activity text to GitHub Models. Use a private report repository and a suitably scoped token, or omit `GITHUB_TOKEN` when running the script locally to disable the summary.

GitHub search indexes commits on default branches and can omit unindexed activity; issues are searched in repositories accessible through the token plus repositories discovered in commit or assigned-issue searches. Assignees reflect the current issue state, not historical assignment. Search and API access are subject to GitHub's limits and token permissions; incomplete or oversized searches fail instead of silently writing a truncated report.

## License

MIT — Feel free to fork, modify, and use it however you like!

