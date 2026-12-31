"""«كم وثيقة مقبولة وكم وثيقة مرفوضة؟» is two questions. The grounding steps read the whole question for every report, so
both reports got both values and the second was dropped as a repetition (2026-12-30). Each report is grounded with its
own part instead."""
import re

from month_grounding import states_period

_COUNT = r"(?:كم|كام|(?:ال)?عدد|اجمالي|إجمالي|how\s+many|the\s+number\s+of|count)"
_NEXT = re.compile(r"\s*[،,؛;؟?]?\s*(?<!\w)(?:و\s*|and\s+)(?=" + _COUNT + r"(?!\w))", re.IGNORECASE)
_FIRST = re.compile(r"(?<!\w)" + _COUNT + r"(?!\w)", re.IGNORECASE)


def _period_words(text, today):
    """The shortest ending of text that states its period («هالشهر», «في أكتوبر 2026»), or ""."""
    words = [match.start() for match in re.finditer(r"\S+", text)]
    if not states_period(text, today):
        return ""
    for start in reversed(words):
        if states_period(text[start:], today):
            # «2026» after «أكتوبر» and «من هذه السنة» after «شهر 9» belong to it; a word before it does not.
            return text[start:]
    return ""


def question_parts(question, today):
    """[part, …] of a question that asks for two counts or more, each complete by itself; [question] otherwise. What is
    said before the first count («في مجلد الوارد كم …») and a period said once at the end hold for every part."""
    first = _FIRST.search(question)
    if not first:
        return [question]
    cuts = [match for match in _NEXT.finditer(question) if match.start() > first.start()]
    if not cuts:
        return [question]
    edges = [first.start()] + [match.end() for match in cuts]
    ends = [match.start() for match in cuts] + [len(question)]
    parts = [question[low:high].strip(" ؟?،,") for low, high in zip(edges, ends)]
    if any(len(part.split()) < 2 for part in parts):
        return [question]
    # «وكم مرفوضة؟» still speaks of documents.
    if today and not any(states_period(part, today) for part in parts[:-1]):
        period = _period_words(parts[-1], today)
        if period:
            parts = [part + " " + period for part in parts[:-1]] + parts[-1:]
    shared = question[:first.start()].strip()
    return [(shared + " " + part).strip() for part in parts]
