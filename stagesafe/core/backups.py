"""Backup files left behind in the site's private/backups folder.

A restored site keeps the backup it was restored from, and that file holds the real data. This module
only lists and (on request) deletes regular files directly inside private/backups. It never follows
a symlink, never recurses and never touches private/files.
"""

import os


def backup_files(site_path):
	"""Regular files directly inside <site>/private/backups, sorted. Missing folder gives []."""
	folder = os.path.join(site_path, "private", "backups")
	if not os.path.isdir(folder):
		return []
	paths = [os.path.join(folder, name) for name in os.listdir(folder)]
	return sorted(p for p in paths if os.path.isfile(p) and not os.path.islink(p))


def delete_backup_files(site_path):
	"""Delete what backup_files lists. Returns (deleted, failed) where failed is [(path, error)]."""
	deleted, failed = [], []
	for path in backup_files(site_path):
		try:
			os.remove(path)
			deleted.append(path)
		except OSError as e:
			failed.append((path, str(e)))
	return deleted, failed
