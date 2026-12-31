"""Months, month ranges and quarters as users write them: «شهر 9»، «سبتمبر»، «9/2026»، «من شهر 6 لشهر 9»، «الربع الثالث».

Live 2026-12-30: «ما هي الوثائق ال pdf اللتي تم ارشفتها في شهر 9» was answered twice with every archived document.
Only «سبتمبر 2026» (name and year) was understood by calendar_grounding, so a month the model put on the wrong field,
or forgot, was never put right. A month without a year is the latest one that has started: created and modified are
past dates. Anything not certain (two separate months, «بداية شهر 9», a Hijri year) returns None and stays with the
planner; states_period() still tells the caller that the answer needs a date.
"""
import re
from calendar import monthrange
from datetime import date

from calendar_grounding import (_CREATED_WORDS, _MODIFIED_WORDS, _MONTHS, _PHRASES, _after_range_word, as_of_day, explicit_day, fixed_named_period, normalize_arabic, older_than_day,
                                period_bounds, period_start, relative_period)

_SPELLED = {word: number for number, words in {
    2: ("اثنين", "اتنين"), 3: ("ثلاثه", "تلاته"), 4: ("اربعه",), 5: ("خمسه",), 6: ("سته",), 7: ("سبعه",),
    8: ("ثمانيه", "تمانيه", "تمنيه"), 9: ("تسعه",), 10: ("عشره",), 11: ("احدعشر", "حداشر"),
    12: ("اثنعشر", "اتناشر", "اثناعشر")}.items() for word in words}
_ARABIC = [name for name in _MONTHS if not name.isascii()]
_ENGLISH = [name for name in _MONTHS if name.isascii()]
_NUMBER = r"(?:1[0-2]|0?[1-9])(?![\d])"
_WORDS = "|".join(sorted(_SPELLED, key=len, reverse=True))
_YEAR = r"(?:\s*[/-]\s*|\s+)(?:(?:من|في|of|in)\s+)?(?:(?:سنه|عام|year)\s+)?((?:19|20|14)\d{2})(?!\d)"
# «شهر واحد» is a duration, so 1 is read only as a digit. English «may» and «march» need a preposition or a year.
_MONTH = (r"(?:(?:شهر|month)\s*(?:رقم\s*)?(?P<n1>" + _NUMBER + "|" + _WORDS + "|" + "|".join(_ARABIC + _ENGLISH) + r")(?!\w)"
          r"|(?P<a1>" + "|".join(_ARABIC) + r")(?!\w)"
          r"|(?<!\w)(?P<e1>" + "|".join(_ENGLISH) + r")(?!\w))(?:" + _YEAR.replace("((?:19", "(?P<y1>(?:19") + r")?")
_ONE = re.compile(r"(?<!\w)(?P<prefix>[وفبل]{0,2})" + _MONTH)
_SECOND = (r"(?:(?:شهر|month)\s*)?(?P<n2>" + _NUMBER + "|" + _WORDS + "|" + "|".join(_ARABIC + _ENGLISH) + r")(?!\w)(?:" +
           _YEAR.replace("((?:19", "(?P<y2>(?:19") + r")?")
_RANGE = re.compile(r"(?<!\w)(?:من|from|بدايه من)?\s*" + _MONTH + r"\s*(?:(?:و?(?:الي|لحد|لغايه|حتي|لين|لما)|to|until|till|through|-)\s+|ل\s*)" + _SECOND)
_BETWEEN = re.compile(r"(?<!\w)(?:ما\s+)?(?:بين|between)\s+" + _MONTH + r"\s*(?:و\s*|and\s+)" + _SECOND)
_NUMERIC = re.compile(r"(?<![\d/.-])(" + _NUMBER + r")\s*/\s*(20\d{2})(?![\d/])")
_PARTS = [(re.compile(pattern), first, length) for pattern, first, length in (
    (r"(?:ال)?ربع\s+(?:ال)?اول(?!\w)|(?<!\w)(?:first|1st)\s+quarter|(?<!\w)q1(?!\w)", 1, 3),
    (r"(?:ال)?ربع\s+(?:ال)?(?:ثاني|تاني)(?!\w)|(?<!\w)(?:second|2nd)\s+quarter|(?<!\w)q2(?!\w)", 4, 3),
    (r"(?:ال)?ربع\s+(?:ال)?(?:ثالث|تالت)(?!\w)|(?<!\w)(?:third|3rd)\s+quarter|(?<!\w)q3(?!\w)", 7, 3),
    (r"(?:ال)?ربع\s+(?:ال)?(?:رابع|اخير)(?!\w)|(?<!\w)(?:fourth|4th|last)\s+quarter|(?<!\w)q4(?!\w)", 10, 3),
    (r"(?:ال)?(?:نصف|نص)\s+(?:ال)?اول(?!\w)|(?<!\w)first\s+half(?!\w)", 1, 6),
    (r"(?:ال)?(?:نصف|نص)\s+(?:ال)?(?:ثاني|تاني)(?!\w)|(?<!\w)second\s+half(?!\w)", 7, 6))]
