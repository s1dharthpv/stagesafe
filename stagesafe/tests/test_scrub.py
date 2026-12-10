import frappe
from frappe.utils.password import check_password

try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

from stagesafe.core import scrub
from stagesafe.core.rules import validate_rules


def rules(**scrub_rules):
	"""Scrub rules with sessions left alone unless a test asks, so tests stay independent."""
	return validate_rules({"scrub": {"clear_sessions": False, "clear_search_index": False, **scrub_rules}})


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


class TestScrubInChunks(IntegrationTestCase):
	"""Masking reads and writes in chunks: every row is done once, and the write count stays small."""

	def _run(self, n, chunk):
		from unittest import mock

		names = [make_contact(f"Chunky{i}", f"chunky{i}@realcompany.com").name for i in range(n)]
		r = rules(
			reset_passwords=False, mask=[{"doctype": "Contact", "fields": {"first_name": "first_name"}}]
		)
		plan = scrub.build_plan(r)
		before = frappe.db.transaction_writes
		with mock.patch.object(scrub, "CHUNK", chunk):
			scrub.apply_plan(plan, "salt", "unused")
		writes = frappe.db.transaction_writes - before
		after = [frappe.db.get_value("Contact", n_, "first_name") for n_ in names]
		return names, after, writes, plan[0].count

	def test_a_table_larger_than_one_chunk_is_masked_completely(self):
		_, after, _, _ = self._run(7, 3)
		self.assertFalse([a for a in after if str(a).startswith("Chunky")])  # none left unmasked
		self.assertTrue(all(after))

	def test_a_table_that_is_an_exact_multiple_of_the_chunk_size(self):
		_, after, _, _ = self._run(6, 3)
		self.assertFalse([a for a in after if str(a).startswith("Chunky")])

	def test_write_statements_do_not_grow_with_the_row_count(self):
		# Frappe refuses a transaction above 200,000 write statements. One per row hit that near 100k rows.
		_, _, writes, count = self._run(9, 3)
		self.assertGreaterEqual(count, 9)
		self.assertLess(writes, count)  # far fewer statements than rows

	def test_same_input_gives_the_same_masked_value_whatever_the_chunk_size(self):
		a = make_contact("Stable", "stable@realcompany.com")
		r = rules(
			reset_passwords=False, mask=[{"doctype": "Contact", "fields": {"first_name": "first_name"}}]
		)
		from unittest import mock

		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		one = frappe.db.get_value("Contact", a.name, "first_name")
		frappe.db.set_value("Contact", a.name, "first_name", "Stable")
		with mock.patch.object(scrub, "CHUNK", 1):
			scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		self.assertEqual(frappe.db.get_value("Contact", a.name, "first_name"), one)

	def test_an_unsafe_name_in_the_rules_is_refused(self):
		with self.assertRaises(ValueError):
			scrub._write_chunk("Contact`; drop table x; --", "first_name", [("a", "b")])


