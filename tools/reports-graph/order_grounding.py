"""«آخر 5 وثائق», «أقدم 3 وثائق», «مرتبة من الأقدم للأحدث»: the order and the number of documents the question states.

On 2026-12-30 qwen3:8b planned «آخر 5 وثائق انضافت» as every document in no order, «وش آخر وثيقة اتعدلت؟» the same, and
«أقدم 3 وثائق في المستودع» as three reports of everything."""
import re

from calendar_grounding import normalize_arabic, period_field

_NUMBERS = {"وثيقتين": 2, "ملفين": 2, "مستندين": 2, "ثلاث": 3, "تلات": 3, "ثلاثه": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5, "ست": 6, "سته": 6,
            "سبع": 7, "سبعه": 7, "ثمان": 8, "ثماني": 8, "تمن": 8, "تسع": 9, "تسعه": 9, "عشر": 10, "عشره": 10, "عشرين": 20, "خمسين": 50, "ميه": 100, "مئه": 100}
_NEWEST, _OLDEST = r"(?:[وب]?(?:ال)?(?:احدث|اخر)|latest|newest|last|most\s+recent)", r"(?:[وب]?(?:ال)?(?:اقدم|اول)|oldest|first|earliest)"
_ONE = r"(?:وثيقه|ملف|مستند|معامله|طلب|قرار|تعميم|عقد|فاتوره|document|file)"
_MANY = r"(?:(?:ال)?(?:وثائق|وثايق|ملفات|مستندات|معاملات|طلبات|قرارات|تعاميم|عقود|فواتير|اوراق|نتائج)|documents|files)"
_NUMBER = r"(?P<n>\d{1,3}|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + r")"
# «آخر 7 أيام»، «أول 3 شهور»، «آخر 3 صفحات»: a period or pages, no order.
_NOT_DOCUMENTS = r"(?!\s*(?:يوم|ايام|يوما|اسبوع|اسابيع|شهر|شهور|اشهر|سنه|سنين|سنوات|عام|اعوام|ساعه|ساعات|دقيقه|دقايق|صفحه|صفحات|days?|weeks?|months?|years?|hours?|pages?)(?!\w))"
_FIRST_SORT = re.compile(r"(?<!\w)(?:من\s+)?(?:ال)?(احدث|جديد|اقدم|قديم)\s+(?:(?:ل|الي\s+)(?:ل|ال)?(?:اقدم|احدث|قديم|جديد)|اولا|الاول)(?!\w)|(?<!\w)(newest|oldest)\s+(?:to\s+\w+|first)(?!\w)")


_PAGES = re.compile(r"(?<!\w)(?:(اكثر|اكتر|اكبر|اعلي|اطول|most|longest)|(?:اقل|اصغر|اقصر|fewest|shortest))\s+(?:" + _NUMBER + r"\s+)?(?:(?P<one>" + _ONE + r")\s+|" + _MANY +
                    r"\s+)?(?:(?:في|من\s+حيث|من\s+ناحيه|by|in)\s+)?(?:ال)?(?:عدد\s+)?(?:ال)?(?:صفحات|pages?)(?!\w)")


def stated_page_order(question):
    """{"sortField", "sortDirection", "limit"} for «وش الوثيقة اللي فيها أكثر صفحات؟», or None."""
    text = normalize_arabic(question).lower()
    match = _PAGES.search(text)
    if not match or re.search(r"(?<!\w)(?:حسب|بحسب|لكل)(?!\w)", text):
        return None
    number = match.group("n")
    single = match.group("one") or re.search(r"(?<!\w)(?:ال)?" + _ONE + r"(?!\w)", text[:match.start()])
    limit = (int(number) if number.isdigit() else _NUMBERS[number]) if number else 1 if single else None
    return {"sortField": "pageCount", "sortDirection": "desc" if match.group(1) else "asc", "limit": limit}


def stated_order(question, default="creationTime"):
    """{"sort", "limit"} of the documents the question asks for first; limit is None for «أحدث الوثائق». None when the
    question states no order, or states one of something else. default is the date when no word says which."""
    text = normalize_arabic(question).lower()
    column = "lastModifiedTime" if period_field(question) == "modified" else "creationTime" if period_field(question) else default
    found = set()
    for cue, direction in ((_NEWEST, "desc"), (_OLDEST, "asc")):
        for match in re.finditer(r"(?<!\w)" + cue + r"\s+" + _NUMBER + r"(?!\w)" + _NOT_DOCUMENTS, text):
            number = match.group("n")
            found.add((direction, int(number) if number.isdigit() else _NUMBERS[number]))
        if re.search(r"(?<!\w)" + cue + r"\s+" + _ONE + r"(?!\w)", text):
            found.add((direction, 1))
        elif not found and re.search(r"(?<!\w)(?:احدث|اقدم|latest|newest|oldest)\s+" + _MANY + r"(?!\w)", text) and re.search(
                r"(?<!\w)" + cue + r"\s+" + _MANY + r"(?!\w)", text):
            found.add((direction, None))
    if not found and (match := _FIRST_SORT.search(text)):
        found.add(("desc" if (match.group(1) or match.group(2)) in ("احدث", "جديد", "newest") else "asc", None))
    if len(found) != 1 or re.search(r"(?<!\w)(?:ال)?(?:اول|first)\s+(?:\S+\s+){1,2}(?:جديده|جديد|مضافه|new)(?!\w)", text):
        # «أول ثلاث إضافات جديدة» are the newest three: left to the planner.
        return None
    direction, limit = found.pop()
    if limit is not None and not 1 <= limit <= 200:
        return None
    return {"sort": column + " " + direction, "limit": limit}