_LAST_YEAR = re.compile(r"(?:ال)?(?:سنه|عام)\s+(?:الماضي|الماضيه|السابق|السابقه|الفائت|الفائته|اللي\s+(?:فاتت|فات|راحت|راح))(?!\w)|(?<!\w)last\s+year")
_THIS_YEAR = re.compile(r"(?:هذه|هذي|هاذي|هذا|هاذا)\s+(?:السنه|العام)|هالسنه|السنادي|(?:السنه|العام)\s+(?:دي|ده|هذي|ذي|هذا|الحالي|الحاليه|الجاري|الجاريه)(?!\w)|(?<!\w)this\s+year")
_OPEN = {"قبل": "before_period", "before": "before_period", "بعد": "after_period", "after": "after_period",
         "حتي": "through_period", "لحد": "through_period", "لغايه": "through_period", "until": "through_period", "till": "through_period",
         "منذ": "from_period", "since": "from_period"}
_NOW = re.compile(r"\s*(?:ل|لحد|لغايه|حتي|الي|to|until)\s*(?:الان|دلوقتي|دلوقت|الحين|اليوم|النهارده|now|today)(?!\w)")
_UNCERTAIN = {"بدايه", "نهايه", "اول", "اخر", "مطلع", "اواخر", "منتصف", "نص", "غير", "مش", "مو", "عدا", "الا", "ماعدا", "except", "not"}
_HIJRI = re.compile(r"هجري|(?<!\w)هـ|\d\s*ه(?!\w)|(?<!\d)14\d{2}(?!\d)")


_COMPARISON = re.compile(r"(?<!\w)(?:قارن\w*|مقارنه|الفرق|compare|comparison|versus|vs)(?!\w)")
_JOINED = re.compile(r"\s*(?:و|او|and|or|[,،&])?\s*(?:(?:في|in)\s+)?")


def _number(word):
    return int(word) if word.isdigit() else _SPELLED.get(word) or _MONTHS[word]


def _month_of(match, index="1"):
    groups = match.groupdict()
    word = groups.get("n" + index) or groups.get("a" + index) or groups.get("e" + index)
    year = groups.get("y" + index)
    return _number(word), int(year) if year else None


def _english_needs_context(match, text):
    """«documents that may …» is no month: a bare English name counts after a preposition or with a year."""
    return (match.groupdict().get("e1") and not match.groupdict().get("y1") and
            not re.search(r"(?:in|during|of|from|since|before|after|until|till|for|by|شهر|في|من)\s+$", text[:match.start("e1")]))


_NAMED_SCOPE = re.compile(r"(?:مجلد|فولدر|دوسيه|folder|اسمه|اسمها|باسم|بعنوان|عنوانه|named|called|titled)\s+(?:(?!(?:في|تم|اللي|التي|خلال|شهر|in)\s)\S+\s+){0,3}$")


def _is_period(match, text):
    """Not a month inside a name («مجلد تقارير سبتمبر») and not the English verb «may»."""
    return not _NAMED_SCOPE.search(text[:match.start()]) and not _english_needs_context(match, text)


_NEXT_NUMBER = re.compile(r"((?:شهر|month)\s*(?:" + _NUMBER + r"))(\s*(?:و|او|and|or|[,،&])\s*)(?=" + _NUMBER +
                          r"\s*(?:$|[?؟.,،&]|و|او\s|and\s|or\s|من\s|في\s|سن|عام|هذ|ال|20\d\d))")


def _text(question):
    """The normalized question with «شهر» written before each month number of a list: «شهري 9 و10»، «شهر 9، 10»."""
    text = re.sub(r"(?<!\w)([وفبل]{0,2})(?:شهري|شهور|اشهر|months)\s+(?=" + _NUMBER + ")", r"\1شهر ", normalize_arabic(question))
    while True:
        spelled = _NEXT_NUMBER.sub(r"\1\2شهر ", text)
        if spelled == text:
            return text
        text = spelled


