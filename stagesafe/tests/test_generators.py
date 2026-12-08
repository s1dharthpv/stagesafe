import unittest

from stagesafe.core.generators import NAMES, mask_value


class TestGenerators(unittest.TestCase):
	def test_same_input_same_output_for_same_salt(self):
		for gen in NAMES:
			self.assertEqual(mask_value(gen, "Real Value 123", "s"), mask_value(gen, "Real Value 123", "s"))

	def test_different_salt_different_output(self):
		self.assertNotEqual(mask_value("email", "a@b.com", "s1"), mask_value("email", "a@b.com", "s2"))

	def test_output_never_contains_original(self):
		original = "alice@realcompany.com"
		for gen in NAMES - {"blank", "text"}:
			self.assertNotIn(original, mask_value(gen, original, "s"))

	def test_empty_stays_empty(self):
		for gen in NAMES:
			self.assertEqual(mask_value(gen, "", "s"), "")
			self.assertIsNone(mask_value(gen, None, "s"))

	def test_digits_keep_length_and_are_digits(self):
		out = mask_value("digits", "GB82WEST12345698765432", "s")
		self.assertEqual(len(out), 22)
		self.assertTrue(out.isdigit())

	def test_email_is_invalid_domain_and_distinct(self):
		a, b = mask_value("email", "a@x.com", "s"), mask_value("email", "b@x.com", "s")
		self.assertTrue(a.endswith("@example.invalid"))
		self.assertNotEqual(a, b)
