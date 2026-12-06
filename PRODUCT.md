# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Two groups at the customer, using it equally:

- Regular employees. They ask about their own documents and want a table or a number quickly, without knowing Laserfiche well.
- Archive and records staff. They build reports, check permissions, and read the recycle bin and audit trail.

Both groups open Reports on a desktop or laptop, usually from the Reports button inside the Laserfiche Web Client. Mobile is not a target.

## Product Purpose

Laserfiche Reports (تقارير ليزرفيش الذكية) answers Arabic questions about a Laserfiche repository with live reports. The two halves of the work happen equally often:

- listings: tables of documents matching conditions, then download as Word, Excel, PDF or HTML, or open the same documents in the Web Client;
- quick answers: counts, who deleted what, and the last change.

Success means the user gets a correct, checkable answer without building a search in Laserfiche.

## Positioning

Every answer is read live from the customer's own Laserfiche repository, with the signed-in user's own permissions. Everything runs on the customer's server (local model, no internet). Answers show their scope and sources, so a number can be checked rather than trusted.

## Operating Context

- On-premises: IIS site, Laserfiche Repository API, LFDS single sign-on, and a local AI planner (Ollama). It must work with the internet off.
- A session follows the signed-in Laserfiche user. A Repository API sign-in lasts about 30 minutes and is renewed silently.
- Questions often follow up on the previous answer, for example narrowing the period or the folder.
- The «الوثائق والنظام» area (service status, indexing, recycle-bin and audit-trail setup, document list) stays visible to everyone as its own area.

## Capabilities and Constraints

- Arabic first and right to left. Dates appear in Saudi time.
- Counts and listings include only what the user's permissions allow, and say so.
- Tables longer than 50 rows are paged on screen; downloads keep every row.
- Recycle-bin and audit answers come only from their real sources. Deletions are never guessed.
- A running question can be stopped.
- Chat history is kept per user and repository in the browser.
- Exports: Word, Excel, PDF (print), HTML, Markdown.

## Brand Commitments

- ISB identity («نشر الوثائق»), from `src/LaserficheReports.Web/wwwroot/brand/brand-tokens.css`: logo `isb-logo.jpg`, local Readex Pro, and the eight-point star pattern.
- The user pinned the existing colors: navy, blue, gold rule and the light grey-blue page. Redesigns change structure, not these colors.

## Evidence on Hand

- The demo repository «demo» on DESKTOP-LR7L5JT, with real documents.
- A golden set of real user questions, used for planner accuracy.
- No customer quotes, logos or metrics exist. Don't invent them.

## Product Principles

1. Every number can be traced to its scope and sources.
2. The user's own permissions bound every answer, visibly.
3. Plain Arabic for employees, with depth one step away for records staff.
4. The report on screen is the report that gets downloaded.
5. Works fully on-premises and offline.
