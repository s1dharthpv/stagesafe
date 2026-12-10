import unittest

from stagesafe.core.guard import GuardError, check_guard, check_live, live_window_minutes


class TestGuard(unittest.TestCase):
	def test_blocked_site_always_refuses(self):
		with self.assertRaises(GuardError):
			check_guard(
				"prod.local", {"stagesafe_block": True, "stagesafe_allow": True}, confirm="prod.local"
			)

	def test_allow_flag_passes(self):
		self.assertIsNone(check_guard("stg.local", {"stagesafe_allow": True}))

	def test_allow_must_be_true_not_truthy(self):
		with self.assertRaises(GuardError):
			check_guard("stg.local", {"stagesafe_allow": "yes"}, confirm=None, prompt=lambda _: "")

	def test_typed_name_passes(self):
		self.assertIsNone(check_guard("stg.local", {}, confirm="stg.local"))

	def test_prompted_name_passes(self):
		self.assertIsNone(check_guard("stg.local", {}, prompt=lambda _: "stg.local"))

	def test_wrong_name_refuses(self):
		with self.assertRaises(GuardError):
			check_guard("stg.local", {}, confirm="other.local")

	def test_no_flag_no_confirm_no_prompt_refuses(self):
		with self.assertRaises(GuardError):
			check_guard("stg.local", {})

	def test_allow_in_common_config_only_is_ignored_and_explained(self):
		merged = {"stagesafe_allow": True}  # came from common_site_config.json
		with self.assertRaises(GuardError) as ctx:
			check_guard("stg.local", merged, own_conf={}, confirm="")
		self.assertIn("common_site_config.json", str(ctx.exception))

	def test_allow_in_the_sites_own_config_passes(self):
		self.assertIsNone(
			check_guard("stg.local", {"stagesafe_allow": True}, own_conf={"stagesafe_allow": True})
		)

	def test_common_allow_still_lets_the_operator_confirm_by_typing_the_name(self):
		merged = {"stagesafe_allow": True}
		self.assertIsNone(check_guard("stg.local", merged, own_conf={}, confirm="stg.local"))

	def test_block_in_either_config_refuses(self):
		with self.assertRaises(GuardError):
			check_guard("p.local", {"stagesafe_block": True}, own_conf={}, confirm="p.local")
		with self.assertRaises(GuardError):
			check_guard("p.local", {}, own_conf={"stagesafe_block": True}, confirm="p.local")

	def test_read_only_needs_no_confirmation_but_still_honours_block(self):
		self.assertIsNone(check_guard("stg.local", {}, read_only=True))
		with self.assertRaises(GuardError):
			check_guard("p.local", {"stagesafe_block": True}, read_only=True)


class TestLiveCheck(unittest.TestCase):
	def test_recent_session_refuses(self):
		with self.assertRaises(GuardError) as ctx:
			check_live("p.local", 3, 15)
		self.assertIn("--allow-live-looking", str(ctx.exception))
		self.assertIn("--yes-site does not override", str(ctx.exception))

	def test_old_or_missing_session_passes(self):
		self.assertIsNone(check_live("s.local", 16, 15))
		self.assertIsNone(check_live("s.local", None, 15))

	def test_exactly_on_the_window_edge_still_refuses(self):
		with self.assertRaises(GuardError):
			check_live("p.local", 15, 15)

	def test_override_flag_passes(self):
		self.assertIsNone(check_live("p.local", 3, 15, allow_live=True))

	def test_dry_run_warns_and_never_refuses(self):
		text = check_live("p.local", 3, 15, read_only=True)
		self.assertIn("looks live", text)
		self.assertIn("nothing changed", text)

	def test_zero_window_switches_the_check_off(self):
		self.assertIsNone(check_live("p.local", 0, 0))

	def test_window_default_and_validation(self):
		self.assertEqual(live_window_minutes({}), 15)
		self.assertEqual(live_window_minutes({"stagesafe_live_window_minutes": 60}), 60)
		self.assertEqual(live_window_minutes({"stagesafe_live_window_minutes": 0}), 0)
		for bad in (-1, "15", 1.5, True, None):
			with self.assertRaises(GuardError):
				live_window_minutes({"stagesafe_live_window_minutes": bad})