def month_numbers(question):
    """Every month number the question writes, certain period or not."""
    text = _text(question)
    found = {_month_of(m)[0] for m in _ONE.finditer(text) if _is_period(m, text)}
    for pattern in (_RANGE, _BETWEEN):
        for match in pattern.finditer(text):
            if not _NAMED_SCOPE.search(text[:match.start()]):
                found |= {_month_of(match)[0], _month_of(match, "2")[0]}
    found |= {int(m.group(1)) for m in _NUMERIC.finditer(text)}
    for pattern, first, length in _PARTS:
        if pattern.search(text):
            found |= set(range(first, first + length))
    return found


def _year_for(first_month, text, today):
    """The year of a month written without one: named elsewhere in the question, else the latest that has started."""
    years = {int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", text)}
    if len(years) == 1:
        return years.pop()
    if years:
        return None
    if _LAST_YEAR.search(text):
        return today.year - 1
    if _THIS_YEAR.search(text) or first_month <= today.month:
        return today.year
    return today.year - 1


_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DAYS = re.compile(r"(?<!\w)(?:[وف]?(?:من|بين)\s+)(?:يوم\s+)?(?P<d1>\d{1,2})(?:\s+(?:(?P<m1>" + _NAMES + r")|شهر\s+(?P<n1>\d{1,2}))(?:\s+(?P<y1>20\d{2}))?)?\s+"
                   r"(?:الي|حتي|لين|لغايه|لحد|و|ل)\s*(?:يوم\s+)?(?P<d2>\d{1,2})\s+(?:(?P<m2>" + _NAMES + r")|شهر\s+(?P<n2>\d{1,2}))(?:\s+(?P<y2>20\d{2}))?(?!\w)")


def day_range(question, today):
    """(first day, last day) of «من 5 إلى 10 ديسمبر» and «بين 1 نوفمبر و 15 نوفمبر», or None: the first was read as its last
    day alone (2026-12-31)."""
    text = _text(question)
    matches = list(_DAYS.finditer(text))
    if len(matches) != 1 or not today:
        return None
    match, now = matches[0], date.fromisoformat(today[:10]) if isinstance(today, str) else today
    month2 = _MONTHS[match.group("m2")] if match.group("m2") else int(match.group("n2"))
    month1 = _MONTHS[match.group("m1")] if match.group("m1") else int(match.group("n1")) if match.group("n1") else month2
    try:
        year2 = int(match.group("y2")) if match.group("y2") else now.year if date(now.year, month1, int(match.group("d1"))) <= now else now.year - 1
        year1 = int(match.group("y1")) if match.group("y1") else year2 if month1 <= month2 else year2 - 1
        first, last = date(year1, month1, int(match.group("d1"))), date(year2, month2, int(match.group("d2")))
    except ValueError:
        return None
    return (first, last) if first <= last else None


_WEEK_OF = re.compile(r"(?<!\w)(?:في|خلال)?\s*(?:(?P<first>اول|اخر)\s+(?:(?P<days>\d{1,2}|ثلاث|اربع|خمس|سبع|عشر)\s+(?:ايام|يوم)|اسبوع)|الاسبوع\s+(?P<order>الاول|الثاني|الثالث|الرابع|الاخير))\s+(?:(?:في|من|ب)\s+)?(?=\w)")
_WEEKS = {"الاول": 0, "الثاني": 1, "الثالث": 2, "الرابع": 3}
_COUNTED = {"ثلاث": 3, "اربع": 4, "خمس": 5, "سبع": 7, "عشر": 10}


def part_of_month(question, today):
    """(first day, last day) of «أول أسبوع في ديسمبر», «آخر 10 أيام من نوفمبر», «الأسبوع الثاني من شهر 9», or None: the
    whole month was counted (2026-12-31). A week here is seven days from the first, or up to the last, day of the month."""
    text = _text(question)
    match = _WEEK_OF.search(text)
    if not match or not today:
        return None
    day = date.fromisoformat(today[:10]) if isinstance(today, str) else today
    rest = text[match.end():]
    if re.match(r"(?:هالشهر|هذا\s+الشهر|الشهر(?:\s+(?:ده|دا|هذا|الحالي))?(?!\s+(?:الماضي|اللي|السابق|الفايت)))(?!\w)", rest):
        year, month = day.year, day.month
    elif re.match(r"الشهر\s+(?:الماضي|السابق|الفايت|اللي\s+(?:فات|راح|طاف))(?!\w)", rest):
        year, month = (day.year, day.month - 1) if day.month > 1 else (day.year - 1, 12)
    else:
        span = month_span(rest, today)
        if not span or len(span) != 1 or span[0][0] != "in_period" or span[0][1].get("day") or not _ONE.match(rest) and not _NUMERIC.match(rest):
            return None
        year, month = span[0][1]["year"], span[0][1]["month"]
    length = monthrange(year, month)[1]
    order = match.group("order")
    size = int(match.group("days")) if (match.group("days") or "").isdigit() else _COUNTED.get(match.group("days"), 7)
    if order in _WEEKS:
        first = 7 * _WEEKS[order] + 1
    else:
        first = 1 if match.group("first") == "اول" else length - size + 1
    if not 1 <= first <= length:
        return None
    return date(year, month, first), date(year, month, min(first + size - 1, length))


_YEARS = r"(?:(?:سنه|عام|سنوات|اعوام|سنتي|عامي|years?)\s+)?((?:19|20)\d{2})(?![\d/.-])"
_YEAR_LIST = re.compile(r"(?<![\w/.-])(?P<lead>(?:[وفب]?(?:في|خلال|سنه|عام|سنوات|اعوام|سنتي|عامي)|بين|من|in|during|between|from|of)\s+)?" + _YEARS +
                        r"((?:\s*(?:الي|لحد|لغايه|حتي|لين|to|till|until|through|و|او|and|or|[,،&-])\s*(?:(?:في|in)\s+)?" + _YEARS + r")+)(?!\w)")
_DATED_NOUN = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:وثائق|وثايق|وثيقه|ملفات|مستندات|معاملات|documents|files)\s+$")


