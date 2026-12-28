# Specification review

What the specification leaves open, where it contradicts itself, and what was built. Section numbers refer to the System Module Specification.

## Decisions only the firm can make

**1. Settlement rules may be changing now (2.3).** The specification assumes five years and 180 days. Commentary found in December 2026 says a Statement of Changes (HC 791, 10 December 2026) makes the Skilled Worker qualifying period ten years from 27 January 2027. This has not been checked against gov.uk. No period or limit is fixed in code: a solicitor must confirm each one in Settings > Visa routes before relying on the absence figures.

**2. "180 days for ILR and citizenship" is not right for citizenship (2.3).** Naturalisation is tested on total absence: 450 days in five years and 90 in the last twelve months (270 in three years for spouses of British citizens). There are two citizenship routes, one with each set of limits.

**3. How long to keep files.** Not mentioned. Closing a case now zips its files into one archive, or they can be deleted for good. Nothing is deleted on a timer. UK GDPR requires a retention period, so the firm must set one and delete archives when it ends. Deleting removes files only: the answers to the information form and the history stay in the database.

**4. Data protection paperwork (3.1).** The assumption names the Law Society. The regulator is the SRA, and it does not approve software. The larger duty is to the ICO: the form collects criminal records, immigration status and children's details, so a data protection impact assessment should be done before launch, along with processor agreements for Dropbox, Twilio, the mail provider and the host. "SRA compliant" describes how a firm works. Software can support it but cannot be it.

**5. Letter wording (4.1).** The client care and terms templates are placeholders. The system refuses to send a letter that still contains placeholder text.

**6. Hosting (3.2).** The existing web space almost certainly cannot run this if it is shared hosting. Budget for a small virtual machine.

## Contradictions, and how each was settled

| Specification says | Problem | What was built |
|---|---|---|
| "Passwordless 1-click magic link" (2.1) and "OTP on email every time" (1.6B) | Both cannot be the whole sign-in | The link says who you are and where to go. One press sends the code. Opening the link alone sends nothing, because mail scanners open links too |
| Module 2 is current scope (cover table) and "Modules 2 to 5, future scope" (section 4) | Opposite statements | Module 2 is treated as current and complete |
| "Document groups" means case checklists (1.2A) and filing categories (1.2B) | One name for two things | Groups are checklists such as Spouse Visa. Categories are folders such as Proof of Identity |
| Directory hierarchy "to be agreed" (1.5A), but the diagram shows `/Clients/[Client_ID]_[Name]/` | The diagram has no room for a client's second matter | The diagram's folder, then one folder per case reference, then categories. Editable in Settings |
| Family - Matrimonial/Divorce is a case type (1.2A), but the questionnaire covers immigration only (2) | Divorce clients would get visa questions | The questionnaire is optional per case type. Without it the portal shows documents only |
| All files under 5 MB, and "6 Months Bank Statements" as one item | One item may be many files | A version can hold up to 30 files, each under 5 MB |

## Answers to "to be agreed"

```
/Clients/CL-00042_Priya-Sharma/IMM-2026-0042/
    Proof of Identity/
        IMM-2026-0042_Priya-Sharma_D01-Passport-Main-Applicant_v2_20260314.pdf
        Archive/IMM-2026-0042_Priya-Sharma_D01-Passport-Main-Applicant_v1_20260310.jpg
    Client Information Form/
        IMM-2026-0042_Priya-Sharma_Client-Information-Form_v1_20260314.pdf
/Clients/CL-00042_Priya-Sharma/IMM-2026-0042_Priya-Sharma_Case-Archive_20260901-101500.zip   (once closed)
```

The parts are case reference, client name, document ID, version and date of upload. Document IDs (D01, D02) number the documents on one case and never change. A version with several files adds `_p1of3` before the extension. Client numbers are assigned by the system. Files saved under the earlier rule keep their names.

## Smaller choices worth knowing

- **Four-day target** means calendar days from the invitation. Reminders go every two days at 9 am, skip weekends and stop after ten. All of this can be changed.
- **One email each way.** The client saves as often as they like and presses Submit once, which sends the legal team one email listing everything. The client gets one email when every submitted document has been reviewed, five minutes after the last decision so that a slip can be undone. A solicitor can also press Send it now. The emails list documents and link to the portal. They do not attach them, because passports should not sit in mailboxes.
- **Compression loses detail.** Only files over 5 MB are compressed, in the browser, and the larger original never leaves the client's device. A long PDF is split into parts so that small print stays readable. Anything under 5 MB is kept byte for byte. Ask clients to keep their originals.
- **Emailed codes protect against forwarded links, not a stolen mailbox.** Someone who can read the client's email can sign in as them. That follows from 1.6B.
- **Text message codes can be hijacked by SIM swapping.** They match the specification. An authenticator app would be stronger.
- **People who share an email address share access.** The set-up screen warns about this.
- **Who sees which client.** Administrators see everyone. A Solicitor or Consultant sees only clients assigned to them, which means the ones they created unless an administrator has moved them. Everyone else gets "page not found". Legal Assistants have no access to clients until the firm decides what they should do. The team mailbox, if one is set, receives alerts about every client.
- **Clients cannot open a document once they have submitted it.** They still see its name and status, and the reason if it is rejected. The information form is different: they can read and download their own answers.
- **The portal is in English only.** Many clients would benefit from translation.
- **Post (4.1)** produces a letter and a "to post" list. No print-and-post company is connected, because none is named.
- **Attachments on received emails (4.2)** are listed by name and left in the mailbox.
- **Time (4.3)** is kept in six-minute units at the hourly rate that applied on the day.

## What has not been proved

Everything else was tested, but these need accounts, devices or people that were not available:

- **A real Dropbox account.** The official Dropbox library was tested against an imitation of the Dropbox service. Use the Test button in Settings.
- **Real text messages, real email delivery, and a public HTTPS certificate.**
- **Physical phones.** Camera capture was checked in an emulated iPhone screen using Chromium, not Safari.
- **An independent security test.** Commission one before real clients use this.
- **The questions themselves.** An immigration solicitor should read every question in `src/intake/schema.py` before launch.
