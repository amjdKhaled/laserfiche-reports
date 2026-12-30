"""Breakdowns the planner answered with a plain count or list.

qwen3:8b planned «كم عدد الوثائق حسب القالب؟», «how many documents per template?», «عدد الوثائق المؤرشفة حسب القالب»
and «كم عدد الوثائق التي أنشئت في كل شهر؟» as one total or a document list (2026-12-05). A count question with
«حسب/لكل/كل/per/by» before «القالب» or a time unit asks for one count per group. A template named after the cue
(«حسب قالب القرار») is a filter, a month or year after the unit («حسب شهر أكتوبر») is a period, and «مرتبة حسب»
is a sort: those stay as planned.
"""
import re

from calendar_grounding import _MONTHS, normalize_arabic, period_field
from catalog_grounding import mentioned_templates

_COUNT = re.compile(r"(?<!\w)(?:[وف]?كم|[وفب]?(?:ال)?(?:عدد|اعداد|احصائيه|احصائيات|احصاء|توزيع|توزيعات|نسبه|نسب|متوسط|معدل|مجموع|اجمالي)|[وف]?(?:وزع|قسم|صنف|جمع|اجمع|فصل|اعرض|وري|ورني)(?:ها|هم)|(?:وزع|وزعلي|صنف|صنفلي)|"
                    r"count|distribution|breakdown|counts|how\s+many|number\s+of|totals?|average)(?!\w)")
_SORTED = re.compile(r"(?<!\w)(?:مرتب\w*|رتب\w*|ترتيب|sort\w*|order\w*)\s+(?:\S+\s+)?(?:حسب|بحسب|علي|by)(?!\w)")
_CUE = r"(?:حسب|بحسب|لكل|كل|per|by|for\s+each|each|every)"
_TEMPLATE = re.compile(r"(?<!\w)" + _CUE + r"\s+(?:ال)?(?:قالب|قوالب|تمبلت|تمبليت|تيمبلت|template|templates)(?!\w)")
_UNIT_WORDS = {"يوم": "day", "اسبوع": "week", "شهر": "month", "سنه": "year", "عام": "year",
               "day": "day", "week": "week", "month": "month", "year": "year"}
_UNIT = re.compile(r"(?<!\w)" + _CUE + r"\s+(?:ال)?(يوم|اسبوع|شهر|سنه|عام|day|week|month|year)(?!\w)")
# «وزع الوثائق السرية على الأشهر» was grouped by the field «Date» (2026-12-31).
_UNITS = re.compile(r"(?<!\w)(?:علي|حسب|بحسب)\s+ال(ايام|اسابيع|اشهر|شهور|سنوات|سنين|اعوام)(?!\w)")
_UNIT_PLURALS = {"ايام": "day", "اسابيع": "week", "اشهر": "month", "شهور": "month", "سنوات": "year", "سنين": "year", "اعوام": "year"}
_ADVERBS = {"يوميا": "day", "اسبوعيا": "week", "شهريا": "month", "سنويا": "year",
            "daily": "day", "weekly": "week", "monthly": "month", "yearly": "year", "annually": "year"}
# «مين أكثر واحد رفع وثائق؟» came back as a plain list, twice (2026-12-30): it asks for the documents of each creator.
_MADE = r"(?:رفع|يرفع|بيرفع|اضاف|يضيف|بيضيف|ضاف|انشا|ينشي|سجل|دخل|يدخل|بيدخل|حمل|عمل|سوي|uploaded|created|added)"
_CREATOR = re.compile(r"(?<!\w)(?:مين|من|منو|who)\s+(?:هو\s+)?(?:(?:اكثر|اكتر|اقل|most|least)\s+(?:(?:واحد|شخص|موظف|مستخدم|حد|احد)\s+)?(?:(?:اللي|الذي)\s+)?" + _MADE + r"(?!\w)|" +
                      r"(?:(?:اللي|الذي)\s+)?" + _MADE + r"\s+(?:(?:ال)?(?:وثائق|ملفات|مستندات|عدد|the|documents|files)\s+)*(?:اكثر|اكتر|اقل|most|least)(?!\w))|" +
                      r"(?<!\w)(?:اكثر|اكتر|اقل)\s+(?:واحد|شخص|موظف|مستخدم)\s+(?:(?:اللي|الذي)\s+)?" + _MADE + r"(?!\w)|" +
                      r"(?<!\w)" + _CUE + r"\s+(?:ال)?(?:منشئ|منشي|مستخدم|creator|user)(?!\w)|"
                      r"(?<!\w)" + _MADE + r"(?:ها|ه|هم)?\s+كل\s+(?:موظف|واحد|شخص|حد)(?!\w)|(?<!\w)كل\s+(?:موظف|واحد|شخص|حد)\s+" + _MADE + r"(?!\w)")
