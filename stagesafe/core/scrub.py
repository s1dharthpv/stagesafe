"""Scrub step: reset passwords and mask personal data from rules.

Same contract as isolate: plan() only reads, apply_plan() writes and never commits.
Primary keys are not changed (for example User.name is the email), see docs/DESIGN.md.
"""

import frappe
from pypika import Field

from stagesafe.core.generators import mask_unique, mask_value
from stagesafe.core.isolate import Action, _meta, _skip


def _search_index_exists():
	return bool(
		frappe.db.sql(
			"select count(*) from information_schema.tables "
			"where table_schema = database() and table_name = '__global_search'"
		)[0][0]
	)


def _table(doctype):
	return frappe.qb.DocType(doctype)


def _read(doctype, field):
	t = _table(doctype)
	return frappe.qb.from_(t).select(Field("name", table=t), Field(field, table=t)).run(as_dict=True)


# Text Editor: ERPNext address/contact display fields are Small Text on v15 but Text Editor on v16.
MASKABLE_TYPES = ("Data", "Phone", "Small Text", "Text", "Long Text", "Read Only", "Text Editor")

# System records keep their identity; their names are not personal data.
SYSTEM_USERS = ("Administrator", "Guest")


def _nonempty(rows, field, doctype=None):
	return [
		r
		for r in rows
		if r.get(field) not in (None, "") and not (doctype == "User" and r["name"] in SYSTEM_USERS)
	]


def build_plan(rules):
	scrub = rules["scrub"]
	plan = []

	for rule in scrub["mask"]:
		dt = rule["doctype"]
		meta = _meta(dt)
		if meta is None:
			plan.append(_skip(dt, "DocType not on this site"))
			continue
		if meta.issingle:
			plan.append(_skip(dt, "Single DocTypes are not supported for masking"))
			continue
		for field, generator in rule["fields"].items():
			df = meta.get_field(field)
			if df is None:
				plan.append(_skip(dt, "field not on this site", field))
			elif df.fieldtype not in MASKABLE_TYPES:
				plan.append(_skip(dt, f"unsupported fieldtype {df.fieldtype}", field))
			else:
				plan.append(
					Action(
						"mask",
						dt,
						field,
						generator,
						len(_nonempty(_read(dt, field), field, dt)),
						unique=bool(df.unique),
					)
				)

	if scrub["clear_sessions"]:
		# Restored prod sessions would stay valid after the password reset until they expire.
		count = frappe.db.sql("select count(*) from tabSessions")[0][0]
		plan.append(Action("clear_sessions", "Sessions", "all sessions", count=int(count)))

	if scrub["clear_search_index"] and _search_index_exists():
		# Masking is a direct UPDATE, which never re-indexes. Frappe's search index keeps the ORIGINAL
		# text of every searchable field (Contact, Address, User, ...), so the real data would stay findable.
		count = frappe.db.sql("select count(*) from __global_search")[0][0]
		plan.append(Action("clear_search_index", "__global_search", "all entries", count=int(count)))

	if scrub["reset_passwords"]:
		users = frappe.db.count("User", {"name": ["!=", "Guest"]})
		plan.append(Action("reset_passwords", "User", "password", count=users))
	return plan


def apply_plan(plan, salt, password):
	"""Execute the scrub plan. Does not commit."""
	for a in plan:
		if a.kind == "mask":
			t = _table(a.doctype)
			all_rows = _read(a.doctype, a.field)
			taken = {str(r[a.field]) for r in all_rows if r.get(a.field) not in (None, "")}
			for row in _nonempty(all_rows, a.field, a.doctype):
				if a.unique and a.value == "blank":
					new = None  # many NULLs are allowed in a UNIQUE column, many '' are not
				elif a.unique:
					new = mask_unique(a.value, row[a.field], salt, taken)
					taken.add(new)
				else:
					new = mask_value(a.value, row[a.field], salt)
				frappe.qb.update(t).set(Field(a.field, table=t), new).where(
					Field("name", table=t) == row["name"]
				).run()
		elif a.kind == "clear_sessions":
			frappe.db.delete("Sessions")
		elif a.kind == "clear_search_index":
			frappe.db.delete("__global_search")  # Frappe's own reset() does exactly this
		elif a.kind == "reset_passwords":
			from frappe.utils.password import update_password

			for user in frappe.get_all("User", filters={"name": ["!=", "Guest"]}, pluck="name"):
				update_password(user, password)
