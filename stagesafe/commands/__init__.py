import click
import frappe
from frappe.commands import get_site, pass_context

from stagesafe.core import runner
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
@click.option("--profile", default="default", show_default=True, help="Shipped rules profile to use.")
@click.option(
	"--rules",
	"rules_file",
	default=None,
	type=click.Path(exists=True, dir_okay=False),
	help="Your own rules file. Start it with `extends: default` to add to the default rules.",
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
def sanitize(context, dry_run, yes_site, profile, rules_file, strict, user_password, seed, deep):
	"""Make a restored copy of production safe to use as staging."""
	sites = getattr(context, "sites", None) or []
	if len(sites) != 1:
		raise click.ClickException(
			f"sanitize works on exactly one site, got {len(sites)}. Use --site <name>, not --site all."
		)
	site = get_site(context)
	frappe.init(site)
	click.echo(f"Target site: {site}")
	try:
		own_conf = frappe.get_file_json(frappe.get_site_path("site_config.json"))
		check_guard(
			site,
			frappe.get_site_config(),
			confirm=yes_site,
			prompt=click.prompt,
			own_conf=own_conf,
			read_only=dry_run,
		)
		rules = load_rules(profile, path=rules_file)
		if deep:
			rules = apply_deep(rules)
	except (GuardError, RulesError) as e:
		frappe.destroy()
		raise click.ClickException(str(e))

	frappe.connect()
	try:
		runner.run(
			rules,
			dry_run=dry_run,
			user_password=user_password,
			seed=seed,
			echo=click.echo,
			strict=strict,
			profile=rules_file or profile,
		)
		if not dry_run:
			click.echo(RESIDUAL)
	except runner.PreCommitError as e:
		raise click.ClickException(f"Failed before commit, rolled back, nothing was changed. ({e})")
	except runner.PostCommitError as e:
		raise click.ClickException(
			"The database changes ARE committed, but a step after the commit failed: "
			f"{e}\nThe scheduler pause and the report may be missing. "
			f"Fix the cause (for example permissions on site_config.json) and run: bench --site {site} set-config pause_scheduler 1"
		)
	finally:
		frappe.destroy()


@click.command("sanitize-protect")
@pass_context
def protect(context):
	"""Mark a site as production, so `sanitize` can never run on it."""
	from frappe.installer import update_site_config

	site = get_site(context)
	frappe.init(site)
	try:
		update_site_config("stagesafe_block", 1)
		click.echo(f"{site} is now protected: sanitize will refuse to run on it.")
	finally:
		frappe.destroy()


commands = [sanitize, protect]
