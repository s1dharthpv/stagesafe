# Changelog

## 0.2.0

Changed behaviour (read this before upgrading)
- `sanitize` now refuses a site where a session was updated in the last 15 minutes, because that looks like a live site. Override with `--allow-live-looking` (`--yes-site` does not override it). Change the window with `stagesafe_live_window_minutes` in the site config, or set it to 0 to switch the check off. `--dry-run` only warns. A quiet production site with no recent session is not detected: run `sanitize-protect` on production.
- The default shared password is now stored as one hash for every user instead of one hash each. It is the same password for everyone, as before.

Added
- Large sites: masking reads and writes in chunks. Before, a run stopped at about 100,000 rows with Frappe's limit of 200,000 write statements in one transaction (it rolled back cleanly). Measured with fake data: 1,000,000 rows in 13.7 min, and 6,000,000 rows of ERPNext data (customers, invoices, ledger) in 18.3 min, with flat memory of about 100 MB. See Performance in the README.
- `sanitize_fields` hook: an app can declare its own fields to mask in `hooks.py`. `--no-app-hooks` ignores them.
- `sanitize-scan`: a read-only report of text columns that still look like they hold emails or long numbers. Counts only, never values.
- `--password-mode per-user`: a different random password per user, saved to a private file (mode 0600), never printed.
- `--delete-backups`: remove the backup files in the site's `private/backups` after a successful run.

Known limits (unchanged, see the README)
- `User.name` and document names are not renamed, so real emails and names can remain in links and `owner` fields. A rename pass is not planned for now: it needs a safe way to update every link and an unsafe one could corrupt a staging site.
- Free text, files and attachments, dates of birth and salary amounts are not covered.
- MariaDB only.

## 0.1.0

First release.
