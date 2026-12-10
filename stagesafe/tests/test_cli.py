"""CLI-level tests. frappe and the runner are mocked, so no database is touched.

The bench context is NOT dict-like on v16 (CliCtxObj has no .get()), and is item-accessed on v15. See
the Ctx class below.
"""

import unittest
from unittest import mock

from click.testing import CliRunner

from stagesafe import commands as cmd


class Ctx:
	"""A bench context that works with both Frappe versions' pass_context.

	v15 reads ctx.obj["profile"] and passes frappe._dict(ctx.obj) to the command (needs item access
	and keys()). v16 uses attributes and passes the object itself. It deliberately has NO .get(): that
	is what v16's CliCtxObj lacks, and a dict-like fake once hid a crash the real CLI showed.
	"""

	def __init__(self, sites):
		self.sites = list(sites)
		self.force = False
		self.profile = False
		self.verbose = False

	def keys(self):
		return ["sites", "force", "profile", "verbose"]

	def __getitem__(self, key):
		return getattr(self, key)


def ctx(sites):
	return Ctx(sites)


_probe = None
_REAL_PROBE = cmd._minutes_since_last_session


def setUpModule():
	"""No test here has a database, so by default the live-site probe sees no session."""
	global _probe
	_probe = mock.patch.object(cmd, "_minutes_since_last_session", return_value=None)
	_probe.start()


def tearDownModule():
	_probe.stop()


def invoke(args, sites=("stg.local",), site_config=None, merged=None):
	"""Run `sanitize` with a fake bench context. Returns (result, mocks)."""
	fake = mock.MagicMock()
	fake.get_file_json.return_value = site_config if site_config is not None else {}
	fake.get_site_config.return_value = merged if merged is not None else (site_config or {})
	fake.get_site_path.return_value = "/x/site_config.json"
	with (
		mock.patch.object(cmd, "frappe", fake),
		mock.patch.object(cmd.runner, "run") as run,
		mock.patch.object(cmd, "load_rules", wraps=cmd.load_rules) as load,
	):
		result = CliRunner().invoke(cmd.sanitize, args, obj=ctx(sites))
	return result, fake, run, load


