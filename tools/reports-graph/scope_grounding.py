"""Deterministic folder scope for «مجلد X» or «فولدر X» in a question.

The planner model sometimes plans «في مجلد الوارد» as a template or a name filter, or invents a
template. An explicit «مجلد X» has one meaning: every folder named X (the backend resolves the
name with Arabic spelling normalization), its direct contents unless the question adds «وما تحته».
"""
import re

from calendar_grounding import normalize_arabic
from month_grounding import month_numbers

_SUBFOLDERS = (r"\s+(?:و\s*|مع\s+|بما\s+فيه(?:ا)?\s+)?(?:كل\s+|جميع\s+)?"
               r"(?:(?:ما|اللي)\s+(?:تحته|تحتها|بداخله|داخله|يندرج(?:\s+تحته)?(?:\s+المجلد)?)"
               r"|(?:المجلدات|مجلداته)(?:\s+(?:اللي|التي))?\s+(?:الفرعيه|تحته|بداخله|داخله)"
               # «مجلد الوارد وفروعه» (2026-12-20): the name was read as «الوارد وفروعه».
               r"|فروع(?:ه|ها))(?!\w)"
               # English (2026-10-29): «and its subfolders», «including subfolders», «and everything under it», «recursively».
               r"|\s+(?:(?:and|including|with|plus)\s+(?:all\s+)?(?:of\s+)?(?:its\s+|the\s+)?(?:sub-?folders|everything\s+(?:under|inside|below)\s+it)"
               r"|recursively)(?!\w)")
# The folder name ends before a relative clause, a qualifier or punctuation.
_NAME_END = (r"(?=" + _SUBFOLDERS + r"|\s+(?:التي|اللتي|الذي|اللذي|اللي|فقط|خلال|المنشاه|المنشئه|المعدله|"
             # «في فولدر المسودات من نوع وورد» was searched as a folder of that whole name (2026-12-30).
             r"و?من\s+(?:نوع|صيغه|قالب)|و?(?:بصيغه|صيغتها|نوعها|بقالب|قالبها|بوسم|عليها|وسمها|حالتها|حالته|تاريخها|اولويتها)|واللي|"
             r"والتي|واللتي|حيث|بتاريخ|منذ|قبل|بعد|حتي|that|which|where|created|modified|updated|added|only|during|since|"
             r"before|after|between|from|in\s+(?:the\s+)?(?:last|this|past|current|previous))(?!\w)|\s*[؟?.,،:;!]|$)")
# Every word users write for a folder (2026-10-29): «ملف» is left out, it means a document.
_FOLDER_WORD = r"(?:مجلد|فولدر|دوسيه|دايركتوري|folder|directory)"
_FOLDER = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?" + _FOLDER_WORD + r"\s+(?:اسمه\s+|اسمها\s+|باسم\s+|named\s+|called\s+)?"
                     r"[\"'«“]?(?P<name>[^؟?.,،:;!\"'»”]+?)[\"'»”]?" + _NAME_END)
# English names the folder first: «documents in the Publications folder».
_FOLDER_AFTER = re.compile(r"(?<!\w)(?:in|inside|under|within|of|from)\s+(?:the\s+)?[\"']?(?P<name>[^?.,;:!\"']+?)[\"']?\s+(?:folder|directory)(?!\w)")
# «ايه اللي جوا فولدر X» and «ملفات فولدر X» ask for its contents: documents and subfolders (2026-10-29).
# «الوثائق في مجلد X» still means documents only.
_FILES = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:محتوي|محتويات|ملفات|عناصر|entries|contents|files)(?!\w)")
_INSIDE = re.compile(r"(?<!\w)[وفبل]{0,2}(?:جوا|جوه|بداخل|داخل|inside)(?!\w)")
# «المجلدات داخل مجلد X» lists only its subfolders.
_SUBFOLDER_LIST = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:مجلدات|فولدرات|دوسيهات|folders|sub-?folders|directories)(?!\w)")
_DOCUMENTS = re.compile(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:وثيقه|وثائق|وثايق|مستند|مستندات|documents?)(?!\w)")


def _without_template_names(text, templates):
    """Blank out template names that contain a folder word: «قالبها مجلد - سري» names a template, not a folder."""
    for name in sorted(templates, key=len, reverse=True):
        key = normalize_arabic(name).replace(" ", "")
        if re.search(_FOLDER_WORD, key):
            text = re.sub(r"\s*".join(re.escape(c) for c in key) + r"(?!\w)", " ", text)
    return text


# «مجلد تقارير الشهر» keeps its name: a bare «الشهر» is no period.
_UNIT = r"(?:ال)?(?:يوم|اسبوع|شهر|سنه|عام)"
_PERIOD_END = re.compile(r"(?<=\S)\s+(?:اليوم|النهارده|انهارده|امس|امبارح|البارح|البارحه|هاليوم|هالاسبوع|هالشهر|هالسنه|(?:هذا|هذه|هذي)\s+" + _UNIT + r"|" +
                         _UNIT + r"\s+(?:ده|دي|هذا|هذه|الحالي|الحاليه|الماضي|الماضيه|الفائت|الفائته|السابق|السابقه|اللي\s+فات|اللي\s+فاتت)|"
                         r"السنادي|today|yesterday|(?:this|last)\s+(?:week|month|year))$")


