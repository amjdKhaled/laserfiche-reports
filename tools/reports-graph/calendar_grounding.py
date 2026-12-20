"""Deterministic periods for relative Arabic date phrases.

The planner model sometimes turns «هذا الشهر» into today's date or the first day of the month.
Phrases with one fixed meaning are resolved here from the question text and today's date, and
replace the single date condition the model planned, or are added when the model planned none
while the question names creation or modification. Anything less certain is left unchanged.
"""
import re
from datetime import date, timedelta

_DIACRITICS = re.compile("[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})


def normalize_arabic(text):
    """أ/إ/آ→ا، ة→ه، ى→ي, without diacritics or tatweel; Arabic-Indic digits become ASCII."""
    text = _DIACRITICS.sub("", text or "").translate(_LETTERS)
    text = text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
    return re.sub(r"\s+", " ", text).strip().lower()


_P = r"(?<!\w)(?:[وفبل]{0,2})"   # attached و/ف/ب/ل, e.g. «بالامس»، «والشهر»
_END = r"(?!\w)"
# Ordered: a longer phrase wins over the shorter phrase it contains.
_PHRASES = [
    ("day", -2, _P + r"(?:اول (?:من )?(?:امس|امبارح)|قبل امس|امس الاول)" + _END),
    ("day", -1, _P + r"(?:(?:ال)?(?:امس|بارحه)|امبارح)" + _END),
    ("day", 0, _P + r"(?:اليوم|النهارده|انهارده)" + _END),
    ("week", -1, _P + r"(?:الاسبوع (?:الماضي|السابق|الفائت)|الاسبوع اللي فات)" + _END),
    ("week", 0, _P + r"(?:(?:هذا|هاذا) الاسبوع|الاسبوع (?:الحالي|الجاري))" + _END),
    ("month", -1, _P + r"(?:الشهر (?:الماضي|السابق|الفائت)|الشهر اللي فات)" + _END),
    ("month", 0, _P + r"(?:(?:هذا|هاذا) الشهر|الشهر (?:الحالي|الجاري))" + _END),
    ("year", -1, _P + r"(?:(?:السنه|العام) (?:الماضي|الماضيه|السابق|السابقه|الفائت|الفائته)|السنه اللي فاتت)" + _END),
    ("year", 0, _P + r"(?:(?:هذه|هذي|هاذي) السنه|(?:هذا|هاذا) العام|(?:السنه|العام) (?:الحالي|الحاليه|الجاري|الجاريه))" + _END),
    # Saudi/Gulf fixed calendar phrases; vague and rolling periods remain with the planner.
    ("day", -1, _P + r"البارح" + _END),
    ("week", 0, _P + r"(?:هالاسبوع|الاسبوع (?:هذا|ذا))" + _END),
    ("week", -1, _P + r"الاسبوع اللي راح" + _END),
    ("month", 0, _P + r"(?:هالشهر|الشهر (?:هذا|ذا))" + _END),
    ("month", -1, _P + r"الشهر اللي راح" + _END),
    ("year", 0, _P + r"(?:هالسنه|السنه (?:هذي|ذي))" + _END),
    ("year", -1, _P + r"السنه اللي راحت" + _END),
    # Egyptian (2026-12-06: «انشئت الشهر ده» lost its period in the hard set).
    ("week", 0, _P + r"الاسبوع (?:ده|دا)" + _END),
    ("month", 0, _P + r"الشهر (?:ده|دا)" + _END),
    ("year", 0, _P + r"(?:السنه (?:دي|ده|دا)|السنادي)" + _END),
    # English (2026-10-29). «past week» is left out: it may mean the last seven days.
    ("day", -2, r"(?<!\w)the day before yesterday" + _END),
    ("day", -1, r"(?<!\w)yesterday" + _END),
    ("day", 0, r"(?<!\w)today" + _END),
    ("week", -1, r"(?<!\w)(?:last|previous) week" + _END),
    ("week", 0, r"(?<!\w)(?:this|current) week" + _END),
    ("month", -1, r"(?<!\w)(?:last|previous) month" + _END),
    ("month", 0, r"(?<!\w)(?:this|current) month" + _END),
    ("year", -1, r"(?<!\w)(?:last|previous) year" + _END),
    ("year", 0, r"(?<!\w)(?:this|current) year" + _END),
]
# A range word just before the phrase makes it an open range («منذ بداية الشهر»، «قبل هذا الشهر»،
# «حتى اليوم»); those stay with the planner.
_RANGE_WORDS = {"منذ", "حتي", "لغايه", "قبل", "بعد", "من", "الي", "اخر", "since", "until", "till", "before", "after", "from", "to"}
_START_WORDS = {"بدايه", "نهايه", "اول", "مطلع", "اواخر", "start", "beginning", "end", "of"}


def _is_word(word, words):
    """Membership allowing one or two attached letters (و/ف/ب/ل), e.g. «ومنذ»، «لبداية»."""
    return any(word[cut:] in words for cut in range(0, 3) if cut == 0 or set(word[:cut]) <= set("وفبل"))


def relative_period(question):
    """(unit, offset) for exactly one fixed relative phrase in the question, otherwise None."""
    text = normalize_arabic(question)
    found = []
    for unit, offset, pattern in _PHRASES:
        match = re.search(pattern, text)
        if not match:
            continue
        before = text[:match.start()].split()[-2:]
        if before and (_is_word(before[-1], _RANGE_WORDS | _START_WORDS) or
                       (len(before) == 2 and _is_word(before[0], _RANGE_WORDS) and _is_word(before[1], _START_WORDS))):
            return None
        found.append((unit, offset))
        text = text[:match.start()] + " " + text[match.end():]
    # The same phrase twice («... الأسبوع الماضي» and a chosen option «... في الأسبوع الماضي») is one period.
    return found[0] if len(set(found)) == 1 else None


# «قبل شهر» = the count as it stood one month ago: everything up to that day (the user's decision, 2026-12-20:
# «من النهارده ارجع شهر، اللي هو يوم 20-11»). «الشهر الماضي» stays the whole previous month.
_AGO_UNITS = {"يوم": ("day", 1), "يومين": ("day", 2), "اسبوع": ("week", 1), "اسبوعين": ("week", 2),
              "شهر": ("month", 1), "شهرين": ("month", 2), "سنه": ("year", 1), "سنتين": ("year", 2),
              "عام": ("year", 1), "عامين": ("year", 2)}
_AGO_PLURALS = {"ايام": "day", "اسابيع": "week", "شهور": "month", "اشهر": "month", "سنين": "year", "سنوات": "year", "اعوام": "year"}
_AGO = re.compile(r"(?<!\w)قبل\s+(?:(\d{1,3})\s+)?(" + "|".join(sorted(list(_AGO_UNITS) + list(_AGO_PLURALS), key=len, reverse=True)) +
                  r")(?=\s*(?:$|[؟?.!,،]|(?:من|في|و|تقريبا|بالظبط|بالضبط|بس|فقط|كام|كم)(?!\w)))")
# «لسه تحت الإجراء من أكتر من شهر»: untouched since that day, the same bound as «قبل شهر» (2026-12-20).
_OLDER = re.compile(r"(?<!\w)(?:اكتر|اكثر|ازيد)\s+من\s+(?:(\d{1,3})\s+)?(" + "|".join(sorted(list(_AGO_UNITS) + list(_AGO_PLURALS), key=len, reverse=True)) + r")(?!\w)")
_AGO_EN = re.compile(r"(?<!\w)(?:(a|one|\d{1,3})\s+)(day|week|month|year)s?\s+ago(?!\w)")


def older_than_day(question, today):
    """The day «من أكتر من شهر» points back to («لسه تحت الإجراء من أكتر من شهر»), or None."""
    return as_of_day(question, today, older=True)


def as_of_day(question, today, older=False):
    """The day «قبل شهر»/«قبل 3 أيام»/«a month ago» points back to, counted from today; None without one clear phrase.
    A plural with no number («قبل شهور») has no fixed day."""
    if not today:
        return None
    text = normalize_arabic(question)
    found = [(m.group(1), m.group(2)) for m in (_OLDER if older else _AGO).finditer(text)]
    if not older:
        found += [("1" if m.group(1) in ("a", "one") else m.group(1), m.group(2)) for m in _AGO_EN.finditer(text.lower())]
    if len(found) != 1:
        return None
    number, word = found[0]
    if word in _AGO_UNITS:
        unit, count = _AGO_UNITS[word]
        if number:
            return None  # «قبل 3 شهرين» is not a phrase
    elif word in _AGO_PLURALS or word in ("day", "week", "month", "year"):
        if not number:
            return None
        unit, count = _AGO_PLURALS.get(word, word), int(number)
    else:
        return None
    today = date.fromisoformat(today) if isinstance(today, str) else today
    if unit == "day":
        return today - timedelta(days=count)
    if unit == "week":
        return today - timedelta(weeks=count)
    months = today.year * 12 + today.month - 1 - (count if unit == "month" else 12 * count)
    year, month = months // 12, months % 12 + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(today.day, last))


def ground_as_of(filters, day, field, date_fields=("created", "modified")):
    """Filters with every planned creation/modification condition replaced by «up to and including day» on field."""
    drop = [leaf for leaf in _leaves(filters) if leaf.get("field") in set(date_fields) | {field}]
    kept = _without(filters, drop) if drop else filters
    condition = {"field": field, "operator": "through_period", "period": {"year": day.year, "month": day.month, "day": day.day}}
    return condition if kept is None else {"logic": "and", "conditions": [kept, condition]}


def _leaves(node):
    if not isinstance(node, dict):
        return []
    if node.get("conditions") is not None:
        return [leaf for child in node["conditions"] for leaf in _leaves(child)]
    return [node]


def period_bounds(unit, offset, today):
    """[start, end) dates of the period; weeks start on Sunday, as in the backend."""
    if unit == "day":
        start = today + timedelta(days=offset)
        return start, start + timedelta(days=1)
    if unit == "week":
        start = today - timedelta(days=(today.weekday() + 1) % 7) + timedelta(weeks=offset)
        return start, start + timedelta(days=7)
    if unit == "month":
        months = today.year * 12 + today.month - 1 + offset
        start = date(months // 12, months % 12 + 1, 1)
        return start, date((months + 1) // 12, (months + 1) % 12 + 1, 1)
    start = date(today.year + offset, 1, 1)
    return start, date(start.year + 1, 1, 1)


def grounded_condition(field, unit, offset, today):
    """The filter (as a dict) selecting the whole period on a date field."""
    start, end = period_bounds(unit, offset, today)
    if unit == "day":
        return {"field": field, "operator": "in_period", "period": {"year": start.year, "month": start.month, "day": start.day}}
    if unit == "month":
        return {"field": field, "operator": "in_period", "period": {"year": start.year, "month": start.month}}
    if unit == "year":
        return {"field": field, "operator": "in_period", "period": {"year": start.year}}
    return {"logic": "and", "conditions": [
        {"field": field, "operator": "from_period", "period": {"year": start.year, "month": start.month, "day": start.day}},
        {"field": field, "operator": "before_period", "period": {"year": end.year, "month": end.month, "day": end.day}}]}


_REPLACEABLE = ("in_period", "equals", "between", "date_between")


def _is_date_condition(node, date_fields):
    return (node.get("conditions") is None and node.get("operator") in _REPLACEABLE and
            (node.get("period") is not None or node.get("field") in date_fields))


def _date_conditions(node, date_fields):
    if not isinstance(node, dict):
        return []
    if node.get("conditions") is not None:
        return [found for child in node["conditions"] for found in _date_conditions(child, date_fields)]
    return [node] if _is_date_condition(node, date_fields) else []


def _replace(node, target, replacement):
    if node is target:
        return replacement
    if isinstance(node, dict) and node.get("conditions") is not None:
        return {**node, "conditions": [_replace(child, target, replacement) for child in node["conditions"]]}
    return node


_MONTHS = {name: number for number, names in enumerate([
    ("يناير", "january"), ("فبراير", "february"), ("مارس", "march"), ("ابريل", "april"), ("مايو", "may"),
    ("يونيو", "يونيه", "june"), ("يوليو", "يوليه", "july"), ("اغسطس", "august"), ("سبتمبر", "september"),
    ("اكتوبر", "october"), ("نوفمبر", "november"), ("ديسمبر", "december")], 1) for name in names}
_NAMED_MONTH = re.compile(_P + r"(?:شهر\s+)?(" + "|".join(_MONTHS) + r")\s+(?:(?:سنه|عام)\s+)?(\d{4})" + _END)


_LONE_YEAR = re.compile(r"(?<!\w)(?:[وفب]?(?:في|سنه|عام|خلال)|in|during)\s+(?:(?:سنه|عام)\s+)?(\d{4})(?!\w)")
# «في كل شهر من 2026»: after a per-month word, «من» names the year the months belong to, not a start
# («من 2026» alone stays an open range). Live 2026-12-21: the monthly plan had no year at all.
_MONTHS_OF_YEAR = re.compile(r"(?<!\w)(?:كل\s+شهر|لكل\s+شهر|شهريا|حسب\s+(?:ال)?شهر|(?:ال)?شهور|(?:ال)?اشهر|each\s+month|per\s+month|monthly)"
                             r"\s+(?:من|of|in)\s+(?:(?:سنه|عام|year)\s+)?(\d{4})(?!\w)")


def _after_range_word(text, start):
    """True when a range word («قبل»، «حتى»، «من بداية») comes right before position start."""
    before = text[:start].split()[-2:]
    return bool(before) and (_is_word(before[-1], _RANGE_WORDS | _START_WORDS) or
                             (len(before) == 2 and _is_word(before[0], _RANGE_WORDS) and _is_word(before[1], _START_WORDS)))


def fixed_named_period(question):
    """{year, month} for exactly one «أكتوبر 2026», else {year} for exactly one «في 2026», or None when the
    question has none, several, or an open range («قبل أكتوبر 2026»، «حتى سنة 2026»)."""
    text = normalize_arabic(question)
    months = list(_NAMED_MONTH.finditer(text))
    if months:
        found = {(int(m.group(2)), _MONTHS[m.group(1)]) for m in months}
        if len(found) != 1 or any(_after_range_word(text, m.start()) for m in months):
            return None
        year, month = found.pop()
        return {"year": year, "month": month}
    numbers = {int(n) for n in re.findall(r"(?<!\d)\d{4}(?!\d)", text)}
    of_year = {int(m.group(1)) for m in _MONTHS_OF_YEAR.finditer(text)}
    if len(of_year) == 1 and len(numbers) == 1 and 1900 <= next(iter(of_year)) <= 2100:
        return {"year": of_year.pop()}
    years = list(_LONE_YEAR.finditer(text))
    if (not years or len({int(m.group(1)) for m in years}) != 1 or len(numbers) != 1 or
            any(_after_range_word(text, m.start()) for m in years) or not 1900 <= int(years[0].group(1)) <= 2100):
        return None
    return {"year": int(years[0].group(1))}


def named_month(question):
    """(year, month) for exactly one «أكتوبر 2026» in the question, otherwise None."""
    found = {(int(year), _MONTHS[name]) for name, year in _NAMED_MONTH.findall(normalize_arabic(question))}
    return found.pop() if len(found) == 1 else None


def ground_named_month(filters, question, date_fields=("created", "modified")):
    """Put the question's named month on the one in_period date condition that has its year but lost the month.

    Seen 2026-10-29: «عليها وسم تم الرفض واتعملت في أكتوبر 2026» was planned as period={year: 2026}."""
    named = named_month(question)
    targets = [node for node in _date_conditions(filters, set(date_fields)) if node.get("operator") == "in_period"]
    if named is None or len(targets) != 1:
        return filters
    period = targets[0].get("period") or {}
    if period.get("year") != named[0] or period.get("day") is not None or period.get("month") == named[1]:
        return filters
    return _replace(filters, targets[0], {**targets[0], "period": {"year": named[0], "month": named[1]}})


def whole_periods(node, date_fields=("created", "modified")):
    """A date range covering exactly one month or year («أغسطس 2026» planned as 08-01..08-31) as that period,
    so the backend computes the bounds and the last day counts in full."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        children = [whole_periods(child, date_fields) for child in node["conditions"]]
        return node if all(a is b for a, b in zip(children, node["conditions"])) else {**node, "conditions": children}
    if node.get("operator") not in ("between", "date_between") or node.get("field") not in date_fields:
        return node
    try:
        low, high = date.fromisoformat(str(node.get("value"))[:10]), date.fromisoformat(str(node.get("upper"))[:10])
    except ValueError:
        return node
    if low.day != 1 or len(str(node.get("value"))) > 10 or len(str(node.get("upper"))) > 10:
        return node
    if low.month == 1 and high in (date(low.year, 12, 31), date(low.year + 1, 1, 1)):
        return {"field": node["field"], "operator": "in_period", "period": {"year": low.year}}
    _, end = period_bounds("month", 0, low)
    if high in (end - timedelta(days=1), end):
        return {"field": node["field"], "operator": "in_period", "period": {"year": low.year, "month": low.month}}
    return node


def _without(node, drop):
    """The filter tree without the leaves in drop (compared by identity); None when nothing is left."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (_without(c, drop) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
    return None if any(node is leaf for leaf in drop) else node


def ground_report_filters(filters, question, today, date_fields=("created", "modified"), field=None):
    """Return filters with the planned date conditions of the question's one fixed period replaced by the exact
    period, or the filters unchanged when the question or the plan is not a certain single-period case.

    The phrase fixes the whole period, so every other bound the model planned on the same date field goes too:
    on 2026-12-03 a retry kept «before 2026-11-30» beside the grounded week and the reviewer rejected the plan.
    field, when given (the question or the glossary names it), is the date field the period applies to."""
    period = relative_period(question)
    if period is None or not isinstance(filters, dict) or not today:
        return filters
    today = date.fromisoformat(today) if isinstance(today, str) else today
    targets = _date_conditions(filters, set(date_fields))
    mentions = [leaf for leaf in _date_mentions(filters, set(date_fields)) if leaf.get("field")]
    planned_fields = {leaf["field"] for leaf in mentions}
    if field is None and len(planned_fields) == 1:
        field = next(iter(planned_fields))
    # Only a plan that meant a period (in_period/equals/between) is replaced; a lone open bound or a relative
    # range the model wrote on purpose stays with the planner.
    if targets and field is not None and (len(planned_fields) == 1 or field in planned_fields):
        # Bounds on the one planned date field (or on the named field when the plan has others) are the period.
        drop = [leaf for leaf in mentions if leaf["field"] == field or len(planned_fields) == 1]
        first = next((leaf for leaf in targets if any(leaf is d for d in drop)), drop[0])
        replaced = _replace(filters, first, grounded_condition(field, *period, today))
        rest = _without(replaced, [leaf for leaf in drop if leaf is not first])
        return rest
    if len(targets) != 1:
        return filters
    return _replace(filters, targets[0], grounded_condition(targets[0]["field"], *period, today))


# Word stems after attached و/ف/ب/ل and «ال». Masculine «معدل» is left out: it also means "rate".
_CREATED_WORDS = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:انش[اءئؤ]|منشا|اضيف|اضاف|اتضاف|اتعمل|انعمل|انضاف|اتنشا|انشئت)|(?<!\w)(?:created|added|uploaded|creation)(?!\w)")
_MODIFIED_WORDS = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:معدله|تعديل|اتعدل|عدلت|عدلها|تعدلت|انعدل|اتحدث|تحديث|تغيرت)|(?<!\w)(?:modified|updated|changed|edited|modification)(?!\w)")


def period_field(question):
    """created or modified when the question names exactly one of them, otherwise None."""
    text = normalize_arabic(question)
    created, modified = bool(_CREATED_WORDS.search(text)), bool(_MODIFIED_WORDS.search(text))
    return "created" if created and not modified else "modified" if modified and not created else None


def _date_mentions(node, date_fields):
    """Every condition that already constrains a date field or a period, whatever its operator."""
    if not isinstance(node, dict):
        return []
    if node.get("conditions") is not None:
        return [found for child in node["conditions"] for found in _date_mentions(child, date_fields)]
    return [node] if node.get("field") in date_fields or node.get("period") or node.get("relative") else []


def add_missing_period(filters, question, today, date_fields=("created", "modified"), field=None):
    """Return filters with the question's one fixed period added on creation or modification when
    the model planned no date condition at all («ما الوثائق التي تم انشاها بتاريخ اليوم» searched the
    whole repository on 2026-10-26), or the filters unchanged in every less certain case.
    field, when given, is the date field a glossary term assigns to its period («اتأرشفت الأسبوع الماضي»).
    A named month or year counts too: «عليها وسم تم الرفض واتعملت في أكتوبر 2026» came back with the tag only
    (2026-12-05, five hard questions)."""
    period, field = relative_period(question), period_field(question) or field
    named = fixed_named_period(question) if period is None else None
    if (period is None and named is None) or field is None or not (filters is None or isinstance(filters, dict)):
        return filters
    if period is not None and not today:
        return filters
    text = normalize_arabic(question)
    if any(re.search(r"(?<!\w)(?:ما|مو|مب|موب|مش|لم|لن|لا|ليس|ليست|بدون|غير|not|never)\s+(?:تم\s+)?$", text[:m.start()])
           for pattern in (_CREATED_WORDS, _MODIFIED_WORDS) for m in pattern.finditer(text)):
        return filters
    if _date_mentions(filters, set(date_fields)):
        return filters
    if named is not None:
        condition = {"field": field, "operator": "in_period", "period": named}
    else:
        today = date.fromisoformat(today) if isinstance(today, str) else today
        condition = grounded_condition(field, *period, today)
    return condition if filters is None else {"logic": "and", "conditions": [filters, condition]}


_TIME_WORDS = re.compile(r"\d|(?<!\w)[وفبل]{0,2}(?:ال)?(?:تاريخ\w*|توقيت|يوم\w*|ايام|اسبوع\w*|اسابيع|شهر\w*|شهور|اشهر|سنه|سنين|سنوات|سنوي\w*|"
                         r"عام|اعوام|ساعه|ساعات|دقيقه|دقائق|امس|امبارح|بارح|بارحه|نهارده|انهارده|الان|مؤخرا|جديد\w*|حديث\w*|"
                         r"قديم\w*|اقدم|احدث|اخر|اول|منذ|قبل|بعد|حتي|لحد|لغايه|خلال|فتره|السنادي|"
                         r"today|yesterday|tomorrow|now|dates?|dated|days?|daily|weeks?|weekly|months?|monthly|years?|yearly|"
                         r"hours?|recent\w*|new\w*|latest|old\w*|last|first|since|before|after|until|ago|during|period)(?!\w)")


def without_unasked_dates(filters, question):
    """Drop creation and modification conditions from a question that states no time at all.

    Seen 2026-12-05: «اعطيني تقرير عن جميع الوثائق الموجودة في مجلد الوارد» came back limited to today. Custom date
    fields stay: «العقود المنتهية» compares an end date with today without naming a time."""
    if not isinstance(filters, dict):
        return filters
    text = normalize_arabic(question).lower()
    if _TIME_WORDS.search(text) or any(re.search(r"(?<!\w)[وفبل]{0,2}" + month + r"(?!\w)", text) for month in _MONTHS):
        return filters
    drop = [leaf for leaf in _date_mentions(filters, {"created", "modified"}) if leaf.get("field") in ("created", "modified")]
    return _without(filters, drop) if drop else filters


def retarget_date_field(filters, question, date_fields=("created", "modified")):
    """Move the period of a question that names creation or modification off a custom date field it never names.

    Seen 2026-12-05: «الوثائق اللي اتعملت في أكتوبر ٢٠٢٦» was planned on the custom field «Date» instead of created.
    Left unchanged when the plan already uses the named field, when the question names the custom field
    («تاريخ الفاتورة»), or when two different custom fields are involved."""
    field = period_field(question)
    if field is None or not isinstance(filters, dict):
        return filters
    leaves = _date_mentions(filters, set(date_fields))
    if any(leaf.get("field") == field for leaf in leaves):
        return filters
    text = normalize_arabic(question).lower().replace(" ", "")
    custom = [leaf for leaf in leaves if leaf.get("field") not in (None, "created", "modified") and
              normalize_arabic(leaf["field"]).lower().replace(" ", "") not in text]
    if not custom or len({leaf["field"] for leaf in custom}) != 1 or len(custom) != len(
            [leaf for leaf in leaves if leaf.get("field") not in ("created", "modified")]):
        return filters
    for leaf in custom:
        filters = _replace(filters, leaf, {**leaf, "field": field})
    return filters


_NUMERIC_DAY = re.compile(r"(?<![\d/.-])(\d{1,2})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(20\d{2})(?![\d/.-])")


def explicit_day(question):
    """The one Gregorian day written as digits («11/10/2026» = 11 October: day/month/year, as Saudi and Egyptian users
    write it), or None. «10/25/2026» can only be month/day. qwen3:8b read «11/10/2026» as 10 November (2026-12-20)."""
    found = set()
    for match in _NUMERIC_DAY.finditer(normalize_arabic(question)):
        first, second, year = map(int, match.groups())
        day, month = (second, first) if second > 12 >= first else (first, second)
        try:
            found.add(date(year, month, day))
        except ValueError:
            return None
    return found.pop() if len(found) == 1 else None


def ground_day(filters, day, field, date_fields=("created", "modified")):
    """Filters with every planned date condition replaced by «on day» on field."""
    drop = [leaf for leaf in _leaves(filters) if leaf.get("field") in set(date_fields) | {field}]
    kept = _without(filters, drop) if drop else filters
    condition = {"field": field, "operator": "in_period", "period": {"year": day.year, "month": day.month, "day": day.day}}
    return condition if kept is None else {"logic": "and", "conditions": [kept, condition]}


_PERIOD_START = re.compile(r"(?<!\w)(?:من|منذ|مع)\s+(?:ال)?(?:اول|بدايه|بدء|مطلع)\s+(?:ال)?(سنه|عام|شهر)(?:\s+(?:الحاليه|الحالي|دي|ده|هذه|هذا))?(?!\s+(?:الماضي|الماضيه|اللي\s+فات|اللي\s+فاتت|القادم|القادمه|الجاي|الجايه|\d))"
                           r"|(?<!\w)(?:since\s+the\s+(?:start|beginning)\s+of\s+the\s+(year|month)|(year|month)\s+to\s+date)(?!\w)")


def period_start(question, today):
    """The first day of the current year or month for «من أول السنة»، «منذ بداية الشهر»، «since the start of the year»,
    or None. qwen3:8b dropped «من أول السنة» and counted every archived document (2026-12-20)."""
    match = _PERIOD_START.search(normalize_arabic(question).lower())
    if not match or not today:
        return None
    if isinstance(today, str):
        today = date.fromisoformat(today[:10])
    unit = next(g for g in match.groups() if g)
    return date(today.year, 1, 1) if unit in ("سنه", "عام", "year") else date(today.year, today.month, 1)


def ground_from_day(filters, day, field, date_fields=("created", "modified")):
    """Filters with every planned date condition replaced by «from day to today» on field."""
    drop = [leaf for leaf in _leaves(filters) if leaf.get("field") in set(date_fields) | {field}]
    kept = _without(filters, drop) if drop else filters
    condition = {"field": field, "operator": "from_period", "period": {"year": day.year, "month": day.month, "day": day.day}}
    return condition if kept is None else {"logic": "and", "conditions": [kept, condition]}
