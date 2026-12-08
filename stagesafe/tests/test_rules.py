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
