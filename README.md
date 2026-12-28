# Weekly Report Automation

A lightweight, zero-dependency automation that generates a fresh Markdown weekly report every Monday morning using **Python** and **GitHub Actions**.

## How It Works

1. **Schedule:** Every Monday at `00:00 UTC` (or manually via `workflow_dispatch`), a GitHub Action triggers the workflow.
2. **Generation:** A standalone Python script reads `templates/week-report-tmpl.md`, calculates the current ISO week number and exact dates (Monday to Sunday), and populates the placeholders.
3. **Commit:** The generated file is saved under `reports/week_XX_YYYY-MM-DD_DD.md` and automatically committed to the repository. Existing files are never overwritten.

## Project Structure

```text
├── .github/
│   ├── scripts/
│   │   └── create_weekly_report.py   # Date calculation & file generation logic
│   └── workflows/
│       └── create-weekly-report.yml  # Scheduled GitHub Action
├── reports/                          # Generated weekly reports live here
└── templates/
    └── week-report-tmpl.md           # Customizable Markdown template
```

## Quick Start

1. **Fork or Clone** this repository (or click **Use this template** if enabled).
2. **Customize the template:** Edit `templates/week-report-tmpl.md` to match your personal workflow. Available placeholders:
   - `{{w}}` — ISO week number
   - `{{d0}}` to `{{d6}}` — Day of the month from Monday (`{{d0}}`) to Sunday (`{{d6}}`)
3. **Verify Workflow Permissions:** Go to **Settings → Actions → General → Workflow permissions** and make sure **Read and write permissions** is selected so the bot can commit the new report.
4. **Test it manually:** Go to the **Actions** tab, select **Create weekly report**, and click **Run workflow**.

## License

MIT — Feel free to fork, modify, and use it however you like!

