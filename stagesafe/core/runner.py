"""Run a sanitize pass. Kept separate from the click command so the commit boundary is testable.

Failure model (this matters, see tests/test_runner.py):
- Anything that fails BEFORE the commit is rolled back and raises PreCommitError.
- The commit is the point of no return.
- Anything that fails AFTER the commit raises PostCommitError. The database is already changed,
  so the new password is printed first and the error says so plainly. Every post-commit step still
  runs even if an earlier one failed, and the error lists all that did.
"""

import csv
import os
import secrets
import time

import frappe

from stagesafe.core import isolate, report, scrub


class PreCommitError(Exception):
	"""Failed before the commit. Everything was rolled back."""


class PostCommitError(Exception):
	"""Failed after the commit. The database changes ARE applied."""


def write_credentials(credentials):
	"""Write (user, password) pairs to a new file only the owner can read. Returns its path.

	Done BEFORE the commit, so a run that cannot save the passwords fails and rolls back instead of
	leaving users with passwords nobody knows. O_EXCL: never overwrites an existing file.
	"""
	path = frappe.get_site_path("private", f"stagesafe-passwords-{time.strftime('%Y%m%d-%H%M%S')}.csv")
	fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
	with os.fdopen(fd, "w", newline="") as f:
		writer = csv.writer(f)
		writer.writerow(["user", "password"])
		writer.writerows(credentials)
	return path


def run(
	rules, *, dry_run, user_password, seed, echo, strict=False, profile="default", password_mode="shared"
):
	iso_plan = isolate.build_plan(rules)
	scrub_plan = scrub.build_plan(rules)
	plan = iso_plan + scrub_plan

	if strict:
		skipped = [a for a in plan if a.kind == "skip"]
		if skipped:
			names = ", ".join(f"{a.doctype}{'.' + a.field if a.field else ''}" for a in skipped)
			raise PreCommitError(f"--strict: {len(skipped)} rule target(s) missing on this site: {names}")

	if dry_run:
		echo(report.format_plan(plan, dry_run=True))
		return plan

	password = user_password or secrets.token_urlsafe(12)
	per_user = password_mode == "per-user" and rules["scrub"]["reset_passwords"]
	credentials = [] if per_user else None
	creds_path = None
	try:
		isolate.apply_plan(iso_plan)
		scrub.apply_plan(scrub_plan, seed or secrets.token_hex(8), password, credentials=credentials)
		if per_user:
			creds_path = write_credentials(credentials)
		# The one deliberate commit: isolate and scrub succeed together or roll back together.
		frappe.db.commit()  # nosemgrep
	except Exception as e:
		frappe.db.rollback()
		if creds_path:
			try:
				os.remove(creds_path)  # the passwords were never applied, so the file would mislead
			except OSError:
				pass
		raise PreCommitError(str(e)) from e

	# Committed. Show the password (or where the passwords are) before anything else can fail.
	if per_user:
		echo(
			f"Each user (including Administrator) has a different random password. They are in {creds_path} "
			"(readable only by you). Move or delete that file when you are done."
		)
	elif rules["scrub"]["reset_passwords"]:
		echo(f"Password for ALL users (including Administrator), shown once, not saved: {password}")

	# Each step is independent: one failure (say a read-only site folder) must not skip the others,
	# above all the cache clear, or running workers keep serving the old rows.
	steps = (
		("config write (scheduler pause, mail mute)", lambda: isolate.finalize(iso_plan)),
		("cache clear", frappe.clear_cache),
		("report", lambda: echo(report.format_plan(plan, dry_run=False))),
		("report file", lambda: echo("Report: " + report.write_json(plan, dry_run=False, profile=profile))),
	)
	failures = []
	for label, step in steps:
		try:
			step()
		except Exception as e:
			failures.append(f"{label}: {e}")
	if failures:
		raise PostCommitError("; ".join(failures))
	return plan
