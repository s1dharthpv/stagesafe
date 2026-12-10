"""Safety guard. Runs before anything else and decides whether sanitizing is allowed.

Rules (docs/DESIGN.md section 5):
- `stagesafe_block: true` in site config always refuses (set it on production with `bench --site X sanitize-protect`).
- Otherwise `stagesafe_allow: true` allows, but ONLY when it is in the site's own site_config.json.
  In common_site_config.json it would allow every site on the bench, so it is ignored there.
- Otherwise the operator must type the exact site name (or pass --yes-site).
- A read-only run (--dry-run) writes nothing, so it only honours the block flag.
- A live-site check (check_live) refuses when a session was active a moment ago: a restored clone is
  frozen in time, a production site keeps moving. It needs a separate flag to override, which
  --yes-site does not satisfy.
"""

BLOCK_KEY = "stagesafe_block"
ALLOW_KEY = "stagesafe_allow"
WINDOW_KEY = "stagesafe_live_window_minutes"
DEFAULT_LIVE_WINDOW_MINUTES = 15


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


def live_window_minutes(conf):
	"""Minutes of recent session activity that make a site look live. 0 switches the check off."""
	value = conf.get(WINDOW_KEY, DEFAULT_LIVE_WINDOW_MINUTES)
	if isinstance(value, bool) or not isinstance(value, int) or value < 0:
		raise GuardError(f"{WINDOW_KEY} must be a whole number of minutes, 0 or more (got {value!r}).")
	return value


def check_live(site, minutes_since_activity, window, allow_live=False, read_only=False):
	"""Refuse when the site looks live. Returns a warning text for a dry run, else None.

	minutes_since_activity: minutes since the newest session was updated, or None if there is none.
	Quiet production sites (no session in the window) are NOT detected: sanitize-protect is the real
	protection, this is a second net.
	"""
	if window == 0 or minutes_since_activity is None or minutes_since_activity > window:
		return None
	text = (
		f"{site} looks live: a session was active {minutes_since_activity:.0f} minute(s) ago "
		f"(window {window} min). A restored clone has no new activity."
	)
	if read_only:
		return text + " (dry run, nothing changed)"
	if allow_live:
		return None
	raise GuardError(
		text + " Refusing to sanitize. If this really is a fresh clone (for example a tester logged in "
		"after the restore), run again with --allow-live-looking. --yes-site does not override this."
	)