# «كم طلب إجازة لكل موظف؟» was one total (2026-12-30).
_EMPLOYEE = re.compile(r"(?<!\w)" + _CUE + r"\s+(?:ال)?(?:موظف|موظفين)(?!\w)")
# «أكثر موظف عنده معاملات مرفوضة» was a list of the rejected ones (2026-12-31).
_TOP_EMPLOYEE = re.compile(r"(?<!\w)(?:اكثر|اكتر|اقل)\s+(?:ال)?(?:موظف|موظفين)(?!\w)")
# «أي شهر انضاف فيه أكثر وثائق؟» was a list of the year (2026-12-31).
_TOP_PERIOD = re.compile(r"(?:^|(?<!\w)(?:في|ب))\s*(?:اي|وش|ايش|انهي|شو|ما\s+هو|which|what)\s+(?:(?:اكثر|اكتر|اقل)\s+)?(?:ال)?(يوم|اسبوع|شهر|سنه|عام|day|week|month|year)(?!\w)(?=.*(?:اكثر|اكتر|اقل|most|least))|"
                         r"(?:^|(?<!\w)(?:وش|ايش|شو|ما))\s*(?:اكثر|اكتر|اقل)\s+(يوم|اسبوع|شهر|سنه|عام)(?!\w)")
_MOST_USED = r"(?:تكرار|استخدام|شيوع|انتشار|استعمال|ورود|وجود)\w*"
# «وش أكثر قالب مستخدم؟»: a list of every document came back twice (2026-12-30).
_TOP_TEMPLATE = re.compile(r"(?<!\w)(?:اكثر|اكتر|اقل|most|least)\s+(?:ال)?(?:قالب|القوالب|قوالب|تمبلت|تمبليت|used\s+template|template)(?!\w)|"
                           r"(?<!\w)(?:ال)?(?:قالب|قوالب|تمبلت)\s+(?:ال)?(?:اكثر|اكتر|اقل)\s+" + _MOST_USED)
# «وش أكثر أولوية متكررة؟» asks for the documents of each priority; «الوثائق الأكثر أولوية» does not.
_TOP = re.compile(r"(?:^|(?<!\w)(?:وش|ايش|شو|ايه|ما|ماهي|ماهو|هي|هو|اي|what))\s*(اكثر|اكتر|اقل)(?!\w)")
_TOP_AFTER = re.compile(r"(?<!\w)(?:ال)?(اكثر|اكتر|اقل)\s+" + _MOST_USED)
_PAGES = r"\s+(?:(?:ال)?عدد\s+|number\s+of\s+)?(?:ال)?(?:صفحات|pages?)(?!\w)"
_HOW_MANY_PAGES = re.compile(r"^(?:\S+\s+){0,2}?(?:[وف]?كم\s+(?:عدد\s+)?(?:ال)?(?:صفحه|صفحات)|how\s+many\s+pages)(?!\w)")
_AGGREGATES = (("sum", r"(?:[وب]?(?:ال)?(?:اجمالي|مجموع)|total|sum\s+of)"), ("average", r"(?:[وب]?(?:ال)?(?:متوسط|معدل)|average)"))
# «حسب شهر أكتوبر»، «لكل سنة 2026»: a period, not a breakdown.
_PERIOD_AFTER = re.compile(r"\s+(?:" + "|".join(_MONTHS) + r"|\d)")


