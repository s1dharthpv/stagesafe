"""Human-readable and JSON report of a plan or a run. Never contains secret values."""

import json
from datetime import datetime

import frappe

LABELS = {
	"set_value": "set",
	"delete_rows": "clear",
	"blank_field": "blank",
	"delete_password": "wipe",
	"pause_scheduler": "pause",
	"mask": "mask",
	"reset_passwords": "reset",
	"skip": "skip",
}


def _target(a):
	if a.kind == "set_value":
		return f"{a.doctype}.{a.field} = {a.value!r}"
	if a.kind == "delete_rows":
		return f"{a.doctype} (all rows)"
	if a.kind == "pause_scheduler":
		return "scheduler"
	if a.kind == "mask":
		return f"{a.doctype}.{a.field} -> {a.value}"
	if a.kind == "reset_passwords":
		return "all user passwords (except Guest)"
	return f"{a.doctype}.{a.field}" if a.field else a.doctype


def format_plan(plan, dry_run):
	lines = []
	for a in plan:
		if a.kind == "skip":
			continue
		lines.append(f"  [{LABELS[a.kind]:<5}] {_target(a)}  ({a.count} affected)")
	skipped = [a for a in plan if a.kind == "skip"]
	changed = sum(a.count for a in plan if a.kind != "skip")
	head = "PLAN (dry run, nothing changed)" if dry_run else "APPLIED"
	out = [head, *lines, f"Total rows/values affected: {changed}"]
	if skipped:
		out.append(f"Skipped {len(skipped)} item(s) not present on this site (version or app differences):")
		out += [f"  - {a.doctype}{'.' + a.field if a.field else ''}: {a.note}" for a in skipped]
	return "\n".join(out)


def write_json(plan, dry_run, profile):
	data = {
		"time": datetime.now().isoformat(timespec="seconds"),
		"site": frappe.local.site,
		"profile": profile,
		"dry_run": dry_run,
		"actions": [a.__dict__ for a in plan],
	}
	path = frappe.get_site_path("private", f"stagesafe-report-{datetime.now():%Y%m%d-%H%M%S}.json")
	# Path is the site private folder plus a timestamp: no user input, so no traversal.
	with open(path, "w") as f:  # nosemgrep
		json.dump(data, f, indent=1, default=str)
	return path
