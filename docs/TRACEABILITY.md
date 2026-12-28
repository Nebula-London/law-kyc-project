# Requirements traceability

Tests are in `src/tests/`. "Browser" means also checked in a real browser against the running containers.

## Module 1

| Ref | Requirement | Where | Checked by |
|---|---|---|---|
| 1.2A | Register a client: names, email, telephone, case reference | Clients > New client | `test_pages`: new client from start to invitation |
| 1.2A | Choose from prepopulated groups, then tick, untick, add | Matter > Change what we need | same test, Browser |
| 1.2B | Create, edit, archive categories | Settings > Categories and documents | `test_pages`, `test_documents`: settings changes |
| 1.2B | Define documents under a category, mandatory or optional, with guidance | same | same |
| 1.2C | Status matrix, "3 of 5 documents uploaded" | Matters | `test_pages`: search and filters, Browser |
| 1.2C | Preview and record approve or reject | Review screen | `test_documents`, Browser |
| 1.2C | A reason is mandatory when rejecting | Screen, service and database constraint | `test_documents`: two tests, Browser |
| 1.2C | One-click reminder, and automatic cadence | Send reminder; Settings > Reminders and alerts | `test_notices`: six tests |
| 1.3A | Checklist grouped by category with guidance | Portal > Upload documents | `test_pages`, Browser |
| 1.3B | Camera capture | Take a photo (phones and tablets) | Browser, emulated phone |
| 1.3B | Upload photos and PDFs, including iPhone HEIC | Choose a file, or drag and drop | `test_inspection`, Browser |
| 1.3B | Compress in the browser, strictly under 5 MB | `static/js/compress.js`, enforced again on the server | Browser: 6.8 MB photo to 2.7 MB, 40-page 40.6 MB PDF to three parts of about 4 MB. `test_inspection`: exact limit |
| 1.3C | Four visual statuses | Portal and dashboard | Browser |
| 1.4 | Email 1: documents requested, 4-day target, "Upload My Documents" | `templates/email/documents_requested` | `test_notices` |
| 1.4 | Email 2: results of a review, with reasons, "Review Feedback & Re-upload" | `documents_reviewed` | `test_notices`, Browser |
| 1.4 | Email 3: client submitted, "Open Review Dashboard" | `client_submitted` | `test_notices`, Browser |
| 1.5A | Dropbox folder created with the client | `cloud/tasks.py` | `test_documents`, `test_dropbox` |
| 1.5B | Automatic transfer into category sub-folders | `cloud/tasks.py` | `test_dropbox`: whole workflow |
| 1.5C | Standard names, set in Settings | Settings > Folders and file names | `test_documents`: naming tests |
| Diagram | Earlier versions archived | Archive sub-folder | `test_documents`, Browser |
| 1.6A | Staff: username, password and texted code | `accounts/services.py` | `test_access` |
| 1.6B | Client: emailed code for every visit | `accounts/services.py` | `test_access` |

## Requests of 27 December 2026

| Item | Request | Where | Checked by |
|---|---|---|---|
| 1 | Administrators see everything, Solicitors and Consultants only their own clients | `clients/models.py`: `for_user`, used by every staff page | `test_permissions`: walks every staff address as the wrong solicitor, Browser |
| 1 | A new client is linked to the username that created it | Clients > New client | `test_permissions`: new client is linked |
| 1 | Existing clients assigned on upgrade | `clients/migrations/0004` | `test_upgrade`, and an upgrade in place |
| 2 | Clients cannot open documents after submitting them | `portal/views.py`: `file` | `test_documents`: client cannot open, Browser |
| 3 | Coloured circles, "Not uploaded" removed | Matters > Status | `test_pages`: status column, Browser |

## Requests of 26 December 2026

| Item | Request | Where | Checked by |
|---|---|---|---|
| 1 | The link is unique to the client | `accounts/services.py`: one signed link per case, plus an emailed code | `test_access`: each case has its own link |
| 2 | Save, return later, one Submit, one email to the legal team | Portal > Upload documents | `test_notices`: saving over several visits, Browser |
| 2 | One email to the client for all decisions | Review screen; Matter > Send it now | `test_notices`: four tests, Browser |
| 5 | Compress files over 5 MB | `static/js/compress.js` | Browser |
| 6 | A link for each status, opening its documents | Matters > Status | `test_pages`, Browser |
| 7 | Boxes removed | Matters > Documents | `test_pages` |
| 8 | Zip and archive, or delete, when a case closes | Matter settings > Close matter | `test_archive`, `test_dropbox`, Browser |
| 9 | Case ID, name, document ID, version, upload date | Settings > Folders and file names | `test_documents` |
| 10 | Child's passport under Proof of Identity for ILR and citizenship | Settings > Document groups | `test_pages`, `test_upgrade` |
| 11 | Proof of Address document 1 and 2, with notes | Settings > Categories and documents | `test_pages`, `test_upgrade` |
| 12 | "Certificates" heading | same | `test_pages`, `test_upgrade` |
| 13 | Every list editable by an administrator | same: add, edit, archive, delete | `test_pages`: every document list |

## Module 2

| Ref | Requirement | Where | Checked by |
|---|---|---|---|
| 2.1 | One invitation for both parts | `documents_requested` email | `test_notices` |
| 2.1 | Two tabs: information form, then documents | Portal | Browser |
| 2.1 | Auto-save, and resume in a later session | `static/js/questionnaire.js` | `test_intake`, Browser including going offline |
| 2.2 | Six route templates, plus citizenship for spouses | Settings > Visa routes | `test_intake` |
| 2.2 | Switch sections on and off, Kids KYC on its own | Change what we need | `test_intake`, `test_pages` |
| 2.2 | Live progress, "Form 80% complete" | Dashboard | `test_intake`, Browser |
| 2.2 | Review answers, download the PDF, send questions back | Matter > Information form | `test_intake`, Browser |
| 2.3 | Seven sections with every listed element | `intake/schema.py` | `test_intake` |
| 2.3 | Gapless address history | `intake/residence.py` | `test_residence`: nine cases, Browser |
| 2.3 | Absence calculation | `intake/residence.py` | `test_residence`: eleven tests, one against a slow count |
| 2.4 | PDF on final submission | `intake/pdf.py` | `test_intake`, pages inspected by eye |
| 2.4 | PDF synced to its own sub-folder | `intake/tasks.py` | `test_intake` |
| 2.4 | Responses stored in a database | Encrypted, one row per answer | `test_intake` |

## Modules 3 to 5 (first versions)

| Ref | Requirement | Where | Checked by |
|---|---|---|---|
| 4.1 | Client care letters and terms, delivered digitally | Matter > Letters | `test_practice` |
| 4.1 | Matter open form filled from the questionnaire | Matter > Letters | `test_practice` |
| 4.1 | Deadline alerts by email and post | Matter > Key dates; Dates and post | `test_practice` |
| 4.1 | Periodic file reviews | Matter > Key dates | `test_practice` |
| 4.2 | Emails attached to the matter timeline | Matter > Communications | `test_practice`, and a real IMAP server |
| 4.2 | Attendance and telephone log, with CSV export | Matter > Communications | `test_practice` |
| 4.3 | Billable and non-billable time | Matter > Time; Time | `test_practice` |

## Protection beyond the specification

Audit history that the database refuses to alter, encryption of answers and waiting files, separate staff and client cookies, limits on password and code guesses, removal of scripts from PDFs, optional virus scanning, a warning when a file has been changed in Dropbox since the client sent it, and a check that production settings are safe before start-up. Tests: `test_access`, `test_documents`, `test_inspection`, `test_pages`.