def several_periods(text, today):
    """[(operator, period)] of two or more whole days, months or years said side by side, or None: «اليوم وأمس», «سنة 2024
    أو 2025», «هالشهر والشهر الماضي» are either one, as «شهر 9 وشهر 11» is; «بين 2022 و2025», «من 2022 لين 2025» are every
    year between. Only the first day was searched, or no year at all (2026-12-31). Weeks and mixed kinds: the planner."""
    if _COMPARISON.search(text):
        return None
    lists = list(_YEAR_LIST.finditer(text))
    if len(lists) == 1 and len(re.findall(r"(?<!\d)\d{4}(?!\d)", text)) == len(re.findall(r"\d{4}", lists[0].group(0))):
        match, years = lists[0], [int(year) for year in re.findall(r"\d{4}", lists[0].group(0))]
        before, lead = text[:match.start()], (match.group("lead") or "").strip()
        ranged = lead in ("من", "from", "بين", "between")
        joined = re.search(r"(?:الي|لحد|لغايه|حتي|لين|to|till|until|through|-)", match.group(3))
        said = lead or re.match(r"(?:سنه|عام|سنوات|اعوام|سنتي|عامي|years?)\s", match.group(0)) or _DATED_NOUN.search(before) or re.search(
            r"(?:" + _CREATED_WORDS.pattern + "|" + _MODIFIED_WORDS.pattern + r")\w*\s+$", before)
        if not said or _preceded(before, len(before)) in {*_OPEN, *_UNCERTAIN}:
            return None
        if ranged or joined:
            return [("from_period", {"year": years[0]}), ("through_period", {"year": years[1]})] if len(years) == 2 and years[0] < years[1] and (
                joined or lead in ("بين", "between")) else None
        return [("in_period", {"year": year}) for year in dict.fromkeys(years)]
    found, rest = [], text
    for unit, offset, pattern in _PHRASES:
        for match in re.finditer(pattern, rest):
            if unit == "week" or _after_range_word(rest, match.start()) or _preceded(rest, match.start()) in {*_OPEN, *_UNCERTAIN, "من", "from", "بين", "between"}:
                return None
            start = match.start() + len(re.match(r"\s*(?:و(?!\w*ثا))?", match.group(0)).group(0))
            found.append((start, match.end(), unit, offset))
        rest = re.sub(pattern, lambda m: " " * len(m.group(0)), rest)
    found.sort()
    if len({(unit, offset) for _, _, unit, offset in found}) < 2 or len(found) > 4 or not all(
            _JOINED.fullmatch(text[a[1]:b[0]]) for a, b in zip(found, found[1:])):
        return None
    periods = []
    for _, _, unit, offset in found:
        first = period_bounds(unit, offset, today)[0]
        periods.append(("in_period", dict([("year", first.year), ("month", first.month), ("day", first.day)][:{"year": 1, "month": 2, "day": 3}[unit]])))
    return [period for at, period in enumerate(periods) if period not in periods[:at]]


