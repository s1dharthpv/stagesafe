import os
import tempfile
import unittest

from stagesafe.core.backups import backup_files, delete_backup_files


class TestBackupFiles(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.TemporaryDirectory()
		self.site = self.tmp.name
		self.folder = os.path.join(self.site, "private", "backups")
		os.makedirs(self.folder)

	def tearDown(self):
		self.tmp.cleanup()

	def _make(self, *names):
		for n in names:
			open(os.path.join(self.folder, n), "w").close()

	def test_lists_regular_files_sorted(self):
		self._make("b.sql.gz", "a.json")
		self.assertEqual(
			[os.path.basename(p) for p in backup_files(self.site)],
			["a.json", "b.sql.gz"],
		)

	def test_missing_folder_is_empty_not_an_error(self):
		self.assertEqual(backup_files(os.path.join(self.site, "nope")), [])

	def test_delete_removes_only_the_listed_files(self):
		self._make("a.sql.gz", "b.json")
		files_dir = os.path.join(self.site, "private", "files")
		os.makedirs(files_dir)
		keep = os.path.join(files_dir, "important.pdf")
		open(keep, "w").close()
		deleted, failed = delete_backup_files(self.site)
		self.assertEqual(len(deleted), 2)
		self.assertEqual(failed, [])
		self.assertEqual(os.listdir(self.folder), [])
		self.assertTrue(os.path.exists(keep))  # private/files is never touched

	def test_symlinks_and_subfolders_are_left_alone(self):
		outside = os.path.join(self.site, "outside.txt")
		open(outside, "w").close()
		os.symlink(outside, os.path.join(self.folder, "link"))
		os.makedirs(os.path.join(self.folder, "sub"))
		open(os.path.join(self.folder, "sub", "inner.txt"), "w").close()
		self.assertEqual(backup_files(self.site), [])
		deleted, _ = delete_backup_files(self.site)
		self.assertEqual(deleted, [])
		self.assertTrue(os.path.exists(outside))
		self.assertTrue(os.path.exists(os.path.join(self.folder, "sub", "inner.txt")))

	def test_a_file_that_cannot_be_removed_is_reported_and_the_rest_still_go(self):
		from unittest import mock

		self._make("a.sql.gz", "b.sql.gz")
		real_remove = os.remove

		def flaky(path):
			if path.endswith("a.sql.gz"):
				raise PermissionError("denied")
			real_remove(path)

		with mock.patch("stagesafe.core.backups.os.remove", side_effect=flaky):
			deleted, failed = delete_backup_files(self.site)
		self.assertEqual([os.path.basename(p) for p in deleted], ["b.sql.gz"])
		self.assertEqual(len(failed), 1)
		self.assertIn("denied", failed[0][1])
