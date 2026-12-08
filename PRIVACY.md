# Privacy

Last checked against version 0.1.0.

## What StageSafe does with data

StageSafe runs entirely on your own bench, against your own site. It reads and changes your site's database as described in the [README](README.md), and nothing else.

- **No network access.** The application code makes no network calls: it does not contact the author, GitHub, Frappe, or anyone else. I checked the code for HTTP, socket, mail and subprocess use and found none.
- **No telemetry or analytics.** Nothing about you, your site or your data is collected or sent anywhere.
- **No data leaves your server.** Masked values are produced locally. No data is used for anything other than the run you start.

## Files it writes

- A JSON report in `sites/<your site>/private/` after a real run. It lists DocType and field names, row counts and the rule settings used. It does not contain data values or secrets. The folder is not served by the web server.
- Nothing else. The new password is printed once to your terminal and is not stored by the app. Your terminal history, scrollback or CI logs may still keep it, and a password given with `--user-password` can appear in shell history.

## The author

I do not collect, store or process any data about the people who use this app. If you email me or open a GitHub issue, I see what you send. GitHub issues are public, so do not post personal data or secrets there (see [SUPPORT.md](SUPPORT.md)).

## Questions

sidharth.thamban@gmail.com

If this policy changes, the change will be visible in this file's history in the repository.
