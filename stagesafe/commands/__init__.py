import click
import frappe
from frappe.commands import get_site, pass_context

from stagesafe.core import runner, scan
from stagesafe.core.backups import backup_files, delete_backup_files
from stagesafe.core.guard import GuardError, check_guard, check_live, live_window_minutes
from stagesafe.core.rules import RulesError, apply_deep, load_rules, merge_app_hooks


def residual(deep):
	"""What a run did NOT cover. Plain, so nobody mistakes a finished run for a fully safe site."""
	lines = [
		"Still NOT covered in this version (review before sharing this site):",
		"  - Primary keys: User.name is the real email and stays as is, so real emails remain in user links and owner/modified_by fields.",
		"  - Document names (Contact, Address, Customer, Supplier, Employee) can contain real names and are not renamed.",
	]
	if not deep:
		lines.append(
			"  - Communication, Comment, Version, Activity Log, Error Log and similar history still hold real data (use --deep to clear them)."
		)
	lines += [
		"  - Files and attachments, free-text fields not in the rules, custom fields not in the rules, dates of birth, salary amounts.",
		"  - Names typed into documents (customer_name on invoices and so on). customer_name, supplier_name and a lead's company_name are left alone; for an individual they are a real person's name.",
		"  - Secrets in ordinary text fields of custom apps are removed only if your rules list them.",
		"  - The restored backup is still on disk in the site's private/backups folder (use --delete-backups), and private/files if you restored files.",
		"  - With the default --password-mode shared, every user shares one password, so do not expose this site to the internet.",
	]
	return "\n".join(lines)


def _add_app_hooks(rules):
	"""Merge the sanitize_fields hooks of installed apps into the rules and say what was taken."""
	entries = frappe.get_hooks("sanitize_fields")
	if not isinstance(entries, list) or not entries:
		return rules
	rules, added, skipped = merge_app_hooks(rules, entries)
	click.echo(
		f"Installed apps declare {added} more field(s) to mask (sanitize_fields). Use --no-app-hooks to ignore."
	)
	if skipped:
		click.echo(f"  Already in your rules, kept as you set them: {', '.join(skipped)}")
	return rules


def _report_backups(delete, dry_run):
	"""Say what backup files sit on disk, and delete them only when asked. Runs after the commit."""
	site_path = frappe.get_site_path()
	files = backup_files(site_path)
	if not files:
		return
	if dry_run:
		verb = "would delete" if delete else "would stay on disk (use --delete-backups to remove them)"
		click.echo(f"Backup files in {site_path}/private/backups: {len(files)} file(s) {verb}.")
		return
	if not delete:
		click.echo(
			f"{len(files)} backup file(s) still hold the real data in {site_path}/private/backups. "
			"Delete them yourself, or run again with --delete-backups."
		)
		return
	deleted, failed = delete_backup_files(site_path)
	click.echo(f"Deleted {len(deleted)} backup file(s) from {site_path}/private/backups.")
	for path, err in failed:
		click.echo(f"Could not delete {path}: {err}")


def _require_one_site(context, command):
	sites = getattr(context, "sites", None) or []
	if len(sites) != 1:
		raise click.ClickException(
			f"{command} works on exactly one site, got {len(sites)}. Use --site <name>, not --site all."
		)


def _read_own_site_config():
	"""The site's OWN site_config.json. A missing, corrupt or non-object file stops the run.

	An empty/null file counts as no settings (not as 'use the merged config'), so an allow flag that
	only exists in common_site_config.json can never be picked up through a broken site file.
	"""
	path = frappe.get_site_path("site_config.json")
	try:
		data = frappe.get_file_json(path)
	except (OSError, ValueError) as e:
		raise GuardError(f"{path} is missing or not valid JSON ({e}). Refusing to run.")
	if data is None:
		return {}
	if not isinstance(data, dict):
		raise GuardError(f"{path} must contain a JSON object. Refusing to run.")
	return data


def _minutes_since_last_session():
	"""Minutes since the newest session was updated, or None if there is no session.

	Needs an open database connection. Raises on a database error; the caller decides what that means.
	"""
	from frappe.utils import get_datetime, now_datetime

	last = frappe.db.sql("select max(lastupdate) from `tabSessions`")[0][0]
	if not last:
		return None
	return max((now_datetime() - get_datetime(last)).total_seconds() / 60, 0)


def _live_check(site, window, allow_live, dry_run):
	"""Refuse a live-looking site before anything is written. A failed probe warns and goes on."""
	if window == 0:
		return
	try:
		minutes = _minutes_since_last_session()
	except Exception as e:
		click.echo(f"Warning: could not check whether {site} looks live ({e}). Check it yourself.")
		return
	warning = check_live(site, minutes, window, allow_live=allow_live, read_only=dry_run)
	if warning:
		click.echo(f"Warning: {warning}")


