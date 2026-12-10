"""Scrub step: reset passwords and mask personal data from rules.

Same contract as isolate: plan() only reads, apply_plan() writes and never commits.
Primary keys are not changed (for example User.name is the email), see docs/DESIGN.md.
"""

import frappe
from frappe.query_builder.functions import Count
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


# Rows read and written per statement. Frappe counts every write statement and refuses a transaction
# above 200,000 of them, so one UPDATE per row stops working around 100k rows. One UPDATE per chunk
# keeps the count tiny and is also far faster.
CHUNK = 1000


def _ident(name):
	if "`" in name:
		raise ValueError(f"unsafe name in rules: {name!r}")
	return name


def _nonempty_filter(t, doctype, field):
	"""Rows to mask: field set (not NULL, not empty), and never the system users."""
	f = Field(field, table=t)
	cond = f.isnotnull() & (f != "")
	if doctype == "User":
		cond = cond & Field("name", table=t).notin(SYSTEM_USERS)
	return cond


def _count_nonempty(doctype, field):
	t = _table(doctype)
	q = frappe.qb.from_(t).select(Count("*")).where(_nonempty_filter(t, doctype, field))
	return int(q.run()[0][0])


def _read_chunks(doctype, field, size=CHUNK):
	"""Yield lists of {name, field} rows to mask, in name order, one chunk at a time."""
	t = _table(doctype)
	last = None
	while True:
		q = (
			frappe.qb.from_(t)
			.select(Field("name", table=t), Field(field, table=t))
			.where(_nonempty_filter(t, doctype, field))
			.orderby(Field("name", table=t))
			.limit(size)
		)
		if last is not None:
			q = q.where(Field("name", table=t) > last)
		rows = q.run(as_dict=True)
		if not rows:
			return
		yield rows
		last = rows[-1]["name"]


def _taken_values(doctype, field):
	"""Every non-empty current value of a UNIQUE column (system users included), so a fake never collides."""
	t = _table(doctype)
	f = Field(field, table=t)
	rows = frappe.qb.from_(t).select(f).where(f.isnotnull() & (f != "")).run()
	return {str(r[0]) for r in rows}


def _write_chunk(doctype, field, pairs):
	"""One UPDATE for many rows: set field = CASE name WHEN ... END WHERE name IN (...). No DDL."""
	if not pairs:
		return
	whens = " ".join(["when %s then %s"] * len(pairs))
	marks = ", ".join(["%s"] * len(pairs))
	values = [x for name, new in pairs for x in (name, new)] + [name for name, _ in pairs]
	frappe.db.sql(
		f"update `tab{_ident(doctype)}` set `{_ident(field)}` = case `name` {whens} end "
		f"where `name` in ({marks})",
		values,
	)


# Text Editor: ERPNext address/contact display fields are Small Text on v15 but Text Editor on v16.
MASKABLE_TYPES = ("Data", "Phone", "Small Text", "Text", "Long Text", "Read Only", "Text Editor")

# System records keep their identity; their names are not personal data.
SYSTEM_USERS = ("Administrator", "Guest")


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
						_count_nonempty(dt, field),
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


def apply_plan(plan, salt, password, credentials=None):
	"""Execute the scrub plan. Does not commit.

	credentials: pass a list to give each user a different random password; (user, password) pairs
	are appended to it. Leave it None for one shared password.
	"""
	for a in plan:
		if a.kind == "mask":
			taken = _taken_values(a.doctype, a.field) if a.unique and a.value != "blank" else set()
			for rows in _read_chunks(a.doctype, a.field):
				pairs = []
				for row in rows:
					if a.unique and a.value == "blank":
						new = None  # many NULLs are allowed in a UNIQUE column, many '' are not
					elif a.unique:
						new = mask_unique(a.value, row[a.field], salt, taken)
						taken.add(new)
					else:
						new = mask_value(a.value, row[a.field], salt)
					pairs.append((row["name"], new))
				_write_chunk(a.doctype, a.field, pairs)
		elif a.kind == "clear_sessions":
			frappe.db.delete("Sessions")
		elif a.kind == "clear_search_index":
			frappe.db.delete("__global_search")  # Frappe's own reset() does exactly this
		elif a.kind == "reset_passwords":
			_reset_passwords(password, credentials)


def _reset_passwords(password, credentials=None):
	"""Give every user (Administrator included, Guest excluded) a new password.

	Shared (default): hashing is slow on purpose (about 12 ms each), so the hash is made once and reused;
	every user gets the same password. Per user (credentials is a list): each user gets their own random
	password and hash, so it costs about 12 ms per user. Written like frappe.utils.password.update_password,
	in chunks.
	"""
	import secrets

	from frappe.utils.password import passlibctx

	shared_hash = None if credentials is not None else passlibctx.hash(password)
	users = frappe.get_all("User", filters={"name": ["!=", "Guest"]}, pluck="name")
	for i in range(0, len(users), CHUNK):
		part = users[i : i + CHUNK]
		hashes = []
		for user in part:
			if credentials is None:
				hashes.append(shared_hash)
			else:
				pwd = secrets.token_urlsafe(12)
				credentials.append((user, pwd))
				hashes.append(passlibctx.hash(pwd))
		marks = ", ".join(["(%s, %s, 'password', %s, 0)"] * len(part))
		values = [x for user, h in zip(part, hashes, strict=True) for x in ("User", user, h)]
		frappe.db.sql(
			f"insert into `__Auth` (`doctype`, `name`, `fieldname`, `password`, `encrypted`) values {marks} "
			"on duplicate key update `password` = values(`password`), `encrypted` = 0",
			values,
		)
