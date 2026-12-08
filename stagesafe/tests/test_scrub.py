import frappe
from frappe.utils.password import check_password

try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

from stagesafe.core import scrub
from stagesafe.core.rules import validate_rules


def rules(**scrub_rules):
	return validate_rules({"scrub": scrub_rules})


def make_contact(first, email):
	return frappe.get_doc(
		{
			"doctype": "Contact",
			"first_name": first,
			"last_name": "Realperson",
			"email_ids": [{"email_id": email, "is_primary": 1}],
			"phone_nos": [{"phone": "9876543210", "is_primary_phone": 1}],
		}
	).insert(ignore_permissions=True)


class TestScrub(IntegrationTestCase):
	def test_mask_changes_listed_fields_only_and_hides_originals(self):
		c = make_contact("Alice", "alice@realcompany.com")
		r = rules(
			reset_passwords=False,
			mask=[
				{"doctype": "Contact", "fields": {"first_name": "first_name"}},
				{"doctype": "Contact Email", "fields": {"email_id": "email"}},
				{"doctype": "Contact Phone", "fields": {"phone": "phone"}},
			],
		)
		plan = scrub.build_plan(r)
		self.assertTrue(all(a.count >= 1 for a in plan))
		scrub.apply_plan(plan, "salt", "unused")
		row = frappe.db.get_value("Contact", c.name, ["first_name", "last_name"], as_dict=True)
		self.assertNotEqual(row.first_name, "Alice")
		self.assertEqual(row.last_name, "Realperson")  # not listed, untouched
		self.assertFalse(frappe.db.exists("Contact Email", {"email_id": "alice@realcompany.com"}))
		self.assertFalse(frappe.db.exists("Contact Phone", {"phone": "9876543210"}))

	def test_same_email_masks_to_same_value_in_two_places(self):
		a = make_contact("Bob", "bob@realcompany.com")
		frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "x",
				"address_line1": "1 Real Rd",
				"city": "Y",
				"email_id": "bob@realcompany.com",
			}
		).insert(ignore_permissions=True, ignore_mandatory=True)
		r = rules(
			reset_passwords=False,
			mask=[
				{"doctype": "Contact Email", "fields": {"email_id": "email"}},
				{"doctype": "Address", "fields": {"email_id": "email"}},
			],
		)
		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		contact_email = frappe.db.get_value("Contact Email", {"parent": a.name}, "email_id")
		self.assertTrue(frappe.db.exists("Address", {"email_id": contact_email}))

	def test_reset_passwords_all_users_including_administrator_not_guest(self):
		frappe.get_doc({"doctype": "User", "email": "ss-user@example.com", "first_name": "SS"}).insert(
			ignore_permissions=True
		)
		r = rules(reset_passwords=True)
		plan = scrub.build_plan(r)
		self.assertGreaterEqual(plan[0].count, 2)
		scrub.apply_plan(plan, "salt", "Newpass!2345")
		self.assertEqual(check_password("ss-user@example.com", "Newpass!2345"), "ss-user@example.com")
		self.assertEqual(check_password("Administrator", "Newpass!2345"), "Administrator")
		with self.assertRaises(frappe.AuthenticationError):
			check_password("Administrator", "admin")

	def test_missing_doctype_skipped_and_single_unsupported(self):
		r = rules(
			reset_passwords=False,
			mask=[
				{"doctype": "No Such DocType ZZ", "fields": {"a": "blank"}},
				{"doctype": "System Settings", "fields": {"language": "blank"}},
				{"doctype": "Contact", "fields": {"no_such_field": "blank"}},
			],
		)
		plan = scrub.build_plan(r)
		self.assertTrue(plan and all(a.kind == "skip" for a in plan))
		scrub.apply_plan(plan, "salt", "unused")  # must not raise

	def test_second_run_is_stable_for_masked_values(self):
		make_contact("Carol", "carol@realcompany.com")
		r = rules(reset_passwords=False, mask=[{"doctype": "Contact Email", "fields": {"email_id": "email"}}])
		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		# masking again does not leak the original and keeps the invalid-domain shape
		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		self.assertFalse(frappe.db.exists("Contact Email", {"email_id": "carol@realcompany.com"}))

	def test_user_masking_skips_administrator_and_guest(self):
		system = ["Administrator", "Guest"]
		before = dict(frappe.db.get_values("User", {"name": ["in", system]}, ["name", "first_name"]))
		frappe.get_doc({"doctype": "User", "email": "ss-mask@example.com", "first_name": "Maskme"}).insert(
			ignore_permissions=True
		)
		r = rules(reset_passwords=False, mask=[{"doctype": "User", "fields": {"first_name": "first_name"}}])
		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		after = dict(frappe.db.get_values("User", {"name": ["in", system]}, ["name", "first_name"]))
		self.assertEqual(before, after)
		self.assertTrue(before)
		self.assertNotEqual(frappe.db.get_value("User", "ss-mask@example.com", "first_name"), "Maskme")
