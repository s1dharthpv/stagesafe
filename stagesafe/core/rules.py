"""Load and validate a rules profile. Typos in a rules file must fail loudly, never be ignored."""

import copy
import re
from pathlib import Path

import yaml

from stagesafe.core.generators import NAMES as GENERATOR_NAMES

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
_PROFILE_RE = re.compile(r"^[a-z0-9_]+$")
_FIELD_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_TOP_KEYS = {"profile", "isolate", "scrub"}
_ISOLATE_KEYS = {
	"pause_scheduler",
	"mute_emails",
	"wipe_all_auth",
	"wipe_two_factor",
	"set_values",
	"clear_rows",
	"deep_clear_rows",
	"secrets",
}
_SCRUB_KEYS = {"reset_passwords", "clear_sessions", "clear_search_index", "mask"}


class RulesError(Exception):
	pass


def load_rules(profile="default", path=None, _allow_extends=True, allow_standalone=False):
	"""Return validated rules for a shipped profile, or for an explicit file path.

	A rules file may say `extends: <profile>` to ADD to a shipped profile (lists are appended,
	so the base protections are never dropped). Booleans override only when set explicitly.

	A file given by path that does NOT extend a shipped profile starts from nothing: no integration is
	disabled, no secret wiped, nothing masked, yet the run would still print APPLIED. That is refused
	unless `allow_standalone` is set (the --no-default-rules flag).
	"""
	user_file = path is not None
	if path is None:
		if not _PROFILE_RE.match(profile or ""):
			raise RulesError(f"Invalid profile name: {profile!r}")
		path = RULES_DIR / f"{profile}.yaml"
	path = Path(path)
	if not path.is_file():
		raise RulesError(f"Rules file not found: {path}")
	try:
		data = yaml.safe_load(path.read_text())
	except yaml.YAMLError as e:
		raise RulesError(f"Rules file is not valid YAML: {e}")

	if isinstance(data, dict) and "extends" in data:
		if not _allow_extends:
			raise RulesError("'extends' is only allowed in your own rules file, not in a shipped profile.")
		raw = dict(data)
		base_name = raw.pop("extends")
		if not isinstance(base_name, str) or not _PROFILE_RE.match(base_name):
			raise RulesError(f"'extends' must be the name of a shipped profile, got {base_name!r}.")
		base = load_rules(base_name, _allow_extends=False)
		return _merge(base, validate_rules(raw), raw)
	if user_file and not allow_standalone:
		raise RulesError(
			"Your rules file does not start with `extends: default`, so NONE of the shipped protections "
			"would apply (no integration disabled, no secret wiped, nothing masked). Add `extends: default`, "
			"or pass --no-default-rules if you really want only your own rules."
		)
	return validate_rules(data)


def _refuse_to_undo_base_values(base, child):
	"""Your rules may add to the base but must not flip a value it protects (such as re-enabling email)."""
	protected = {(r["doctype"], f): v for r in base["isolate"]["set_values"] for f, v in r["values"].items()}
	for rule in child["isolate"]["set_values"]:
		for field, value in rule["values"].items():
			key = (rule["doctype"], field)
			if key in protected and protected[key] != value:
				raise RulesError(
					f"Your rules would undo a shipped protection: {key[0]}.{field} is set to "
					f"{protected[key]!r} by the default profile and your file sets {value!r}."
				)


def _merge(base, child, raw):
	"""Append the child's lists to the base. A boolean changes only if the child set it."""
	_refuse_to_undo_base_values(base, child)
	out = copy.deepcopy(base)
	out["profile"] = child["profile"]
	iso_raw = raw.get("isolate") or {}
	scrub_raw = raw.get("scrub") or {}
	for key in ("set_values", "secrets"):
		out["isolate"][key] += child["isolate"][key]
	for key in ("clear_rows", "deep_clear_rows"):
		out["isolate"][key] += [d for d in child["isolate"][key] if d not in out["isolate"][key]]
	for key in ("pause_scheduler", "mute_emails", "wipe_all_auth", "wipe_two_factor"):
		if key in iso_raw:
			out["isolate"][key] = child["isolate"][key]
	out["scrub"]["mask"] += child["scrub"]["mask"]
	for key in ("reset_passwords", "clear_sessions", "clear_search_index"):
		if key in scrub_raw:
			out["scrub"][key] = child["scrub"][key]
	return out


def validate_rules(data):
	if not isinstance(data, dict):
		raise RulesError("Rules must be a mapping.")
	_no_unknown(data, _TOP_KEYS, "top level")

	isolate = data.get("isolate") or {}
	if not isinstance(isolate, dict):
		raise RulesError("'isolate' must be a mapping.")
	_no_unknown(isolate, _ISOLATE_KEYS, "isolate")

	out = {
		"profile": str(data.get("profile", "custom")),
		"isolate": {
			"pause_scheduler": _bool(isolate.get("pause_scheduler", True), "isolate.pause_scheduler"),
			"mute_emails": _bool(isolate.get("mute_emails", True), "isolate.mute_emails"),
			"wipe_all_auth": _bool(isolate.get("wipe_all_auth", True), "isolate.wipe_all_auth"),
			"wipe_two_factor": _bool(isolate.get("wipe_two_factor", True), "isolate.wipe_two_factor"),
			"set_values": [_set_value(r) for r in _list(isolate, "set_values")],
			"clear_rows": [_doctype(r, "isolate.clear_rows") for r in _list(isolate, "clear_rows")],
			"deep_clear_rows": [
				_doctype(r, "isolate.deep_clear_rows") for r in _list(isolate, "deep_clear_rows")
			],
			"secrets": [_secret(r) for r in _list(isolate, "secrets")],
		},
		"scrub": _scrub(data.get("scrub") or {}),
	}
	return out


