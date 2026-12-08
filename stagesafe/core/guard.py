"""Safety guard. Runs before anything else and decides whether sanitizing is allowed.

Rules (docs/DESIGN.md section 5):
- `stagesafe_block: true` in site config always refuses (set it on production with `bench --site X sanitize-protect`).
- Otherwise `stagesafe_allow: true` allows, but ONLY when it is in the site's own site_config.json.
  In common_site_config.json it would allow every site on the bench, so it is ignored there.
- Otherwise the operator must type the exact site name (or pass --yes-site).
- A read-only run (--dry-run) writes nothing, so it only honours the block flag.
"""

BLOCK_KEY = "stagesafe_block"
ALLOW_KEY = "stagesafe_allow"


class GuardError(Exception):
	pass


def check_guard(site, conf, confirm=None, prompt=None, own_conf=None, read_only=False):
	"""Return None if allowed, raise GuardError if not. Never changes anything.

	conf: the merged config (site + common). own_conf: the site's own site_config.json only.
	"""
	own = conf if own_conf is None else own_conf

	if conf.get(BLOCK_KEY) or own.get(BLOCK_KEY):
		raise GuardError(f"{site} is marked as blocked ({BLOCK_KEY}). Refusing to sanitize.")

	if read_only:
		return

	if own.get(ALLOW_KEY) is True:
		return

	hint = ""
	if conf.get(ALLOW_KEY) is True:
		hint = (
			f" Note: {ALLOW_KEY} is set in common_site_config.json, which would allow every site on the "
			"bench, so it is ignored. Set it in this site's own site_config.json instead."
		)

	if confirm is None and prompt is not None:
		confirm = prompt(f"This will change data on {site}. Type the site name to continue")

	if confirm != site:
		raise GuardError(
			f"{site} is not marked as staging ({ALLOW_KEY}) and the site name was not confirmed. "
			f"Nothing was changed.{hint}"
		)
