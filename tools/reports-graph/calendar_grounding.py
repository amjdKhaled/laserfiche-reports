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


def word_root(word):
    """The consonants a word shares with its plural: «التعاميم»/«التعميم» → «تعمم», «القرارات»/«القرار» → «قرر»."""
    word = re.sub(r"^(?:[وفبك]?ال|لل)(?=\w{3})", "", word)
    word = re.sub(r"(?<=\w{3})(?:ات|ين|ون|ه)$", "", word)
    # The first «و» of «وثيقة»/«وثائق» belongs to the root; a first «ا» («اعتماد») does not.
    return re.sub(r"^ا", "", word[:1]) + re.sub(r"[اويءئؤ]", "", word[1:])


# «مرفوضة»، «انرفضت»، «اتقبلت»: the root of a passive word. «مقبل» (next) is no «قبول»: a three-letter root needs its «و».
_PASSIVE = (re.compile(r"^(?:ال)?م(\w)(\w)و(\w)(?:ه|ات|ين)?$"), re.compile(r"^(?:ان|ات)(\w)(\w)(\w)(?:ت|وا)?$"))
_LONG_PASSIVE = re.compile(r"^(?:ال)?م(\w{4,}?)(?:ه|ات|ين)?$")


def passive_root(word):
    """«مرفوضة» → «رفض», «المعتمدة» → «عتمد», or None for a word that is no passive participle or verb."""
    for pattern in _PASSIVE:
        match = pattern.match(word)
        if match and not set("".join(match.groups())) & set("اوي"):
            return "".join(match.groups())
    match = _LONG_PASSIVE.match(word)
    root = re.sub(r"[اويءئؤ]", "", match.group(1)) if match else ""
    return root if len(root) >= 4 else None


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


_OPEN_RANGE = re.compile(r"(?<!\w)(?:لليوم|للحين|للان|لحد|لغايه|حتي|الي|ليومنا|until|till|to)(?!\w)")
_SPAN = r"(?:يوم|ايام|يومين|اسبوع|اسابيع|اسبوعين|شهر|شهور|اشهر|شهرين|سنه|سنين|سنوات|سنتين|عام|اعوام|عامين)"
_SAID_TIMES = re.compile(
    r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:اسبوع|شهر|سنه|عام)\s+(?:ال(?:منصرم|مقبل|قادم|جاي|جايه)\w*|اللي\s+(?:قبل|بعد|فات|راح)\w*)|"
    r"(?<!\w)(?:اخر|خلال|منذ)\s+(?:اخر\s+)?(?:\d{1,3}\s+)?(?:ال)?" + _SPAN + r"(?!\w)|"
    r"(?<!\w)قبل\s+(?:\d{1,3}\s+)?" + _SPAN + r"(?!\w)|(?<!\w)[وفبل]{0,2}(?:بدايه|نهايه|اول|منتصف|نص|اواخر|اوائل)\s+(?:ال)?(?:اسبوع|شهر|سنه|عام)(?!\w)|"
    r"(?<!\w)[وفبل]?(?:بكره|بكرا|غدا|الغد|بعد\s+بكره|tomorrow)(?!\w)|"
    r"(?<!\w)[وفبل]?يوم\s+(?:الاحد|الاثنين|الثلاثاء|الاربعاء|الخميس|الجمعه|السبت)(?!\w)|"
    r"(?<!\w)[وفبل]?(?:شهر\s+)?(?:رمضان|شوال|رجب|شعبان|ذ[وي]\s+(?:ال)?(?:حجه|قعده))(?!\w)")


def said_time(question):
    """The words of a time the question says, whether or not the code can date them: a plan without any date condition
    has lost it. «التعاميم السرية من الشهر الماضي بصيغة PDF» listed every month (2026-12-31)."""
    text = normalize_arabic(question).lower()
    match = next((m for _, _, pattern in _PHRASES if (m := re.search(pattern, text))), None) or _SAID_TIMES.search(text)
    return match.group(0).strip() if match else None


