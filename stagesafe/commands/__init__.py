import click
import frappe
from frappe.commands import get_site, pass_context

from stagesafe.core.guard import GuardError, check_guard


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
	except GuardError as e:
		raise click.ClickException(str(e))

	# Guard passed. The pipeline is not built yet, so fail loudly instead of
	# pretending the site is safe.
	raise click.ClickException(
		"Guard passed, but the isolate and scrub steps are not implemented yet (scaffold only). Nothing was changed."
	)


commands = [sanitize]
