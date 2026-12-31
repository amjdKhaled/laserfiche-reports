"""Hijri (Umm al-Qura) periods in a question become Gregorian day bounds on a Gregorian date field.

Saudi users date their work in the Hijri calendar: «المعاملات اللي في رجب 1448»، «كم وثيقة اتعملت سنة 1448 هـ».
This repository stores Hijri dates as text («تاريخ المعاملة - هـ*» = «11/07/1448»), which cannot be compared as dates,
next to a Gregorian twin field («تاريخ المعاملة - م*»). The owner decided on 2026-12-20 to convert in code: the Hijri
period searches the twin, created or modified field between the converted days.

The month starts below come from Windows' System.Globalization.UmAlQuraCalendar (generated 2026-12-20; it gives
2026-12-20 = 11 Rajab 1448, as the repository's own «11/07/1448»). Nothing is installed. Outside 1440–1460 AH the
question is left to the planner.
"""
import re
from datetime import date, timedelta

from calendar_grounding import normalize_arabic, period_field

# Hijri year: the Gregorian start day of each of its 12 months, then the first day of the next year.
_STARTS = {
    1440: ("2018-09-11", "2018-10-10", "2018-11-09", "2018-12-08", "2019-01-07", "2019-02-06", "2019-03-08", "2019-04-06", "2019-05-06", "2019-06-04", "2019-07-04", "2019-08-02", "2019-08-31"),
    1441: ("2019-08-31", "2019-09-30", "2019-10-29", "2019-11-28", "2019-12-27", "2020-01-26", "2020-02-25", "2020-03-25", "2020-04-24", "2020-05-24", "2020-06-22", "2020-07-22", "2020-08-20"),
    1442: ("2020-08-20", "2020-09-18", "2020-10-18", "2020-11-16", "2020-12-16", "2021-01-14", "2021-02-13", "2021-03-14", "2021-04-13", "2021-05-13", "2021-06-11", "2021-07-11", "2021-08-09"),
    1443: ("2021-08-09", "2021-09-08", "2021-10-07", "2021-11-06", "2021-12-05", "2022-01-04", "2022-02-02", "2022-03-04", "2022-04-02", "2022-05-02", "2022-05-31", "2022-06-30", "2022-07-30"),
    1444: ("2022-07-30", "2022-08-28", "2022-09-27", "2022-10-26", "2022-11-25", "2022-12-25", "2023-01-23", "2023-02-21", "2023-03-23", "2023-04-21", "2023-05-21", "2023-06-19", "2023-07-19"),
    1445: ("2023-07-19", "2023-08-17", "2023-09-16", "2023-10-16", "2023-11-15", "2023-12-14", "2024-01-13", "2024-02-11", "2024-03-11", "2024-04-10", "2024-05-09", "2024-06-07", "2024-07-07"),
    1446: ("2024-07-07", "2024-08-05", "2024-09-04", "2024-10-04", "2024-11-03", "2024-12-02", "2025-01-01", "2025-01-31", "2025-03-01", "2025-03-30", "2025-04-29", "2025-05-28", "2025-06-26"),
    1447: ("2025-06-26", "2025-07-26", "2025-08-24", "2025-09-23", "2025-10-23", "2025-11-22", "2025-12-21", "2026-01-20", "2026-02-18", "2026-03-20", "2026-04-18", "2026-05-18", "2026-06-16"),
    1448: ("2026-06-16", "2026-07-15", "2026-08-14", "2026-09-12", "2026-10-12", "2026-11-11", "2026-12-10", "2027-01-09", "2027-02-08", "2027-03-09", "2027-04-08", "2027-05-07", "2027-06-06"),
    1449: ("2027-06-06", "2027-07-05", "2027-08-03", "2027-09-02", "2027-10-01", "2027-10-31", "2027-11-29", "2027-12-29", "2028-01-28", "2028-02-26", "2028-03-27", "2028-04-26", "2028-05-25"),
    1450: ("2028-05-25", "2028-06-24", "2028-07-23", "2028-08-22", "2028-09-20", "2028-10-19", "2028-11-18", "2028-12-17", "2029-01-16", "2029-02-14", "2029-03-16", "2029-04-15", "2029-05-14"),
    1451: ("2029-05-14", "2029-06-13", "2029-07-13", "2029-08-11", "2029-09-10", "2029-10-09", "2029-11-07", "2029-12-07", "2030-01-05", "2030-02-04", "2030-03-05", "2030-04-04", "2030-05-03"),
    1452: ("2030-05-03", "2030-06-02", "2030-07-02", "2030-08-01", "2030-08-30", "2030-09-29", "2030-10-28", "2030-11-26", "2030-12-26", "2031-01-24", "2031-02-23", "2031-03-24", "2031-04-23"),
    1453: ("2031-04-23", "2031-05-22", "2031-06-21", "2031-07-21", "2031-08-20", "2031-09-18", "2031-10-17", "2031-11-16", "2031-12-15", "2032-01-14", "2032-02-12", "2032-03-13", "2032-04-11"),
    1454: ("2032-04-11", "2032-05-10", "2032-06-09", "2032-07-09", "2032-08-08", "2032-09-06", "2032-10-06", "2032-11-04", "2032-12-04", "2033-01-02", "2033-02-01", "2033-03-02", "2033-04-01"),
    1455: ("2033-04-01", "2033-04-30", "2033-05-29", "2033-06-28", "2033-07-28", "2033-08-26", "2033-09-25", "2033-10-24", "2033-11-23", "2033-12-23", "2034-01-21", "2034-02-20", "2034-03-21"),
    1456: ("2034-03-21", "2034-04-20", "2034-05-19", "2034-06-17", "2034-07-17", "2034-08-15", "2034-09-14", "2034-10-13", "2034-11-12", "2034-12-12", "2035-01-11", "2035-02-09", "2035-03-11"),
    1457: ("2035-03-11", "2035-04-09", "2035-05-09", "2035-06-07", "2035-07-06", "2035-08-05", "2035-09-03", "2035-10-02", "2035-11-01", "2035-12-01", "2035-12-30", "2036-01-29", "2036-02-28"),
    1458: ("2036-02-28", "2036-03-29", "2036-04-27", "2036-05-27", "2036-06-25", "2036-07-24", "2036-08-23", "2036-09-21", "2036-10-20", "2036-11-19", "2036-12-19", "2037-01-17", "2037-02-16"),
    1459: ("2037-02-16", "2037-03-18", "2037-04-17", "2037-05-16", "2037-06-15", "2037-07-14", "2037-08-12", "2037-09-11", "2037-10-10", "2037-11-08", "2037-12-08", "2038-01-07", "2038-02-05"),
    1460: ("2038-02-05", "2038-03-07", "2038-04-06", "2038-05-05", "2038-06-04", "2038-07-03", "2038-08-02", "2038-08-31", "2038-09-30", "2038-10-29", "2038-11-27", "2038-12-27", "2039-01-26"),
}