def relative_period(question):
    """(unit, offset) for exactly one fixed relative phrase in the question, otherwise None."""
    text = normalize_arabic(question)
    found = []
    for unit, offset, pattern in _PHRASES:
        match = re.search(pattern, text)
        if not match:
            continue
        before = text[:match.start()].split()[-2:]
        # «التعاميم السرية من الشهر الماضي»: that month's documents, no open range; «المضافة من الشهر الماضي» may be one.
        whole = before and before[-1] == "من" and unit != "day" and not _OPEN_RANGE.search(text[match.end():]) and (
            offset == 0 or len(before) == 2 and before[0] not in ("اكثر", "اكتر", "اقل") and not _CREATED_WORDS.search(before[0]) and not _MODIFIED_WORDS.search(before[0]) and
            not re.match(r"[وف]?(?:ال)?(?:مضاف|مرفوع|معدل|مؤرشف|مسجل)", before[0]))
        if before and not whole and (_is_word(before[-1], _RANGE_WORDS | _START_WORDS) or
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
# «وثائق أقدم من سنة» is how old the document is: its creation; «تحت الإجراء من أكتر من شهر» how long a state lasted.
OLD_DOCUMENT = re.compile(r"(?<!\w)(?:اقدم|(?:عمرها|عمره|لها|له|ليها|صار\s+لها|صارلها|مر\s+عليها)\s+(?:اكثر|اكتر|ازيد))\s+من(?!\w)")
_OLDER = re.compile(r"(?<!\w)(?:اكتر|اكثر|ازيد|اقدم)\s+من\s+(?:(\d{1,3})\s+)?(" + "|".join(sorted(list(_AGO_UNITS) + list(_AGO_PLURALS), key=len, reverse=True)) + r")(?!\w)")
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


# «لغاية 2037»، «حتى نهاية 2037»: the whole year counts.
_THROUGH_YEAR = re.compile(r"(?<!\w)(?:لغايه|لحد|حتي|الي|until|till|through|up\s+to)\s+(?:(?:عام|سنه|نهايه|اخر|ال|the|end|of|year)\s+){0,3}((?:19|20)\d{2})(?![\d/-])")


def through_year(node, question, date_fields):
    """An upper bound the question states as a whole year, planned one day short: «لغاية 2037» came back as before
    2037-12-31, which leaves out the documents of that very day (2026-12-30)."""
    match = _THROUGH_YEAR.search(normalize_arabic(question))
    if not match or not isinstance(node, dict):
        return node
    year = int(match.group(1))
    if node.get("conditions") is not None:
        children = [through_year(child, question, date_fields) for child in node["conditions"]]
        return node if all(a is b for a, b in zip(children, node["conditions"])) else {**node, "conditions": children}
    value = str(node.get("value") or "")[:10]
    if (node.get("field") in date_fields and node.get("operator") in ("less_than", "less_or_equal", "date_before") and
            value[:4] == str(year) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
        return {"field": node["field"], "operator": "through_period", "period": {"year": year}}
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
_CREATED_WORDS = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:انش[اءئؤ]|منشا|اضيف|اضاف|اتضاف|مضاف|اتعمل|انعمل|انضاف|اتنشا|انشئت|انحفظ|اتحفظ|حفظت)|(?<!\w)(?:created|added|uploaded|creation)(?!\w)")
_MODIFIED_WORDS = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:معدله|تعديل|اتعدل|عدلت|عدلها|تعدلت|انعدل|اتحدث|تحديث|تغيرت)|(?<!\w)(?:modified|updated|changed|edited|modification)(?!\w)")


def dated_clauses(question):
    """[("created", clause), ("modified", clause)] of a question that dates both, in its own order, or None."""
    text = normalize_arabic(question)
    made, changed = _CREATED_WORDS.search(text), _MODIFIED_WORDS.search(text)
    if not made or not changed or re.search(r"(?<!\w)(?:و?ما|و?لم|و?لا|او|or|not)\s+$", text[:max(made.start(), changed.start())]):
        return None
    cut = max(made.start(), changed.start())
    pair = [("created" if made.start() < changed.start() else "modified", text[:cut]), ("modified" if made.start() < changed.start() else "created", text[cut:])]
    return pair if all(said_time(clause) or relative_period(clause) or re.search(r"\d|(?<!\w)[وب]?(?:" + "|".join(_MONTHS) + r")(?!\w)", clause) for _, clause in pair) else None


def period_field(question):
    """created or modified when the question names exactly one of them, otherwise None."""
    text = normalize_arabic(question)
    created, modified = bool(_CREATED_WORDS.search(text)), bool(_MODIFIED_WORDS.search(text))
    return "created" if created and not modified else "modified" if modified and not created else None


