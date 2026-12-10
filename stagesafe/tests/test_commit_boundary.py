import unittest
from unittest import mock

from stagesafe.core import runner
from stagesafe.core.isolate import Action
from stagesafe.core.rules import validate_rules

RULES = validate_rules({"isolate": {"pause_scheduler": True}, "scrub": {"reset_passwords": True}})


def make_mocks():
	"""Patch everything the runner touches so the commit boundary can be tested without a database."""
	order = mock.Mock()
	patches = {
		"frappe": mock.patch.object(runner, "frappe", order.frappe),
		"build_iso": mock.patch.object(
			runner.isolate, "build_plan", return_value=[Action("pause_scheduler")]
		),
		"build_scrub": mock.patch.object(runner.scrub, "build_plan", return_value=[]),
		"apply_iso": mock.patch.object(runner.isolate, "apply_plan", order.apply_iso),
		"apply_scrub": mock.patch.object(runner.scrub, "apply_plan", order.apply_scrub),
		"finalize": mock.patch.object(runner.isolate, "finalize", order.finalize),
		"write_json": mock.patch.object(runner.report, "write_json", return_value="/x/report.json"),
	}
	return order, patches


class TestCommitBoundary(unittest.TestCase):
	def _run(self, patches, **kw):
		out = []
		for p in patches.values():
			p.start()
		self.addCleanup(lambda: [p.stop() for p in patches.values()])
		args = dict(dry_run=False, user_password="Pw!12345678", seed="s", echo=out.append)
		args.update(kw)
		return out, runner.run(RULES, **args)

	def test_success_order_apply_commit_password_finalize(self):
		order, patches = make_mocks()
		out, _ = self._run(patches)
		wanted = ("apply_iso", "apply_scrub", "frappe.db.commit", "finalize", "frappe.clear_cache")
		names = [c[0] for c in order.mock_calls if c[0] in wanted]
		# the cache is cleared only AFTER the commit, never before
		self.assertEqual(
			names, ["apply_iso", "apply_scrub", "frappe.db.commit", "finalize", "frappe.clear_cache"]
		)
		self.assertTrue(any("Pw!12345678" in line for line in out))

	def test_failure_before_commit_rolls_back_and_never_commits(self):
		order, patches = make_mocks()
		out = []
		for p in patches.values():
			p.start()
			self.addCleanup(p.stop)
		runner.scrub.apply_plan.side_effect = RuntimeError("boom")
		with self.assertRaises(runner.PreCommitError):
			runner.run(RULES, dry_run=False, user_password="Pw!12345678", seed="s", echo=out.append)
		order.frappe.db.rollback.assert_called_once()
		order.frappe.db.commit.assert_not_called()
		order.finalize.assert_not_called()
		self.assertFalse(any("Pw!12345678" in line for line in out))  # nothing changed, no password shown

	def test_failure_after_commit_is_reported_as_committed_and_password_was_shown_first(self):
		order, patches = make_mocks()
		out = []
		for p in patches.values():
			p.start()
			self.addCleanup(p.stop)
		runner.isolate.finalize.side_effect = OSError("site_config.json is read-only")
		with self.assertRaises(runner.PostCommitError):
			runner.run(RULES, dry_run=False, user_password="Pw!12345678", seed="s", echo=out.append)
		order.frappe.db.commit.assert_called_once()
		order.frappe.db.rollback.assert_not_called()  # rolling back after a commit would be a lie
		self.assertTrue(any("Pw!12345678" in line for line in out))

	def test_dry_run_changes_nothing(self):
		order, patches = make_mocks()
		out, plan = self._run(patches, dry_run=True)
		order.apply_iso.assert_not_called()
		order.apply_scrub.assert_not_called()
		order.frappe.db.commit.assert_not_called()
		order.frappe.db.rollback.assert_not_called()
		order.finalize.assert_not_called()
		self.assertTrue(plan)
		self.assertIn("dry run", out[0])

	def test_strict_fails_before_any_change_when_a_target_is_missing(self):
		order, patches = make_mocks()
		for p in patches.values():
			p.start()
			self.addCleanup(p.stop)
		runner.isolate.build_plan.return_value = [Action("skip", "Missing DocType", note="not on this site")]
		with self.assertRaises(runner.PreCommitError):
			runner.run(RULES, dry_run=False, user_password="x", seed="s", echo=lambda _: None, strict=True)
		order.apply_iso.assert_not_called()
		order.frappe.db.commit.assert_not_called()

	def test_random_password_is_long_when_none_given(self):
		_, patches = make_mocks()
		out, _ = self._run(patches, user_password=None)
		line = next(line for line in out if line.startswith("Password for ALL users"))
		self.assertGreaterEqual(len(line.split(": ")[-1]), 12)

	def test_a_failed_config_write_does_not_skip_the_cache_clear_or_the_report(self):
		order, patches = make_mocks()
		out = []
		for p in patches.values():
			p.start()
			self.addCleanup(p.stop)
		runner.isolate.finalize.side_effect = OSError("site folder is read-only")
		with self.assertRaises(runner.PostCommitError) as ctx:
			runner.run(RULES, dry_run=False, user_password="Pw!12345678", seed="s", echo=out.append)
		order.frappe.clear_cache.assert_called_once()  # stale workers would otherwise keep the old rows
		self.assertTrue(any(line.startswith("Report:") for line in out))  # the report was still written
		self.assertIn("config write", str(ctx.exception))
		self.assertNotIn("cache clear", str(ctx.exception))  # it did not fail, so it is not blamed

	def test_every_failed_post_commit_step_is_named_in_the_error(self):
		order, patches = make_mocks()
		for p in patches.values():
			p.start()
			self.addCleanup(p.stop)
		runner.isolate.finalize.side_effect = OSError("read-only")
		order.frappe.clear_cache.side_effect = RuntimeError("redis down")
		with self.assertRaises(runner.PostCommitError) as ctx:
			runner.run(RULES, dry_run=False, user_password="x", seed="s", echo=lambda _: None)
		self.assertIn("config write", str(ctx.exception))
		self.assertIn("cache clear", str(ctx.exception))


