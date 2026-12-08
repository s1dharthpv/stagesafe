"""Guard against typos in the shipped rules: every field a rule names must exist on this site's
DocType, except the reviewed version differences below. (--strict does this for operators.)

ERPNext, HRMS, India Compliance and payments rules are checked against those apps' DocType JSON by
hand when the rules change (see docs/ISOLATE_TARGETS.md); CI only has Frappe core installed, so
their DocTypes are absent here and are skipped.
"""

import frappe

try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

from stagesafe.core.rules import load_rules

# Fields that exist on one supported Frappe version only (reviewed 2026-12-08 against 15.130 and 16.64).
VERSION_ONLY_FIELDS = {
	("Email Account", "api_key"),  # v16 only
	("Email Account", "api_secret"),  # v16 only
}


def rule_pairs(rules):
	pairs = set()
	for r in rules["isolate"]["set_values"]:
		pairs |= {(r["doctype"], f) for f in r["values"]}
	for r in rules["isolate"]["secrets"]:
		pairs |= {(r["doctype"], f) for f in r["fields"]}
	for r in rules["scrub"]["mask"]:
		pairs |= {(r["doctype"], f) for f in r["fields"]}
	return pairs


class TestDefaultRulesMatchSite(IntegrationTestCase):
	def test_every_rule_field_exists_on_the_doctypes_present_here(self):
		missing = set()
		checked = 0
		for doctype, field in sorted(rule_pairs(load_rules("default"))):
			if not frappe.db.exists("DocType", doctype):
				continue  # app not installed here (ERPNext and so on) or other Frappe version
			checked += 1
			if not frappe.get_meta(doctype).has_field(field):
				missing.add((doctype, field))
		self.assertGreater(checked, 30, "the check ran against too few rules to mean anything")
		unexpected = missing - VERSION_ONLY_FIELDS
		self.assertFalse(unexpected, f"rules name fields that do not exist (typo?): {sorted(unexpected)}")