def folder_scope(question, templates=()):
    """(folder name, include subfolders) for exactly one «مجلد X» in the question, otherwise None."""
    text = _without_template_names(normalize_arabic(question), templates)
    matches = list(_FOLDER.finditer(text)) or list(_FOLDER_AFTER.finditer(text))
    if not matches:
        # Explicit current archive location is independent of the old archived-field concept.
        archive = re.search(r"(?<!\w)(?:داخل|بداخل|جوا|جوه|في)\s+(مركز الوثائق والمحفوظات)(?!\w)", text)
        if archive and not re.search(r"نقل|ارشف|تاريخ|متي|متى|(?<!\w)(?:مو|مب|موب|مش|ليس|ليست|ما|لا|غير|بدون)(?!\w)", text[:archive.start()]):
            return _original_spelling(question, archive.group(1)), bool(re.search(_SUBFOLDERS, text[archive.end():]))
        # «كم وثيقة في الوارد؟» is the folder; it was read as the place of receipt «الواردة» (2026-12-31).
        tray = re.search(r"(?:(?<!\w)(?:في|داخل|جوا)\s+|^\s*)(ال(?:وارد|صادر))(?=\W*$)|(?<!\w)(?:في|داخل|جوا)\s+(ال(?:وارد|صادر))(?!\w)", text)
        if tray:
            return _original_spelling(question, tray.group(1) or tray.group(2)), bool(re.search(_SUBFOLDERS, text[tray.end():]))
    if len(matches) != 1:
        return None
    # «في مجلد الوارد اليوم» was searched as a folder named «الوارد اليوم» (2026-12-30): the period is no part of it.
    name = _PERIOD_END.sub("", matches[0].group("name").strip()).strip()
    # «وثائق مجلد الوارد السرية»: a feminine adjective is about the documents, not «الوارد» (2026-12-31).
    name = re.sub(r"^(ال(?:وارد|صادر|ارشيف))\s+و?ال\w+ه(?:\s.*)?$", r"\1", name)
    if (not name or len(name) > 120 or re.search(r"(?<!\w)[وفبل]{0,2}(?:ال)?" + _FOLDER_WORD + r"(?!\w)", name) or
            re.fullmatch(r"(?:رقم\s*)?\d+", name)):
        return None  # Two folders, or a folder ID («المجلد رقم 42»), stay with the planner.
    after = text[matches[0].end():]
    return _original_spelling(question, name), bool(re.match(_SUBFOLDERS, after) or re.search(r"(?<!\w)(?:and|including)\s+(?:all\s+)?(?:its\s+)?sub-?folders(?!\w)", text))


_VARIANTS = {"ا": "[اأإآ]", "ه": "[هة]", "ي": "[يى]"}


def _original_spelling(question, normalized):
    """The folder name as the user wrote it (e.g. with ة), for the report heading."""
    pattern = r"\s+".join("".join(_VARIANTS.get(c, re.escape(c)) for c in word) for word in normalized.split())
    match = re.search(pattern, question, re.IGNORECASE)
    return match.group(0) if match else normalized


def _mentioned(value, question):
    return isinstance(value, str) and normalize_arabic(value).replace(" ", "") in normalize_arabic(question).replace(" ", "")


def _not_a_template(value, templates):
    """A template value no live template has: «الوثائق في مجلد الوارد» came back with template = «مجلد الوارد»
    (2026-12-05). Without a catalog nothing is known, so nothing is dropped."""
    names = {normalize_arabic(name).replace(" ", "") for name in templates}
    return bool(names) and normalize_arabic(str(value or "")).replace(" ", "") not in names


def _is_folder(value, folder):
    """The folder written as a name: «الوارد», «مجلد الوارد» or «Inbox folder»; qwen3:8b planned «اعطيني تقرير عن جميع
    الوثائق الموجودة في مجلد الوارد» as folder «الوارد» AND name = «مجلد الوارد», which matches no document (2026-12-06)."""
    value = normalize_arabic(str(value or "")).strip().lower()
    value = re.sub(r"^[وفبل]{0,2}(?:ال)?" + _FOLDER_WORD + r"\s+|\s+" + _FOLDER_WORD + r"$", "", value)
    return value == normalize_arabic(folder).lower()