class TestPerUserPasswords(IntegrationTestCase):
	def test_each_user_gets_their_own_password_that_works(self):
		for n in ("one", "two"):
			frappe.get_doc({"doctype": "User", "email": f"ss-{n}@example.com", "first_name": n}).insert(
				ignore_permissions=True
			)
		creds = []
		scrub.apply_plan(scrub.build_plan(rules(reset_passwords=True)), "salt", "unused", credentials=creds)
		by_user = dict(creds)
		self.assertNotIn("Guest", by_user)
		self.assertIn("Administrator", by_user)
		self.assertEqual(len(set(by_user.values())), len(by_user))  # all different
		for user in ("ss-one@example.com", "ss-two@example.com", "Administrator"):
			self.assertEqual(check_password(user, by_user[user]), user)
		with self.assertRaises(frappe.AuthenticationError):
			check_password("ss-one@example.com", by_user["ss-two@example.com"])  # not each other's

	def test_the_stored_hashes_differ_between_users(self):
		creds = []
		scrub.apply_plan(scrub.build_plan(rules(reset_passwords=True)), "salt", "unused", credentials=creds)
		hashes = frappe.db.sql(
			"select count(distinct password) from __Auth where doctype='User' and fieldname='password'"
		)[0][0]
		self.assertEqual(hashes, len(creds))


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
		expected = [
			frappe.db.count("Contact", {"first_name": ["is", "set"]}),
			frappe.db.count("Contact Email", {"email_id": ["is", "set"]}),
			frappe.db.count("Contact Phone", {"phone": ["is", "set"]}),
		]
		plan = scrub.build_plan(r)
		self.assertEqual([a.count for a in plan], expected)  # exact: a partial plan would differ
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

	def test_rerunning_masks_again_without_leaking_the_original_and_keeps_the_masked_shape(self):
		"""Masking is NOT idempotent: a second run hashes the already-masked value, so fake values change.

		What must hold on every run: the original never comes back and the fake shape is kept.
		"""
		make_contact("Carol", "carol@realcompany.com")
		r = rules(reset_passwords=False, mask=[{"doctype": "Contact Email", "fields": {"email_id": "email"}}])
		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		self.assertFalse(frappe.db.exists("Contact Email", {"email_id": "carol@realcompany.com"}))
		emails = frappe.db.get_all("Contact Email", pluck="email_id")
		self.assertTrue(emails and all(e.endswith("@example.invalid") for e in emails))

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

	def test_unique_column_masks_stay_unique_even_when_the_generator_collides(self):
		# User.mobile_no is UNIQUE. Force every first attempt to the same value and check the retry.
		from unittest import mock

		emails = []
		for i, mobile in enumerate(("9000000001", "9000000002", "9000000003")):
			email = f"ss-uniq-{i}@example.com"
			frappe.get_doc({"doctype": "User", "email": email, "first_name": f"U{i}"}).insert(
				ignore_permissions=True
			)
			frappe.db.set_value("User", email, "mobile_no", mobile, update_modified=False)
			emails.append(email)

		def colliding(gen, original, salt):
			if salt == "salt":
				return "5500000000"  # same for everyone on the first attempt
			return f"55{abs(hash((original, salt))) % 10**8:08d}"

		r = rules(reset_passwords=False, mask=[{"doctype": "User", "fields": {"mobile_no": "phone"}}])
		# scrub.py holds its own imported reference, so both names must be patched or the
		# collisions never reach the code under test.
		with (
			mock.patch("stagesafe.core.generators.mask_value", colliding),
			mock.patch("stagesafe.core.scrub.mask_value", colliding),
		):
			scrub.apply_plan(scrub.build_plan(r), "salt", "unused")
		got = [frappe.db.get_value("User", e, "mobile_no") for e in emails]
		self.assertEqual(len(set(got)), 3)
		self.assertFalse(set(got) & {"9000000001", "9000000002", "9000000003"})

	def test_blank_generator_on_unique_column_uses_null(self):
		emails = []
		for i, mobile in enumerate(("9111111111", "9222222222")):
			email = f"ss-blank-{i}@example.com"
			frappe.get_doc({"doctype": "User", "email": email, "first_name": f"B{i}"}).insert(
				ignore_permissions=True
			)
			frappe.db.set_value("User", email, "mobile_no", mobile, update_modified=False)
			emails.append(email)
		r = rules(reset_passwords=False, mask=[{"doctype": "User", "fields": {"mobile_no": "blank"}}])
		scrub.apply_plan(scrub.build_plan(r), "salt", "unused")  # two '' would violate the unique index
		self.assertEqual([frappe.db.get_value("User", e, "mobile_no") for e in emails], [None, None])

	def test_sessions_are_cleared_so_restored_prod_sessions_do_not_survive(self):
		frappe.db.sql(
			"insert into tabSessions (user, sid, sessiondata, ipaddress, lastupdate, status) values "
			"('Administrator', 'ss-sid-1', '{}', '1.2.3.4', now(), 'Active'), "
			"('Guest', 'ss-sid-2', '{}', '5.6.7.8', now(), 'Active')"
		)
		plan = scrub.build_plan(rules(reset_passwords=False, clear_sessions=True))
		self.assertGreaterEqual(next(a for a in plan if a.kind == "clear_sessions").count, 2)
		scrub.apply_plan(plan, "salt", "unused")
		self.assertEqual(frappe.db.sql("select count(*) from tabSessions")[0][0], 0)

	def test_apply_never_clears_the_cache_before_the_commit(self):
		from unittest import mock

		with mock.patch("frappe.clear_cache") as clear:
			scrub.apply_plan(scrub.build_plan(rules(reset_passwords=False, clear_sessions=True)), "s", "x")
		clear.assert_not_called()

	def test_text_editor_fields_are_masked_v16_address_displays_are_text_editor(self):
		note = frappe.get_doc(
			{"doctype": "Note", "title": "ss-note", "content": "<p>12 Real Road, Kochi 682001</p>"}
		).insert(ignore_permissions=True)
		self.assertEqual(frappe.get_meta("Note").get_field("content").fieldtype, "Text Editor")
		plan = scrub.build_plan(
			rules(reset_passwords=False, mask=[{"doctype": "Note", "fields": {"content": "text"}}])
		)
		self.assertEqual(plan[0].kind, "mask")  # was skipped as an unsupported fieldtype before
		scrub.apply_plan(plan, "salt", "unused")
		self.assertEqual(frappe.db.get_value("Note", note.name, "content"), "REDACTED")

	def test_masked_personal_data_does_not_survive_in_the_search_index(self):
		"""Masking is a raw UPDATE, so Frappe's search index keeps the ORIGINAL name unless it is cleared."""
		from frappe.utils.global_search import sync_global_search, update_global_search

		contact = make_contact("Searchable", "searchable@realcompany.com")
		update_global_search(contact)
		sync_global_search()

		def hits():
			return frappe.db.sql(
				"select count(*) from __global_search where content like %s", ("%Searchable%",)
			)[0][0]

		self.assertGreaterEqual(hits(), 1)  # the real name is in the index
		mask = [{"doctype": "Contact", "fields": {"first_name": "first_name"}}]

		scrub.apply_plan(scrub.build_plan(rules(reset_passwords=False, mask=mask)), "salt", "unused")
		self.assertGreaterEqual(hits(), 1)  # THE LEAK: masked in the table, still searchable by the real name

		plan = scrub.build_plan(rules(reset_passwords=False, mask=mask, clear_search_index=True))
		self.assertGreaterEqual(next(a for a in plan if a.kind == "clear_search_index").count, 1)
		scrub.apply_plan(plan, "salt", "unused")
		self.assertEqual(hits(), 0)
