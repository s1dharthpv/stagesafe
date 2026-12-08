"""Isolate step: cut a restored site off from the outside world.

plan() only reads. apply() writes but never commits and never clears the cache (the runner does
that AFTER the commit, otherwise a running worker could re-cache the old rows), so the caller
can roll everything back on error. The one non-transactional piece (pausing the scheduler in site_config) is finalize(),
which the caller runs after a successful commit.
"""

import re
from dataclasses import dataclass

import frappe

TEXT_TYPES = {"Data", "Small Text", "Text", "Long Text", "Code", "Password", "Link"}

# Config keys that look like secrets. Only the NAMES are ever shown, never the values.
_SECRET_KEY_RE = re.compile(
	r"(password|passwd|secret|token|api_key|private_key|encryption_key|mail_login)", re.I
)
_EXPECTED_KEYS = {"db_password"}  # staging needs its own database password


@dataclass
class Action:
	kind: str  # set_value | delete_rows | blank_field | delete_password | pause_scheduler | skip
	doctype: str = ""
	field: str = ""
	value: object = None
	count: int = 0
	note: str = ""
	unique: bool = False  # the column has a UNIQUE index, so blank means NULL, not ''


def _meta(doctype):
	"""Return the DocType meta, or None if the DocType (or its table) is not on this site."""
	if not frappe.db.exists("DocType", doctype):
		return None
	meta = frappe.get_meta(doctype)
	if not meta.issingle and not frappe.db.table_exists(doctype):
		return None
	return meta


def _skip(doctype, note, field=""):
	return Action("skip", doctype, field, note=note)


def build_plan(rules):
	iso = rules["isolate"]
	plan = []

	for rule in iso["set_values"]:
		dt = rule["doctype"]
		meta = _meta(dt)
		if meta is None:
			plan.append(_skip(dt, "DocType not on this site"))
			continue
		for field, value in rule["values"].items():
			if not meta.has_field(field):
				plan.append(_skip(dt, "field not on this site", field))
				continue
			if meta.issingle:
				count = int(str(frappe.db.get_single_value(dt, field) or "0") != str(value))
			else:
				count = frappe.db.count(dt, {field: ["!=", value]})
			plan.append(Action("set_value", dt, field, value, count))

	for dt in iso["clear_rows"]:
		meta = _meta(dt)
		if meta is None or meta.issingle:
			plan.append(_skip(dt, "DocType not on this site or is a Single"))
			continue
		plan.append(Action("delete_rows", dt, count=frappe.db.count(dt)))

	for rule in iso["secrets"]:
		dt = rule["doctype"]
		meta = _meta(dt)
		if meta is None:
			plan.append(_skip(dt, "DocType not on this site"))
			continue
		for field in rule["fields"]:
			df = meta.get_field(field)
			if df is None:
				plan.append(_skip(dt, "field not on this site", field))
			elif df.fieldtype not in TEXT_TYPES:
				plan.append(_skip(dt, f"unsupported fieldtype {df.fieldtype}", field))
			elif df.fieldtype == "Password":
				count = frappe.db.count("__Auth", {"doctype": dt, "fieldname": field})
				plan.append(Action("delete_password", dt, field, count=count, unique=bool(df.unique)))
			else:
				plan.append(
					Action(
						"blank_field",
						dt,
						field,
						count=_count_nonempty(dt, field, meta),
						unique=bool(df.unique),
					)
				)

	if iso["wipe_all_auth"]:
		plan.append(_plan_wipe_auth(iso["secrets"]))

	if iso["wipe_two_factor"]:
		count = frappe.db.count("DefaultValue", {"defkey": ["like", "%otpsecret"]})
		plan.append(Action("wipe_2fa", "DefaultValue", "<user>_otpsecret", count=count))

	if iso["mute_emails"]:
		# Two locks: the DB default (restored with the data, set in this transaction) and site_config.
		locks_to_set = int(not _queue_suspended()) + int(not frappe.conf.get("mute_emails"))
		plan.append(Action("mute_emails", "Email Queue", "suspend + mute_emails", 1, count=locks_to_set))

	if iso["pause_scheduler"]:
		plan.append(
			Action(
				"pause_scheduler",
				"System Settings",
				"enable_scheduler",
				0,
				count=int(bool(frappe.db.get_single_value("System Settings", "enable_scheduler"))),
			)
		)
	plan += _config_warnings()
	return plan


def _queue_suspended():
	return int(frappe.db.get_default("suspend_email_queue") or 0) == 1


