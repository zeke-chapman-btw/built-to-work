"""Read ad spend exported from Facebook Ads Manager or Google Ads (CSV or Excel).

Exports differ a little, so columns are found by name:
  amount:   "Amount spent (USD)", "Amount spent", "Cost", "Spend"
  dates:    "Reporting starts"/"Reporting ends", or "Day", "Date", "Week", "Month"
  campaign: "Campaign name", "Campaign"
Title lines above the header row and total rows at the bottom are skipped.
"""
import calendar
import csv
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

AMOUNT = ("amount spent", "cost", "spend", "amount")
START = ("reporting starts", "start date", "starts", "day", "date", "week", "month")
END = ("reporting ends", "end date", "ends")
CAMPAIGN = ("campaign name", "campaign")
TOTAL_WORDS = ("total", "totals")


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _find(header, names):
    for name in names:
        for i, cell in enumerate(header):
            if cell == name or cell.startswith(name + " (") or cell.startswith(name + ":"):
                return i
    return None


def _money(value):
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    text = re.sub(r"[^0-9.\-]", "", str(value))
    if not text or text in {"-", "."}:
        return None
    try:
        return Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}


def _date(value, kind):
    """(start, end) for a cell. Months cover the whole month; weeks cover 7 days."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        start = value
    else:
        text = str(value).strip()
        start = None
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%Y/%m/%d"):
            try:
                start = datetime.strptime(text, fmt).date()
                break
            except ValueError:
                continue
        if start is None:
            match = re.match(r"^([A-Za-z]+)\s+(\d{4})$", text) or re.match(r"^(\d{4})-(\d{1,2})$", text)
            if match and match.group(1).lower() in MONTHS:
                start = date(int(match.group(2)), MONTHS[match.group(1).lower()], 1)
                kind = "month"
            elif match and match.group(1).isdigit():
                start = date(int(match.group(1)), int(match.group(2)), 1)
                kind = "month"
            else:
                return None
    if kind == "month":
        return start.replace(day=1), start.replace(day=calendar.monthrange(start.year, start.month)[1])
    if kind == "week":
        return start, start + timedelta(days=6)
    return start, start


def _rows(upload):
    name = (getattr(upload, "name", "") or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        book = load_workbook(upload, read_only=True, data_only=True)
        sheet = book.worksheets[0]
        return [list(row) for row in sheet.iter_rows(values_only=True)]
    raw = upload.read()
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    dialect = "excel-tab" if text.count("\t") > text.count(",") else "excel"
    return list(csv.reader(io.StringIO(text), dialect=dialect))


def read(upload, channel=""):
    """Returns (rows, problems). Each row: dict(channel, starts_on, ends_on, amount, campaign)."""
    table = _rows(upload)
    header_at = None
    for i, row in enumerate(table[:30]):
        cells = [_norm(c) for c in row]
        if _find(cells, AMOUNT) is not None and (_find(cells, START) is not None):
            header_at = i
            break
    if header_at is None:
        return [], ["Couldn't find the columns. The file needs an amount column (like \"Amount spent\" or \"Cost\") "
                    "and a date column (like \"Reporting starts\", \"Day\" or \"Month\")."]
    header = [_norm(c) for c in table[header_at]]
    amount_i, start_i, end_i, campaign_i = _find(header, AMOUNT), _find(header, START), _find(header, END), _find(header, CAMPAIGN)
    kind = header[start_i].split(" (")[0] if start_i is not None else "day"
    kind = "month" if kind == "month" else "week" if kind == "week" else "day"
    if not channel:
        joined = " ".join(header)
        channel = "facebook" if "amount spent" in joined or "reporting starts" in joined else "google" if "cost" in header else "other"
    rows, problems = [], []
    for n, row in enumerate(table[header_at + 1:], start=header_at + 2):
        if not row or all(c in (None, "") for c in row):
            continue
        cells = list(row) + [None] * len(header)
        first = _norm(cells[0])
        if any(first.startswith(w) for w in TOTAL_WORDS) or (campaign_i is not None and _norm(cells[campaign_i]).startswith(TOTAL_WORDS)):
            continue
        amount = _money(cells[amount_i])
        when = _date(cells[start_i], kind)
        if amount is None and when is None:
            continue
        if when is None and (campaign_i is None or not str(cells[campaign_i] or "").strip()):
            continue  # a summary row (Facebook puts account totals on an unlabeled line)
        if amount is None or when is None:
            problems.append(f"Row {n}: couldn't read the {'amount' if amount is None else 'date'}; skipped.")
            continue
        if amount < 0:
            problems.append(f"Row {n}: negative amount; skipped.")
            continue
        starts_on, ends_on = when
        if end_i is not None:
            end = _date(cells[end_i], "day")
            if end:
                ends_on = max(end[0], starts_on)
        campaign = str(cells[campaign_i] or "").strip()[:200] if campaign_i is not None else ""
        if amount == 0:
            continue
        rows.append(dict(channel=channel, starts_on=starts_on, ends_on=ends_on, amount=amount, campaign=campaign))
    if not rows and not problems:
        problems.append("No spend rows found in the file.")
    return rows, problems
