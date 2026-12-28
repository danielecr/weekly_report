from datetime import date, timedelta
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[2]
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    week = monday.isocalendar().week
    report = root / "reports" / f"week_{week}_{monday:%Y-%m-%d}_{sunday:%d}.md"

    template = (root / "templates" / "week-report-tmpl.md").read_text(encoding="utf-8")
    content = template.replace("{{w}}", str(week))
    for day in range(7):
        content = content.replace(f"{{{{d{day}}}}}", str((monday + timedelta(days=day)).day))

    try:
        with report.open("x", encoding="utf-8") as file:
            file.write(content)
    except FileExistsError:
        print(f"Report already exists: {report}")
    else:
        print(f"Created report: {report}")


if __name__ == "__main__":
    main()
