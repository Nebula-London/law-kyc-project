# Example Legal Services: client portal

Clients send documents and immigration information through a secure page instead of WhatsApp. Solicitors request, review and chase from one dashboard, and every file is named and filed in Dropbox automatically.

Modules 1 and 2 of the specification are complete. Modules 3 to 5, which the specification describes only in outline, are working first versions behind a switch.

![Dashboard](docs/screens/dashboard.png)

## Run the demo

You need Docker with Compose 2.24 or later. No configuration is needed.

```
docker compose up --build
```

| Open | What it is |
|---|---|
| http://localhost:8080/staff/ | Solicitor portal. Sign in as `alex` with `Demo-Passw0rd!` |
| http://localhost:8080/portal/ | Client portal. Use `priya.sharma@example.com` or `daniel.mensah@example.com` |
| http://localhost:8025 | Test inbox. Every email **and** every text message arrives here, including sign-in codes |

`alex` is the administrator and sees every client. `consultant` and `assistant` use the same password: the consultant sees only Sofia Rossi, whom she created, and the assistant sees no clients. All people and documents are fictional. Start again from nothing with `docker compose down -v`.

A five-minute tour:

1. Sign in as `alex` and get the code from the test inbox.
2. In Priya Sharma's row, press **To review**. Approve one document and reject the other. The client gets one email covering every decision, sent when the last document has been reviewed.
3. In the test inbox, open that email and press its button. You land on the client portal once you enter the emailed code.
4. Add files to two or three documents, pressing **Save** each time. Nothing is sent. Then press **Submit** once at the bottom of the list: the solicitor gets one email about all of them, and each earlier version moves to an Archive folder.
5. Open Priya's Information form, press Query beside an answer and send it. She can now change only that answer.
6. Under Matter settings, press **Close matter**. The files become one ZIP. Reopening the case puts them back.

In the demo, "Dropbox" is a folder. To see it:

```
docker compose exec worker find /data/dropbox-demo -type f
```

## Put it into production

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). In short: run `scripts/setup.sh`, fill in `.env`, then `docker compose up -d --build`. The server refuses to start with demo secrets, without HTTPS, or without real email, SMS and Dropbox settings.

## Read before going further

- [docs/SPEC_REVIEW.md](docs/SPEC_REVIEW.md): contradictions and gaps in the specification, how each was settled, and what the firm must decide.
- [docs/TRACEABILITY.md](docs/TRACEABILITY.md): every requirement, where it lives, and how it is tested.

## How it fits together

```
browser ── nginx (HTTPS) ── web (Django) ── PostgreSQL
                              │
                            Redis ── worker (Celery) ── Dropbox, email, PDFs
                              │
                            beat (timers: reminders, grouped alerts, retries)
```

The database is the source of truth. Emails and Dropbox transfers are rows with a status, so if Redis, Dropbox or the mail server is down the work waits and is retried. Only the proxy can be reached from outside.

| Folder in `src/` | Contents |
|---|---|
| `accounts` | Staff accounts, sign-in codes, client links |
| `clients` | Clients, matters, invitations, reminders |
| `documents` | Categories, groups, uploads, file checks, naming, review |
| `intake` | Questionnaire (`schema.py` holds every question), address and absence calculators, PDF |
| `cloud` | Dropbox and the sync |
| `notifications` | Email outbox, text messages |
| `practice` | Modules 3 to 5 |
| `staff`, `portal` | Screens |
| `core` | Encryption, audit history, sessions, settings |

## Tests

```
docker compose --profile test run --rm --build test
```

239 tests run against PostgreSQL in about half a minute.
