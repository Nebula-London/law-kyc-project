# Specification review

What the specification leaves open, where it contradicts itself, and what was built. Section numbers refer to the System Module Specification.

## Decisions only the firm can make

**1. Settlement rules may be changing now (2.3).** The specification assumes five years and 180 days. Commentary found in December 2026 says a Statement of Changes (HC 791, 10 December 2026) makes the Skilled Worker qualifying period ten years from 27 January 2027. This has not been checked against gov.uk. No period or limit is fixed in code: a solicitor must confirm each one in Settings > Visa routes before relying on the absence figures.

**2. "180 days for ILR and citizenship" is not right for citizenship (2.3).** Naturalisation is tested on total absence: 450 days in five years and 90 in the last twelve months (270 in three years for spouses of British citizens). There are two citizenship routes, one with each set of limits.

**3. How long to keep files.** Not mentioned. The system keeps everything for ever and has no delete button for matters. UK GDPR requires a retention period, so the firm must set one before a purge can be built.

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
        CL-00042_Passport-Main-Applicant_20260314_v2.pdf
        Archive/CL-00042_Passport-Main-Applicant_20260310_v1.jpg
    Client Information Form/
        CL-00042_Client-Information-Form_20260314_v1.pdf
```

A version with several files adds `_p1of3` before the extension. Client numbers are assigned by the system.

## Smaller choices worth knowing

- **Four-day target** means calendar days from the invitation. Reminders go every two days at 9 am, skip weekends and stop after ten. All of this can be changed.
- **Alerts are grouped.** One email per file would mean fifteen emails for one client. Uploads within 10 minutes share one alert and rejections within 5 minutes share one email, which also gives time to undo a slip. Set both to 0 for one email each. The demo uses 0.
- **Compression loses detail.** A photo over 2.5 MB or a PDF over 5 MB is redrawn in the browser, and the larger original never leaves the client's device. Smaller files are kept byte for byte. Ask clients to keep their originals.
- **Emailed codes protect against forwarded links, not a stolen mailbox.** Someone who can read the client's email can sign in as them. That follows from 1.6B.
- **Text message codes can be hijacked by SIM swapping.** They match the specification. An authenticator app would be stronger.
- **People who share an email address share access.** The set-up screen warns about this.
- **All staff can see all matters.** The specification does not ask for restrictions.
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
