"""setup-gitleaks: the pinned gitleaks lands in the state folder only when its archive's SHA-256 matches. No network: the
download is replaced by an archive built here."""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import tarfile
import unittest
import zipfile
from unittest import mock

from factory.errors import Die, Usage
from factorytest import TempRepo
from line import gitleaks


def archive(name: str, member: str, body: bytes) -> bytes:
	buf = io.BytesIO()
	if name.endswith(".zip"):
		with zipfile.ZipFile(buf, "w") as z:
			z.writestr("README.md", "readme")
			z.writestr(member, body)
	else:
		with tarfile.open(fileobj=buf, mode="w:gz") as t:
			for n, data in (("README.md", b"readme"), (member, body)):
				info = tarfile.TarInfo(n)
				info.size = len(data)
				t.addfile(info, io.BytesIO(data))
	return buf.getvalue()


class SetupGitleaks(unittest.TestCase):
	def setUp(self):
		self.repo = TempRepo()
		self.addCleanup(self.repo._tmp.cleanup)
		self.ctx = self.repo.ctx()
		self.urls = []

	def install(self, name: str, data: bytes, pinned: str | None = None):
		"""Run the command with `data` as the downloaded `name` asset; `pinned` is the hash it must have (default: its own)."""
		pin = {name: pinned or hashlib.sha256(data).hexdigest()}
		out = io.StringIO()
		with mock.patch.object(gitleaks, "asset", return_value=name), mock.patch.dict(gitleaks.SHA256, pin), \
				mock.patch.object(gitleaks, "_download", side_effect=lambda url: (self.urls.append(url), data)[1]), contextlib.redirect_stdout(out):
			rc = gitleaks.run(self.ctx, [])
		return rc, out.getvalue()

	def test_each_archive_kind_installs_only_the_binary(self):
		for name in ("windows_x64.zip", "linux_x64.tar.gz"):
			with self.subTest(name=name):
				gitleaks.path(self.ctx).unlink(missing_ok=True)
				rc, out = self.install(name, archive(name, gitleaks.EXE, b"the binary"))
				self.assertEqual(0, rc)
				target = gitleaks.path(self.ctx)
				self.assertEqual(f"GITLEAKS={target.as_posix()}\n", out)
				self.assertEqual(str(target), gitleaks.find(self.ctx))
				self.assertEqual(b"the binary", target.read_bytes())
				self.assertEqual([gitleaks.EXE], [p.name for p in target.parent.iterdir()])
				self.assertEqual(f"https://github.com/gitleaks/gitleaks/releases/download/v{gitleaks.VERSION}/gitleaks_{gitleaks.VERSION}_{name}", self.urls[-1])

	def test_the_path_names_the_version_so_a_bump_needs_setup_again(self):
		self.assertIn(f"gitleaks-{gitleaks.VERSION}", gitleaks.path(self.ctx).as_posix())
		self.assertIsNone(gitleaks.find(self.ctx))

	def test_an_installed_gitleaks_is_not_downloaded_again(self):
		name = "linux_x64.tar.gz"
		self.install(name, archive(name, gitleaks.EXE, b"first"))
		rc, _ = self.install(name, archive(name, gitleaks.EXE, b"second"))
		self.assertEqual((0, 1), (rc, len(self.urls)))
		self.assertEqual(b"first", gitleaks.path(self.ctx).read_bytes())

	def test_a_wrong_checksum_installs_nothing(self):
		name = "linux_x64.tar.gz"
		with self.assertRaises(Die) as e:
			self.install(name, archive(name, gitleaks.EXE, b"tampered"), pinned="0" * 64)
		self.assertIn("SHA-256 does not match", str(e.exception))
		self.assertIsNone(gitleaks.find(self.ctx))
		self.assertFalse(gitleaks.path(self.ctx).parent.exists())

	def test_an_archive_without_the_binary_installs_nothing(self):
		name = "windows_x64.zip"
		with self.assertRaises(Die) as e:
			self.install(name, archive(name, "other.exe", b"x"))
		self.assertIn("not found in the archive", str(e.exception))
		self.assertIsNone(gitleaks.find(self.ctx))

	def test_a_download_cut_short_stops_with_a_message(self):
		with mock.patch.object(gitleaks, "_download", side_effect=http.client.IncompleteRead(b"half")), self.assertRaises(Die) as e:
			gitleaks.install(self.ctx)
		self.assertIn("could not download", str(e.exception))

	def test_a_refused_replace_stops_with_a_message_and_leaves_nothing(self):
		"""Windows refuses it when a setup running at the same time holds the binary."""
		name = "windows_x64.zip"
		with mock.patch.object(gitleaks.os, "replace", side_effect=PermissionError("in use")), self.assertRaises(Die) as e:
			self.install(name, archive(name, gitleaks.EXE, b"x"))
		self.assertIn("could not install", str(e.exception))
		self.assertEqual([], list(gitleaks.path(self.ctx).parent.iterdir()))

	def test_a_refused_replace_is_a_success_when_another_setup_has_installed_it(self):
		name = "windows_x64.zip"
		target = gitleaks.path(self.ctx)

		def other_setup_wins(part, to):
			target.write_bytes(b"the binary")
			raise PermissionError("in use")

		with mock.patch.object(gitleaks.os, "replace", side_effect=other_setup_wins):
			rc, out = self.install(name, archive(name, gitleaks.EXE, b"the binary"))
		self.assertEqual((0, f"GITLEAKS={target.as_posix()}\n"), (rc, out))
		self.assertEqual([target], list(target.parent.iterdir()))

	def test_it_takes_no_arguments(self):
		with self.assertRaises(Usage):
			gitleaks.run(self.ctx, ["x"])


if __name__ == "__main__":
	unittest.main()