def _plan_wipe_auth(secret_rules):
	"""Plan to delete every __Auth secret except user login passwords.

	The explicit `secrets` list only knows apps I have looked at. Anything else (custom apps,
	other Password fields) would otherwise survive and stay decryptable with a copied
	encryption_key. Pairs that were NOT in the rules are named in the note.
	"""
	rows = frappe.db.sql(
		"select doctype, fieldname, count(*) from __Auth "
		"where not (doctype = 'User' and fieldname = 'password') group by doctype, fieldname"
	)
	listed = {(r["doctype"], f) for r in secret_rules for f in r["fields"]}
	total = sum(int(n) for _, _, n in rows)
	unlisted = [f"{dt}.{fn} ({n})" for dt, fn, n in rows if (dt, fn) not in listed]
	note = ""
	if unlisted:
		shown = ", ".join(unlisted[:15]) + (f" and {len(unlisted) - 15} more" if len(unlisted) > 15 else "")
		note = f"Not in the rules, wiped anyway: {shown}"
	return Action("wipe_auth", "__Auth", "all except User.password", count=total, note=note)


def _config_warnings():
	"""Warn about secret-looking keys in site_config / common_site_config. Names only."""
	names = sorted(k for k in frappe.conf if _SECRET_KEY_RE.search(k) and k not in _EXPECTED_KEYS)
	if not names:
		return []
	note = (
		"site_config has secret-looking keys: "
		+ ", ".join(names)
		+ ". If this file was copied from production, rotate them (values are never shown)."
	)
	return [Action("warn", "site_config", note=note)]


def _count_nonempty(doctype, field, meta):
	if meta.issingle:
		return int(bool(frappe.db.get_single_value(doctype, field)))
	return frappe.db.count(doctype, {field: ["is", "set"]})


def _set(doctype, field, value, meta):
	if meta.issingle:
		frappe.db.set_single_value(doctype, field, value, update_modified=False)
	else:
		frappe.db.set_value(doctype, {field: ["!=", value]}, field, value, update_modified=False)


def _blank(doctype, field, meta, unique):
	"""Empty a field. A UNIQUE column gets NULL: many rows may be NULL, but not many ''."""
	if meta.issingle:
		frappe.db.set_single_value(doctype, field, "", update_modified=False)
	else:
		value = None if unique else ""
		frappe.db.set_value(doctype, {field: ["is", "set"]}, field, value, update_modified=False)


def apply_plan(plan):
	"""Execute the plan. Does not commit."""
	for a in plan:
		if a.kind == "skip":
			continue
		if a.kind == "set_value":
			_set(a.doctype, a.field, a.value, frappe.get_meta(a.doctype))
		elif a.kind == "delete_rows":
			meta = frappe.get_meta(a.doctype)
			for df in meta.get_table_fields():
				frappe.db.delete(df.options, {"parenttype": a.doctype})
			frappe.db.delete(a.doctype)
		elif a.kind == "blank_field":
			_blank(a.doctype, a.field, frappe.get_meta(a.doctype), a.unique)
		elif a.kind == "delete_password":
			frappe.db.delete("__Auth", {"doctype": a.doctype, "fieldname": a.field})
			# the column only holds a mask; blank it so the UI shows the field as empty
			_blank(a.doctype, a.field, frappe.get_meta(a.doctype), a.unique)
		elif a.kind == "wipe_auth":
			frappe.db.sql("delete from __Auth where not (doctype = 'User' and fieldname = 'password')")
		elif a.kind == "wipe_2fa":
			frappe.db.delete("DefaultValue", {"defkey": ["like", "%otpsecret"]})
		elif a.kind == "mute_emails":
			# Frappe will not send while this default is 1 (EmailQueue.can_send_now). The site_config
			# half (mute_emails) is not transactional, so finalize() writes it after the commit.
			frappe.db.set_default("suspend_email_queue", 1)
		elif a.kind == "warn":
			pass
		elif a.kind == "pause_scheduler":
			from frappe.utils.scheduler import disable_scheduler

			disable_scheduler()
		else:
			raise ValueError(f"Unknown action kind: {a.kind}")


def finalize(plan):
	"""Non-transactional steps. Run only after the commit succeeded."""
	from frappe.installer import update_site_config

	if any(a.kind == "pause_scheduler" for a in plan):
		update_site_config("pause_scheduler", 1)
	if any(a.kind == "mute_emails" for a in plan):
		update_site_config("mute_emails", 1)
