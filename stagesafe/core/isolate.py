"""Isolate step: cut a restored site off from the outside world.

plan() only reads. apply() writes but never commits, so the caller can roll everything back
on error. The one non-transactional piece (pausing the scheduler in site_config) is finalize(),
which the caller runs after a successful commit.
"""

from dataclasses import dataclass

import frappe

TEXT_TYPES = {"Data", "Small Text", "Text", "Long Text", "Code", "Password", "Link"}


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
	return plan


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
		elif a.kind == "pause_scheduler":
			from frappe.utils.scheduler import disable_scheduler

			disable_scheduler()
		else:
			raise ValueError(f"Unknown action kind: {a.kind}")
	frappe.clear_cache()


def finalize(plan):
	"""Non-transactional steps. Run only after the commit succeeded."""
	if any(a.kind == "pause_scheduler" for a in plan):
		from frappe.installer import update_site_config

		update_site_config("pause_scheduler", 1)