@click.command("sanitize")
@click.option("--dry-run", is_flag=True, help="Show the plan and change nothing.")
@click.option("--yes-site", default=None, help="Confirm by passing the exact site name (for CI).")
@click.option(
	"--allow-live-looking",
	"allow_live",
	is_flag=True,
	help="Run even though a session was active recently (a fresh clone someone already logged into).",
)
@click.option(
	"--no-app-hooks",
	"no_app_hooks",
	is_flag=True,
	help="Ignore the sanitize_fields hooks that installed apps declare in their hooks.py.",
)
@click.option(
	"--password-mode",
	type=click.Choice(["shared", "per-user"]),
	default="shared",
	show_default=True,
	help="shared: one password for every user, printed once. per-user: a different random password per user, saved to a private file.",
)
@click.option(
	"--delete-backups",
	is_flag=True,
	help="After a successful run, delete the files in this site's private/backups folder (they hold the real data).",
)
@click.option("--profile", default="default", show_default=True, help="Shipped rules profile to use.")
@click.option(
	"--rules",
	"rules_file",
	default=None,
	type=click.Path(exists=True, dir_okay=False),
	help="Your own rules file. Start it with `extends: default` to add to the default rules.",
)
@click.option(
	"--no-default-rules",
	"no_default_rules",
	is_flag=True,
	help="Allow a --rules file that does not extend the default rules (none of the shipped protections apply).",
)
@click.option(
	"--strict",
	is_flag=True,
	help="Fail before changing anything if a rule targets a DocType or field missing on this site.",
)
@click.option(
	"--user-password", default=None, help="Password to set for every user. Random if omitted (shown once)."
)
@click.option(
	"--seed", default=None, help="Seed for fake values. Same seed gives the same output. Random if omitted."
)
@click.option(
	"--deep",
	is_flag=True,
	help="Also clear history tables (Communication, Comment, Version, logs). Destructive.",
)
@pass_context
def sanitize(
	context,
	dry_run,
	yes_site,
	allow_live,
	delete_backups,
	no_app_hooks,
	password_mode,
	profile,
	rules_file,
	no_default_rules,
	strict,
	user_password,
	seed,
	deep,
):
	"""Make a restored copy of production safe to use as staging."""
	_require_one_site(context, "sanitize")
	if password_mode == "per-user" and user_password:
		raise click.UsageError(
			"--user-password sets one password for everyone: it cannot be used with --password-mode per-user."
		)
	site = get_site(context)
	frappe.init(site)
	click.echo(f"Target site: {site}")
	try:
		own_conf = _read_own_site_config()
		check_guard(
			site,
			frappe.get_site_config(),
			confirm=yes_site,
			prompt=click.prompt,
			own_conf=own_conf,
			read_only=dry_run,
		)
		window = live_window_minutes(frappe.get_site_config())
		rules = load_rules(profile, path=rules_file, allow_standalone=no_default_rules)
		if not no_app_hooks:
			rules = _add_app_hooks(rules)
		if deep:
			if not rules["isolate"]["deep_clear_rows"]:
				raise RulesError(
					"--deep has nothing to clear: your rules have no isolate.deep_clear_rows. "
					"Use `extends: default`, or list the history tables yourself."
				)
			rules = apply_deep(rules)
	except (GuardError, RulesError) as e:
		frappe.destroy()
		raise click.ClickException(str(e))

	frappe.connect()
	try:
		_live_check(site, window, allow_live, dry_run)
		runner.run(
			rules,
			dry_run=dry_run,
			user_password=user_password,
			seed=seed,
			echo=click.echo,
			strict=strict,
			profile=rules_file or profile,
			password_mode=password_mode,
		)
		if not dry_run:
			click.echo(residual(deep))
		_report_backups(delete_backups, dry_run)
	except GuardError as e:
		raise click.ClickException(str(e))
	except runner.PreCommitError as e:
		raise click.ClickException(f"Failed before commit, rolled back, nothing was changed. ({e})")
	except runner.PostCommitError as e:
		raise click.ClickException(
			"The database changes ARE committed, but these steps after the commit failed: "
			f"{e}\n"
			"Fix the cause (for example permissions on the site folder), then finish by hand: "
			f"bench --site {site} set-config pause_scheduler 1 && "
			f"bench --site {site} set-config mute_emails 1 && bench --site {site} clear-cache\n"
			"Then restart the bench processes: running web and worker processes keep caches in memory."
		)
	finally:
		frappe.destroy()


@click.command("sanitize-protect")
@pass_context
def protect(context):
	"""Mark a site as production, so `sanitize` can never run on it."""
	from frappe.installer import update_site_config

	_require_one_site(context, "sanitize-protect")
	site = get_site(context)
	frappe.init(site)
	try:
		update_site_config("stagesafe_block", 1)
		click.echo(f"{site} is now protected: sanitize will refuse to run on it.")
	finally:
		frappe.destroy()


@click.command("sanitize-scan")
@click.option(
	"--sample",
	default=20000,
	show_default=True,
	type=click.IntRange(min=0),
	help="Rows to look at in each table (the first ones). 0 means all rows.",
)
@click.option(
	"--top", default=30, show_default=True, type=click.IntRange(min=1), help="How many columns to list."
)
@click.option("--table", "tables", multiple=True, help="Only this table (like tabContact). Repeat for more.")
@pass_context
def scan_command(context, sample, top, tables):
	"""Read-only: list text columns that still look like they hold emails or phone numbers.

	Counts only, never the values. Columns that the rules already mask or wipe are skipped.
	"""
	_require_one_site(context, "sanitize-scan")
	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	try:
		rules = _add_app_hooks(load_rules("default"))
		columns = scan.text_columns(frappe.db)
		only = set(tables) or None
		findings = scan.scan(
			frappe.db,
			columns,
			skip=scan.masked_columns(rules),
			sample=sample,
			only=only,
			on_error=lambda t, e: click.echo(f"Could not scan {t}: {e}"),
		)
		count = len([t for t in columns if not only or t in only])
		click.echo(scan.format_report(findings, count, sample, top=top))
	finally:
		frappe.destroy()


commands = [sanitize, protect, scan_command]
