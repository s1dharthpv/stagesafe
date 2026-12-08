import secrets

import click
import frappe
from frappe.commands import get_site, pass_context

from stagesafe.core import isolate, report, scrub
from stagesafe.core.guard import GuardError, check_guard
from stagesafe.core.rules import RulesError, apply_deep, load_rules

RESIDUAL = """Still NOT covered in this version (review before sharing this site):
  - Primary keys: User.name is the real email and stays as is, so real emails remain in user links and owner/modified_by fields.
  - Unless you passed --deep: Communication, Comment, Version, Activity Log, Error Log and similar history still hold real data (names, emails, old values).
  - Files and attachments, free-text fields not in the rules, custom fields not in the rules, dates of birth, salary amounts.
  - Names typed into documents (customer_name on invoices and so on)."""


@click.command("sanitize")
@click.option("--dry-run", is_flag=True, help="Show the plan and change nothing.")
@click.option("--yes-site", default=None, help="Confirm by passing the exact site name (for CI).")
@click.option("--profile", default="default", show_default=True, help="Rules profile to use.")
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
def sanitize(context, dry_run, yes_site, profile, user_password, seed, deep):
	"""Make a restored copy of production safe to use as staging."""
	site = get_site(context)
	frappe.init(site)
	try:
		check_guard(site, frappe.get_site_config(), confirm=yes_site, prompt=click.prompt)
		rules = load_rules(profile)
		if deep:
			rules = apply_deep(rules)
	except (GuardError, RulesError) as e:
		raise click.ClickException(str(e))

	frappe.connect()
	try:
		iso_plan = isolate.build_plan(rules)
		scrub_plan = scrub.build_plan(rules)
		plan = iso_plan + scrub_plan
		if dry_run:
			click.echo(report.format_plan(plan, dry_run=True))
			return
		password = user_password or secrets.token_urlsafe(9)
		isolate.apply_plan(iso_plan)
		scrub.apply_plan(scrub_plan, seed or secrets.token_hex(8), password)
		# One deliberate commit: isolate and scrub succeed together or roll back together (see except below).
		frappe.db.commit()  # nosemgrep
		isolate.finalize(iso_plan)
		click.echo(report.format_plan(plan, dry_run=False))
		click.echo("Report: " + report.write_json(plan, dry_run=False, profile=profile))
		if rules["scrub"]["reset_passwords"]:
			click.echo(f"Password for ALL users (including Administrator), shown once, not saved: {password}")
		click.echo(RESIDUAL)
	except Exception as e:
		frappe.db.rollback()
		raise click.ClickException(f"Failed, rolled back. Nothing was changed. ({e})")
	finally:
		frappe.destroy()


commands = [sanitize]