class TestPerUserPasswords(unittest.TestCase):
	"""--password-mode per-user: the passwords are saved to a file BEFORE the commit, never printed."""

	def _start(self, extra=None):
		order, patches = make_mocks()
		patches["write_credentials"] = mock.patch.object(runner, "write_credentials", order.write_credentials)
		order.write_credentials.return_value = "/x/private/stagesafe-passwords-1.csv"
		for p in patches.values():
			p.start()
			self.addCleanup(p.stop)
		return order

	def test_file_is_written_before_the_commit_and_no_password_is_printed(self):
		order = self._start()
		out = []
		runner.run(
			RULES, dry_run=False, user_password="x", seed="s", echo=out.append, password_mode="per-user"
		)
		names = [
			c[0] for c in order.mock_calls if c[0] in ("apply_scrub", "write_credentials", "frappe.db.commit")
		]
		self.assertEqual(names, ["apply_scrub", "write_credentials", "frappe.db.commit"])
		creds = order.apply_scrub.call_args.kwargs["credentials"]
		self.assertEqual(creds, [])  # a list the scrub step fills in
		text = "\n".join(out)
		self.assertIn("stagesafe-passwords-1.csv", text)
		self.assertNotIn("shown once", text)

	def test_shared_mode_passes_no_credentials_list(self):
		order = self._start()
		runner.run(RULES, dry_run=False, user_password="Pw!12345678", seed="s", echo=[].append)
		self.assertIsNone(order.apply_scrub.call_args.kwargs["credentials"])
		order.write_credentials.assert_not_called()

	def test_if_the_file_cannot_be_written_nothing_is_committed(self):
		order = self._start()
		order.write_credentials.side_effect = OSError("disk full")
		with self.assertRaises(runner.PreCommitError):
			runner.run(
				RULES, dry_run=False, user_password="x", seed="s", echo=[].append, password_mode="per-user"
			)
		order.frappe.db.commit.assert_not_called()
		order.frappe.db.rollback.assert_called_once()

	def test_if_the_commit_fails_the_password_file_is_removed(self):
		order = self._start()
		order.frappe.db.commit.side_effect = RuntimeError("lost connection")
		with (
			mock.patch.object(runner.os, "remove") as remove,
			self.assertRaises(runner.PreCommitError),
		):
			runner.run(
				RULES, dry_run=False, user_password="x", seed="s", echo=[].append, password_mode="per-user"
			)
		remove.assert_called_once_with("/x/private/stagesafe-passwords-1.csv")

	def test_dry_run_writes_nothing(self):
		order = self._start()
		runner.run(RULES, dry_run=True, user_password="x", seed="s", echo=[].append, password_mode="per-user")
		order.write_credentials.assert_not_called()


class TestWriteCredentials(unittest.TestCase):
	def test_file_is_private_has_a_header_and_is_never_overwritten(self):
		import os
		import stat
		import tempfile

		with tempfile.TemporaryDirectory() as tmp:
			target = os.path.join(tmp, "pw.csv")
			fake = mock.Mock()
			fake.get_site_path.return_value = target
			with mock.patch.object(runner, "frappe", fake):
				path = runner.write_credentials([("a@x.com", "p1"), ("Administrator", "p2")])
				self.assertEqual(path, target)
				self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
				with open(path) as f:
					self.assertEqual(
						f.read().splitlines(), ["user,password", "a@x.com,p1", "Administrator,p2"]
					)
				with self.assertRaises(FileExistsError):
					runner.write_credentials([("b", "q")])
