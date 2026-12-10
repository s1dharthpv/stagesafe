# StageSafe

Turn a restored production backup into a safe staging site with one command.

Restoring prod onto staging leaves real personal data, working passwords and API keys, live integrations, a running scheduler and queued mail that can reach real customers. `bench sanitize` cuts the clone off from the outside world, removes secrets and masks personal data, then tells you what it did and what it did not cover.

Frappe v15 and v16 on MariaDB. (Postgres is not supported: parts of it use raw SQL on `__Auth` and `tabSessions`.) Frappe core only; ERPNext, HRMS, India Compliance and payments DocTypes are handled when installed.

## Use

```bash
# before restoring: stop the clone acting on restored data (recommended)
bench --site staging.example.com set-config pause_scheduler 1

bench --site staging.example.com restore <backup>

bench --site staging.example.com sanitize --dry-run        # plan only, changes nothing
bench --site staging.example.com sanitize --yes-site staging.example.com

# once, on production, so it can never run there
bench --site production.example.com sanitize-protect
```

By default the new password for every user (Administrator included) is printed once, before the report, and never saved. With `--password-mode per-user` each user has their own password, saved to a private file instead.

| Option | What it does |
|---|---|
| `--dry-run` | Show the plan and change nothing. Needs no confirmation. |
| `--yes-site NAME` | Confirm the target by name (for scripts). |
| `--deep` | Also clear history tables: Communication, Comment, Version, Activity Log, Error Log, Deleted Document and similar. Destructive. |
| `--no-app-hooks` | Ignore the `sanitize_fields` hooks that installed apps declare (see below). |
| `--delete-backups` | After a successful run, delete the files directly inside this site's `private/backups` folder. They hold the real data. Never touches `private/files`, subfolders or symlinks. Off by default; with `--dry-run` it only lists the files. |
| `--rules FILE` | Your own rules. Start the file with `extends: default` to add to the shipped rules. A file without it is refused, and your rules cannot undo a shipped protection (for example re-enabling email). |
| `--no-default-rules` | Allow a `--rules` file that does not extend the default, so none of the shipped protections apply. |
| `--strict` | Fail before changing anything if a rule names a DocType or field missing on the site. |
| `--user-password` | Password to set for every user. Random if omitted. |
| `--password-mode per-user` | Give every user a different random password instead of one shared one. They are written to `private/stagesafe-passwords-<time>.csv` (readable only by you), not printed. The file is written before the commit, so a run that cannot save it changes nothing. Takes about 12 ms per user longer. Cannot be combined with `--user-password`. Delete the file when you are done. |
| `--seed` | Repeat the same fake values. Random if omitted. Keep it secret: with a known seed, low-entropy values such as phone numbers can be guessed back from the masked output. |

## What a run does

All database changes happen in one transaction with one commit.

- Disables outbound integrations (email accounts, notifications, webhooks, auto repeat, social login, Google, LDAP) and clears the email queue.
- Locks outbound mail twice (`suspend_email_queue` and `mute_emails`), so the queue will not send. Disabling email accounts alone is not enough, because Frappe can build an outgoing account from `site_config` mail settings. A user pressing Send Now (force send) bypasses the lock, but the queue is cleared, so there is nothing to send unless mail is queued afterwards.
- Deletes every stored Password-field secret (every `__Auth` row except user login passwords), listed or not, and 2FA seeds. The report names the ones that were not in the rules. Secrets kept in ordinary text fields of custom apps are removed only if your rules list them.
- Pauses the scheduler, clears restored sessions and the search index, resets every user's password. The search index must go: masking is a direct update that never re-indexes, so Frappe's search would otherwise still find the real names. Search finds nothing until documents are saved again.
- Masks personal data in User, Contact, Address, Employee, Bank Account and (when installed) ERPNext leads, customers, suppliers and sales and purchase documents. The same real value always becomes the same fake value.

## What it does not cover

Read this before sharing a sanitized site.

- `User.name` is the real email and is not renamed, so real emails remain in user links and `owner` and `modified_by` fields. Likewise document names of Contact, Address, Customer, Supplier and Employee can contain real names.
- History tables unless you pass `--deep`.
- Files and attachments, free-text fields and custom fields that are not in the rules, dates of birth, salary amounts, names typed into documents. `customer_name` and `supplier_name` are left alone, so for an individual they are a real person's name.
- With the default `--password-mode shared`, every user shares one password, so do not expose the site to the internet.
- The restored backup file is still on disk in the site's `private/backups` folder (and `private/files` if you restored files). The run lists the backup files and `--delete-backups` removes them; `private/files` you must clear yourself.
- Very large sites: masking runs in one transaction, so a failure rolls back everything. Measured on generated Frappe-only and ERPNext sites (see Performance below). Not measured: `--deep` on huge history tables, a failure and rollback at 1M rows, real customer data, or MariaDB tuned differently from a default install.