_ENDS = {"بدايه": re.compile(r"(?<!\w)[وفب]?(?:بداي(?:تها|ته|تهم)|(?:ت|ي|بت|بي)(?:بدا|بتدي)|بدات)(?!\w)"),
         "نهايه": re.compile(r"(?<!\w)[وفب]?(?:نهاي(?:تها|ته|تهم)|(?:ت|ي|بت|بي)(?:نتهي|خلص)|انته(?:ت|ي))(?!\w)")}


def short_date_fields(question, names):
    """The fields the question means by «بدايتها», «نهايتها», «تنتهي»: «طلبات الإجازة اللي نهايتها في أكتوبر» is «تاريخ
    نهاية الإجازة». The field's other words must be in the question too, so «وثائق تنتهي هالسنة» names none."""
    text = normalize_arabic(question)
    roots = {word_root(word) for word in re.findall(r"\w+", text)}
    found = []
    for name in names:
        words = [word for word in re.findall(r"\w+", normalize_arabic(name)) if word not in ("تاريخ", "م", "هـ")]
        end = next((end for end in _ENDS if end in words), None)
        rest = [word for word in words if word != end]
        if end and rest and _ENDS[end].search(text) and all(word_root(word) in roots for word in rest):
            found.append(name)
    return found


def written_date_field(question, date_fields):
    """The one date field whose name the question writes in full, or None. «طلبات الإجازة اللي تاريخ بداية الإجازة فيها
    في أكتوبر 2026» was planned on «Start Date» and then grounded on the creation date (2026-12-30). A one-word name
    («التاريخ»، «من») and «تاريخ اليوم», which is how people say today, name no field."""
    if period_field(question) is not None:
        return None
    short = short_date_fields(question, date_fields)
    if len(short) == 1:
        return short[0]
    text = " ".join(re.findall(r"\w+", normalize_arabic(question)))
    found = {}
    for name in date_fields:
        words = re.findall(r"\w+", re.sub(r"\s*-\s*(?:م|هـ)\s*\*?\s*$", "", normalize_arabic(name)))
        if len(words) < 2 or words[-1] in ("اليوم", "2") or name in ("created", "modified"):
            continue
        if re.search(r"(?<!\w)[وفبل]?" + re.escape(" ".join(words)) + r"(?!\w)", text):
            found[name] = len(" ".join(words))
        elif len(words) >= 3 and words[0] == "تاريخ" and re.search(
                r"(?<!\w)[وفبل]?" + r"\s+".join(r"(?:ال)?" + re.escape(re.sub(r"^ال|ه$", "", word)) + r"(?:ه|ها|تها|ته)?" for word in words[1:]) + r"(?!\w)", text):
            # «اعتمادها النهائي في نوفمبر» is «تاريخ الاعتماد النهائي» (2026-12-31).
            found[name] = len(" ".join(words[1:]))
    best = [name for name, size in found.items() if size == max(found.values())]
    return best[0] if len(best) == 1 else None


def _date_mentions(node, date_fields):
    """Every condition that already constrains a date field or a period, whatever its operator."""
    if not isinstance(node, dict):
        return []
    if node.get("conditions") is not None:
        return [found for child in node["conditions"] for found in _date_mentions(child, date_fields)]
    return [node] if node.get("field") in date_fields or node.get("period") or node.get("relative") else []


def negated_date_word(question):
    """True for «ما اتعدلت»، «لم يتم إنشاؤها»: the period then limits what did not happen."""
    text = normalize_arabic(question)
    return any(re.search(r"(?<!\w)(?:ما|مو|مب|موب|مش|لم|لن|لا|ليس|ليست|بدون|غير|not|never)\s+(?:تم\s+)?$", text[:m.start()])
               for pattern in (_CREATED_WORDS, _MODIFIED_WORDS) for m in pattern.finditer(text))


_FUTURE_WORDS = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:تنتهي|ينتهي|منتهيه|منتهي|انتهت|انتهاء|استحقاق|مستحقه|موعد|تستحق|expir\w*|due|deadline)(?!\w)")


def _skeleton(word):
    return re.sub(r"[اويهتةءئؤ]", "", word[2:] if word.startswith("ال") else word)


