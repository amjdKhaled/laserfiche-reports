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

_COUNT = re.compile(r"(?<!\w)(?:[وف]?كم|[وفب]?(?:ال)?(?:عدد|اعداد|احصائيه|احصائيات|احصاء)|count|counts|how\s+many|number\s+of|totals?)(?!\w)")
_SORTED = re.compile(r"(?<!\w)(?:مرتب\w*|رتب\w*|ترتيب|sort\w*|order\w*)\s+(?:\S+\s+)?(?:حسب|بحسب|علي|by)(?!\w)")
_CUE = r"(?:حسب|بحسب|لكل|كل|per|by|for\s+each|each|every)"
_TEMPLATE = re.compile(r"(?<!\w)" + _CUE + r"\s+(?:ال)?(?:قالب|قوالب|تمبلت|تمبليت|تيمبلت|template|templates)(?!\w)")
_UNIT_WORDS = {"يوم": "day", "اسبوع": "week", "شهر": "month", "سنه": "year", "عام": "year",
               "day": "day", "week": "week", "month": "month", "year": "year"}
_UNIT = re.compile(r"(?<!\w)" + _CUE + r"\s+(?:ال)?(يوم|اسبوع|شهر|سنه|عام|day|week|month|year)(?!\w)")
_ADVERBS = {"يوميا": "day", "اسبوعيا": "week", "شهريا": "month", "سنويا": "year",
            "daily": "day", "weekly": "week", "monthly": "month", "yearly": "year", "annually": "year"}
# «حسب شهر أكتوبر»، «لكل سنة 2026»: a period, not a breakdown.
_PERIOD_AFTER = re.compile(r"\s+(?:" + "|".join(_MONTHS) + r"|\d)")


def breakdown_dimensions(question, catalog):
    """[{"field": "template"}] and/or [{"field": created|modified, "bucket": unit}] for the breakdown a count
    question asks for, or [] when it asks for none or the wording is unclear."""
    text = normalize_arabic(question).lower()
    if not _COUNT.search(text) or _SORTED.search(text):
        return []
    found = []
    if _TEMPLATE.search(text) and not mentioned_templates(question, catalog):
        found.append({"field": "template"})
    units = {_UNIT_WORDS[m.group(1)] for m in _UNIT.finditer(text) if not _PERIOD_AFTER.match(text, m.end())}
    units |= {unit for word, unit in _ADVERBS.items() if re.search(r"(?<!\w)[وف]?" + word + r"(?!\w)", text)}
    if len(units) > 1:
        return []
    if units:
        found.append({"field": period_field(question) or "created", "bucket": units.pop()})
    if not found and (field := _named_list_field(text, catalog)):
        found.append({"field": field})
    return found


def _named_list_field(text, catalog):
    """The one List field named right after «حسب/بحسب/by»: «عدد الوثائق حسب السرية» came back as a search for secret
    documents (2026-12-20). Two fields with the same name («الإدارة»، «الادارة») are no single answer."""
    hits = {}
    for field in catalog.get("fields") or []:
        if (field.get("fieldType") or "").lower() != "list":
            continue
        name = normalize_arabic(field["name"]).replace("*", "").strip()
        bare = name[2:] if name.startswith("ال") else name
        if len(bare) < 3:
            continue
        match = re.search(r"(?<!\w)(?:حسب|بحسب|by)\s+(?:ال)?" + re.escape(bare) + r"(?!\w)", text)
        if match:
            hits.setdefault(bare, set()).add(field["name"])
    if not hits:
        return None
    longest = max(hits, key=len)
    names = hits[longest]
    return next(iter(names)) if len(names) == 1 else None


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
