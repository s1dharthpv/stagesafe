import unittest

import frappe

try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

from stagesafe.core import scan
from stagesafe.core.rules import validate_rules


class FakeDb:
	"""Returns canned rows and records the SQL it was given."""

	def __init__(self, rows):
		self.rows = rows
		self.calls = []

	def sql(self, query, values=None):
		self.calls.append((query, values))
		return self.rows


class TestScanPure(unittest.TestCase):
	def test_hits_are_read_from_the_count_and_the_per_column_sums(self):
		db = FakeDb([(500, 3, 0, 0, 7)])  # looked at 500 rows; col a: 3 emails; col b: 7 numbers
		hits, looked = scan.scan_table(db, "tabX", ["a", "b"], 500)
		self.assertEqual(looked, 500)
		self.assertEqual(hits, [("a", 3, 0), ("b", 0, 7)])
		query, values = db.calls[0]
		self.assertIn("limit 500", query)
		self.assertEqual(values, [scan.EMAIL, scan.PHONE, scan.EMAIL, scan.PHONE])

	def test_sample_zero_means_no_limit(self):
		db = FakeDb([(10, 0, 0)])
		scan.scan_table(db, "tabX", ["a"], 0)
		self.assertNotIn("limit", db.calls[0][0])

	def test_an_unsafe_table_or_column_name_is_refused(self):
		with self.assertRaises(ValueError):
			scan.scan_table(FakeDb([(0, 0, 0)]), "tab`x", ["a"], 10)
		with self.assertRaises(ValueError):
			scan.scan_table(FakeDb([(0, 0, 0)]), "tabX", ["a`b"], 10)

	def test_masked_and_wiped_columns_are_skipped(self):
		rules = validate_rules(
			{
				"isolate": {"secrets": [{"doctype": "Email Account", "fields": ["password"]}]},
				"scrub": {"mask": [{"doctype": "Contact", "fields": {"first_name": "first_name"}}]},
			}
		)
		self.assertEqual(
			scan.masked_columns(rules), {("tabContact", "first_name"), ("tabEmail Account", "password")}
		)
		db = FakeDb([(5, 1, 0)])
		found = scan.scan(db, {"tabContact": ["first_name"]}, skip={("tabContact", "first_name")})
		self.assertEqual(found, [])
		self.assertEqual(db.calls, [])  # nothing left to scan, no query at all

	def test_a_table_that_cannot_be_read_is_reported_and_the_scan_goes_on(self):
		class Flaky(FakeDb):
			def sql(self, query, values=None):
				if "tabBad" in query:
					raise RuntimeError("boom")
				return super().sql(query, values)

		errors = []
		found = scan.scan(
			Flaky([(3, 2, 0)]),
			{"tabBad": ["a"], "tabGood": ["b"]},
			on_error=lambda t, e: errors.append((t, str(e))),
		)
		self.assertEqual(errors, [("tabBad", "boom")])
		self.assertEqual(found, [("tabGood", "b", 2, 0, 3)])

	def test_only_limits_the_tables(self):
		db = FakeDb([(1, 1, 0)])
		found = scan.scan(db, {"tabA": ["a"], "tabB": ["b"]}, only={"tabB"})
		self.assertEqual([f[0] for f in found], ["tabB"])

	def test_report_lists_biggest_first_and_never_contains_a_value(self):
		findings = [
			("tabSmall", "x", 1, 0, 100),
			("tabBig", "y", 90, 5, 100),
		]
		text = scan.format_report(findings, tables_scanned=2, sample=100, top=30)
		self.assertLess(text.index("tabBig.y"), text.index("tabSmall.x"))
		self.assertIn("90 email-like, 5 number-like", text)
		self.assertIn("never the values", text)
		self.assertNotIn("@", text)

	def test_report_top_cuts_the_list_and_says_so(self):
		findings = [(f"tab{i}", "c", i + 1, 0, 10) for i in range(5)]
		text = scan.format_report(findings, 5, 10, top=2)
		self.assertIn("and 3 more", text)

	def test_report_for_a_clean_site_does_not_claim_it_is_clean(self):
		text = scan.format_report([], 10, 20000)
		self.assertIn("Nothing found", text)
		self.assertIn("does not prove", text)


class TestScanDatabase(IntegrationTestCase):
	def test_it_finds_a_real_email_and_number_but_not_a_fake_address(self):
		frappe.get_doc(
			{
				"doctype": "ToDo",
				"description": "call bob@realcompany.com on 9876543210 and also x-1a2b@example.invalid",
			}
		).insert(ignore_permissions=True)
		found = scan.scan(frappe.db, scan.text_columns(frappe.db), only={"tabToDo"})
		row = [f for f in found if f[1] == "description"]
		self.assertEqual(len(row), 1)
		self.assertGreaterEqual(row[0][2], 1)  # the real address
		self.assertGreaterEqual(row[0][3], 1)  # the 10 digit number

	def test_a_fake_address_alone_is_not_reported(self):
		frappe.get_doc({"doctype": "ToDo", "description": "only user-0a1b2c@example.invalid here"}).insert(
			ignore_permissions=True
		)
		looked_at_fake = frappe.db.sql(
			"select count(*) from `tabToDo` where `description` like %s", ["%only user-0a1b2c%"]
		)[0][0]
		matched = frappe.db.sql(
			"select count(*) from `tabToDo` where `description` like %s and `description` regexp %s",
			["%only user-0a1b2c%", scan.EMAIL],
		)[0][0]
		self.assertEqual(looked_at_fake, 1)  # the row exists
		self.assertEqual(matched, 0)  # and the scan's pattern ignores it

	def test_text_columns_lists_text_types_only(self):
		cols = scan.text_columns(frappe.db)
		self.assertIn("description", cols["tabToDo"])
		self.assertNotIn("creation", cols["tabToDo"])  # a datetime