def custom_date_asked(name, question):
    """True when the question means a date field of the repository itself: «المعاملات في شهر 9» with «تاريخ المعاملة»,
    «المعتمدة في شهر 9» with «تاريخ الاعتماد», or an expiry. A field such as «Date» that shares no word is a guess."""
    text = normalize_arabic(question)
    if name is None or name in ("created", "modified"):
        return False
    if _FUTURE_WORDS.search(text):
        return True
    words = [_skeleton(w) for w in re.findall(r"\w+", text)]
    return any(len(key) >= 3 and any(key in word for word in words)
               for key in (_skeleton(w) for w in re.findall(r"\w+", normalize_arabic(name)) if w not in ("تاريخ", "التاريخ")))


def expects_future_date(question):
    return bool(_FUTURE_WORDS.search(normalize_arabic(question)))


_NEXT_TO_IT = re.compile(r"(?<!\w)[وفب]?(?:ال)?(يوم|اسبوع|شهر|سنه|عام)\s+(?:(?:اللي|الي|الذي|التي)\s+)?(?:(قبل(?:ه|ها)?)|(بعد(?:ه|ها)?))\W*$")


def neighbour_period(question):
    """("month", -1) for «والشهر اللي قبله؟», ("year", 1) for «والسنة اللي بعدها؟», else None."""
    match = _NEXT_TO_IT.search(normalize_arabic(question).strip())
    return ({"يوم": "day", "اسبوع": "week", "شهر": "month", "سنه": "year", "عام": "year"}[match.group(1)], -1 if match.group(2) else 1) if match else None


