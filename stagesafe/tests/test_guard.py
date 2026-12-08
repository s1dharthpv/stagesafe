import unittest

from stagesafe.core.guard import GuardError, check_guard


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
