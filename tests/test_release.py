"""Offline Lightsail layout exercise. Only temporary Sonu repositories and stub services."""
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import closing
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
        self.git(self.source, "config", "uploadpack.allowFilter", "true")
        self.git(self.source, "config", "user.name", "Offline fixture")
        self.git(self.source, "config", "user.email", "test@example.invalid")
        for name in ("web/index.html", "web/app.js", "deploy/cryptoapp-chart.service"):
            self.copy(name)
        (self.source / "web/index.html").write_text("old")
        self.old = self.commit("baseline")
        self.git(self.home, "clone", "-q", str(self.source), str(self.live))
        (self.live / "DEPLOYED").write_text(self.old[:7] + " legacy marker\n")
        self.files = (ROOT / release.MANIFEST).read_text().splitlines()
        for name in self.files:
            self.copy(name)
        # Inert markers exercise exclusion without copying optional application code.
        for name in ("web/long-only/index.html", "long_only/server.py", "web/long-only.js"):
            marker = self.source / name
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("# excluded fixture\n")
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
        self.assertEqual(self.git(self.live, "rev-parse", "--is-shallow-repository").strip(), b"true")
        self.assertEqual(self.git(self.live, "config", "remote.origin.partialclonefilter").strip(),
                         b"blob:none")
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
        for extra in ("web/long-only/index.html", "long_only/server.py", "web/long-only.js"):
            with self.subTest(extra=extra):
                manifest.write_text("\n".join(sorted(self.files + [extra])) + "\n")
                with self.assertRaisesRegex(RuntimeError, "unsafe"):
                    release.payload(self.source, self.commit("bad manifest"))
        self.copy(release.MANIFEST)
        target = self.source / "web/app.js"
        target.unlink()
        target.symlink_to("index.html")
        with self.assertRaisesRegex(RuntimeError, "unsafe"):
            release.payload(self.source, self.commit("unsafe link"))


class StandaloneTests(unittest.TestCase):
    """Check the actual source selection independently of the simulated updater."""

    def test_manifest_matches_standalone_runtime(self):
        files = (ROOT / release.MANIFEST).read_text().splitlines()
        self.assertEqual(files, sorted(set(files)))
        self.assertEqual(len(files), 29)
        for folder, count in (("web", 9), ("market_data", 9), ("deploy", 11)):
            selected = [name for name in files if name.startswith(folder + "/")]
            self.assertEqual(len(selected), count)
            for name in selected:
                self.assertEqual(Path(name).parent, Path(folder))
                self.assertTrue((ROOT / name).is_file())
                self.assertFalse((ROOT / name).is_symlink())
                self.assertNotRegex(name, r"long[-_]only|\.env|\.sqlite|strategy|portfolio")
        self.assertFalse((ROOT / "long_only").exists())
        self.assertFalse((ROOT / "web/long-only").exists())

    def test_engine_imports_from_its_package_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = Path(folder) / "market_data"
            engine.mkdir()
            for name in (ROOT / release.MANIFEST).read_text().splitlines():
                if name.startswith("market_data/"):
                    shutil.copyfile(ROOT / name, Path(folder) / name)
            code = """
import sys, pathlib, importlib
root = pathlib.Path.cwd()
sys.path.insert(0, str(root))
def guard(event, args):
    if event == 'socket.connect' or event == 'sqlite3.connect':
        raise RuntimeError('unexpected I/O during import')
    if event == 'import' and args[0].split('.')[0] in {'long_only', 'strategy', 'portfolio'}:
        raise RuntimeError('unexpected trading dependency')
sys.addaudithook(guard)
for file in sorted((root / 'market_data').glob('*.py')):
    name = 'market_data' if file.stem == '__init__' else 'market_data.' + file.stem
    module = importlib.import_module(name)
    assert pathlib.Path(module.__file__).resolve() == file
"""
            subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=folder,
                           check=True, timeout=15)

    def test_invalid_approvals_fail_before_storage_or_network(self):
        from market_data import __main__ as engine

        with tempfile.TemporaryDirectory() as state:
            for value in ("", "true", "1", "YES", "yes "):
                settings = {"DELTA_COLLECTION_AND_RETENTION_APPROVED": value}
                args = ["market_data", "collect", "--state", state]
                with (
                    patch.dict(os.environ, settings, clear=True),
                    patch.object(sys, "argv", args),
                    patch("sys.stderr"),
                    patch.object(engine, "Store") as store,
                    patch.object(engine, "Collector") as worker,
                    self.assertRaises(SystemExit) as error,
                ):
                    engine.main()
                self.assertEqual(error.exception.code, 2, value)
                store.assert_not_called()
                worker.assert_not_called()
                self.assertEqual(list(Path(state).iterdir()), [])

    def test_foreign_schema_rejected_without_writing(self):
        from market_data.store import Store

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "foreign.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("PRAGMA user_version=1; CREATE TABLE candles(ts, value);"
                                 "INSERT INTO candles VALUES(60, 42);")
            before = path.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "incompatible candle database"):
                Store(path)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(path.parent.iterdir()), [path])
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_chart_and_collector_have_independent_startup(self):
        deploy = ROOT / "deploy"
        chart = (deploy / "cryptoapp-chart.service").read_text()
        collector = (deploy / "cryptoapp-market-data.service").read_text()
        self.assertIn("-m http.server 8050 --bind 127.0.0.1 --directory web", chart)
        self.assertNotRegex(chart, r"market[-_]data|long[-_]only")
        self.assertNotIn("/long-only/", (ROOT / "web/index.html").read_text())
        self.assertNotRegex(collector, r"cryptoapp-chart|long[-_]only|DELTA_COLLECTION")
        for directive in ("User=cryptoapp-market-data", "Group=cryptoapp-market-data",
                          "StateDirectory=cryptoapp-market-data", "StateDirectoryMode=0700",
                          "ConditionPathExists=/etc/cryptoapp-market-data.env",
                          "EnvironmentFile=/etc/cryptoapp-market-data.env"):
            self.assertIn(directive, collector.splitlines())
        self.assertIn(" -m market_data collect", collector)
        for name in ("dispatch.sh", "server-update.sh", "release.py", "deploy.ps1"):
            self.assertNotRegex((deploy / name).read_text(),
                                r"install-market-data|prepare-market-data|cryptoapp-market-data|"
                                r"DELTA_COLLECTION|market_data collect")
        self.assertNotIn("systemctl", (deploy / "prepare-market-data.sh").read_text())
        self.assertNotRegex((deploy / "install-market-data.sh").read_text(),
                            r"systemctl\s+(start|enable|restart)|DELTA_COLLECTION")