def moved_period(question, today, unit, by, field="created"):
    """The condition for the period next to the one the earlier question states («كم وثيقة انضافت هالشهر؟» then «والشهر
    اللي قبله؟»), or None when that question states no single period of the same length."""
    condition = add_missing_period(None, question, today, (), field)
    if not isinstance(condition, dict):
        return None
    leaves = condition.get("conditions") or [condition]
    days = [_period_day(leaf) for leaf in leaves]
    if unit == "week":
        if [leaf.get("operator") for leaf in leaves] != ["from_period", "before_period"] or None in days or (days[1] - days[0]).days != 7:
            return None
        periods = [day + timedelta(days=7 * by) for day in days]
        return {**condition, "conditions": [{**leaf, "period": {"year": day.year, "month": day.month, "day": day.day}} for leaf, day in zip(leaves, periods)]}
    if len(leaves) != 1:
        return None
    leaf, day = leaves[0], days[0]
    if unit == "day":
        if day is None or leaf.get("operator") not in ("in_period", "equals"):
            return None
        day += timedelta(days=by)
        return {"field": leaf["field"], "operator": "in_period", "period": {"year": day.year, "month": day.month, "day": day.day}}
    period = leaf.get("period") or {}
    if leaf.get("operator") != "in_period" or period.get("day") or not period.get("year") or bool(period.get("month")) != (unit == "month"):
        return None
    if unit == "year":
        return {**leaf, "period": {"year": period["year"] + by}}
    months = period["year"] * 12 + period["month"] - 1 + by
    return {**leaf, "period": {"year": months // 12, "month": months % 12 + 1}}


def _period_day(leaf):
    """The day a leaf names, or None."""
    period = leaf.get("period") or {}
    if period.get("day"):
        return date(period["year"], period["month"], period["day"])
    return date.fromisoformat(leaf["value"]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(leaf.get("value") or "")) else None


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
    if negated_date_word(question):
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


_ORDERED_NOUN = re.compile(r"(?<!\w)(?:ال)?(?:اخر|احدث|اقدم|اول|latest|newest|oldest|last|first)\s+(?:\d{1,3}\s+)?(?:ال)?(?:وثيقه|وثائق|وثايق|ملف|ملفات|مستند|مستندات|documents?|files?)(?!\w)")


def without_unasked_dates(filters, question):
    """Drop creation and modification conditions from a question that states no time at all.

    Seen 2026-12-05: «اعطيني تقرير عن جميع الوثائق الموجودة في مجلد الوارد» came back limited to today. Custom date
    fields stay: «العقود المنتهية» compares an end date with today without naming a time."""
    if not isinstance(filters, dict):
        return filters
    # «وش آخر وثيقة تعدلت؟» asks for an order; the model added «since today» (2026-12-31).
    text = _ORDERED_NOUN.sub(" ", normalize_arabic(question).lower())
    if _TIME_WORDS.search(text) or any(re.search(r"(?<!\w)[وفبل]{0,2}" + month + r"(?!\w)", text) for month in _MONTHS):
        return filters
    drop = [leaf for leaf in _date_mentions(filters, {"created", "modified"}) if leaf.get("field") in ("created", "modified")]
    return _without(filters, drop) if drop else filters


def retarget_date_field(filters, question, date_fields=("created", "modified"), field=None):
    """Move the period of a question that names creation or modification off a custom date field it never names.

    Seen 2026-12-05: «الوثائق اللي اتعملت في أكتوبر ٢٠٢٦» was planned on the custom field «Date» instead of created.
    Left unchanged when the plan already uses the named field, when the question names the custom field
    («تاريخ الفاتورة»), or when two different custom fields are involved."""
    named = period_field(question)
    # field: the date a glossary term assigns («اتأرشفت» = modified), when the question names none itself.
    field = named or field
    if field is None or not isinstance(filters, dict):
        return filters
    leaves = _date_mentions(filters, set(date_fields))
    if any(leaf.get("field") == field for leaf in leaves):
        return filters
    text = normalize_arabic(question).lower().replace(" ", "")
    custom = [leaf for leaf in leaves if leaf.get("field") not in (None, "created", "modified") and
              normalize_arabic(leaf["field"]).lower().replace(" ", "") not in text and
              (named is not None or not custom_date_asked(leaf["field"], question))]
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


_WEEKDAYS = {"الاثنين": 0, "الاتنين": 0, "الثلاثاء": 1, "التلات": 1, "الاربعاء": 2, "الاربع": 2, "الخميس": 3, "الجمعه": 4, "السبت": 5, "الاحد": 6}
_WEEKDAY = re.compile(r"(?<!\w)(?:[وفبل]?يوم\s+(" + "|".join(_WEEKDAYS) + r")|(" + "|".join(_WEEKDAYS) + r")(?=\s+(?:الماضي|اللي\s+(?:فات|راح|طاف)|السابق|الفايت)))(?!\w)(\s+(?:الماضي|اللي\s+(?:فات|راح|طاف)|السابق|الفايت))?(\s+(?:القادم|الجاي|المقبل|اللي\s+قبل\w*))?")


def weekday_day(question, today):
    """The day «يوم الاثنين» was last, or None: it was searched as the whole week (2026-12-31)."""
    if not today:
        return None
    found = list(_WEEKDAY.finditer(normalize_arabic(question)))
    if len(found) != 1 or found[0].group(4) or re.search(r"(?<!\w)(?:قبل|بعد|من|منذ|حتي|لين|الي|كل|لغايه)\s+$", normalize_arabic(question)[:found[0].start()]):
        return None
    today = date.fromisoformat(today[:10]) if isinstance(today, str) else today
    back = (today.weekday() - _WEEKDAYS[found[0].group(1) or found[0].group(2)]) % 7
    return today - timedelta(days=back or (7 if found[0].group(3) else 0))


def ground_day(filters, day, field, date_fields=("created", "modified")):
    """Filters with every planned date condition replaced by «on day» on field."""
    drop = [leaf for leaf in _leaves(filters) if leaf.get("field") in set(date_fields) | {field}]
    kept = _without(filters, drop) if drop else filters
    condition = {"field": field, "operator": "in_period", "period": {"year": day.year, "month": day.month, "day": day.day}}
    return condition if kept is None else {"logic": "and", "conditions": [kept, condition]}


_PERIOD_START = re.compile(r"(?<!\w)(?:من|منذ|مع)\s+(?:ال)?(?:اول|بدايه|بدء|مطلع)\s+(?:ال)?(سنه|عام|شهر)(?:\s+(?:الحاليه|الحالي|دي|ده|هذه|هذا))?(?!\s+(?:الماضي|الماضيه|اللي\s+فات|اللي\s+فاتت|القادم|القادمه|الجاي|الجايه|\d))"
                           r"|(?<!\w)(?:since\s+the\s+(?:start|beginning)\s+of\s+the\s+(year|month)|(year|month)\s+to\s+date)(?!\w)")


_UNTOUCHED = re.compile(r"(?<!\w)(?:ما|لم|لا|مو|مب|موب|مش|محد|ماحد|not|never)\s+(?:\w+\s+){0,2}?(?:"
                        r"(?P<modified>(?:ات|ان|ت|ي)?عدل\w*|تعديل\w*|(?:ات|ت)?حدث\w*|تحديث\w*|(?:ات|ت)غير\w*|modified|updated|changed|edited)|"
                        r"(?P<created>(?:ان|ات)ضاف\w*|اضيف\w*|(?:ات)?انشئ\w*))(?!\w)(?P<rest>.*)")
_SINCE_UNITS = re.compile(r"(?<!\w)(?:من|منذ|خلال|في|لمده|بقالها|لها|for|in|since)\s+(?:(?:اخر|اكثر\s+من|اكتر\s+من|the\s+last|the\s+past|over|more\s+than)\s+)?(?:(\d{1,3})\s+)?("
                          + "|".join(sorted([*_AGO_UNITS, *_AGO_PLURALS, "يوما", "شهرا", "days", "day", "weeks", "week", "months", "month", "years", "year"], key=len, reverse=True)) + r")(?!\w)(?!\s+\d)")
_THIS_ONE = re.compile(r"(?<!\w)(?:هال|(?:هذا|هذه|هذي)\s+ال|ال|this\s+)(يوم|اسبوع|شهر|سنه|عام|day|week|month|year)(?:\s+(?:دي|ده|الحالي|الحاليه|هذا|هذه|هذي))?(?!\w)(?!\s+(?:ال)?(?:ماضي|فات|سابق|اللي))")


def months_back(today, count):
    """The same day count months earlier; the last day of a shorter month."""
    months = today.year * 12 + today.month - 1 - count
    year, month = months // 12, months % 12 + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(today.day, last))


def rolling_day(relative, today):
    """The day of a planned «today minus N units», or None."""
    if not relative or relative.get("boundary") != "rolling" or relative.get("unit") not in ("day", "week", "month", "year"):
        return None
    today, count = date.fromisoformat(today[:10]) if isinstance(today, str) else today, -int(relative.get("offset") or 0)
    if relative["unit"] in ("day", "week"):
        return today - timedelta(days=count * (7 if relative["unit"] == "week" else 1))
    return months_back(today, count * (12 if relative["unit"] == "year" else 1))


def untouched_since(question, today):
    """("modified" or "created", first day) for «ما تعدلت من 6 شهور» and «ما تعدلت هالسنة»: the documents last changed
    before that day. The model answered with the documents that WERE changed in those 6 months (2026-12-31). None when
    the question says no such thing or names another period."""
    if not today:
        return None
    today = date.fromisoformat(today[:10]) if isinstance(today, str) else today
    match = _UNTOUCHED.search(normalize_arabic(question).lower())
    if not match:
        return None
    field, rest = "modified" if match.group("modified") else "created", match.group("rest")
    named = re.search(r"(?<!\w)(?:من|منذ|since)\s+(?:(شهر)\s+(\d{1,2})|(?:(?:سنه|عام)\s+)?((?:19|20)\d\d))(?!\w)", rest)
    if named:
        if named.group(3):
            return field, date(int(named.group(3)), 1, 1)
        month = int(named.group(2))
        return (field, date(today.year - (month > today.month), month, 1)) if 1 <= month <= 12 else None
    if since := _SINCE_UNITS.search(rest):
        number, word = since.groups()
        unit, count = _AGO_UNITS.get(word) or ({"يوما": "day", "شهرا": "month"}.get(word) or _AGO_PLURALS.get(word) or word.rstrip("s"), None)
        if count is None and not number and word in _AGO_PLURALS:
            return None
        count = int(number or 1) * (count or 1)
        if unit in ("day", "week"):
            return field, today - timedelta(days=count * (7 if unit == "week" else 1))
        return field, months_back(today, count * (12 if unit == "year" else 1))
    if this := _THIS_ONE.search(rest):
        unit = {"يوم": "day", "اسبوع": "week", "شهر": "month", "سنه": "year", "عام": "year"}.get(this.group(1), this.group(1))
        return field, {"day": today, "week": today - timedelta(days=(today.weekday() + 1) % 7), "month": today.replace(day=1), "year": date(today.year, 1, 1)}[unit]
    return None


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
