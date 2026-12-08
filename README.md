# StageSafe

Turn a restored production backup into a safe staging site with one command.

Restoring prod onto staging leaves real personal data, working passwords and API keys, live integrations, a running scheduler and queued mail that can reach real customers. `bench sanitize` cuts the clone off from the outside world, removes secrets and masks personal data, then tells you what it did and what it did not cover.

Frappe v15 and v16. Frappe core only; ERPNext, HRMS, India Compliance and payments DocTypes are handled when installed.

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

The new password for every user (Administrator included) is printed once, before the report, and never saved.

| Option | What it does |
|---|---|
| `--dry-run` | Show the plan and change nothing. Needs no confirmation. |
| `--yes-site NAME` | Confirm the target by name (for scripts). |
| `--deep` | Also clear history tables: Communication, Comment, Version, Activity Log, Error Log, Deleted Document and similar. Destructive. |
| `--rules FILE` | Your own rules. Start the file with `extends: default` to add to the shipped rules. |
| `--strict` | Fail before changing anything if a rule names a DocType or field missing on the site. |
| `--user-password` | Password to set for every user. Random if omitted. |
| `--seed` | Repeat the same fake values. Random if omitted. |

## What a run does

All database changes happen in one transaction with one commit.

- Disables outbound integrations (email accounts, notifications, webhooks, auto repeat, social login, Google, LDAP) and clears the email queue.
- Locks outbound mail twice (`suspend_email_queue` and `mute_emails`). Disabling email accounts alone is not enough, because Frappe can build an outgoing account from `site_config` mail settings.
- Deletes every stored secret except user login passwords, listed or not, and 2FA seeds. The report names secrets that were not in the rules.
- Pauses the scheduler, clears restored sessions, resets every user's password.
- Masks personal data in User, Contact, Address, Employee, Bank Account and (when installed) ERPNext leads, customers, suppliers and sales and purchase documents. The same real value always becomes the same fake value.

## What it does not cover

Read this before sharing a sanitized site.

- `User.name` is the real email and is not renamed, so real emails remain in user links and `owner` and `modified_by` fields.
- History tables unless you pass `--deep`.
- Files and attachments, free-text fields and custom fields that are not in the rules, dates of birth, salary amounts, names typed into documents.
- Every user shares one password, so do not expose the site to the internet.
- Large sites: masking is row by row in one transaction and has only been tested on small data.

## Safety guard

`sanitize` works on exactly one site, and refuses unless that site's own `site_config.json` has `"stagesafe_allow": true` or you type the exact site name. A site with `stagesafe_block` (set by `sanitize-protect`) is always refused. The guard is open by default: nothing detects that a site looks like production, so run `sanitize-protect` on yours.

If a step fails before the commit, everything is rolled back. If a step fails after it, the message says the changes are committed and gives the commands to finish by hand.

## Development

```bash
bench --site test_site set-config allow_tests true
bench --site test_site run-tests --app stagesafe
```

Database tests need Redis for the bench. They roll back and never commit. Install `pre-commit` and enable it (`pre-commit install`); CI runs ruff and Semgrep.

## License

MIT