def breakdown_dimensions(question, catalog):
    """[{"field": "template"}] and/or [{"field": created|modified, "bucket": unit}] for the breakdown a count
    question asks for, or [] when it asks for none or the wording is unclear."""
    text = normalize_arabic(question).lower()
    if _CREATOR.search(text) and not _SORTED.search(text):
        return [{"field": "creator"}]
    if _TOP_TEMPLATE.search(text) and not mentioned_templates(question, catalog):
        return [{"field": "template"}]
    if top := top_field(question, catalog):
        return [{"field": top[0]}]
    if (period := _TOP_PERIOD.search(text)) and not _SORTED.search(text):
        return [{"field": period_field(question) or "created", "bucket": _UNIT_WORDS[period.group(1) or period.group(2)]}]
    if _TOP_EMPLOYEE.search(text) and not _SORTED.search(text):
        return [{"field": name} for name in employee_fields(catalog)]
    if not _COUNT.search(text) or _SORTED.search(text):
        return []
    found = []
    if _TEMPLATE.search(text) and not mentioned_templates(question, catalog):
        found.append({"field": "template"})
    units = {_UNIT_WORDS[m.group(1)] for m in _UNIT.finditer(text) if not _PERIOD_AFTER.match(text, m.end())}
    units |= {unit for word, unit in _ADVERBS.items() if re.search(r"(?<!\w)[وف]?" + word + r"(?!\w)", text)}
    units |= {_UNIT_PLURALS[m.group(1)] for m in _UNITS.finditer(text)}
    if len(units) > 1:
        return []
    if units:
        found.append({"field": period_field(question) or "created", "bucket": units.pop()})
    if not found and (field := _named_list_field(text, catalog)):
        found.append({"field": field})
    if not found and _EMPLOYEE.search(text):
        found += [{"field": name} for name in employee_fields(catalog)]
    return found


def employee_fields(catalog):
    """The fields «اسم الموظف» that hold values: this repository keeps leave requests in «اسم_الموظف» and assets in the List
    of the same name, so both are shown side by side instead of guessing one."""
    fields = [f for f in catalog.get("fields") or [] if re.sub(r"[_\s]+", " ", normalize_arabic(f["name"])).strip() == "اسم الموظف"]
    lists = [f["name"] for f in fields if (f.get("fieldType") or "").lower() == "list"]
    return lists + [f["name"] for f in fields if f["name"] not in lists and (catalog.get("fieldSamples") or {}).get(f["name"])]


def top_field(question, catalog):
    """(List field, "desc" or "asc") for «وش أكثر أولوية متكررة؟» and «وش الأولوية الأكثر تكرارًا؟», else None."""
    text = normalize_arabic(question).lower()
    if _SORTED.search(text):
        return None
    if (match := _TOP.search(text)) and (field := _named_list_field(text, catalog, [match.end()])):
        return field, "asc" if match.group(1) == "اقل" else "desc"
    if (match := _TOP_AFTER.search(text)) and (field := _named_list_field(text, catalog, [match.start()], before=True)):
        return field, "asc" if match.group(1) == "اقل" else "desc"
    return None


_GROUPS = re.compile(r"(?<!\w)[وب]?(?:ال)?(?:حسب|بحسب|لكل|توزيع|توزيعات|وزع|وزعها|وزعهم|قسم|قسمها|صنف|صنفها|قارن|مقارنه|نسبه|نسب|معدل|متوسط|مجموع|اجمالي|احصائيه|"
                     r"احصائيات|تحليل|لوحه|by|per|each|every|distribution|breakdown|statistics|compare|average|total|sum)(?!\w)|(?<!\w)(?:في\s+)?كل\s+(?:ال)?(?:يوم|اسبوع|شهر|سنه|عام|اداره|قالب)(?!\w)|"
                     r"(?<!\w)(?:يوميا|اسبوعيا|شهريا|سنويا|daily|weekly|monthly|yearly)(?!\w)")


def asks_for_groups(question):
    """Whether any word of the question asks for a count per group, a total or an average."""
    text = normalize_arabic(question).lower()
    return bool(_GROUPS.search(text) or _CREATOR.search(text) or _TOP_TEMPLATE.search(text) or re.search(r"(?<!\w)(?:اكثر|اكتر|اقل|اعلي|most|least|top)(?!\w)", text))


