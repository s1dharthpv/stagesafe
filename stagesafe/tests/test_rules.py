import unittest

from stagesafe.core.rules import RulesError, load_rules, merge_app_hooks, validate_rules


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

	def test_default_covers_the_secret_fields_found_by_the_source_scan(self):
		covered = {
			(r["doctype"], f) for r in load_rules("default")["isolate"]["secrets"] for f in r["fields"]
		}
		for pair in (
			("Website Settings", "indexing_refresh_token_secret"),
			("Webhook Header", "value"),
			("SMS Settings", "sms_gateway_url"),
			("SMS Parameter", "value"),
			("Flow Provider", "api_key"),
			("Flow Model", "api_key"),
			("Flow Settings", "search_api_key"),
			("Google Calendar", "next_sync_token"),
			("Google Contacts", "next_sync_token"),
			("User", "new_password"),
		):
			self.assertIn(pair, covered)

	def test_global_isolation_steps_default_on(self):
		iso = load_rules("default")["isolate"]
		self.assertTrue(iso["wipe_all_auth"] and iso["wipe_two_factor"] and iso["mute_emails"])
		set_values = {r["doctype"]: r["values"] for r in iso["set_values"]}
		self.assertEqual(set_values["System Settings"], {"enable_two_factor_auth": 0})


class TestRulesFile(unittest.TestCase):
	"""A user's own rules file, optionally `extends: default`."""

	def _load(self, text, **kw):
		import tempfile
		from pathlib import Path

		with tempfile.TemporaryDirectory() as d:
			path = Path(d) / "mine.yaml"
			path.write_text(text)
			return load_rules(path=path, **kw)

	def test_extends_default_keeps_every_default_protection_and_adds_custom_field(self):
		default = load_rules("default")
		mine = self._load(
			"extends: default\nscrub:\n  mask:\n    - doctype: Customer\n      fields: {my_custom_pan: digits}\n"
		)
		self.assertEqual(len(mine["isolate"]["secrets"]), len(default["isolate"]["secrets"]))
		self.assertEqual(len(mine["scrub"]["mask"]), len(default["scrub"]["mask"]) + 1)
		self.assertEqual(mine["scrub"]["mask"][-1]["doctype"], "Customer")
		self.assertTrue(mine["isolate"]["wipe_all_auth"])  # not switched off by omission

	def test_extends_boolean_changes_only_when_set_explicitly(self):
		mine = self._load("extends: default\nisolate:\n  wipe_all_auth: false\n")
		self.assertFalse(mine["isolate"]["wipe_all_auth"])
		self.assertTrue(mine["isolate"]["wipe_two_factor"])
		self.assertTrue(mine["isolate"]["mute_emails"])

	def test_extends_lists_are_appended_without_duplicates(self):
		mine = self._load("extends: default\nisolate:\n  clear_rows: [Email Queue, My Log]\n")
		rows = mine["isolate"]["clear_rows"]
		self.assertEqual(rows.count("Email Queue"), 1)
		self.assertIn("My Log", rows)

	def test_standalone_file_without_extends_is_validated_on_its_own(self):
		mine = self._load(
			"scrub:\n  mask:\n    - doctype: Customer\n      fields: {mobile_no: phone}\n",
			allow_standalone=True,
		)
		self.assertEqual(len(mine["scrub"]["mask"]), 1)
		self.assertEqual(mine["isolate"]["secrets"], [])

	def test_extends_must_be_a_shipped_profile_name_not_a_path(self):
		for bad in ("../default", "/etc/passwd", "a/b", "Default", 5, ""):
			with self.assertRaises(RulesError):
				self._load(f"extends: {bad!r}\n")

	def test_unknown_profile_in_extends_fails(self):
		with self.assertRaises(RulesError):
			self._load("extends: nope\n")

	def test_typos_in_your_own_file_still_fail_loudly(self):
		with self.assertRaises(RulesError):
			self._load(
				"extends: default\nscrub:\n  mask:\n    - doctype: X\n      fields: {a: not_a_generator}\n"
			)
		with self.assertRaises(RulesError):
			self._load("extends: default\nisolat: {}\n")

	def test_shipped_profile_cannot_use_extends(self):
		import tempfile
		from pathlib import Path

		with tempfile.TemporaryDirectory() as d:
			p = Path(d) / "x.yaml"
			p.write_text("extends: default\n")
			with self.assertRaises(RulesError):
				load_rules(path=p, _allow_extends=False)

	def test_clear_sessions_defaults_on_and_extends_respects_explicit_off(self):
		self.assertTrue(load_rules("default")["scrub"]["clear_sessions"])
		import tempfile
		from pathlib import Path

		with tempfile.TemporaryDirectory() as d:
			p = Path(d) / "m.yaml"
			p.write_text("extends: default\nscrub:\n  clear_sessions: false\n")
			self.assertFalse(load_rules(path=p)["scrub"]["clear_sessions"])

	def test_default_covers_erpnext_contact_data_and_extra_history(self):
		rules = load_rules("default")
		masked = {r["doctype"] for r in rules["scrub"]["mask"]}
		for doctype in ("Lead", "Customer", "Supplier", "Opportunity", "Quotation", "Sales Order",
			"Sales Invoice", "Delivery Note", "Purchase Order", "Purchase Invoice", "Purchase Receipt",
			"User Social Login"):  # fmt: skip
			self.assertIn(doctype, masked)
		for doctype in ("Deleted Document", "Access Log", "Prepared Report", "Scheduled Job Log"):
			self.assertIn(doctype, rules["isolate"]["deep_clear_rows"])

	def test_clear_search_index_defaults_on_and_can_be_turned_off_explicitly(self):
		self.assertTrue(load_rules("default")["scrub"]["clear_search_index"])
		import tempfile
		from pathlib import Path

		with tempfile.TemporaryDirectory() as d:
			p = Path(d) / "m.yaml"
			p.write_text("extends: default\nscrub:\n  clear_search_index: false\n")
			self.assertFalse(load_rules(path=p)["scrub"]["clear_search_index"])

	def test_file_without_extends_is_refused_because_it_drops_every_protection(self):
		with self.assertRaises(RulesError) as ctx:
			self._load("scrub:\n  mask:\n    - doctype: Customer\n      fields: {mobile_no: phone}\n")
		self.assertIn("extends: default", str(ctx.exception))
		self.assertIn("--no-default-rules", str(ctx.exception))

	def test_even_an_empty_file_is_refused_without_extends(self):
		with self.assertRaises(RulesError):
			self._load("profile: mine\n")

	def test_your_rules_cannot_reenable_what_the_default_disabled(self):
		with self.assertRaises(RulesError) as ctx:
			self._load(
				"extends: default\nisolate:\n  set_values:\n    - {doctype: Email Account, values: {enable_outgoing: 1}}\n"
			)
		self.assertIn("Email Account.enable_outgoing", str(ctx.exception))

	def test_your_rules_may_repeat_the_same_value_or_add_new_targets(self):
		mine = self._load(
			"extends: default\nisolate:\n  set_values:\n"
			"    - {doctype: Email Account, values: {enable_outgoing: 0}}\n"
			"    - {doctype: My Integration, values: {enabled: 0}}\n"
		)
		self.assertTrue(any(r["doctype"] == "My Integration" for r in mine["isolate"]["set_values"]))

	def test_lead_and_customer_personal_name_fields_are_masked(self):
		"""Found by a live ERPNext run: Lead.first_name/middle_name/last_name and the Customer.first_name and
		last_name copies of the primary contact's name were left real (only lead_name was masked)."""
		masks = {r["doctype"]: r["fields"] for r in load_rules("default")["scrub"]["mask"]}
		for field in ("first_name", "middle_name", "last_name"):
			self.assertIn(field, masks["Lead"])
		for field in ("first_name", "last_name"):
			self.assertIn(field, masks["Customer"])