def month_span(question, today):
    """[(operator, period)] for the one month, month range or quarter the question names, or None.
    Two or more in_period entries are alternatives («شهر 9 وشهر 11»); other operators bound one range."""
    if not today:
        return None
    today = date.fromisoformat(today[:10]) if isinstance(today, str) else today
    text = _text(question)
    if _HIJRI.search(text) or explicit_day(question) is not None:
        return None
    if _COMPARISON.search(text) and len(month_numbers(question)) > 1:
        return None  # «قارن بين شهر 6 وشهر 9»: two results side by side, not one selection.
    ranges = [m for pattern in (_RANGE, _BETWEEN) for m in pattern.finditer(text) if not _NAMED_SCOPE.search(text[:m.start()])]
    if ranges:
        if len(ranges) != 1 or len(list(_ONE.finditer(text))) > 2 or _preceded(text, ranges[0].start()) in _UNCERTAIN:
            return None
        (first, first_year), (last, last_year) = _month_of(ranges[0]), _month_of(ranges[0], "2")
        if last_year is None:
            last_year = first_year if first_year and first <= last else first_year + 1 if first_year else None
        if last_year is None:
            # «من شهر 11 لشهر 2» crosses the year: it ends in the latest February that has started.
            last_year = _year_for(first if first <= last else last, text, today)
        if last_year is None:
            return None
        if first_year is None:
            first_year = last_year if first <= last else last_year - 1
        if (first_year, first) > (last_year, last):
            return None
        return [("from_period", {"year": first_year, "month": first}), ("through_period", {"year": last_year, "month": last})]
    parts = [(first, length) for pattern, first, length in _PARTS if pattern.search(text)]
    singles = [m for m in _ONE.finditer(text) if _is_period(m, text)]
    numeric = [m for m in _NUMERIC.finditer(text) if not any(s.start() <= m.start() < s.end() for s in singles)]
    if not parts and not singles and not numeric:
        return several_periods(text, today)
    if parts:
        year = _year_for(parts[0][0], text, today) if len(parts) == 1 and not singles and not numeric else None
        first, length = parts[0]
        return None if year is None else [("from_period", {"year": year, "month": first}),
                                          ("through_period", {"year": year, "month": first + length - 1})]
    if len(singles) > 1 and not numeric and _preceded(text, singles[0].start()) not in {*_OPEN, *_UNCERTAIN, "من", "from"}:
        if not all(_JOINED.fullmatch(text[a.end():b.start()]) for a, b in zip(singles, singles[1:])):
            return None
        if re.search(r"\d\s+(?:من\s+)?$", text[:singles[0].start()]):
            return None  # «15 سبتمبر و20 أكتوبر»
        periods = []
        for match in singles:
            month, year = _month_of(match)
            year = year or _year_for(month, text, today)
            if year is None:
                return None
            periods.append(("in_period", {"year": year, "month": month}))
        return periods
    if len(singles) + len(numeric) != 1:
        return None
    if singles:
        match = singles[0]
        month, year = _month_of(match)
    else:
        match = numeric[0]
        month, year = int(match.group(1)), int(match.group(2))
    year = year or _year_for(month, text, today)
    if year is None:
        return None
    period = {"year": year, "month": month}
    before = text[:match.start()]
    # «15 سبتمبر»، «يوم 15 من شهر 9»: one day of that month.
    day = re.search(r"(?<![\d/.-])([12]\d|3[01]|0?[1-9])\s+(?:من\s+|of\s+)?$", before)
    if day:
        try:
            date(year, month, int(day.group(1)))
        except ValueError:
            return None
        before, period = before[:day.start()], {**period, "day": int(day.group(1))}
        before = re.sub(r"(?<!\w)(?:يوم|بتاريخ|في|on)\s+$", "", before)
    word = _preceded(before, len(before))
    if word in _UNCERTAIN:
        return None
    if word in ("من", "from"):
        # «من شهر 9 لحد دلوقتي» is a start. «من شهر 9» alone may also mean "of": left to the planner.
        return [("from_period", period)] if _NOW.match(text[match.end():]) else None
    prefix = match.groupdict().get("prefix") or ""
    if "ل" in prefix:
        return None
    return [(_OPEN.get(word, "in_period"), period)]


def _preceded(text, position):
    words = text[:position].split()
    if not words:
        return None
    word = words[-1]
    if word in ("في", "خلال", "in", "during") and len(words) > 1 and words[-2] in _UNCERTAIN:
        word = words[-2]  # «مش في شهر 9»
    return word if word in _OPEN or word in _UNCERTAIN or word in ("من", "from") else word.lstrip("وف")


def states_period(question, today):
    """True when the question limits its answer to a time the backend can recognise. An answer without any date
    condition is then wrong, whatever the model or the reviewer said."""
    return bool(month_numbers(question) or relative_period(question) or fixed_named_period(question) or explicit_day(question) or month_span(question, today)
                or (today and (period_start(question, today) or older_than_day(question, today) or as_of_day(question, today))))
