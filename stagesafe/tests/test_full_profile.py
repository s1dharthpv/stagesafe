"""The REAL default profile, applied end to end to awkward data.

Earlier tests used tiny hand-made rules, so they could not see failures that only appear with the
shipped rules (a UNIQUE column blanked to '', unique masked values colliding). Nothing here commits:
the test framework rolls the transaction back.
"""

import frappe
from frappe.utils.password import check_password

try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

from stagesafe.core import isolate, runner, scrub
from stagesafe.core.rules import apply_deep, load_rules

PASSWORD = "Stage!Full-Test-1"
REAL_NOTE = "<p>12 Real Road, Kochi. Customer said this in confidence.</p>"


def seed(n):
	"""Real-looking data that trips the failure modes found in review.

	Frappe's test class shares ONE transaction across its tests (rolled back at the end of the class),
	so each test passes its own number `n` and gets data that cannot collide with the others.
	"""
	users = []
	for i in range(1, 4):
		email = f"ss-full-{n}-{i}@realcompany.com"
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": f"Real{i}", "last_name": "Person"}
		).insert(ignore_permissions=True)
		# UNIQUE columns: two or more users with a key / a mobile number
		frappe.db.set_value(
			"User",
			email,
			{"api_key": f"real-key-{n}-{i}", "mobile_no": f"9{n}0000000{i}"},
			update_modified=False,
		)
		users.append(email)

	frappe.get_doc(
		{
			"doctype": "Contact",
			"first_name": "Alice",
			"last_name": "Realperson",
			"email_ids": [{"email_id": f"alice{n}@realcompany.com", "is_primary": 1}],
			"phone_nos": [{"phone": f"98765432{n}0", "is_primary_phone": 1}],
		}
	).insert(ignore_permissions=True)
	note = frappe.get_doc({"doctype": "Note", "title": f"ss-full-note-{n}", "content": REAL_NOTE}).insert(
		ignore_permissions=True
	)

	app = f"Some Custom App {n}"
	frappe.db.sql(
		"insert into __Auth (doctype, name, fieldname, password, encrypted) values (%s, %s, 'api_key', 'x', 1)",
		(app, app),
	)
	frappe.db.sql(
		"insert into tabSessions (user, sid, sessiondata, ipaddress, lastupdate, status) "
		"values ('Administrator', %s, '{}', '1.2.3.4', now(), 'Active')",
		(f"ss-full-sid-{n}",),
	)
	from frappe.twofactor import set_default as set_2fa_default

	set_2fa_default(f"ss-full-{n}-1@realcompany.com_otpsecret", "encrypted-seed")
	return users, note.name, app


def apply_everything(rules):
	iso_plan = isolate.build_plan(rules)
	scrub_plan = scrub.build_plan(rules)
	isolate.apply_plan(iso_plan)
	scrub.apply_plan(scrub_plan, "full-salt", PASSWORD)
	return iso_plan, scrub_plan