class TestSanitizeCli(unittest.TestCase):
	def test_more_than_one_site_is_refused_before_anything_starts(self):
		result, fake, run, _ = invoke(["--yes-site", "a.local"], sites=("a.local", "b.local"))
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("exactly one site", result.output)
		fake.init.assert_not_called()
		fake.connect.assert_not_called()
		run.assert_not_called()

	def test_no_site_is_refused(self):
		result, fake, _, _ = invoke([], sites=())
		self.assertNotEqual(result.exit_code, 0)
		fake.init.assert_not_called()

	def test_guard_failure_never_connects_or_runs(self):
		result, fake, run, _ = invoke(["--yes-site", "wrong.local"])
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("not marked as staging", result.output)
		fake.connect.assert_not_called()
		run.assert_not_called()

	def test_blocked_site_refuses_even_with_right_name_and_allow_flag(self):
		cfg = {"stagesafe_block": True, "stagesafe_allow": True}
		result, _, run, _ = invoke(["--yes-site", "stg.local"], site_config=cfg)
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("blocked", result.output)
		run.assert_not_called()

	def test_allow_flag_only_in_common_config_does_not_skip_confirmation(self):
		result, _, run, _ = invoke(
			["--yes-site", "other.local"], site_config={}, merged={"stagesafe_allow": True}
		)
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("common_site_config.json", result.output)
		run.assert_not_called()

	def test_right_name_runs_and_prints_the_target_site(self):
		result, _, run, _ = invoke(["--yes-site", "stg.local"])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Target site: stg.local", result.output)
		run.assert_called_once()
		self.assertFalse(run.call_args.kwargs["dry_run"])

	def test_dry_run_needs_no_confirmation_and_passes_dry_run(self):
		result, _, run, _ = invoke(["--dry-run"])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertTrue(run.call_args.kwargs["dry_run"])

	def test_dry_run_still_refuses_a_blocked_site(self):
		result, _, run, _ = invoke(["--dry-run"], site_config={"stagesafe_block": True})
		self.assertNotEqual(result.exit_code, 0)
		run.assert_not_called()

	def test_deep_adds_history_tables_to_the_rules_given_to_the_runner(self):
		_, _, run, _ = invoke(["--yes-site", "stg.local", "--deep"])
		self.assertIn("Communication", run.call_args.args[0]["isolate"]["clear_rows"])
		_, _, run2, _ = invoke(["--yes-site", "stg.local"])
		self.assertNotIn("Communication", run2.call_args.args[0]["isolate"]["clear_rows"])

	def test_strict_user_password_and_seed_are_passed_through(self):
		_, _, run, _ = invoke(
			["--yes-site", "stg.local", "--strict", "--user-password", "Pw!123456789", "--seed", "abc"]
		)
		kw = run.call_args.kwargs
		self.assertTrue(kw["strict"])
		self.assertEqual(kw["user_password"], "Pw!123456789")
		self.assertEqual(kw["seed"], "abc")

	def test_pre_and_post_commit_errors_are_reported_differently(self):
		fake = mock.MagicMock()
		fake.get_file_json.return_value = {}
		fake.get_site_config.return_value = {}
		for exc, expect in (
			(cmd.runner.PreCommitError("boom"), "rolled back, nothing was changed"),
			(cmd.runner.PostCommitError("disk full"), "ARE committed"),
		):
			with (
				mock.patch.object(cmd, "frappe", fake),
				mock.patch.object(cmd.runner, "run", side_effect=exc),
			):
				result = CliRunner().invoke(cmd.sanitize, ["--yes-site", "stg.local"], obj=ctx(["stg.local"]))
			self.assertNotEqual(result.exit_code, 0)
			self.assertIn(expect, result.output)

	def test_residual_risk_text_depends_on_deep(self):
		plain = cmd.residual(deep=False)
		deep = cmd.residual(deep=True)
		self.assertIn("use --deep to clear them", plain)
		self.assertNotIn("use --deep", deep)
		for text in (plain, deep):
			self.assertIn("User.name is the real email", text)  # never dropped
			self.assertIn("one password", text)
			self.assertIn("Document names", text)
			self.assertIn("private/backups", text)
			self.assertIn("--delete-backups", text)
			self.assertIn("ordinary text fields", text)
			self.assertIn("customer_name", text)
			self.assertIn("real person", text)

	def test_post_commit_hint_gives_both_recovery_commands(self):
		fake = mock.MagicMock()
		fake.get_file_json.return_value = {}
		fake.get_site_config.return_value = {}
		with (
			mock.patch.object(cmd, "frappe", fake),
			mock.patch.object(cmd.runner, "run", side_effect=cmd.runner.PostCommitError("disk full")),
		):
			result = CliRunner().invoke(cmd.sanitize, ["--yes-site", "stg.local"], obj=ctx(["stg.local"]))
		self.assertIn("set-config pause_scheduler 1", result.output)
		self.assertIn("set-config mute_emails 1", result.output)
		self.assertIn("clear-cache", result.output)
		self.assertIn("restart the bench processes", result.output)

	def test_deep_with_no_history_list_is_an_error_not_a_silent_no_op(self):
		from stagesafe.core.rules import validate_rules

		empty = validate_rules({"isolate": {}})  # a standalone file: no deep_clear_rows
		fake = mock.MagicMock()
		fake.get_file_json.return_value = {}
		fake.get_site_config.return_value = {}
		with (
			mock.patch.object(cmd, "frappe", fake),
			mock.patch.object(cmd, "load_rules", return_value=empty),
			mock.patch.object(cmd.runner, "run") as run,
		):
			result = CliRunner().invoke(
				cmd.sanitize, ["--yes-site", "stg.local", "--deep"], obj=ctx(["stg.local"])
			)
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("--deep has nothing to clear", result.output)
		run.assert_not_called()

	def test_no_default_rules_flag_is_passed_to_the_loader(self):
		_, _, _, load = invoke(["--yes-site", "stg.local", "--no-default-rules"])
		self.assertTrue(load.call_args.kwargs["allow_standalone"])
		_, _, _, load2 = invoke(["--yes-site", "stg.local"])
		self.assertFalse(load2.call_args.kwargs["allow_standalone"])


