import unittest

from stagesafe.core.rules import RulesError, load_rules, validate_rules


class TestRules(unittest.TestCase):
	def test_default_profile_loads(self):
		rules = load_rules("default")
		self.assertTrue(rules["isolate"]["secrets"])
		self.assertTrue(rules["isolate"]["pause_scheduler"])

	def test_unknown_top_level_key_fails(self):
		with self.assertRaises(RulesError):
			validate_rules({"isolat": {}})

	def test_unknown_isolate_key_fails(self):
		with self.assertRaises(RulesError):
			validate_rules({"isolate": {"clear_row": ["Email Queue"]}})

	def test_profile_name_cannot_traverse(self):
		for bad in ("../default", "a/b", "", "Default", "x.yaml"):
			with self.assertRaises(RulesError):
				load_rules(bad)

	def test_missing_profile_fails(self):
		with self.assertRaises(RulesError):
			load_rules("does_not_exist")

	def test_bad_fieldname_fails(self):
		bad = {"isolate": {"secrets": [{"doctype": "X", "fields": ["pass word; drop"]}]}}
		with self.assertRaises(RulesError):
			validate_rules(bad)

	def test_empty_values_fails(self):
		with self.assertRaises(RulesError):
			validate_rules({"isolate": {"set_values": [{"doctype": "X", "values": {}}]}})

	def test_bool_value_rejected_use_int(self):
		with self.assertRaises(RulesError):
			validate_rules({"isolate": {"set_values": [{"doctype": "X", "values": {"enabled": False}}]}})

	def test_non_mapping_fails(self):
		with self.assertRaises(RulesError):
			validate_rules(["a"])

	def test_unknown_generator_fails(self):
		bad = {"scrub": {"mask": [{"doctype": "X", "fields": {"a": "no_such_generator"}}]}}
		with self.assertRaises(RulesError):
			validate_rules(bad)

	def test_unknown_scrub_key_fails(self):
		with self.assertRaises(RulesError):
			validate_rules({"scrub": {"mask_": []}})

	def test_default_scrub_resets_passwords(self):
		self.assertTrue(load_rules("default")["scrub"]["reset_passwords"])

	def test_deep_clear_rows_default_and_merge(self):
		from stagesafe.core.rules import apply_deep

		rules = load_rules("default")
		self.assertIn("Communication", rules["isolate"]["deep_clear_rows"])
		self.assertNotIn("Communication", rules["isolate"]["clear_rows"])  # not cleared without --deep
		deep = apply_deep(rules)
		self.assertIn("Communication", deep["isolate"]["clear_rows"])
		self.assertIn("Email Queue", deep["isolate"]["clear_rows"])
		self.assertEqual(len(deep["isolate"]["clear_rows"]), len(set(deep["isolate"]["clear_rows"])))
		self.assertNotIn("Communication", rules["isolate"]["clear_rows"])  # original not mutated

	def test_google_client_id_is_wiped_by_default(self):
		secrets = {s["doctype"]: s["fields"] for s in load_rules("default")["isolate"]["secrets"]}
		self.assertIn("client_id", secrets["Google Settings"])