class TestAppHooks(unittest.TestCase):
	"""sanitize_fields hooks: apps declare fields to mask, the operator's rules always win."""

	def _base(self):
		return validate_rules(
			{"scrub": {"mask": [{"doctype": "Contact", "fields": {"first_name": "first_name"}}]}}
		)

	def test_a_new_field_is_added(self):
		base = self._base()
		rules, added, skipped = merge_app_hooks(
			base, [{"doctype": "Customer", "fields": {"mobile_no": "phone", "customer_name": "name"}}]
		)
		self.assertEqual(added, 2)
		self.assertEqual(skipped, [])
		masks = {m["doctype"]: m["fields"] for m in rules["scrub"]["mask"]}
		self.assertEqual(masks["Customer"], {"mobile_no": "phone", "customer_name": "name"})
		self.assertEqual(len(base["scrub"]["mask"]), 1)  # the input is not changed

	def test_a_field_already_in_your_rules_is_kept_as_you_set_it(self):
		rules, added, skipped = merge_app_hooks(
			self._base(), [{"doctype": "Contact", "fields": {"first_name": "blank", "phone": "phone"}}]
		)
		self.assertEqual(added, 1)
		self.assertEqual(skipped, ["Contact.first_name"])
		contact = [m for m in rules["scrub"]["mask"] if m["doctype"] == "Contact"]
		self.assertEqual(contact[0]["fields"], {"first_name": "first_name"})
		self.assertEqual(contact[1]["fields"], {"phone": "phone"})

	def test_two_apps_declaring_the_same_field_count_once(self):
		entry = {"doctype": "Customer", "fields": {"mobile_no": "phone"}}
		_, added, skipped = merge_app_hooks(self._base(), [entry, entry])
		self.assertEqual(added, 1)
		self.assertEqual(skipped, ["Customer.mobile_no"])

	def test_a_bad_entry_fails_loudly_and_names_which_one(self):
		bad_entries = [
			{"doctype": "Customer", "fields": {"mobile_no": "no_such_generator"}},
			{"doctype": "Customer", "fields": {"Bad Name": "phone"}},
			{"doctype": "Customer", "fields": {}},
			{"doctype": "", "fields": {"a": "blank"}},
			{"doctype": "Customer", "fields": {"a": "blank"}, "extra": 1},
			"not a mapping",
		]
		for bad in bad_entries:
			with self.assertRaises(RulesError) as ctx:
				merge_app_hooks(self._base(), [{"doctype": "A", "fields": {"x": "blank"}}, bad])
			self.assertIn("entry 2", str(ctx.exception))

	def test_hook_value_must_be_a_list(self):
		with self.assertRaises(RulesError):
			merge_app_hooks(self._base(), {"doctype": "Customer", "fields": {"a": "blank"}})

	def test_no_entries_changes_nothing(self):
		rules, added, skipped = merge_app_hooks(self._base(), [])
		self.assertEqual((added, skipped), (0, []))
		self.assertEqual(rules, self._base())