class TestLiveSiteCli(unittest.TestCase):
	"""A recent session means the site looks live: refuse before the runner is touched."""

	def _run(self, args, minutes, site_config=None, probe_error=None):
		kw = {"side_effect": probe_error} if probe_error else {"return_value": minutes}
		with mock.patch.object(cmd, "_minutes_since_last_session", **kw):
			return invoke(args, site_config=site_config)

	def test_live_looking_site_is_refused_even_with_the_right_name(self):
		result, _, run, _ = self._run(["--yes-site", "stg.local"], minutes=2)
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("looks live", result.output)
		self.assertIn("--allow-live-looking", result.output)
		run.assert_not_called()

	def test_override_flag_lets_it_run(self):
		result, _, run, _ = self._run(["--yes-site", "stg.local", "--allow-live-looking"], minutes=2)
		self.assertEqual(result.exit_code, 0, result.output)
		run.assert_called_once()

	def test_override_flag_alone_does_not_skip_the_site_name_check(self):
		result, _, run, _ = self._run(["--yes-site", "wrong.local", "--allow-live-looking"], minutes=2)
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("not marked as staging", result.output)
		run.assert_not_called()

	def test_quiet_site_runs(self):
		result, _, run, _ = self._run(["--yes-site", "stg.local"], minutes=120)
		self.assertEqual(result.exit_code, 0, result.output)
		run.assert_called_once()

	def test_dry_run_warns_and_still_runs(self):
		result, _, run, _ = self._run(["--dry-run"], minutes=2)
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("looks live", result.output)
		self.assertTrue(run.call_args.kwargs["dry_run"])

	def test_window_zero_in_site_config_skips_the_probe(self):
		cfg = {"stagesafe_live_window_minutes": 0}
		with mock.patch.object(cmd, "_minutes_since_last_session") as probe:
			result, _, run, _ = invoke(["--yes-site", "stg.local"], site_config=cfg)
		self.assertEqual(result.exit_code, 0, result.output)
		probe.assert_not_called()
		run.assert_called_once()

	def test_bad_window_value_is_an_error_before_connecting(self):
		cfg = {"stagesafe_live_window_minutes": "soon"}
		result, fake, run, _ = invoke(["--yes-site", "stg.local"], site_config=cfg)
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("stagesafe_live_window_minutes", result.output)
		fake.connect.assert_not_called()
		run.assert_not_called()

	def test_failed_probe_warns_and_continues(self):
		result, _, run, _ = self._run(
			["--yes-site", "stg.local"], minutes=None, probe_error=RuntimeError("no table")
		)
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("could not check", result.output)
		run.assert_called_once()


class TestScanCli(unittest.TestCase):
	def _invoke(self, args, sites=("stg.local",)):
		fake = mock.MagicMock()
		fake.get_hooks.return_value = []
		with (
			mock.patch.object(cmd, "frappe", fake),
			mock.patch.object(cmd.scan, "text_columns", return_value={"tabA": ["x"], "tabB": ["y"]}),
			mock.patch.object(cmd.scan, "scan", return_value=[("tabA", "x", 4, 0, 10)]) as scan_mock,
		):
			result = CliRunner().invoke(cmd.scan_command, args, obj=ctx(sites))
		return result, fake, scan_mock

	def test_it_prints_the_report_and_changes_nothing(self):
		result, fake, scan_mock = self._invoke([])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("tabA.x: 4 email-like", result.output)
		self.assertIn("Scanned 2 table(s)", result.output)
		fake.db.commit.assert_not_called()
		self.assertEqual(scan_mock.call_args.kwargs["sample"], 20000)

	def test_options_are_passed_through(self):
		_, _, scan_mock = self._invoke(["--sample", "0", "--table", "tabA"])
		self.assertEqual(scan_mock.call_args.kwargs["sample"], 0)
		self.assertEqual(scan_mock.call_args.kwargs["only"], {"tabA"})

	def test_more_than_one_site_is_refused(self):
		result, fake, _ = self._invoke([], sites=("a.local", "b.local"))
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("exactly one site", result.output)
		fake.connect.assert_not_called()


