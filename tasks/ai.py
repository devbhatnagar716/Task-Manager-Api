"""Natural-language helpers.

Both functions are deliberately plain Python so they can later be replaced by an
LLM call with the SAME signature. The view never trusts their output: it is
passed through TaskSerializer before anything is saved.
"""
import calendar
import re
from datetime import date, timedelta

_PREFIXES = ("remind me to", "remember to", "don't forget to", "i need to", "i have to", "need to", "please")
_RECURRENCE = [
    (r"\bevery\s+day\b|\bdaily\b", "daily"),
    (r"\bevery\s+week\b|\bweekly\b", "weekly"),
    (r"\bevery\s+month\b|\bmonthly\b", "monthly"),
    (r"\bevery\s+year\b|\byearly\b|\bannually\b", "yearly"),
]


def _next_day_of_month(day, today):
    year, month = today.year, today.month
    for _ in range(14):
        if day <= calendar.monthrange(year, month)[1]:
            candidate = date(year, month, day)
            if candidate >= today:
                return candidate
        month += 1
        if month > 12:
            month, year = 1, year + 1
    return None


def parse_task_text(text, today):
    """parse_task_text(text: str, today: datetime.date) -> dict

    Returns {"title": str, "description": str, "due_date": "YYYY-MM-DD" | None,
             "recurrence": "daily" | "weekly" | "monthly" | "yearly" | None}
    """
    original = text.strip()
    work = original

    recurrence = None
    for pattern, name in _RECURRENCE:
        if re.search(pattern, work, re.I):
            recurrence = name
            work = re.sub(pattern, " ", work, flags=re.I)
            break

    due = None
    if re.search(r"\btomorrow\b", work, re.I):
        due = today + timedelta(days=1)
        work = re.sub(r"\btomorrow\b", " ", work, flags=re.I)
    elif re.search(r"\btoday\b", work, re.I):
        due = today
        work = re.sub(r"\btoday\b", " ", work, flags=re.I)
    elif re.search(r"\bnext week\b", work, re.I):
        due = today + timedelta(days=7)
        work = re.sub(r"\bnext week\b", " ", work, flags=re.I)
    else:
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", work, re.I)
        if m:
            due = _next_day_of_month(int(m.group(1)), today)
            work = work[: m.start()] + " " + work[m.end():]

    title = re.sub(r"\s+", " ", work).strip(" .,;")
    for prefix in _PREFIXES:
        if title.lower().startswith(prefix):
            title = title[len(prefix):].strip()
            break
    # drop dangling connectors left behind by removed date phrases ("pay rent on the")
    while True:
        cleaned = re.sub(r"\s+\b(on|by|at|the|of|every|each)\b\s*$", "", title, flags=re.I).strip(" .,;")
        if cleaned == title:
            break
        title = cleaned
    title = (title[:1].upper() + title[1:]) if title else original[:200]

    return {
        "title": title[:200],
        "description": original,
        "due_date": due.isoformat() if due else None,
        "recurrence": recurrence,
    }


def break_down_task(task):
    """break_down_task(task: Task) -> list[dict]  (each dict is subtask input)"""
    parts = [p.strip(" .") for p in re.split(r",|\band\b", task.title, flags=re.I) if p.strip(" .")]
    if len(parts) < 2:
        parts = [f"Plan: {task.title}", f"Do: {task.title}", f"Review: {task.title}"]
    items = []
    for part in parts:
        item = {
            "title": (part[:1].upper() + part[1:])[:200],
            "description": f"Part of: {task.title}",
            "priority": task.priority,
        }
        if task.due_date:
            item["due_date"] = task.due_date.isoformat()
        items.append(item)
    return items