def _without_invented_scope(node, folder, question, templates=()):
    """Drop template/name conditions the question does not state (the folder already scopes the report)."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (_without_invented_scope(c, folder, question, templates) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 and node.get("logic") == "and" else {**node, "conditions": kept}
    if node.get("field") in ("template", "name") and (
            _is_folder(node.get("value"), folder) or not _mentioned(node.get("value"), question) or
            (node["field"] == "template" and _not_a_template(node.get("value"), templates))):
        return None
    return node


# Words of a request that only asks to list a folder: «الوثائق في مجلد الواردة», «list the subfolders of folder X».
_LISTING_WORDS = set("""
وثائق وثايق وثيقه ملفات ملف مستندات مستند محتويات محتوي عناصر مجلدات فولدرات فرعيه اعرض اعرضلي هات هاتلي جيب جيبلي
عاوز عايز اريد ابغي ابي ابغا اعطيني اعطني عطني ارسل ارسلي ممكن لو سمحت فضلك قائمه قايمه تقرير عن كل جميع في داخل بداخل
جوا جوه اللي التي الذي الموجوده الموجود موجوده موجود الموجودين ما ماهي هي هو ايه ماذا شو وش يوجد فيه لي ليا
list show me give get display all the documents files contents items entries in of inside within subfolders sub folders
what are is there please which
""".split())


def _listing_word(word):
    return word in _LISTING_WORDS or re.sub(r"^[وفبل]{0,2}ال(?=\w{3})", "", word) in _LISTING_WORDS or (
        word[:1] in "وفبل" and word[1:] in _LISTING_WORDS)


def plain_folder_listing(question, templates=()):
    """True when the question only asks for one named folder's contents, with no other criterion.

    qwen3:8b answered «الوثائق في مجلد الواردة» and «list the subfolders of folder طلبات قيد الاعتماد» with a
    clarification (2026-12-05); such a question has one meaning."""
    text = _without_template_names(normalize_arabic(question), templates).lower()
    matches = list(_FOLDER.finditer(text)) or list(_FOLDER_AFTER.finditer(text))
    if len(matches) != 1:
        return False
    rest = re.sub(_SUBFOLDERS, " ", text[:matches[0].start()] + " " + text[matches[0].end():])
    return all(_listing_word(word) for word in re.findall(r"\w+", rest))


_BUILTINS = ("created", "modified", "name", "template", "entryId", "creator", "pageCount", "extension")


def without_unasked_fields(node, question, grounded_names):
    """Drop metadata conditions the question never states once a folder, tag or template explains it.

    Seen 2026-10-29: «عليها وسم تم الرفض» came back with Status = Rejected or Status is_not_empty, and
    «مجلد الطلبات المرفوضة» with Status = Rejected. A condition stays when the question, without the grounded
    names, still mentions its field, its value or its structured period's year."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (without_unasked_fields(c, question, grounded_names) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 and node.get("logic") == "and" else {**node, "conditions": kept}
    if node.get("tag") is not None or node.get("field") in _BUILTINS or node.get("field") is None:
        return node
    rest = normalize_arabic(question)
    for name in grounded_names:
        rest = rest.replace(normalize_arabic(name), " ")
    if _mentioned(node.get("field"), rest) or _mentioned(node.get("value"), rest):
        return node
    # Calendar filters store their date in `period`, not `value`. A paraphrase
    # such as «ينتهي حتى 2042» can state that year without the full catalog field
    # name. Do not discard that explicit condition while grounding a catalog name.
    # Date/schema validation remains in the planner; the year must occur outside
    # grounded names and must not be a substring of a different number.
    period = node.get("period")
    # «في شهر 9» states the period without a year: live 2026-12-30 this dropped September and listed every archived document.
    if isinstance(period, dict) and period.get("month") in month_numbers(question):
        return node
    year = period.get("year") if isinstance(period, dict) else None
    if type(year) is int and re.search(r"(?<!\d)" + re.escape(str(year)) + r"(?!\d)", rest):
        return node
    return None


def ground_folder_scope(plan, question, templates=()):
    """Return the plan dict with the explicit folder scope applied, or the plan unchanged."""
    scope = folder_scope(question, templates)
    if scope is None or plan.get("operation") not in ("search", "folders"):
        return plan
    folder, subfolders = scope
    grounded = {**plan, "folderName": folder, "folderId": None, "includeSubfolders": subfolders}
    text = normalize_arabic(question)
    if _DOCUMENTS.search(text) or plan.get("entryType") == "all":
        pass
    elif _FILES.search(text):
        grounded["operation"], grounded["entryType"] = "search", "all"
    elif _SUBFOLDER_LIST.search(text):
        grounded["operation"], grounded["entryType"] = "folders", "folder"
    elif _INSIDE.search(text):
        grounded["operation"], grounded["entryType"] = "search", "all"
    if grounded.get("template") and (_is_folder(grounded["template"], folder) or
                                     not _mentioned(grounded["template"], question) or _not_a_template(grounded["template"], templates)):
        grounded["template"] = None
    if grounded.get("filters") is not None:
        grounded["filters"] = without_unasked_fields(_without_invented_scope(grounded["filters"], folder, question, templates), question, [folder])
    if grounded.get("name") is not None and _is_folder(grounded["name"], folder):
        grounded["name"] = None
    return grounded
