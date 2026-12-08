"""Check the shipped rules against the real DocType JSON of ERPNext, HRMS, India Compliance, payments.

CI has Frappe only, so there is nothing to check there. Locally, point STAGESAFE_APP_SOURCES at one or
more app source folders (separated by os.pathsep), for example:

	STAGESAFE_APP_SOURCES=/path/erpnext/erpnext:/path/hrms/hrms bench --site X run-tests --app stagesafe

Without it the test is skipped, and that is said out loud, not silently passed.
"""

import glob
import json
import os
import unittest

from stagesafe.core.isolate import TEXT_TYPES
from stagesafe.core.rules import load_rules
from stagesafe.core.scrub import MASKABLE_TYPES

# Fields that exist on one supported version only (reviewed 2026-12-08). At run time the tool skips them
# where they are absent, so they are not typos.
VERSION_ONLY_FIELDS = {("Bank Account", "statement_password")}  # ERPNext v16 only

SOURCES = [p for p in os.environ.get("STAGESAFE_APP_SOURCES", "").split(os.pathsep) if p]


def doctype_fields():
	found = {}
	for root in SOURCES:
		for path in glob.glob(os.path.join(root, "**", "doctype", "*", "*.json"), recursive=True):
			if "node_modules" in path:
				continue
			try:
				with open(path) as f:
					data = json.load(f)
			except ValueError:
				continue
			if isinstance(data, dict) and data.get("doctype") == "DocType":
				found.setdefault(data["name"], {}).update(
					{f["fieldname"]: f["fieldtype"] for f in data.get("fields", [])}
				)
	return found


@unittest.skipUnless(
	SOURCES, "set STAGESAFE_APP_SOURCES to check the rules against ERPNext, HRMS and other apps"
)
class TestRulesAgainstAppSources(unittest.TestCase):
	def test_every_rule_field_exists_with_a_supported_type(self):
		rules = load_rules("default")
		found = doctype_fields()
		problems, checked = [], 0
		for rule in rules["scrub"]["mask"]:
			if rule["doctype"] not in found:
				continue
			for field in rule["fields"]:
				checked += 1
				ftype = found[rule["doctype"]].get(field)
				if ftype is None and (rule["doctype"], field) in VERSION_ONLY_FIELDS:
					continue
				if ftype is None:
					problems.append(f"mask {rule['doctype']}.{field}: no such field")
				elif ftype not in MASKABLE_TYPES:
					problems.append(f"mask {rule['doctype']}.{field}: unsupported type {ftype}")
		for rule in rules["isolate"]["secrets"]:
			if rule["doctype"] not in found:
				continue
			for field in rule["fields"]:
				checked += 1
				ftype = found[rule["doctype"]].get(field)
				if ftype is None and (rule["doctype"], field) in VERSION_ONLY_FIELDS:
					continue
				if ftype is None:
					problems.append(f"secret {rule['doctype']}.{field}: no such field")
				elif ftype not in TEXT_TYPES:
					problems.append(f"secret {rule['doctype']}.{field}: unsupported type {ftype}")
		self.assertGreater(checked, 20, "too few rules matched these sources to mean anything")
		self.assertFalse(problems, problems)