MONTH_NAMES = ("محرم", "صفر", "ربيع الأول", "ربيع الآخر", "جمادى الأولى", "جمادى الآخرة", "رجب", "شعبان", "رمضان", "شوال",
               "ذو القعدة", "ذو الحجة")
# Normalized spellings of each month, longest first inside a month so «ربيع الاول» wins over «ربيع».
_MONTHS = [
    (1, ["محرم"]), (2, ["صفر"]),
    (3, ["ربيع الاول", "ربيع اول", "ربيع 1"]), (4, ["ربيع الاخر", "ربيع الثاني", "ربيع ثاني", "ربيع اخر", "ربيع 2"]),
    (5, ["جمادي الاولي", "جمادي الاول", "جمادي اولي", "جمادي 1"]),
    (6, ["جمادي الاخره", "جمادي الاخر", "جمادي الثانيه", "جمادي الثاني", "جمادي 2"]),
    (7, ["رجب"]), (8, ["شعبان"]), (9, ["رمضان"]), (10, ["شوال"]),
    (11, ["ذو القعده", "ذي القعده", "ذوالقعده"]), (12, ["ذو الحجه", "ذي الحجه", "ذوالحجه"]),
]
_MARK = r"(?:ه|هـ|هجري|هجريه|للهجره)"
_YEAR = r"(14[4-6]\d)"
# A bare 14xx is a Hijri year only with a cue: «سنة/عام 1448» or «1448 هـ» (a document number can be 1448 too).
_YEAR_CUED = [re.compile(r"(?<!\w)(?:[وفبل]{0,2}(?:ال)?(?:سنه|عام))\s+" + _YEAR + r"(?!\d)"),
              re.compile(r"(?<!\d)" + _YEAR + r"\s*" + _MARK + r"(?!\w)")]