def stated_aggregate(question, catalog):
    """{"function", "field"} of the total or average of a number field the question names in full, or None: «إجمالي عدد
    أيام الإجازة» was answered with the number of documents (2026-12-30). Pages are left to the planner: the repository
    has its own page count beside a field of that name. «متوسط عدد صفحات الوثائق» was answered with the number of documents
    (2026-12-30): the repository's own page count, unless the question says «حقل»."""
    text = normalize_arabic(question).lower()
    if "حقل" not in text:
        for function, cue in _AGGREGATES:
            if re.search(r"(?<!\w)" + cue + _PAGES, text):
                return {"function": function, "field": "pageCount"}
        if _HOW_MANY_PAGES.search(text):
            return {"function": "sum", "field": "pageCount"}
    found = {}
    bare_word = lambda word: re.sub(r"(?<=\w{3})(?:ات|ه)$", "", re.sub(r"^ال(?=\w{3})", "", word))
    for field in catalog.get("fields") or []:
        name = normalize_arabic(field["name"]).lower().replace("*", "").strip()
        if (field.get("fieldType") or "").lower() not in ("number", "integer", "longinteger", "shortinteger", "currency") or len(name) < 4 or "صفحات" in name:
            continue
        bare = name[2:] if name.startswith("ال") else name
        for function, cue in _AGGREGATES:
            if re.search(r"(?<!\w)" + cue + r"\s+(?:(?:قيمه|قيم)\s+)?(?:حقل\s+)?(?:ال)?" + re.escape(bare) + r"(?!\w)", text):
                found[(function, field["name"])] = len(bare)
                continue
            # «مجموع أيام الإجازات» is «عدد أيام الإجازة»: the words after the cue, without «عدد» and in the plural.
            wanted = [bare_word(word) for word in re.findall(r"\w+", name) if word not in ("عدد", "العدد")]
            for match in re.finditer(r"(?<!\w)" + cue + r"(?!\w)", text) if wanted and "عدد" in name else ():
                after = [bare_word(word) for word in re.findall(r"\w+", text[match.end():]) if word not in ("عدد", "العدد")]
                if after[:len(wanted)] == wanted:
                    found[(function, field["name"])] = len(" ".join(wanted))
    best = [key for key, size in found.items() if size == max(found.values())]
    return {"function": best[0][0], "field": best[0][1]} if len(best) == 1 else None


_LEVELS = {"مستوي", "مستويات", "درجه", "درجات", "قيم", "قيمه", "حقل", "خانه"}
_BROKEN_PLURALS = {"انواع": "نوع", "وثائق": "وثيقه", "وثايق": "وثيقه", "دول": "دوله", "اسماء": "اسم", "ملفات": "ملف"}


def base_word(word):
    """The word without «ال», its preposition and its plural or feminine ending: «المعاملات» and «معاملة» are one."""
    word = re.sub(r"^(?:[وفبل]?ال|لل)(?=\w{3})", "", word)
    return re.sub(r"(?<=\w{3})(?:ات|ين|ه)$", "", _BROKEN_PLURALS.get(word, word))


def _named_list_field(text, catalog, places=None, before=False):
    """The one List field named right after «حسب/بحسب/by»: «عدد الوثائق حسب السرية» came back as a search for secret
    documents (2026-12-20), «توزيع حالات المعاملات» as two fields (2026-12-30). Two fields with the same name («الإدارة»،
    «الادارة») are no single answer. places are positions of the text to look at instead, before them when told so."""
    words = list(re.finditer(r"\w+", text))
    bases = [base_word(word.group(0)) for word in words]
    if places is None:
        cue = r"(?<!\w)[وب]?(?:حسب|بحسب|لكل|by|per|(?:ال)?توزيع|(?:ال)?توزيعات" + (r"|علي" if re.search(r"(?<!\w)(?:ال)?(?:توزيع|وزع)", text) else "") + r")(?!\w)"
        places = [match.end() for match in re.finditer(cue, text)]
    starts = set()
    for place in places:
        at = next((i for i, word in enumerate(words) if word.start() >= place), len(words))
        starts.add(at)
        if not before and at < len(words) and words[at].group(0) in _LEVELS:
            # «حسب مستوى السرية» is «حسب السرية».
            starts.add(at + 1)
    hits = {}
    for field in catalog.get("fields") or []:
        listed = (field.get("fieldType") or "").lower() == "list"
        own = [base_word(word) for word in re.findall(r"\w+", normalize_arabic(field["name"]).lower())]
        if not listed:
            # «لكل نوع إجازة»: a text field named in full (2026-12-31).
            if (field.get("fieldType") or "").lower() == "string" and len(own) == 2 and own[0] in ("نوع", "سبب", "حاله") and not before and any(bases[at:at + 2] == own for at in starts):
                hits.setdefault(" ".join(own), set()).add(field["name"])
            continue
        if len("".join(own)) < 3:
            continue
        # «لكل تصنيف رئيسي» is «التصنيف الرئيسي للوثيقة»: the first two words of the name or more.
        for size in range(len(own), min(len(own), 2) - 1, -1):
            if any(bases[at - size:at] == own[:size] if before and at >= size else not before and bases[at:at + size] == own[:size] for at in starts):
                hits.setdefault(" ".join(own[:size]), set()).add(field["name"])
                break
    if not hits and not before:
        # «وزع المعاملات حسب الحالة» is «حالة المعاملة» (2026-12-31): the field of the documents the question is about.
        for field in catalog.get("fields") or []:
            own = [base_word(word) for word in re.findall(r"\w+", normalize_arabic(field["name"]).lower())]
            if (field.get("fieldType") or "").lower() == "list" and len(own) == 2 and own[0] in ("حال", "نوع") and own[1] in bases and any(bases[at:at + 1] == own[:1] for at in starts):
                hits.setdefault("", set()).add(field["name"])
    if not hits:
        return None
    names = hits[max(hits, key=len)]
    if len(names) > 1 and all("ادار" in normalize_arabic(name) for name in names):
        # «كم وثيقة لكل إدارة؟»: this repository writes it «الإدارة» and «الادارة»; the document's department is the one
        # that owns it. The title says which field was used (2026-12-31).
        names = {f["name"] for f in catalog.get("fields") or [] if re.search(r"ادار\w*\s+(?:ال)?مالك", normalize_arabic(f["name"])) and (f.get("fieldType") or "").lower() == "list"} or names
    return next(iter(names)) if len(names) == 1 else None


