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
	"wipe_auth": "wipe",
	"wipe_2fa": "wipe",
	"mute_emails": "mute",
	"clear_sessions": "clear",
	"clear_search_index": "clear",
	"skip": "skip",
	"warn": "warn",
}


def _target(a):
	if a.kind == "set_value":
		return f"{a.doctype}.{a.field} = {a.value!r}"
	if a.kind == "delete_rows":
		return f"{a.doctype} (all rows)"
	if a.kind == "pause_scheduler":
		return "scheduler"
	if a.kind == "clear_sessions":
		return "Sessions (every logged-in session)"
	if a.kind == "clear_search_index":
		return "search index (__global_search keeps the original text)"
	if a.kind in ("wipe_auth", "wipe_2fa"):
		return f"{a.doctype}.{a.field}"
	if a.kind == "mute_emails":
		return "outbound email (queue suspended + site_config mute_emails = 1)"
	if a.kind == "mask":
		return f"{a.doctype}.{a.field} -> {a.value}"
	if a.kind == "reset_passwords":
		return "all user passwords (except Guest)"
	return f"{a.doctype}.{a.field}" if a.field else a.doctype


def format_plan(plan, dry_run):
	lines = []
	for a in plan:
		if a.kind in ("skip", "warn"):
			continue
		lines.append(f"  [{LABELS[a.kind]:<5}] {_target(a)}  ({a.count} affected)")
		if a.note:
			lines.append(f"          {a.note}")
	skipped = [a for a in plan if a.kind == "skip"]
	warnings = [a for a in plan if a.kind == "warn"]
	changed = sum(a.count for a in plan if a.kind not in ("skip", "warn"))
	head = "PLAN (dry run, nothing changed)" if dry_run else "APPLIED"
	out = [head, *lines, f"Total rows/values affected: {changed}"]
	if warnings:
		out.append("Warnings:")
		out += [f"  ! {a.note}" for a in warnings]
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
