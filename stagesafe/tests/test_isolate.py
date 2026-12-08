import json

import frappe
from frappe.utils.password import get_decrypted_password, set_encrypted_password

try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

from stagesafe.core import isolate
from stagesafe.core.rules import validate_rules

OFF = {"pause_scheduler": False, "mute_emails": False, "wipe_all_auth": False, "wipe_two_factor": False}


def rules(**isolate_rules):
	"""Rules with every global step off, so each test turns on only what it checks."""
	return validate_rules({"isolate": {**OFF, **isolate_rules}})


def make_notification(name, enabled=1):
	return frappe.get_doc(
		{
			"doctype": "Notification",
			"name": name,
			"subject": f"subject {name}",
			"document_type": "User",
			"event": "New",
			"channel": "System Notification",
			"enabled": enabled,
			"message": "x",
			"recipients": [{"receiver_by_role": "System Manager"}],
		}
	).insert(ignore_permissions=True, ignore_mandatory=True)


class TestIsolate(IntegrationTestCase):
	def test_set_value_disables_all_rows_and_leaves_other_fields(self):
		make_notification("ss-test-a")
		make_notification("ss-test-b")
		r = rules(set_values=[{"doctype": "Notification", "values": {"enabled": 0}}])
		plan = isolate.build_plan(r)
		self.assertGreaterEqual(plan[0].count, 2)
		isolate.apply_plan(plan)
		self.assertEqual(frappe.db.count("Notification", {"enabled": 1}), 0)
		# a field that is not in the rules is untouched
		self.assertEqual(frappe.db.get_value("Notification", "ss-test-a", "subject"), "subject ss-test-a")

	def test_password_field_wiped_from_auth_and_column(self):
		doc = frappe.get_doc("Google Settings")
		doc.client_id = "ss-id"
		doc.client_secret = "ss-secret"
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)
		self.assertEqual(
			get_decrypted_password("Google Settings", "Google Settings", "client_secret"), "ss-secret"
		)

		r = rules(secrets=[{"doctype": "Google Settings", "fields": ["client_secret", "client_id"]}])
		plan = isolate.build_plan(r)
		kinds = {a.field: a.kind for a in plan}
		self.assertEqual(kinds["client_secret"], "delete_password")
		self.assertEqual(kinds["client_id"], "blank_field")
		isolate.apply_plan(plan)

		self.assertEqual(
			frappe.db.count("__Auth", {"doctype": "Google Settings", "fieldname": "client_secret"}), 0
		)
		self.assertFalse(
			get_decrypted_password(
				"Google Settings", "Google Settings", "client_secret", raise_exception=False
			)
		)
		self.assertFalse(frappe.db.get_single_value("Google Settings", "client_secret"))
		self.assertFalse(frappe.db.get_single_value("Google Settings", "client_id"))

	def test_clear_rows_removes_parent_and_child_rows(self):
		frappe.get_doc(
			{
				"doctype": "Email Queue",
				"sender": "a@example.com",
				"message": "hello",
				"status": "Not Sent",
				"recipients": [{"recipient": "b@example.com"}],
			}
		).insert(ignore_permissions=True, ignore_mandatory=True)
		self.assertGreaterEqual(frappe.db.count("Email Queue Recipient"), 1)
		isolate.apply_plan(isolate.build_plan(rules(clear_rows=["Email Queue"])))
		self.assertEqual(frappe.db.count("Email Queue"), 0)
		self.assertEqual(frappe.db.count("Email Queue Recipient"), 0)

	def test_missing_doctype_and_field_are_skipped_not_fatal(self):
		r = rules(
			set_values=[
				{"doctype": "No Such DocType ZZ", "values": {"enabled": 0}},
				{"doctype": "Notification", "values": {"no_such_field": 0}},
			],
			secrets=[{"doctype": "No Such DocType ZZ", "fields": ["secret"]}],
		)
		plan = isolate.build_plan(r)
		self.assertTrue(plan)
		self.assertTrue(
			all(a.kind in ("skip", "warn") for a in plan)
		)  # warn = site_config keys, not a change
		isolate.apply_plan(plan)  # must not raise

	def test_second_run_changes_nothing(self):
		make_notification("ss-test-c")
		r = rules(set_values=[{"doctype": "Notification", "values": {"enabled": 0}}])
		isolate.apply_plan(isolate.build_plan(r))
		again = isolate.build_plan(r)
		self.assertEqual(sum(a.count for a in again), 0)

	def test_pause_scheduler_action_sets_system_setting(self):
		frappe.db.set_single_value("System Settings", "enable_scheduler", 1)
		r = rules(pause_scheduler=True)
		plan = isolate.build_plan(r)
		self.assertEqual(plan[0].count, 1)
		isolate.apply_plan(plan)
		self.assertEqual(int(frappe.db.get_single_value("System Settings", "enable_scheduler")), 0)

	def test_deep_rules_clear_history_tables(self):
		from stagesafe.core.rules import apply_deep, load_rules

		frappe.get_doc(
			{
				"doctype": "Comment",
				"comment_type": "Comment",
				"reference_doctype": "User",
				"reference_name": "Administrator",
				"content": "real customer said this",
			}
		).insert(ignore_permissions=True)
		self.assertGreaterEqual(frappe.db.count("Comment"), 1)

		shallow = isolate.build_plan(load_rules("default"))
		self.assertFalse([a for a in shallow if a.kind == "delete_rows" and a.doctype == "Comment"])

		deep = isolate.build_plan(apply_deep(load_rules("default")))
		self.assertTrue([a for a in deep if a.kind == "delete_rows" and a.doctype == "Comment"])
		isolate.apply_plan(deep)
		self.assertEqual(frappe.db.count("Comment"), 0)

	def test_blank_on_unique_column_writes_null_so_many_rows_can_be_blanked(self):
		# User.api_key is UNIQUE. Writing '' to two rows raises "Duplicate entry '' for key api_key".
		names = []
		for i in (1, 2, 3):
			email = f"ss-key-{i}@example.com"
			frappe.get_doc({"doctype": "User", "email": email, "first_name": f"K{i}"}).insert(
				ignore_permissions=True
			)
			frappe.db.set_value("User", email, "api_key", f"key-{i}", update_modified=False)
			names.append(email)
		plan = isolate.build_plan(rules(secrets=[{"doctype": "User", "fields": ["api_key"]}]))
		self.assertTrue(plan[0].unique)
		self.assertGreaterEqual(plan[0].count, 3)
		isolate.apply_plan(plan)  # must not raise
		for email in names:
			self.assertIsNone(frappe.db.get_value("User", email, "api_key"))

	def test_wipe_all_auth_removes_unlisted_secrets_but_keeps_user_passwords(self):
		frappe.db.sql(
			"insert into __Auth (doctype, name, fieldname, password, encrypted) values "
			"('Some Custom App', 'Some Custom App', 'api_key', 'x', 1), "
			"('Some Custom App', 'Some Custom App', 'webhook_token', 'y', 1)"
		)
		user_pw_before = frappe.db.count("__Auth", {"doctype": "User", "fieldname": "password"})
		self.assertGreaterEqual(user_pw_before, 1)

		plan = isolate.build_plan(rules(wipe_all_auth=True))
		wipe = next(a for a in plan if a.kind == "wipe_auth")
		self.assertGreaterEqual(wipe.count, 2)
		self.assertIn("Some Custom App.api_key", wipe.note)  # unknown pairs are named, not silent
		isolate.apply_plan(plan)

		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Some Custom App"}), 0)
		self.assertEqual(
			frappe.db.count("__Auth", {"doctype": "User", "fieldname": "password"}), user_pw_before
		)

	def test_wipe_two_factor_seeds_only(self):
		from frappe.twofactor import set_default as set_2fa_default

		# seed it the way Frappe itself stores a user's 2FA secret (its own parent value)
		set_2fa_default("ss-2fa@example.com_otpsecret", "encrypted-seed")
		frappe.db.set_default("ss-keep", "stay")
		plan = isolate.build_plan(rules(wipe_two_factor=True))
		self.assertGreaterEqual(next(a for a in plan if a.kind == "wipe_2fa").count, 1)
		isolate.apply_plan(plan)
		self.assertEqual(frappe.db.count("DefaultValue", {"defkey": ["like", "%otpsecret"]}), 0)
		self.assertEqual(frappe.db.count("DefaultValue", {"defkey": "ss-keep"}), 1)

	def test_mute_emails_is_written_to_site_config_by_finalize(self):
		from unittest import mock

		# finalize() also updates the in-memory config; restore it or later tests see a muted site
		patcher = mock.patch.dict(frappe.conf)
		patcher.start()
		self.addCleanup(patcher.stop)
		path = frappe.get_site_path("site_config.json")
		with open(path) as f:
			original = f.read()
		try:
			plan = isolate.build_plan(rules(mute_emails=True))
			self.assertEqual(next(a for a in plan if a.kind == "mute_emails").value, 1)
			isolate.apply_plan(plan)  # transactional part must not touch site_config
			with open(path) as f:
				self.assertEqual(f.read(), original)
			isolate.finalize(plan)
			with open(path) as f:
				self.assertEqual(json.load(f).get("mute_emails"), 1)
		finally:
			with open(path, "w") as f:
				f.write(original)

	def test_secret_looking_config_keys_are_warned_by_name_never_by_value(self):
		from unittest import mock

		with mock.patch.dict(frappe.conf, {"mail_password": "hunter2-do-not-print"}):
			warn = [a for a in isolate.build_plan(rules()) if a.kind == "warn"]
		self.assertTrue(warn)
		self.assertIn("mail_password", warn[0].note)
		self.assertNotIn("hunter2-do-not-print", warn[0].note)

	def test_apply_never_clears_the_cache_before_the_commit(self):
		from unittest import mock

		with mock.patch("frappe.clear_cache") as clear:
			isolate.apply_plan(isolate.build_plan(rules(clear_rows=["Email Queue"])))
		clear.assert_not_called()

	def test_pause_scheduler_is_written_to_site_config_by_finalize(self):
		from unittest import mock

		# finalize() also updates the in-memory config; restore it or later tests see a muted site
		patcher = mock.patch.dict(frappe.conf)
		patcher.start()
		self.addCleanup(patcher.stop)
		path = frappe.get_site_path("site_config.json")
		with open(path) as f:
			original = f.read()
		try:
			plan = isolate.build_plan(rules(pause_scheduler=True))
			isolate.apply_plan(plan)
			with open(path) as f:
				self.assertEqual(f.read(), original)  # apply is transactional only
			isolate.finalize(plan)
			with open(path) as f:
				self.assertEqual(json.load(f).get("pause_scheduler"), 1)
		finally:
			with open(path, "w") as f:
				f.write(original)

	def test_password_secret_wiped_on_a_multi_row_doctype(self):
		"""Social Login Key is a normal (non-Single) DocType with a Password field, client_secret."""
		keys = []
		for i in (1, 2):
			doc = frappe.get_doc(
				{
					"doctype": "Social Login Key",
					"provider_name": f"ss-provider-{i}",
					"social_login_provider": "Custom",
					"client_id": f"cid-{i}",
					"client_secret": f"secret-{i}",
					"enable_social_login": 1,
				}
			)
			doc.flags.ignore_mandatory = True
			doc.flags.ignore_validate = True
			doc.insert(ignore_permissions=True)
			keys.append(doc.name)
			self.assertEqual(
				get_decrypted_password("Social Login Key", doc.name, "client_secret"), f"secret-{i}"
			)

		plan = isolate.build_plan(
			rules(
				set_values=[{"doctype": "Social Login Key", "values": {"enable_social_login": 0}}],
				secrets=[{"doctype": "Social Login Key", "fields": ["client_secret", "client_id"]}],
			)
		)
		isolate.apply_plan(plan)
		for name in keys:
			self.assertFalse(
				get_decrypted_password("Social Login Key", name, "client_secret", raise_exception=False)
			)
			self.assertFalse(frappe.db.get_value("Social Login Key", name, "client_secret"))
			self.assertFalse(frappe.db.get_value("Social Login Key", name, "client_id"))
			self.assertEqual(frappe.db.get_value("Social Login Key", name, "enable_social_login"), 0)

	def _start_unmuted(self):
		"""Explicit precondition: a site that is NOT muted, whatever state the test site was left in."""
		from unittest import mock

		patcher = mock.patch.dict(frappe.conf, {"mute_emails": 0})
		patcher.start()
		self.addCleanup(patcher.stop)
		frappe.db.set_default("suspend_email_queue", 0)

	def test_muted_mail_is_blocked_by_the_queue_gate_but_the_same_mail_is_sendable_when_not_muted(self):
		"""What the mute locks really do, read from Frappe: mail is still QUEUED, but can_send_now() is False.

		This matters because disabling Email Accounts is not enough: Frappe falls back to an outgoing
		account built from site_config mail settings (EmailAccount.find_from_config). Muting is the lock.
		Limits: this checks Frappe's own send gate (can_send_now), not that an SMTP connection is impossible,
		and EmailQueue.send(force_send=True), the Send Now button, bypasses the gate by design.
		"""
		from unittest import mock

		self._start_unmuted()
		with mock.patch.dict(frappe.conf, {"mute_emails": 1}):
			self.assertTrue(frappe.are_emails_muted())
			frappe.sendmail(recipients=["real.customer@example.com"], subject="s", message="m")
			row = frappe.get_last_doc("Email Queue")
			self.assertEqual(row.status, "Not Sent")
			self.assertFalse(row.can_send_now())
		self.assertTrue(row.can_send_now())  # control: the same queued mail is sendable once unmuted

	def test_mute_emails_step_suspends_the_queue_inside_the_transaction(self):
		"""The DB half of the lock is restored with the data and set transactionally (not only site_config)."""
		self._start_unmuted()
		row = frappe.get_doc(
			{
				"doctype": "Email Queue",
				"sender": "a@example.com",
				"message": "hello",
				"status": "Not Sent",
				"recipients": [{"recipient": "b@example.com"}],
			}
		).insert(ignore_permissions=True, ignore_mandatory=True)
		self.assertTrue(row.can_send_now())  # before: sendable

		plan = isolate.build_plan(rules(mute_emails=True))
		self.assertEqual(next(a for a in plan if a.kind == "mute_emails").count, 2)  # both locks to set
		isolate.apply_plan(plan)  # DB half only: site_config is untouched until finalize

		frappe.clear_cache()
		self.assertFalse(frappe.get_doc("Email Queue", row.name).can_send_now())  # after: cannot send
		again = isolate.build_plan(rules(mute_emails=True))
		self.assertEqual(next(a for a in again if a.kind == "mute_emails").count, 1)  # only site_config left