def bare_department(question):
    """Whether the question groups by «إدارة» without saying which one."""
    return bool(re.search(r"(?<!\w)(?:" + _CUE[3:-1] + r"|اكثر|اكتر|اقل)\s+(?:ال)?(?:اداره|ادارات|قسم|department)(?!\w)(?!\s+(?:ال)?(?:مالك|مختص))", normalize_arabic(question).lower()))


def top_period(question):
    return bool(_TOP_PERIOD.search(normalize_arabic(question).lower()))


def top_direction(question, catalog):
    """"desc" or "asc" when the question asks for the group with the most or the fewest documents, else None."""
    text = normalize_arabic(question).lower()
    most = re.search(r"(?<!\w)(?:ال)?(?:(اكثر|اكتر|most)|(?:اقل|least))(?!\w)", text)
    if not most or _SORTED.search(text):
        return None
    if not (_CREATOR.search(text) or _TOP_PERIOD.search(text) or _TOP_EMPLOYEE.search(text) or _TOP_TEMPLATE.search(text) and not mentioned_templates(question, catalog) or top_field(question, catalog)):
        return None
    return "desc" if most.group(1) else "asc"


# A count question opens with its count word, after at most two polite words: «كم عدد الوثائق في المستودع؟»,
# «اعطيني عدد الوثائق المؤرشفة», «how many documents are under action?». «من كم يوم» (a few days ago) and
# «الوثائق اللي عدد صفحاتها …» do not open with one.
_COUNT_OPENING = re.compile(r"^(?:\S+\s+){0,2}?(?:[وف]?كم|[وف]?(?:ما\s+(?:هو\s+)?)?عدد|how\s+many|what\s+is\s+the\s+number\s+of|"
                            r"number\s+of|count(?:\s+the)?)(?!\w)(?!\s+(?:ال)?(?:صفح\w*|pages?)(?!\w))")
# Words asking to see the documents too: «كم وثيقة … واعرضها», «how many … and list them».
_LIST_WORDS = re.compile(r"(?<!\w)[وف]?(?:اعرض\w*|عرض|وريني|ورني|ورينا|اظهر\w*|طلع\w*|قائمه|قايمه|اسماء|اسامي|جدول|تفاصيل|تقرير|"
                         r"list\w*|show\w*|display\w*|names?|table|details|report)(?!\w)")


def count_only_question(question):
    """True for a question asking for one total and nothing else: «كم عدد الوثائق في المستودع؟» is the count card with
    its «عرض الوثائق» button (decided 2026-10-29), but qwen3:8b planned it once in two runs as a list (2026-12-06)."""
    text = normalize_arabic(question).lower().strip()
    return bool(_COUNT_OPENING.search(text)) and not _LIST_WORDS.search(text) and not _SORTED.search(text)
