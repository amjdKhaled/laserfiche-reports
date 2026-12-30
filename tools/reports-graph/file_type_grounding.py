"""The electronic file type a question names («ال pdf»، «ملفات وورد») as a condition on the built-in property extension.

Live 2026-12-30: «ما هي الوثائق ال pdf اللتي تم ارشفتها في شهر 9» listed every archived document under a title that
said PDF. No property held the file type, so the model could only put the word in the title. The site compiles
extension to Laserfiche's {LF:Ext="pdf"}; a site without that property gets a plain refusal, never an unfiltered list.
"""
import re

from calendar_grounding import normalize_arabic

FIELD = "extension"
_KINDS = [
    ("PDF", ("pdf",), r"pdfs?|بي\s*دي\s*اف|بيدياف"),
    ("Word", ("doc", "docx"), r"word|docx?|وورد|ورد"),
    ("Excel", ("xls", "xlsx"), r"excel|xlsx?|اكسل|اكسيل|ايكسل"),
    ("PowerPoint", ("ppt", "pptx"), r"power\s*point|pptx?|بوربوينت|باوربوينت|بور\s+بوينت"),
    ("CSV", ("csv",), r"csv"),
    ("TXT", ("txt",), r"txt"),
]
_LABELS = {extension: label for label, extensions, _ in _KINDS for extension in extensions}
_NAME = re.compile(r"(?:اسمه|اسمها|باسم|بعنوان|عنوانه|عنوانها|كلمه|عباره|نص|named|called|titled|word)\s*$")
_NEGATION = re.compile(r"(?<!\w)(?:(?:(?<=وثيقه\s)|(?<=وثائق\s)|(?<=ملف\s)|(?<=ملفات\s)|(?<=اللي\s)|(?<=التي\s))ما\s+(?:هي|هو|هم)|مش|مو|مب|موب|غير|ليس|ليست|لا|ما\s*عدا|الا|بدون|not|non|except|without)\s*[-]?\s*(?:ال|ملفات\s+|ملف\s+|نوعها\s+|بصيغه\s+)?$")


_EXPORT = r"^(?:\S+\s+){0,2}?(?:صدر(?:لي|ها)|صدر\s+(?:لي\s+|ال)|(?:نزل|حمل)(?:لي|\s+لي)|export|download)"


def file_types(question):
    """[(label, extensions, negated)] for each file type the question names, in question order."""
    text, found = normalize_arabic(question), []
    # «صدر لي القرارات إكسل»: the format to export to, not the type of the documents (2026-12-31).
    export = re.search(_EXPORT, text)
    for label, extensions, pattern in _KINDS:
        # Not «report.pdf» (a document name) and not «the word contract».
        for match in re.finditer(r"(?<![\w.])(?:[وفبل]{0,2}(?:ال)?)?\s?(?<![\w.])?(?:" + pattern + r")(?!\w)", text):
            before = text[:match.start()]
            # «ورد» also means "was received" or a name: it counts only as «ملفات ورد»، «بصيغة ورد».
            if match.group(0).strip().endswith("ورد") and "وورد" not in match.group(0) and not re.search(
                    r"(?:ملف|ملفات|صيغه|نوع|نوعها|بصيغه|امتداد)\s*$", before):
                continue
            # English «word» needs a document noun beside it.
            if match.group(0).strip() == "word" and text.isascii() and not re.match(r"\s+(?:files?|documents?|docs?)\b", text[match.end():]):
                continue
            if _NAME.search(before) or export and not re.match(r"\s*\w", text[match.end():]) and not re.search(r"(?<!\w)(?:ال)?(?:وثائق|ملفات|مستندات|documents|files)\s*$", before):
                continue
            found.append((match.start(), label, extensions, bool(_NEGATION.search(before))))
            break
    return [item[1:] for item in sorted(found)]


def _leaves(node):
    if not isinstance(node, dict):
        return []
    if node.get("conditions") is not None:
        return [leaf for child in node["conditions"] for leaf in _leaves(child)]
    return [node]


def _without(node, drop):
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (_without(c, drop) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
    return None if drop(node) else node


def _clean(value):
    """«.PDF»، «application/pdf»، «Word» as the extensions Laserfiche stores."""
    key = normalize_arabic(str(value or "")).split("/")[-1].strip(" .*")
    for _, extensions, pattern in _KINDS:
        if key in extensions or re.fullmatch(pattern, key):
            return extensions
    return (key,) if re.fullmatch(r"[a-z0-9]{1,10}", key) else ()


def _condition(extensions, negated):
    leaves = [{"field": FIELD, "operator": "not_equals" if negated else "equals", "value": e} for e in extensions]
    return leaves[0] if len(leaves) == 1 else {"logic": "and" if negated else "or", "conditions": leaves}


def ground_file_types(filters, question):
    """Filters with exactly the file types the question names. When it names none (a follow-up), the planned
    conditions on extension are only written the way the site accepts."""
    types = file_types(question)
    if not types:
        def normalised(node):
            if not isinstance(node, dict):
                return node
            if node.get("conditions") is not None:
                kept = [c for c in map(normalised, node["conditions"]) if c is not None]
                return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
            if node.get("field") != FIELD:
                return node
            extensions = _clean(node.get("value"))
            return _condition(extensions, node.get("operator") == "not_equals") if extensions else None
        return normalised(filters) if any(leaf.get("field") == FIELD for leaf in _leaves(filters)) else filters
    labels = {label.lower() for label, _, _ in types} | {e for _, extensions, _ in types for e in extensions}
    # The model's own guesses go: a condition on extension, or «name contains pdf».
    filters = _without(filters, lambda leaf: leaf.get("field") == FIELD or
                       normalize_arabic(str(leaf.get("value") or "")).strip(" .*") in labels)
    wanted = [e for _, extensions, negated in types if not negated for e in extensions]
    unwanted = [e for _, extensions, negated in types if negated for e in extensions]
    for extensions, negated in ((wanted, False), (unwanted, True)):
        if extensions:
            condition = _condition(extensions, negated)
            filters = condition if filters is None else {"logic": "and", "conditions": [filters, condition]}
    return filters


def label_types(types):
    return " أو ".join(label for label, _, _ in types)