_CURRENT_YEAR = re.compile(r"(?:السنه|العام|هالسنه|هالعام)\s+(?:ال)?هجري(?:ه)?\s+(?:الحاليه|الحالي|دي|ده|هذي|هذه|هذا|ذي)(?!\w)|"
                           r"(?:هذه|هذي|هذا)\s+(?:السنه|العام)\s+(?:ال)?هجري(?:ه)?(?!\w)")
_LAST_YEAR = re.compile(r"(?:السنه|العام)\s+(?:ال)?هجري(?:ه)?\s+(?:الماضيه|الماضي|اللي فاتت|اللي فات|الفايته|الفايت|السابقه|السابق)(?!\w)")
_PAST = r"\s+(?:الماضي|اللي فات|الي فات|الفايت|المنصرم|السابق)(?!\w)"


def _days(year, month):
    starts = _STARTS[year]
    return date.fromisoformat(starts[month - 1]), date.fromisoformat(starts[month])


def hijri_today(today):
    """(year, month, day) of a Gregorian day, or None outside the table."""
    for year, starts in _STARTS.items():
        for month in range(12):
            if date.fromisoformat(starts[month]) <= today < date.fromisoformat(starts[month + 1]):
                return year, month + 1, (today - date.fromisoformat(starts[month])).days + 1
    return None


def _month_mentions(text):
    """[(month, start, end, year or None, past)] for every Hijri month name the question uses as a month: after
    «شهر», before a Hijri year, or with «الماضي». «رمضان» alone is also a first name, «صفر» also zero."""
    found = []
    for month, spellings in _MONTHS:
        for spelling in spellings:
            for match in re.finditer(r"(?<!\w)(?:[وفبل]{0,2})(?:" + re.escape(spelling) + r")(?!\w)", text):
                after = text[match.end():]
                year = re.match(r"\s*(?:من\s+)?(?:سنه\s+|عام\s+)?" + _YEAR + r"(?!\d)", after)
                past = re.match(_PAST, after)
                named = re.search(r"(?<!\w)(?:[وفبل]{0,2})(?:ال)?شهر\s+$", text[:match.start()])
                if year or past or named:
                    found.append((month, match.start(), match.end(), int(year.group(1)) if year else None, bool(past)))
            if found and found[-1][0] == month:
                break
    return found


def hijri_period(question, today):
    """(start, end exclusive, label) of exactly one Hijri period in the question, otherwise None.

    A month without a year is its latest occurrence that has begun («رمضان» in Rajab 1448 = Ramadan 1447); with
    «الماضي» the occurrence before the current one. A year alone is the whole year."""
    text = normalize_arabic(question)
    now = hijri_today(today)
    if now is None:
        return None
    months = _month_mentions(text)
    years = [int(m.group(1)) for pattern in _YEAR_CUED for m in pattern.finditer(text)]
    current, last = bool(_CURRENT_YEAR.search(text)), bool(_LAST_YEAR.search(text))
    if len(months) > 1 or (months and (current or last)):
        return None
    if months:
        month, _, _, year, past = months[0]
        if year is None:
            year = now[0] if month < now[1] or (month == now[1] and not past) else now[0] - 1
            if past and month < now[1]:
                year = now[0]
        if year not in _STARTS:
            return None
        start, end = _days(year, month)
        return start, end, MONTH_NAMES[month - 1] + " " + str(year) + " هـ"
    distinct = set(years)
    if len(distinct) + current + last != 1:
        return None
    year = distinct.pop() if distinct else now[0] if current else now[0] - 1
    if year not in _STARTS:
        return None
    start, end = date.fromisoformat(_STARTS[year][0]), date.fromisoformat(_STARTS[year][12])
    return start, end, "سنة " + str(year) + " هـ"


