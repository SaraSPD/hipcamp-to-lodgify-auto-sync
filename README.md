# Hipcamp → Lodgify Sync

[![tests](https://github.com/SaraSPD/hipcamp-to-lodgify-auto-sync/actions/workflows/tests.yml/badge.svg)](https://github.com/SaraSPD/hipcamp-to-lodgify-auto-sync/actions/workflows/tests.yml)

Automatically turn Hipcamp booking-confirmation emails into Lodgify reservations.

If you list the same property on both Hipcamp and Lodgify, every Hipcamp booking has to be
re-entered into Lodgify by hand or your calendar drifts out of sync and you get double bookings.
Hipcamp does not offer a host-facing booking API, so the confirmation email is the only signal
available. This tool reads those emails, parses them, and creates the matching reservation.

It runs on your own machine. Your API key and mailbox password stay in local files that are never
transmitted anywhere except to Lodgify and your own mail server.

```
  Mailbox (IMAP)          This tool                    Lodgify
 ┌──────────────┐    ┌───────────────────┐        ┌──────────────┐
 │ "New booking │    │ parse the email   │        │              │
 │ confirmation:│───▶│ match the listing │───────▶│ reservation  │
 │  ..."        │    │ apply commission  │        │  + note      │
 └──────────────┘    └───────────────────┘        └──────────────┘
                              │
                              ▼
                     ledger + log + notification
```

---

## Quick start

```bash
git clone https://github.com/SaraSPD/hipcamp-to-lodgify-auto-sync.git
cd hipcamp-to-lodgify-auto-sync

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python setup_wizard.py          # opens a setup page in your browser
```

The wizard walks you through every value it needs and tells you where to find each one. When it's
done, check it works without changing anything:

```bash
python run_pipeline.py --dry-run
```

That reads your real emails and prints exactly what it *would* create in Lodgify, without creating
anything and without marking any email as read. When the output looks right, run it for real, then
schedule it:

```bash
python run_pipeline.py                          # one real run
python scripts/install_launchd.py install       # then run automatically, every 15 min
```

---

## Setup guide

The wizard covers all of this inline, but here it is in writing.

### Lodgify API key

Lodgify dashboard → **Settings → Public API**. This key can read and write everything in your
Lodgify account, so treat it exactly like a password. It is stored in `.env`, which is gitignored
and written with owner-only permissions.

**Rotating it:** `.env` is the only place the key is stored — nothing caches it, and `config.json`
never contains it. So changing it is a one-liner: rerun `python setup_wizard.py` and paste the new
key, or edit `LODGIFY_API_KEY` in `.env` by hand. No reinstall of the schedule is needed; the next
run picks it up. Verify with `python run_pipeline.py --dry-run` before trusting it — a revoked key
shows up as a Lodgify authentication error, not a parsing problem. If you have ever copied `.env`
elsewhere, remember the old key stays live in your Lodgify account until you revoke it there.

### Mailbox access

You need an **app-specific password**, not your normal account password. Providers issue these so a
tool can read your mail without holding the keys to your whole account, and you can revoke one
without changing your real password.

**Turn on two-factor authentication first.** Most providers, Google and Apple included, hide the
app-password screen entirely until 2FA is enabled, which is the single most common thing that stops
people at this step. Google's is at
[2-Step Verification](https://myaccount.google.com/signinoptions/two-step-verification); Apple's is
under [two-factor authentication](https://support.apple.com/102660).

| Provider | Where to create one | Status |
|---|---|---|
| Gmail | 2-Step Verification on, then [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) | **Tested** |
| iCloud | [appleid.apple.com](https://appleid.apple.com) → Sign-In and Security → App-Specific Passwords | Should work |
| Fastmail | Settings → Privacy & Security → App Passwords (with IMAP access) | Should work |
| Yahoo | Account Security → Generate app password | Should work |
| **Outlook / Microsoft 365** | - | **Not supported** |

Outlook and Microsoft 365 are genuinely unsupported, not merely untested: Microsoft disabled
basic-authentication IMAP for Exchange Online, so a username and password will simply be rejected.
Supporting it requires an OAuth2 flow, which is out of scope for a tool meant to run entirely on
your own machine.

"Should work" means the protocol is identical and there is no provider-specific code, but it has not
been verified against a live account. The wizard tests the connection before saving, so you will
know in about five seconds whether your provider works.

### Filtering to a label (recommended)

Point the tool at a dedicated folder or label rather than your whole inbox. In Gmail, create a
filter that applies a `Hipcamp` label to booking confirmations; the wizard will list your labels and
let you pick it. This keeps the search fast and avoids touching unrelated mail.

### Commission

Hipcamp takes a cut, so the amount in the email is not what lands in your account. Set
`commission_percent` to the percentage to deduct (`15` for 15%) and Lodgify records the net figure.
Set it to `0` to record the full amount. The original gross amount is preserved in the note attached
to each reservation, so nothing is lost.

### Property mapping

Each Hipcamp listing needs to point at a Lodgify property and room type. If the wizard can reach
Lodgify it will fetch your properties and offer them as dropdowns; otherwise you can enter the
numeric IDs by hand.

Matching is case-insensitive and partial, so a mapping named `Sunrise Airstream` will match a
listing line reading *Coastal Sunrise Airstream - Bay View*. When several mappings match, the
longest one wins, so a more specific name always beats a more general one.

---

## Running it

Three ways, all of which work at once:

| | How | When |
|---|---|---|
| **Scheduled** | Step 6 of the setup wizard, or `python scripts/install_launchd.py install --interval 15` | The normal way. Runs in the background forever; no terminal. |
| **On demand** | Double-click `run_sync.command` | When you want to force a sync and watch it happen. |
| **Terminal** | `python run_pipeline.py` | Scripting, debugging, or non-macOS. |

The wizard's last step turns automatic syncing on and off with a button and a dropdown, so a
non-technical user never has to touch the command line. Fifteen minutes suits most hosts; checking
more often will not get you a booking any sooner than Hipcamp sends the email.

The installed job is the single source of truth for the schedule. The interval is read back from it
rather than cached anywhere, so the wizard can never disagree with what is actually running.

Useful flags:

```bash
python run_pipeline.py --dry-run    # change nothing, just report
python run_pipeline.py --summary    # what did the last run do?
python run_pipeline.py --all        # include already-read emails (for backfilling)
python run_pipeline.py --verbose    # more detail in the log
```

Manage the schedule with `python scripts/install_launchd.py status` and `... uninstall`.

### Pausing between seasons

If you stop taking bookings for a while, uninstall the job rather than leaving it running against
an empty inbox:

```bash
python scripts/install_launchd.py uninstall     # or the wizard's toggle
```

That removes the launchd job and nothing else — `config.json`, `.env`, `logs/` and the
`state/processed_bookings.json` ledger are all kept, so the duplicate guard still holds and the
history is intact. While it is off, `status` reports "Not installed" and syncing happens only when
you run it by hand. Reinstalling with `install --interval 15` picks up exactly where it left off;
any confirmation emails that arrived in the meantime get caught by `--all`.

On Linux, use cron instead:

```cron
*/15 * * * * cd /path/to/hipcamp-lodgify-sync && .venv/bin/python run_pipeline.py
```

### Knowing what happened

A scheduled run has no window to watch, so it reports in three ways:

- **A notification** after any run that created or failed a booking. Runs that find nothing stay
  silent, deliberately - a banner every fifteen minutes saying "nothing happened" gets muted within
  a day, and then the real failures get missed too. (macOS only; elsewhere the log is the record.)
- **`logs/sync.log`** - the full history.
- **`python run_pipeline.py --summary`** - the last run's outcome on demand.

---

## ⚠️ The important limitation: this depends on Hipcamp's email format

There is no Hipcamp API for host bookings, so this tool reads the confirmation email with regular
expressions. **If Hipcamp changes its email template, parsing will break.** That is inherent to the
approach, not a bug that can be designed away, and you should know it before relying on this.

What it does *not* do is fail quietly. The design assumes the format will eventually change:

- Every field that fails to parse is recorded as a warning and written to the log.
- A booking missing any required field is **skipped, never partially created**. You will not get a
  reservation with the wrong dates or a missing guest.
- Skipped emails are **left unread**, so they stay visible in your mailbox as a prompt to act.
- Failed bookings are not recorded in the ledger, so the next run retries them automatically.

**If it breaks**, the fix is usually a few minutes:

1. Look in `logs/sync.log` for `could not parse` warnings - they name the exact field.
2. Copy the new email into `tests/fixtures/`, **replacing the guest's real name, email and phone
   with fake ones.**
3. Add a test in `tests/test_parser.py` asserting the correct values.
4. Adjust the pattern in `hipcamp_lodgify_sync/parser.py` until it passes.

Watch for the failure mode where every booking is suddenly skipped - that is the signature of a
template change.

---

## How it's built

```
hipcamp_lodgify_sync/
  config.py        load + validate .env and config.json
  models.py        Booking, BookingResult, RunSummary
  email_client.py  IMAP: fetch without marking read
  parser.py        email text → Booking      ← the fragile part
  lodgify.py       API client: timeouts, retries, commission maths
  ledger.py        which bookings were already synced
  notify.py        desktop notifications (best-effort)
  pipeline.py      orchestration
```

Two entry points: `setup_wizard.py` (a local page, run once) and `run_pipeline.py` (the sync
itself). **The sync is not a server** - it wakes, does one pass, and exits. The wizard is the only
part that listens on a port, it binds to `127.0.0.1` only, and it is alive only while you're using
it.

### The ordering guarantee

The single most important property in the codebase:

1. Create the reservation in Lodgify.
2. Record it in the ledger.
3. **Only then** mark the email as read.

In that order, a crash or an API failure leaves the email unread so the next run retries it, while
the ledger stops that retry from creating a second reservation. Marking the email read first - the
obvious way to write it - silently loses bookings whenever Lodgify is unavailable. This is enforced
by tests in `tests/test_pipeline.py`.

### Tests

```bash
pip install -r requirements-dev.txt
pytest
ruff check .
```

The full suite runs with no network access and no credentials required, and runs in CI on
Python 3.9, 3.11 and 3.12 (3.9 is what macOS ships and what this runs on in production; the
newer two catch anything that silently assumes a later version). Every booking sample in `tests/fixtures/`
is fictional and written by hand - real confirmation emails contain guest names, phone numbers and
email addresses, and must never be committed.

---

## Security

- **Nothing is hosted.** There is no server holding your credentials. Your Lodgify key talks
  directly to Lodgify; your mailbox password talks directly to your mail server.
- `.env` (secrets) and `config.json` (settings) are both gitignored, and `.env` is written
  `chmod 600`. The split is deliberate: you can share `config.json` when asking for help without
  leaking anything.
- **No credentials are in the source.** The tool refuses to start with a clear error rather than
  falling back to a hardcoded default.
- Use an **app-specific password**, never your real account password, so access can be revoked
  independently.
- The setup wizard never sends a saved secret back to the browser - it shows only whether one
  exists.

If you fork this, verify `.env` and `config.json` are gitignored **before** your first commit. A
secret committed once stays in git history even after you delete it.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| **Scheduled runs do nothing, but manual runs work** | macOS Full Disk Access. A background job cannot read `~/Desktop`, `~/Documents` or `~/Downloads` without it. Grant it in System Settings → Privacy & Security → Full Disk Access, or move the project somewhere else. This is the single most common cause of a silent scheduled job. |
| `Lodgify rejected this API key` | Wrong or revoked key. Regenerate it under Settings → Public API. |
| `Login failed for <address>` | You used your account password. You need an app-specific password (see the table above). |
| `Mailbox 'X' not found` | The label name doesn't match. Re-run the wizard - it lists the real folder names. |
| `listing '...' is not in your property map` | A Hipcamp listing has no mapping, or its name changed. Re-run the wizard and add it. |
| `could not parse required field(s)` | Likely a Hipcamp template change. See the limitation section above. |
| Every booking is skipped as "already synced" | Expected after a successful run. Use `--all` plus a cleared `state/processed_bookings.json` only if you genuinely need to re-import. |
| `NotOpenSSLWarning` on startup | Harmless. macOS's system Python 3.9 is built against LibreSSL. Use Python 3.10+ to silence it. |

Logs are in `logs/sync.log`; scheduled-run output also goes to `logs/launchd.*.log`.

---

## Requirements

- Python 3.9+ (3.10+ recommended)
- A Lodgify account with API access
- An IMAP mailbox receiving Hipcamp booking confirmations
- macOS for the scheduling and notification helpers; the sync itself is cross-platform

## Built with

Written with [Claude Code](https://claude.com/claude-code) as a pair-programming tool; the
design decisions, the Hipcamp email-format reverse-engineering, and the production use against
live bookings are my own.

## License

MIT - see [LICENSE](LICENSE).
