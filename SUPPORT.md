# Support

StageSafe is a small personal project. Help is best effort, with no response-time promise.

## Where to ask

- **Bugs and questions:** open an issue at https://github.com/s1dharthpv/stagesafe/issues
- **Anything you should not post publicly** (for example a security problem): email sidharth.thamban@gmail.com

## What to include

- Frappe version, ERPNext version if installed, and `stagesafe` version (`0.1.0` or later).
- The exact command you ran, and the output with anything private removed.
- Whether the run was `--dry-run` or a real run, and the site's MariaDB version.

## Please do not post

Real personal data, passwords, API keys, the contents of `site_config.json`, or the report file from a real site without reading it first. Issues on GitHub are public. The report lists DocType and field names and counts only, but check it before sharing.

## Supported

Frappe v15 and v16 on MariaDB. Postgres is not supported. Known limits are listed in the [README](README.md). A report that a limit listed there exists is not a bug, but a limit that is missing from the list is worth telling me about.

## Before you run it on a real site

Run `--dry-run` first, work on a restored copy and never on production, and run `sanitize-protect` on production so the command cannot run there.