def _base(name):
    """«تاريخ المعاملة - هـ*» and «تاريخ المعاملة - م*» share the base «تاريخالمعامله»."""
    key = re.sub(r"[\s\-*_]", "", normalize_arabic(name))
    return re.sub(r"(?:ه|م)$", "", key)


def hijri_field(question, catalog):
    """(Gregorian twin, Hijri text field) when the question names a Hijri text field («تاريخ المعاملة - هـ»), else None."""
    text = re.sub(r"[\s\-*_]", "", normalize_arabic(question))
    fields = catalog.get("fields") or []
    gregorian = {_base(f["name"]): f["name"] for f in fields
                 if (f.get("fieldType") or "").lower() in ("date", "datetime") and re.search(r"م\W*$", f["name"].strip())}
    for field in sorted(fields, key=lambda f: -len(f["name"])):
        name = field["name"].strip()
        if not re.search(r"هـ?\W*$", name) or (field.get("fieldType") or "").lower() in ("date", "datetime"):
            continue
        base = _base(name)
        if base in gregorian and base and base in text:
            return gregorian[base], field["name"]
    return None


def hijri_grounding(question, today, catalog, term_field=None, planned_field=None):
    """{start, end, label, field, source, reason} for the question's Hijri period, or None.

    The date field: a named Hijri field's Gregorian twin, else created/modified as the question says, else the
    glossary term's field («اتودعت سنة 1448»), else the planner's own date field, else created."""
    if not today:
        return None
    day = date.fromisoformat(today) if isinstance(today, str) else today
    period = hijri_period(question, day)
    if period is None:
        return None
    start, end, label = period
    twin = hijri_field(question, catalog)
    named = period_field(question)
    if twin:
        field, source, reason = twin[0], twin[1], "الحقل الميلادي المقابل لـ«" + twin[1] + "»"
    elif named:
        field, source, reason = named, None, "مذكور في السؤال"
    elif term_field:
        field, source, reason = term_field, None, "تعريف صاحب المستودع في القاموس"
    elif planned_field and _named_or_builtin(planned_field, question):
        # A custom date field only when the question names it: «كم عدد الوثائق في رجب 1448؟» was planned on the
        # custom field «Date» on the live site (2026-12-20); the Gregorian path moves such a period to created too.
        field, source, reason = planned_field, None, "حقل التاريخ في الخطة"
    else:
        field, source, reason = "created", None, "الافتراضي: تاريخ الإنشاء"
    return {"start": start, "end": end, "label": label, "field": field, "source": source, "reason": reason}


def ground_hijri(filters, grounding, date_fields):
    """Filters with the planned date conditions (and any condition on the Hijri text field) replaced by the
    converted day bounds on the chosen field."""
    def leaves(node):
        if not isinstance(node, dict):
            return []
        if node.get("conditions") is not None:
            return [leaf for child in node["conditions"] for leaf in leaves(child)]
        return [node]

    def without(node, drop):
        if not isinstance(node, dict):
            return node
        if node.get("conditions") is not None:
            kept = [child for child in (without(c, drop) for c in node["conditions"]) if child is not None]
            return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
        return None if any(node is leaf for leaf in drop) else node

    dates = set(date_fields) | {grounding["field"]} | ({grounding["source"]} if grounding["source"] else set())
    drop = [leaf for leaf in leaves(filters) if leaf.get("field") in dates or leaf.get("period") or leaf.get("relative")]
    kept = without(filters, drop) if drop else filters
    first, last = grounding["start"], grounding["end"] - timedelta(days=1)
    bounds = [{"field": grounding["field"], "operator": "from_period", "period": {"year": first.year, "month": first.month, "day": first.day}},
              {"field": grounding["field"], "operator": "through_period", "period": {"year": last.year, "month": last.month, "day": last.day}}]
    parts = ([kept] if kept is not None else []) + bounds
    return {"logic": "and", "conditions": parts}


def _named_or_builtin(field, question):
    """created/modified, or a custom field whose name the question writes."""
    if field in ("created", "modified"):
        return True
    squash = lambda text: normalize_arabic(text).lower().replace(" ", "")
    return squash(field) in squash(question)
