"""Safety guard. Runs before anything else and decides whether sanitizing is allowed.

Rules (from docs/DESIGN.md section 5):
- `stagesafe_block: true` in site config always refuses. Set it on production.
- Otherwise `stagesafe_allow: true` in site config allows.
- Otherwise the operator must type the exact site name (or pass --yes-site).
"""

BLOCK_KEY = "stagesafe_block"
ALLOW_KEY = "stagesafe_allow"


class GuardError(Exception):
	pass


def check_guard(site, conf, confirm=None, prompt=None):
	"""Return None if allowed, raise GuardError if not. Never changes anything."""
	if conf.get(BLOCK_KEY):
		raise GuardError(f"{site} is marked as blocked ({BLOCK_KEY}). Refusing to sanitize.")

	if conf.get(ALLOW_KEY) is True:
		return

	if confirm is None and prompt is not None:
		confirm = prompt(f"This will change data on {site}. Type the site name to continue")

	if confirm != site:
		raise GuardError(
			f"{site} is not marked as staging ({ALLOW_KEY}) and the site name was not confirmed. Nothing was changed."
		)