def merge_app_hooks(rules, entries):
	"""Add the mask entries that installed apps declare in their hooks.py (`sanitize_fields`).

	Each entry has the same shape as a rules-file mask entry: {"doctype": ..., "fields": {field: generator}}.
	Returns (new_rules, added, skipped): `added` counts the field rules taken, `skipped` lists
	"Doctype.field" already covered by your rules (your rules always win). A malformed entry raises
	RulesError, because an app that thinks its field is masked when it is not is worse than a stopped run.
	"""
	if not isinstance(entries, list):
		raise RulesError("sanitize_fields must be a list of {doctype, fields} entries.")
	out = copy.deepcopy(rules)
	have = {(m["doctype"], f) for m in out["scrub"]["mask"] for f in m["fields"]}
	added, skipped = 0, []
	for i, raw in enumerate(entries, 1):
		try:
			entry = _mask(raw)
		except RulesError as e:
			raise RulesError(f"sanitize_fields hook entry {i} is invalid: {e}") from e
		fresh = {}
		for field, generator in entry["fields"].items():
			if (entry["doctype"], field) in have:
				skipped.append(f"{entry['doctype']}.{field}")
			else:
				fresh[field] = generator
				have.add((entry["doctype"], field))
		if fresh:
			out["scrub"]["mask"].append({"doctype": entry["doctype"], "fields": fresh})
			added += len(fresh)
	return out, added, skipped


def apply_deep(rules):
	"""Return a copy of the rules with deep_clear_rows added to clear_rows (no duplicates)."""
	out = copy.deepcopy(rules)
	iso = out["isolate"]
	iso["clear_rows"] = iso["clear_rows"] + [d for d in iso["deep_clear_rows"] if d not in iso["clear_rows"]]
	return out


def _no_unknown(mapping, allowed, where):
	unknown = set(mapping) - allowed
	if unknown:
		raise RulesError(f"Unknown key(s) in {where}: {sorted(unknown)}")


def _list(mapping, key):
	value = mapping.get(key) or []
	if not isinstance(value, list):
		raise RulesError(f"'{key}' must be a list.")
	return value


def _bool(value, where):
	if not isinstance(value, bool):
		raise RulesError(f"{where} must be true or false.")
	return value


def _doctype(value, where):
	if not isinstance(value, str) or not value.strip():
		raise RulesError(f"{where}: DocType name must be a non-empty string.")
	return value


def _field(value, where):
	if not isinstance(value, str) or not _FIELD_RE.match(value):
		raise RulesError(f"{where}: invalid fieldname {value!r}.")
	return value


def _set_value(rule):
	if not isinstance(rule, dict):
		raise RulesError("Each set_values entry must be a mapping.")
	_no_unknown(rule, {"doctype", "values"}, "set_values entry")
	doctype = _doctype(rule.get("doctype"), "set_values")
	values = rule.get("values")
	if not isinstance(values, dict) or not values:
		raise RulesError(f"set_values for {doctype}: 'values' must be a non-empty mapping.")
	for field, value in values.items():
		_field(field, f"set_values {doctype}")
		if not isinstance(value, (int, str)) or isinstance(value, bool):
			raise RulesError(f"set_values {doctype}.{field}: value must be an int or string.")
	return {"doctype": doctype, "values": dict(values)}


def _secret(rule):
	if not isinstance(rule, dict):
		raise RulesError("Each secrets entry must be a mapping.")
	_no_unknown(rule, {"doctype", "fields"}, "secrets entry")
	doctype = _doctype(rule.get("doctype"), "secrets")
	fields = rule.get("fields")
	if not isinstance(fields, list) or not fields:
		raise RulesError(f"secrets for {doctype}: 'fields' must be a non-empty list.")
	return {"doctype": doctype, "fields": [_field(f, f"secrets {doctype}") for f in fields]}


def _scrub(scrub):
	if not isinstance(scrub, dict):
		raise RulesError("'scrub' must be a mapping.")
	_no_unknown(scrub, _SCRUB_KEYS, "scrub")
	return {
		"reset_passwords": _bool(scrub.get("reset_passwords", True), "scrub.reset_passwords"),
		"clear_sessions": _bool(scrub.get("clear_sessions", True), "scrub.clear_sessions"),
		"clear_search_index": _bool(scrub.get("clear_search_index", True), "scrub.clear_search_index"),
		"mask": [_mask(r) for r in _list(scrub, "mask")],
	}


def _mask(rule):
	if not isinstance(rule, dict):
		raise RulesError("Each mask entry must be a mapping.")
	_no_unknown(rule, {"doctype", "fields"}, "mask entry")
	doctype = _doctype(rule.get("doctype"), "mask")
	fields = rule.get("fields")
	if not isinstance(fields, dict) or not fields:
		raise RulesError(f"mask for {doctype}: 'fields' must be a non-empty mapping of field to generator.")
	for field, generator in fields.items():
		_field(field, f"mask {doctype}")
		if generator not in GENERATOR_NAMES:
			raise RulesError(
				f"mask {doctype}.{field}: unknown generator {generator!r}. Use one of {sorted(GENERATOR_NAMES)}."
			)
	return {"doctype": doctype, "fields": dict(fields)}
