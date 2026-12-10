"""Report-only scan for personal data that is still in text columns after a run.

It reads, never writes. It counts rows that look like an email address (other than StageSafe's own fake
@example.invalid ones) or hold a run of 10 or more digits (a phone number, but also many ids), per column.
It never prints a value: only table, column and counts. It is a smoke test, not a proof: it finds the
shape of the data, not names, and by default it looks at the first rows of each table, not all of them.
"""

# MariaDB REGEXP is PCRE, so the lookahead works. Case does not matter for an address.
EMAIL = r"[A-Za-z0-9._%+-]+@(?!example\.invalid)[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
PHONE = r"[0-9]{10,}"

TEXT_TYPES = ("char", "varchar", "tinytext", "text", "mediumtext", "longtext")


def _ident(name):
	if "`" in name:
		raise ValueError(f"unsafe name: {name!r}")
	return name


def text_columns(db):
	"""{table: [columns]} for every text-like column of the current database."""
	marks = ", ".join(["%s"] * len(TEXT_TYPES))
	rows = db.sql(
		"select table_name, column_name from information_schema.columns "
		f"where table_schema = database() and data_type in ({marks}) order by table_name, ordinal_position",
		list(TEXT_TYPES),
	)
	out = {}
	for table, column in rows:
		out.setdefault(table, []).append(column)
	return out


def masked_columns(rules):
	"""{(table, column)} the rules already mask or wipe: they hold fake or empty values by design."""
	skip = set()
	for rule in rules["scrub"]["mask"]:
		for field in rule["fields"]:
			skip.add((f"tab{rule['doctype']}", field))
	for rule in rules["isolate"]["secrets"]:
		for field in rule["fields"]:
			skip.add((f"tab{rule['doctype']}", field))
	return skip


def scan_table(db, table, columns, sample):
	"""Return [(column, email_rows, phone_rows)] with at least one hit, and the rows looked at."""
	table = _ident(table)
	cols = [_ident(c) for c in columns]
	select = ", ".join(f"`{c}`" for c in cols)
	limit = f" limit {int(sample)}" if sample else ""
	sums = ", ".join(f"coalesce(sum(`{c}` regexp %s), 0), coalesce(sum(`{c}` regexp %s), 0)" for c in cols)
	row = db.sql(
		f"select count(*), {sums} from (select {select} from `{table}`{limit}) t",
		[p for _ in cols for p in (EMAIL, PHONE)],
	)[0]
	looked = int(row[0])
	hits = []
	for i, c in enumerate(cols):
		email, phone = int(row[1 + 2 * i]), int(row[2 + 2 * i])
		if email or phone:
			hits.append((c, email, phone))
	return hits, looked


def scan(db, columns_by_table, skip=(), sample=20000, only=None, on_error=None):
	"""Scan every table. Returns a list of (table, column, email_rows, phone_rows, rows_looked_at)."""
	findings = []
	for table, columns in columns_by_table.items():
		if only and table not in only:
			continue
		cols = [c for c in columns if (table, c) not in set(skip)]
		if not cols:
			continue
		try:
			hits, looked = scan_table(db, table, cols, sample)
		except Exception as e:  # a table or column that cannot be read must not stop the scan
			if on_error:
				on_error(table, e)
			continue
		findings += [(table, c, em, ph, looked) for c, em, ph in hits]
	return findings


def format_report(findings, tables_scanned, sample, top=30):
	"""Plain text report. Counts only: never a value from the database."""
	lines = [
		"StageSafe scan (read only): text columns that still look like they hold personal data.",
		f"Scanned {tables_scanned} table(s), "
		+ (f"the first {sample} rows of each." if sample else "all rows.")
		+ " Counts of ROWS, never the values. This finds the shape of the data, not names.",
	]
	if not findings:
		lines.append("Nothing found. That does not prove the site is clean.")
		return "\n".join(lines)
	ordered = sorted(findings, key=lambda f: (-(f[2] + f[3]), f[0], f[1]))
	lines.append(f"{len(findings)} column(s) with matches, biggest first (emails / 10+ digit numbers):")
	for table, column, email, phone, looked in ordered[:top]:
		lines.append(
			f"  {table}.{column}: {email} email-like, {phone} number-like (of {looked} rows looked at)"
		)
	if len(ordered) > top:
		lines.append(f"  ... and {len(ordered) - top} more (use --top to see more)")
	lines.append("Number-like includes many ids and amounts. Check what a hit really is before acting on it.")
	return "\n".join(lines)