## Performance

Measured 2026-12-10 on a 10 core, 15 GB laptop, Frappe v16, default MariaDB, with fake data: N Contacts (each with one email and one phone row), N Addresses, N/10 Users, N Comments, N Communications. A normal `sanitize` run with the default rules, one transaction, one committed result.

| N | Time | Peak memory |
|---|---|---|
| 10,000 | 12 s | 110 MB |
| 100,000 | 86 s | 112 MB |
| 1,000,000 | 13.7 min | 124 MB |

ERPNext shaped data, same machine: N Customers, N Sales Invoices (with the personal fields the default rules mask), 2N Sales Invoice Items and 2N GL Entries. The ledger rows are not masked, so they only add size.

| N | Rows in those tables | Time | Peak memory |
|---|---|---|---|
| 100,000 | 600,000 | 113 s | 94 MB |
| 1,000,000 | 6,000,000 | 18.3 min | 93 MB |

After the 1M run no real value was left in the masked Customer or Sales Invoice fields. Time grows in line with row count and memory stays flat, because rows are read and written in chunks of 1,000. Your numbers will differ with your hardware, database settings and which doctypes are big. Run `--dry-run` first, then a real run on a copy.

Earlier versions did one UPDATE per row and stopped at about 100,000 rows: Frappe refuses a transaction above 200,000 write statements (`max_writes_per_transaction`). That run failed cleanly and changed nothing. All users now share one stored password hash instead of 1 hash per user, which is the same password for everyone as before.

## Check what is left: `sanitize-scan`

```
bench --site staging.example.com sanitize-scan
```

Read-only. It lists the text columns that still look like they hold email addresses or numbers of 10 or more digits, with counts of rows, never the values. StageSafe's own fake emails (`@example.invalid`) and columns the rules already mask or wipe are skipped. By default it looks at the first 20,000 rows of each table (`--sample 0` for all rows, `--table tabX` for one table, `--top N` for a longer list). A run of 2 s on 293 tables with 20,000 rows each is typical.

Use it after `sanitize` to find free text the rules do not know about. It finds the shape of data, not names, and numbers include many ids and amounts, so read each hit before acting on it. "Nothing found" does not prove a site is clean.

## For app developers: declare your own fields

An app can say which of its fields hold personal data, in its `hooks.py`, in the same shape as a `mask` entry in a rules file:

```python
sanitize_fields = [
	{"doctype": "Acme Client", "fields": {"contact_phone": "phone", "contact_email": "email"}},
]
```

Generators are `address_line`, `blank`, `digits`, `email`, `first_name`, `handle`, `last_name`, `name`, `phone` and `text` (the same as in a rules file). When `sanitize` runs it merges the entries of every installed app into the rules and prints how many fields they added. Your own rules file always wins where it names the same field. A malformed entry stops the run before anything changes, with the entry number. A DocType or field that does not exist on the site is skipped and shown in the plan. `--dry-run` lists everything that will be masked, and `--no-app-hooks` ignores the hooks. Review the plan: an app can only add fields to mask, but a wrong one would change data you wanted to keep.

Only fields that can be masked work: Data, Phone, Small Text, Text, Long Text, Read Only and Text Editor. Fields added through Customize Form belong to no app, so they still need a rules file.

## Safety guard

`sanitize` works on exactly one site, and refuses unless that site's own `site_config.json` has `"stagesafe_allow": true` or you type the exact site name. A site with `stagesafe_block` (set by `sanitize-protect`) is always refused. The guard is open by default, so run `sanitize-protect` on your production site.

As a second net, `sanitize` also refuses when a session on the site was updated in the last 15 minutes: a restored clone is frozen in time, a production site keeps moving. If you really are sanitizing a fresh clone that someone already logged into, add `--allow-live-looking` (`--yes-site` does not override this). `--dry-run` only warns. Change the window with `bench --site <site> set-config stagesafe_live_window_minutes 60`, or set it to 0 to switch the check off. It does not detect a quiet production site with no recent session, so it does not replace `sanitize-protect`.

If a step fails before the commit, everything is rolled back. If a step fails after it, the message says the changes are committed, names each step that failed, and gives the commands to finish by hand (then restart the bench processes so running workers drop their caches).

## Development

```bash
bench --site test_site set-config allow_tests true
bench --site test_site run-tests --app stagesafe
```

Database tests need Redis for the bench. They roll back and never commit. Install `pre-commit` and enable it (`pre-commit install`); CI runs ruff and Semgrep.

## Support and privacy

See [SUPPORT.md](SUPPORT.md) for how to get help and what to include, and [PRIVACY.md](PRIVACY.md): the app makes no network calls and sends nothing anywhere.

## License

MIT
