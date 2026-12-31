"""Fixed plans for the page's ready reports (wwwroot/app.js `readyReports`).

A ready report is the same question every time, so it needs no model: the plan is
written here and still passes the normal grounding and validation steps in
server.plan_reports. That makes it correct every time and saves the ~20 s planning
call. On 2026-12-20 «اعرض الوثائق التي أنشئت هذا الشهر» took 20.5 s to plan, and the
model added a document-content request that failed the answer.

Only the exact question text matches (after Arabic normalization and dropping the
question mark). Anything typed differently still goes to the model.
«ما الوثائق التي تم حذفها هذا الأسبوع؟» is left to the model on purpose: it depends
on whether the Recycle Bin / Audit Trail sources are set up, and the model's rules
already handle both cases.
"""

import re
from datetime import date

from calendar_grounding import normalize_arabic
from scope_grounding import folder_scope


def _key(question):
    return normalize_arabic(question).rstrip("؟?.! ").strip()


def _month(today, offset):
    index = today.year * 12 + today.month - 1 + offset
    return {"year": index // 12, "month": index % 12 + 1}


def _created_this_month(today):
    return {"operation": "search", "title": "الوثائق التي أنشئت هذا الشهر",
            "selection": {"requiresFilter": True, "filters": {
                "field": "created", "operator": "in_period", "period": _month(today, 0)}}}


def _modified_last_month(today):
    return {"operation": "search", "title": "الوثائق التي تم تعديلها الشهر الماضي",
            "selection": {"requiresFilter": True, "filters": {
                "field": "modified", "operator": "in_period", "period": _month(today, -1)}}}


def _incoming_folder(today):
    return {"operation": "search", "title": "الوثائق في مجلد الوارد",
            "selection": {"requiresFilter": True, "folder": {"name": "الوارد"}}}


def _count_all(today):
    return {"operation": "search", "title": "عدد الوثائق في المستودع",
            "selection": {"requiresFilter": False}, "countOnly": True}


def _count_by_template(today):
    return {"operation": "group", "title": "عدد الوثائق حسب القالب",
            "selection": {"requiresFilter": False},
            "groupFields": [{"field": "template"}], "metrics": [{"function": "count"}]}


def _count_by_month(today):
    return {"operation": "group", "title": "عدد الوثائق التي أنشئت في كل شهر",
            "selection": {"requiresFilter": False},
            "groupFields": [{"field": "created", "bucket": "month"}], "metrics": [{"function": "count"}]}


def _schema(today):
    return {"operation": "schema", "title": "الحقول والقوالب المتاحة للبحث",
            "selection": {"requiresFilter": False}}


READY_REPORTS = {_key(question): build for question, build in (
    ("اعرض الوثائق التي أنشئت هذا الشهر", _created_this_month),
    ("اعرض الوثائق التي تم تعديلها الشهر الماضي", _modified_last_month),
    ("اعرض الوثائق في مجلد الوارد", _incoming_folder),
    ("كم عدد الوثائق في المستودع؟", _count_all),
    ("كم عدد الوثائق حسب القالب؟", _count_by_template),
    ("كم عدد الوثائق التي أنشئت في كل شهر؟", _count_by_month),
    ("ما الحقول والقوالب المتاحة للبحث؟", _schema),
)}


# «لخص/ملخص/تلخيص/نظرة عامة/summarize/overview»: a summary request. Document text is not read here.
_SUMMARY = re.compile(r"(?<!\w)(?:[وف]?(?:لخص|لخصلي|لخصي|تلخيص|ملخص|خلاصه)\w*|نظره عامه|summar\w*|overview)(?!\w)")


def folder_summary_plan(question, catalog):
    """«لخص الوثائق اللي في مجلد الوارد» (2026-12-20, the user's decision): a folder summary is two counts,
    the documents directly inside the folder and its subfolders, both without going deeper. Folder contents
    are not read as text. Every folder with that name counts, like any «مجلد X» question."""
    text = normalize_arabic(question)
    if not _SUMMARY.search(text):
        return None
    scope = folder_scope(question, (catalog or {}).get("templates") or ())
    if scope is None:
        return None
    # «وفروعه» asks for the whole tree: both counts then include every level below the folder.
    folder, deep = scope
    def count(entry_type, title):
        return {"operation": "search", "title": title, "selection": {"requiresFilter": True, "folder": {"name": folder}},
                "countOnly": True, "entryType": entry_type, "includeSubfolders": deep}
    tail = " وكل مجلداته الفرعية" if deep else ""
    return {"reports": [count("document", "عدد الوثائق داخل مجلد " + folder + tail),
                        count("folder", "عدد المجلدات الفرعية داخل مجلد " + folder + tail)], "contextMode": "current"}


def ready_report_plan(question, today, catalog):
    """The fixed planner output for a ready-report question, or None.

    The result has the model's output shape ({"reports": [...], "contextMode"}), so
    the caller can run it through the same grounding as a model plan. Dates come from
    the request's `today`; without one there is no fixed plan.
    """
    build = READY_REPORTS.get(_key(question))
    if build is None:
        return folder_summary_plan(question, catalog)
    if not today:
        return None
    try:
        day = date.fromisoformat(str(today)[:10])
    except ValueError:
        return None
    plan = build(day)
    properties = set((catalog or {}).get("entryProperties") or ["created", "modified", "template"])
    needed = {"_created_this_month": "created", "_count_by_month": "created",
              "_modified_last_month": "modified", "_count_by_template": "template"}.get(build.__name__)
    if needed and needed not in properties:
        return None
    return {"reports": [plan], "contextMode": "current"}