class TestFullDefaultProfile(IntegrationTestCase):
	def test_default_profile_applies_cleanly_and_leaves_nothing_behind(self):
		users, note, app = seed(1)
		admin_name = frappe.db.get_value("User", "Administrator", "first_name")
		guest_name = frappe.db.get_value("User", "Guest", "first_name")

		apply_everything(apply_deep(load_rules("default")))  # must not raise (unique columns!)

		# unique columns: NULL not '', and masked values still distinct and not the originals
		for email in users:
			self.assertIsNone(frappe.db.get_value("User", email, "api_key"))
		mobiles = [frappe.db.get_value("User", e, "mobile_no") for e in users]
		self.assertEqual(len(set(mobiles)), 3)
		self.assertFalse({"9100000001", "9100000002", "9100000003"} & set(mobiles))

		# personal data masked, secrets/sessions/2FA gone
		self.assertFalse(frappe.db.exists("Contact Email", {"email_id": "alice1@realcompany.com"}))
		self.assertFalse(frappe.db.exists("Contact Phone", {"phone": "9876543210"}))
		self.assertEqual(frappe.db.count("__Auth", {"doctype": app}), 0)
		self.assertEqual(frappe.db.sql("select count(*) from tabSessions")[0][0], 0)
		self.assertEqual(frappe.db.count("DefaultValue", {"defkey": ["like", "%otpsecret"]}), 0)

		# every user can log in with the new password, and only that
		for email in (*users, "Administrator"):
			self.assertEqual(check_password(email, PASSWORD), email)
		with self.assertRaises(frappe.AuthenticationError):
			check_password("Administrator", "admin")

		# things the rules do not mention are untouched (a real PII-looking row, not a trivial field)
		self.assertEqual(frappe.db.get_value("Note", note, "content"), REAL_NOTE)
		self.assertEqual(frappe.db.get_value("User", "Administrator", "first_name"), admin_name)
		self.assertEqual(frappe.db.get_value("User", "Guest", "first_name"), guest_name)

	def test_applying_the_profile_twice_still_succeeds_and_stays_unique(self):
		users, _, _ = seed(2)
		rules = load_rules("default")
		apply_everything(rules)
		apply_everything(rules)  # masks already-masked values: must not break uniqueness
		mobiles = [frappe.db.get_value("User", e, "mobile_no") for e in users]
		self.assertEqual(len(set(mobiles)), 3)

	def test_dry_run_writes_nothing(self):
		"""runner.run(dry_run=True) against the real database: no commit and no change at all."""
		from unittest import mock

		users, _, _ = seed(3)

		def snapshot():
			return {
				"auth": frappe.db.count("__Auth"),
				"sessions": frappe.db.sql("select count(*) from tabSessions")[0][0],
				"queue": frappe.db.count("Email Queue"),
				"users": frappe.db.sql(
					"select name, mobile_no, api_key, first_name from tabUser order by name"
				),
				"contact_email": frappe.db.sql("select email_id from `tabContact Email` order by name"),
				"scheduler": frappe.db.get_single_value("System Settings", "enable_scheduler"),
				"otp": frappe.db.count("DefaultValue", {"defkey": ["like", "%otpsecret"]}),
			}

		before = snapshot()
		out = []
		with mock.patch("frappe.db.commit") as commit, mock.patch("frappe.db.rollback") as rollback:
			runner.run(
				apply_deep(load_rules("default")),
				dry_run=True,
				user_password=None,
				seed=None,
				echo=out.append,
			)
		self.assertEqual(snapshot(), before)
		commit.assert_not_called()
		rollback.assert_not_called()
		self.assertTrue(any("dry run" in line for line in out))
		self.assertTrue(users)

	def test_apply_never_commits_and_never_runs_ddl(self):
		"""An implicit commit (DDL, or an explicit commit inside apply) would break the all-or-nothing promise.

		The framework test transaction would hide it, so watch for it explicitly.
		"""
		import re
		from unittest import mock

		seed(4)
		real_sql = frappe.db.sql

		def no_ddl(query, *args, **kwargs):
			self.assertFalse(
				re.match(r"\s*(create|alter|drop|truncate|rename)\b", str(query), re.I),
				f"DDL runs an implicit commit: {query}",
			)
			return real_sql(query, *args, **kwargs)

		with (
			mock.patch("frappe.db.commit", side_effect=AssertionError("explicit commit inside apply")),
			mock.patch.object(frappe.db, "sql", no_ddl),
		):
			apply_everything(apply_deep(load_rules("default")))

	def test_the_real_runner_end_to_end_with_only_the_commit_replaced(self):
		"""runner.run for real: real isolate, scrub, finalize (site_config), cache clear and report file.

		Only frappe.db.commit is replaced, so the framework can still roll the data back.
		"""
		import json
		import os
		from unittest import mock

		users, _, app = seed(5)
		path = frappe.get_site_path("site_config.json")
		with open(path) as f:
			original = f.read()
		patcher = mock.patch.dict(frappe.conf)  # finalize also updates the in-memory config
		patcher.start()
		self.addCleanup(patcher.stop)
		out = []
		report_path = None
		try:
			with mock.patch("frappe.db.commit") as commit:
				runner.run(
					apply_deep(load_rules("default")),
					dry_run=False,
					user_password=PASSWORD,
					seed="runner-seed",
					echo=out.append,
				)
			with open(path) as f:
				written = json.load(f)
			report_path = next(line.split(": ", 1)[1] for line in out if line.startswith("Report: "))
		finally:
			with open(path, "w") as f:
				f.write(original)
			if report_path and os.path.exists(report_path):
				os.remove(report_path)

		commit.assert_called_once()
		self.assertTrue(out[0].startswith("Password for ALL users"), out[0])  # printed before anything else
		self.assertIn(PASSWORD, out[0])
		self.assertTrue(any(line.startswith("APPLIED") for line in out))
		# the non-transactional half really reached site_config, and the transactional half the database
		self.assertEqual(written.get("mute_emails"), 1)
		self.assertEqual(written.get("pause_scheduler"), 1)
		self.assertEqual(frappe.db.count("__Auth", {"doctype": app}), 0)
		self.assertEqual(frappe.db.get_default("suspend_email_queue"), "1")
		self.assertEqual(check_password(users[0], PASSWORD), users[0])