class TestAppHooksCli(unittest.TestCase):
	def setUp(self):
		self.ENTRY = {"doctype": "Acme Client", "fields": {"contact_phone": "phone"}}

	def _run(self, args, entries):
		fake = mock.MagicMock()
		fake.get_file_json.return_value = {}
		fake.get_site_config.return_value = {}
		fake.get_hooks.return_value = entries
		with mock.patch.object(cmd, "frappe", fake), mock.patch.object(cmd.runner, "run") as run:
			result = CliRunner().invoke(cmd.sanitize, args, obj=ctx(["stg.local"]))
		return result, run

	def _masked(self, run):
		return {m["doctype"] for m in run.call_args.args[0]["scrub"]["mask"]}

	def test_app_fields_are_added_to_the_rules_and_announced(self):
		result, run = self._run(["--yes-site", "stg.local"], [self.ENTRY])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Installed apps declare 1 more field(s)", result.output)
		self.assertIn("Acme Client", self._masked(run))

	def test_no_app_hooks_flag_ignores_them(self):
		result, run = self._run(["--yes-site", "stg.local", "--no-app-hooks"], [self.ENTRY])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertNotIn("Acme Client", self._masked(run))
		self.assertNotIn("Installed apps declare", result.output)

	def test_no_hooks_declared_says_nothing(self):
		result, _ = self._run(["--yes-site", "stg.local"], [])
		self.assertNotIn("Installed apps declare", result.output)

	def test_a_malformed_hook_stops_the_run_before_anything_is_changed(self):
		bad = {"doctype": "Acme Client", "fields": {"contact_phone": "nope"}}
		result, run = self._run(["--yes-site", "stg.local"], [bad])
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("sanitize_fields hook entry 1 is invalid", result.output)
		run.assert_not_called()

	def test_the_dry_run_shows_app_fields_too(self):
		_, run = self._run(["--dry-run"], [self.ENTRY])
		self.assertIn("Acme Client", self._masked(run))


class TestPasswordModeCli(unittest.TestCase):
	def test_mode_is_passed_to_the_runner(self):
		_, _, run, _ = invoke(["--yes-site", "stg.local", "--password-mode", "per-user"])
		self.assertEqual(run.call_args.kwargs["password_mode"], "per-user")
		_, _, run2, _ = invoke(["--yes-site", "stg.local"])
		self.assertEqual(run2.call_args.kwargs["password_mode"], "shared")

	def test_user_password_cannot_be_combined_with_per_user_mode(self):
		result, fake, run, _ = invoke(
			["--yes-site", "stg.local", "--password-mode", "per-user", "--user-password", "Pw!1234567890"]
		)
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("cannot be used with --password-mode per-user", result.output)
		fake.init.assert_not_called()
		run.assert_not_called()


class TestBackupsCli(unittest.TestCase):
	"""--delete-backups removes backup files only after a successful, committed run."""

	def _run(self, args, files=("/x/private/backups/a.sql.gz",), run_error=None):
		fake = mock.MagicMock()
		fake.get_file_json.return_value = {}
		fake.get_site_config.return_value = {}
		fake.get_site_path.return_value = "/x"
		with (
			mock.patch.object(cmd, "frappe", fake),
			mock.patch.object(cmd, "backup_files", return_value=list(files)),
			mock.patch.object(cmd, "delete_backup_files", return_value=(list(files), [])) as delete,
			mock.patch.object(cmd.runner, "run", side_effect=run_error),
		):
			result = CliRunner().invoke(cmd.sanitize, args, obj=ctx(["stg.local"]))
		return result, delete

	def test_default_run_only_reports_the_files_and_deletes_nothing(self):
		result, delete = self._run(["--yes-site", "stg.local"])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("1 backup file(s) still hold the real data", result.output)
		delete.assert_not_called()

	def test_flag_deletes_after_a_successful_run(self):
		result, delete = self._run(["--yes-site", "stg.local", "--delete-backups"])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Deleted 1 backup file(s)", result.output)
		delete.assert_called_once()

	def test_a_failed_run_never_deletes_anything(self):
		result, delete = self._run(
			["--yes-site", "stg.local", "--delete-backups"], run_error=cmd.runner.PreCommitError("boom")
		)
		self.assertNotEqual(result.exit_code, 0)
		delete.assert_not_called()

	def test_dry_run_with_the_flag_only_says_what_it_would_do(self):
		result, delete = self._run(["--dry-run", "--delete-backups"])
		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("would delete", result.output)
		delete.assert_not_called()

	def test_no_backup_files_prints_nothing_extra(self):
		result, delete = self._run(["--yes-site", "stg.local", "--delete-backups"], files=())
		self.assertNotIn("backup file(s)", result.output)
		delete.assert_not_called()


