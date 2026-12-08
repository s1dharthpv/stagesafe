import click
import frappe
from frappe.commands import get_site, pass_context

from stagesafe.core import isolate, report
from stagesafe.core.guard import GuardError, check_guard
from stagesafe.core.rules import RulesError, load_rules

NOT_SAFE = (
	"NOTE: the scrub step (passwords, personal data) is not built yet. "
	"This site is isolated from outside systems but still holds real personal data. "
	"Do NOT treat it as safe."
)


@click.command("sanitize")
@click.option("--dry-run", is_flag=True, help="Show the plan and change nothing.")
@click.option("--yes-site", default=None, help="Confirm by passing the exact site name (for CI).")
@click.option("--profile", default="default", show_default=True, help="Rules profile to use.")
@pass_context
def sanitize(context, dry_run, yes_site, profile):
	"""Make a restored copy of production safe to use as staging."""
	site = get_site(context)
	frappe.init(site)
	try:
		check_guard(site, frappe.get_site_config(), confirm=yes_site, prompt=click.prompt)
		rules = load_rules(profile)
	except (GuardError, RulesError) as e:
		raise click.ClickException(str(e))

	frappe.connect()
	try:
		plan = isolate.build_plan(rules)
		if dry_run:
			click.echo(report.format_plan(plan, dry_run=True))
			return
		isolate.apply_plan(plan)
		frappe.db.commit()
		isolate.finalize(plan)
		click.echo(report.format_plan(plan, dry_run=False))
		click.echo("Report: " + report.write_json(plan, dry_run=False, profile=profile))
		click.echo(NOT_SAFE)
	except Exception as e:
		frappe.db.rollback()
		raise click.ClickException(f"Failed, rolled back. Nothing was changed. ({e})")
	finally:
		frappe.destroy()


commands = [sanitize]
