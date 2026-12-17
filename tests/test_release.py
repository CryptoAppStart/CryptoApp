"""Offline Lightsail layout exercise. Only temporary Sonu repositories and stub services."""
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy import release

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.source, self.live = self.home / "Sonu", self.home / "cryptoapp"
        self.source.mkdir()
        self.git = release.git
        self.git(self.source, "init", "-q", "-b", "Sonu")
        self.git(self.source, "config", "user.name", "Offline fixture")
        self.git(self.source, "config", "user.email", "test@example.invalid")
        for name in ("web/index.html", "web/app.js", "deploy/cryptoapp-chart.service"):
            self.copy(name)
        (self.source / "web/index.html").write_text("old")
        self.old = self.commit("baseline")
        self.git(self.home, "clone", "-q", str(self.source), str(self.live))
        (self.live / "DEPLOYED").write_text(self.old[:7] + " legacy marker\n")
        self.files = (ROOT / release.MANIFEST).read_text().splitlines()
        for name in self.files + ["web/long-only/index.html", "long_only/server.py"]:
            self.copy(name)
        self.new = self.commit("candidate")
        self.restarts = []
        # No SSH, public network, privileged commands, real main branch or real server.
        def local_git(path, *args):
            if args[0] == "branch":
                self.assertEqual(self.git(path, *args).strip(), b"Sonu")
                return b"main\n"
            if args[0] == "clone":
                args = tuple("Sonu" if arg == "main" else arg for arg in args)
            if args[0] == "ls-remote":
                return (self.new + "\trefs/heads/main\n").encode()
            return self.git(path, *args)

        for name, value in {
            "REPO": self.source.as_uri(), "UNIT": ROOT / "deploy/cryptoapp-chart.service",
            "git": local_git, "verify_http": lambda path: None,
            "restart": lambda path: self.restarts.append(release.revision(path)),
            "check_restart_permission": lambda: None,
        }.items():
            guard = patch.object(release, name, value)
            guard.start()
            self.addCleanup(guard.stop)

    def copy(self, name):
        to = self.source / name
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, to)

    def commit(self, msg):
        self.git(self.source, "add", ".")
        self.git(self.source, "-c", "commit.gpgSign=false", "commit", "-qm", msg)
        return release.revision(self.source)

    def test_exact_artifact_and_no_portfolio(self):
        archive = self.home / "release.tar"
        release.package(self.source, self.new, archive)
        with tarfile.open(archive) as tar:
            self.assertEqual(tar.getnames(), self.files)
            self.assertEqual(tar.pax_headers["comment"], self.new)
            for name in tar.getnames():
                self.assertNotRegex(name, r"long[-_]only|^tests/")
                self.assertEqual(tar.extractfile(name).read(), (ROOT / name).read_bytes())

    def test_idempotent_swap_rollback_and_repeat(self):
        release.release(self.home, self.old, self.new)
        release.release(self.home, self.old, self.new)
        self.assertFalse((self.live / "web/long-only").exists())
        self.assertFalse((self.live / "long_only").exists())
        self.assertTrue((self.live / "market_data/collector.py").exists())
        self.assertEqual(self.restarts, [self.new])
        release.release(self.home, self.new, self.old, rollback=True)
        self.assertEqual((self.live / "web/index.html").read_text(), "old")
        release.release(self.home, self.old, self.new)
        self.assertEqual(self.restarts, [self.new, self.old, self.new])

    def test_wrong_main_or_live_or_dirty_tree_refused(self):
        for source, target in [(self.old, "1" * 40), ("2" * 40, self.new), (self.old, self.new[:7])]:
            with self.assertRaises(RuntimeError):
                release.release(self.home, source, target)
        (self.live / "web/hidden").write_text("unreviewed file")
        with self.assertRaisesRegex(RuntimeError, "untracked"):
            release.release(self.home, self.old, self.new)
        self.assertEqual(release.revision(self.live), self.old)
        self.assertFalse(self.restarts)

    def test_changed_main_after_activation_restores_previous(self):
        with patch.object(release, "verify_main", side_effect=[None, None, RuntimeError("moved")]):
            with self.assertRaisesRegex(RuntimeError, "moved"):
                release.release(self.home, self.old, self.new)
        self.assertEqual(release.revision(self.live), self.old)
        self.assertEqual(self.restarts, [self.new, self.old])

    def test_failed_chart_readiness_restores_previous(self):
        with patch.object(release, "restart", side_effect=[OSError("failed"), None]) as restart:
            with self.assertRaises(OSError):
                release.release(self.home, self.old, self.new)
        self.assertEqual(restart.call_count, 2)
        self.assertEqual(release.revision(self.live), self.old)

    def test_reject_mixed_or_linked_files(self):
        manifest = self.source / release.MANIFEST
        manifest.write_text("\n".join(sorted(self.files + ["web/long-only/index.html"])) + "\n")
        with self.assertRaisesRegex(RuntimeError, "unsafe"):
            release.payload(self.source, self.commit("bad manifest"))
        self.copy(release.MANIFEST)
        target = self.source / "web/app.js"
        target.unlink()
        target.symlink_to("index.html")
        with self.assertRaisesRegex(RuntimeError, "unsafe"):
            release.payload(self.source, self.commit("unsafe link"))
