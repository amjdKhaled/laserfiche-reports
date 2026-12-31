"""«أقل من 3 صفحات»: the page count the question states, as an exact condition on pageCount.

On 2026-12-30 qwen3:8b dropped it from «وثائق قالب القرار اللي أقل من 3 صفحات», and when asked again planned the
document with ID 3. The words are few and fixed, so the code reads them."""
import re

from calendar_grounding import normalize_arabic

FIELD = "pageCount"
_WORDS = {"صفحه": 1, "صفحتين": 2, "ثلاث": 3, "تلات": 3, "اربع": 4, "خمس": 5, "ست": 6, "سبع": 7, "ثمان": 8, "تمن": 8, "تسع": 9, "عشر": 10,
          "عشرين": 20, "ثلاثين": 30, "تلاتين": 30, "خمسين": 50, "ميه": 100, "مئه": 100, "مائه": 100}
_NUMBER = r"(?P<n>\d{1,6}|" + "|".join(word for word in _WORDS if word not in ("صفحه", "صفحتين")) + r")"
_PAGES = r"(?:صفحه|صفحات|صفحة|pages?)"
_COUNT = r"(?:[وف]?(?:عدد\s+)?(?:ال)?(?:صفحات(?:ها|ه|هم)?|صفحاتها)|(?:number\s+of\s+pages|page\s+count))(?:\s+(?:فيها|فيه|بها|تكون|يكون|is))?"
# The longest first: «لا تقل عن» holds «تقل عن».
_COMPARISONS = (
    ("greater_or_equal", r"(?:(?:لا|ما|مش|مو)\s+(?:ت|ي|ب?ت|ب?ي)?قل(?:ش)?\s+عن|على\s+الاقل|علي\s+الاقل|at\s+least)"),
    ("less_or_equal", r"(?:(?:لا|ما|مش|مو)\s+(?:ت|ي|ب?ت|ب?ي)?(?:زيد|تجاوز|تعدي|تعدى)(?:ش)?(?:\s+عن|\s+علي)?|علي\s+الاكثر|لغايه|لحد|حتي|at\s+most|up\s+to)"),
    ("greater_than", r"(?:اكثر\s+من|اكتر\s+من|اكبر\s+من|ازيد\s+من|اعلي\s+من|فوق(?:\s+ال)?|(?:ت|ي)زيد\s+عن|(?:ت|ي)تجاوز|(?:ت|ي)تعدي|more\s+than|over|above)"),
    ("less_than", r"(?:اقل\s+من|اصغر\s+من|تحت(?:\s+ال)?|(?:ت|ي)قل\s+عن|less\s+than|fewer\s+than|under|below)"),
    ("equals", r"(?:(?:ت|ي)ساوي|=|equals?)"))
_AFTER = (("greater_or_equal", r"\s*(?:او|و|فا|or)\s*(?:اكثر|اكتر|اكبر|ازيد|فوق|more)"), ("less_or_equal", r"\s*(?:او|و|فا|or)\s*(?:اقل|اصغر|less|fewer)"),
          ("greater_or_equal", r"\s+علي\s+الاقل"), ("less_or_equal", r"\s+علي\s+الاكثر"))


def _value(text):
    return int(text) if text.isdigit() else _WORDS[text]


def page_condition(question):
    """The leaf for the one page count the question states, or None: a comparison beside «N صفحات» or after «عدد
    الصفحات». «الصفحة 3» is a page's own number, and «بين 5 و 10 صفحات» a range."""
    text = normalize_arabic(question)
    between = re.search(r"(?<!\w)بين\s+(\d{1,6})\s+و\s*(\d{1,6})\s+" + _PAGES + r"(?!\w)|" + _COUNT + r"\s+بين\s+(\d{1,6})\s+و\s*(\d{1,6})(?!\w)", text)
    if between:
        low, high = sorted(int(number) for number in between.groups() if number)
        return {"field": FIELD, "operator": "between", "value": str(low), "upper": str(high)}
    found = []
    for operator, words in _COMPARISONS:
        for pattern in (r"(?<!\w)" + words + r"\s*" + _NUMBER + r"\s+" + _PAGES + r"(?!\w)", r"(?<!\w)" + _COUNT + r"\s+" + words + r"\s*" + _NUMBER + r"(?!\w)"):
            found += [(match.start("n"), operator, match) for match in re.finditer(pattern, text)]
        single = re.search(r"(?<!\w)" + words + r"\s+(صفحه\s+(?:واحده|وحده)|صفحه|صفحتين)(?!\w)", text)
        if single and not found:
            found.append((single.start(1), operator, None))
            number = 2 if single.group(1) == "صفحتين" else 1
            return {"field": FIELD, "operator": operator, "value": str(number)}
        if found:
            break
    if not found:
        # «كم وثيقة من صفحة وحدة؟», «الوثائق اللي من صفحتين»: planned as a count of the whole repository (2026-12-30).
        single = re.search(r"(?<!\w)(?:[وفب]?(?:صفحه\s+(?:واحده|وحده)|صفحتين)|(?:one|single|1)[\s-]pages?)(?!\w)", text)
        if single and not re.search(r"(?<!\w)(?:اول|اخر|كل|first|last|every)\s+$", text[:single.start()]):
            return {"field": FIELD, "operator": "equals", "value": "2" if "صفحتين" in single.group(0) else "1"}
        for pattern in (r"(?<![\w/-])" + _NUMBER + r"\s+" + _PAGES + r"(?!\w)", r"(?<!\w)" + _COUNT + r"\s+" + _NUMBER + r"(?!\w)"):
            found += [(match.start("n"), "equals", match) for match in re.finditer(pattern, text)]
    if len({at for at, _, _ in found}) != 1 or re.search(r"(?<!\w)(?:اول|اخر|first|last)\s+\S+\s+" + _PAGES, text):
        return None
    _, operator, match = found[0]
    if operator == "equals":
        operator = next((after for after, words in _AFTER if re.match(words + r"(?!\w)", text[match.end():])), operator)
    return {"field": FIELD, "operator": operator, "value": str(_value(match.group("n")))}


def ground_pages(filters, question):
    """filters with the stated page count in place of what was planned for it; the same object when there is none."""
    condition = page_condition(question)
    if condition is None:
        return filters

    def without(node):
        if node.get("conditions") is None:
            return None if node.get("field") == FIELD else node
        kept = [child for child in map(without, node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}

    def alternatives(node):
        return isinstance(node, dict) and node.get("conditions") is not None and (
            node.get("logic") == "or" and any(child.get("field") == FIELD for child in node["conditions"]) or any(map(alternatives, node["conditions"])))
    if filters and alternatives(filters):
        # «10 صفحات أو قالب القرار»: a stated alternative keeps its place.
        return filters
    rest = without(filters) if filters else None
    if rest is None:
        return condition
    if rest.get("logic") == "and":
        return {**rest, "conditions": [*rest["conditions"], condition]}
    return {"logic": "and", "conditions": [rest, condition]}
