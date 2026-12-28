# Deployment and operations

## 1. Server

A Linux virtual machine with Docker, 2 CPUs, 4 GB of memory and 40 GB of disk, with ports 80 and 443 open. ClamAV alone needs over 1 GB of memory. For a 2 GB machine, remove `antivirus` from `COMPOSE_PROFILES` and empty `CLAMAV_HOST`.

Ordinary shared web hosting (cPanel and similar) cannot run this. Choose a UK or EU data centre.

## 2. Accounts to open first

| Service | What to do | Goes in `.env` |
|---|---|---|
| Domain | Point the domain on the certificate (e.g. `kyc.rentoption.com`) at the server | `SITE_ADDRESS` |
| Email | Any SMTP service. Set up SPF, DKIM and DMARC for the sending domain, or codes will land in spam and clients cannot sign in | `EMAIL_...`, `DEFAULT_FROM_EMAIL` |
| Twilio (optional) | A UK number or approved sender name. Leave `SMS_BACKEND=none` to email staff sign-in codes instead | `SMS_BACKEND=twilio`, `TWILIO_...` |
| Dropbox (optional) | At dropbox.com/developers create an app with **Scoped access** and **Full Dropbox**. Tick `account_info.read`, `files.metadata.read`, `files.metadata.write`, `files.content.read` and `files.content.write`. Add the redirect address `https://YOUR-DOMAIN/staff/settings/dropbox/return/`. Leave `CLOUD_BACKEND=local` to keep files in the server's own encrypted folder | `CLOUD_BACKEND=dropbox`, `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET` |

Use a Dropbox business plan, not somebody's personal account.

## 3. Start

```
scripts/setup.sh          # creates .env with random secrets
nano .env                 # fill in the rest
docker compose up -d --build
```

Nginx terminates HTTPS using the certbot tree in `/home/ubuntu/certs` (mounted read-only at `/etc/letsencrypt` by `docker-compose.prod.yml`), with `SITE_ADDRESS` selecting `/etc/letsencrypt/live/<domain>/`. Renew it with the certbot container before it expires and reload nginx (`docker compose restart proxy`) so it picks up the new files. `.env` already selects the production files, so every later command is plain `docker compose ...`.

Then, signed in as the administrator:

1. If you enabled Dropbox, **Settings > Dropbox**: connect, then press Test the connection.
2. **Settings > Firm details**: address, telephone, SRA number, team mailbox.
3. **Settings > Folders and file names**: agree these before the first real client. Existing folders are not renamed later.
4. **Settings > Visa routes**: check every limit against the current Immigration Rules.
5. **Settings > Staff accounts**: add people. They get a link to choose a password.
6. Set up yourself as a client and run one document through the whole cycle on a real iPhone and a real Android phone.
7. Remove `ADMIN_PASSWORD` from `.env`.

Keep a copy of `.env` somewhere safe that is not with the backups. If `FIELD_ENCRYPTION_KEYS` is lost, answers and waiting files cannot be recovered by anyone.

## 4. Backups

The `backup` service writes a database dump and the working files to `backups/` at start-up and at 02:00 UTC, and keeps 14 days. **Copy that folder to another place every day.** A backup on the same disk does not survive losing the server. Names and email addresses in the dump are readable, so store it accordingly.

```
docker compose run --rm backup once       # one backup now
scripts/restore.sh 20260314-020000        # restore, asks for confirmation
```

Once a file is in Dropbox, Dropbox is its permanent home. The server's own encrypted copy is deleted after 30 days.

## 5. Everyday operations

| Task | Command or place |
|---|---|
| Upgrade | Take a backup, update the code, `docker compose up -d --build` |
| Logs | `docker compose logs -f web worker` |
| Files not reaching Dropbox | Settings > Dropbox lists each one with the error |
| Emails not arriving | A matter's History tab shows each email and any error |
| Change the encryption key | Put the new key first: `FIELD_ENCRYPTION_KEYS=new,old`. Restart, run `docker compose exec worker python manage.py rotate_encryption`, then remove the old key and restart |
| Turn on modules 3 to 5 | `OPTIONAL_MODULES=3,4,5`, then `docker compose up -d` |
| File client replies automatically (module 4) | Set the three `IMAP_` lines to a mailbox used only for this |

Run exactly one `beat` container. Two would send reminders twice as often.

## 6. Closing a case

Close matter offers two choices.

**Zip and archive** puts every version of every document, the information form and any letters into one ZIP in the client's folder, with a list of what is inside. The ZIP is read back and compared with every original before the separate copies are removed. Reopening the case puts the files back.

**Delete for good** can be used by an administrator, or by the person the client is assigned to. They must type the case reference. It removes the files and any ZIP. Copies remain in the server's nightly backups until those expire (14 days by default), and Dropbox keeps deleted files for a period set by the plan.

Cases that were closed before this feature existed show a "Zip and archive them now" button.

## 7. Upgrading an installation from before 26 December 2026

Take a backup, then upgrade as usual. The first start changes these things once:

- **Document lists.** Child's Passport moves to Proof of Identity and is added to the ILR and citizenship groups as optional. Council Tax Bill, Utility Bill and GP or NHS Letter are archived and replaced by Proof of Address - Document 1 and 2. Qualifications and English becomes Certificates. Anything the firm renamed or added is left alone, and all of it can be edited in Settings.
- **File names.** New files use the new rule, unless the firm had already written its own. Existing files are not renamed.
- **Cases under way** keep the documents and wording their clients were sent. Use Change what we need to move one to the new list.
- **Files a client had added but not sent** are kept and now show as saved.

## 8. Upgrading to the 27 December 2026 version

The first start assigns every existing client to the person responsible for their newest matter, and brings their other matters into line. From then on Solicitors and Consultants see only their own clients, and Legal Assistants see none. **Before upgrading, make sure at least one account is an administrator** (Settings > Staff accounts). To move a client, an administrator opens the client and changes Assigned to.

When someone leaves, an administrator should close their account and reassign their clients. Until then, alerts about those clients go to the administrators.