class TestSessionProbe(unittest.TestCase):
	"""The real probe function with a fake database, so the time maths is checked."""

	def _probe(self, last):
		import datetime

		fake = mock.MagicMock()
		fake.db.sql.return_value = [[last]]
		now = datetime.datetime(2026, 12, 10, 12, 0, 0)
		with (
			mock.patch.object(cmd, "frappe", fake),
			mock.patch("frappe.utils.now_datetime", return_value=now),
		):
			return _REAL_PROBE()

	def test_minutes_since_the_newest_session(self):
		import datetime

		self.assertAlmostEqual(self._probe(datetime.datetime(2026, 12, 10, 11, 45, 0)), 15.0)

	def test_no_session_is_none(self):
		self.assertIsNone(self._probe(None))

	def test_a_future_timestamp_counts_as_now_not_negative(self):
		import datetime

		self.assertEqual(self._probe(datetime.datetime(2026, 12, 10, 12, 5, 0)), 0)


class TestProtectCli(unittest.TestCase):
	def test_protect_sets_the_block_flag(self):
		fake = mock.MagicMock()
		with (
			mock.patch.object(cmd, "frappe", fake),
			mock.patch("frappe.installer.update_site_config") as update,
		):
			result = CliRunner().invoke(cmd.protect, [], obj=ctx(["prod.local"]))
		self.assertEqual(result.exit_code, 0, result.output)
		update.assert_called_once_with("stagesafe_block", 1)


class TestGuardEdgeCases(unittest.TestCase):
	"""The site's own config can be missing, corrupt or null; none of that may weaken the guard."""

	def _invoke(self, own, merged, args=("--yes-site", "wrong.local")):
		fake = mock.MagicMock()
		if isinstance(own, Exception):
			fake.get_file_json.side_effect = own
		else:
			fake.get_file_json.return_value = own
		fake.get_site_config.return_value = merged
		with mock.patch.object(cmd, "frappe", fake), mock.patch.object(cmd.runner, "run") as run:
			result = CliRunner().invoke(cmd.sanitize, list(args), obj=ctx(["stg.local"]))
		return result, run

	def test_null_site_config_does_not_fall_back_to_the_merged_allow_flag(self):
		result, run = self._invoke(None, {"stagesafe_allow": True})
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("common_site_config.json", result.output)
		run.assert_not_called()

	def test_corrupt_site_config_stops_the_run_with_a_clear_message(self):
		result, run = self._invoke(ValueError("Expecting value"), {}, args=("--yes-site", "stg.local"))
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("not valid JSON", result.output)
		run.assert_not_called()

	def test_missing_site_config_stops_the_run(self):
		result, run = self._invoke(FileNotFoundError("no such file"), {}, args=("--yes-site", "stg.local"))
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("missing or not valid JSON", result.output)
		run.assert_not_called()

	def test_site_config_that_is_not_an_object_stops_the_run(self):
		result, run = self._invoke(["a", "list"], {}, args=("--yes-site", "stg.local"))
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("JSON object", result.output)
		run.assert_not_called()

	def test_protect_refuses_more_than_one_site(self):
		fake = mock.MagicMock()
		with (
			mock.patch.object(cmd, "frappe", fake),
			mock.patch("frappe.installer.update_site_config") as update,
		):
			result = CliRunner().invoke(cmd.protect, [], obj=ctx(["a.local", "b.local"]))
		self.assertNotEqual(result.exit_code, 0)
		self.assertIn("exactly one site", result.output)
		update.assert_not_called()
		fake.init.assert_not_called()
