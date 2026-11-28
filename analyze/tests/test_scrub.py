import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).parents[2]
SCRUB = ROOT / "scripts" / "scrub-check.sh"


class ScrubCheckTests(unittest.TestCase):
    def test_scrubber_casefolds_history_only_blob_content(self):
        historical_name = "fixture-casefold-content.bin"
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            (repo / historical_name).write_text(
                "FIXTURE-CASEFOLD-CONTENT\n", encoding="utf-8"
            )
            (repo / "keep.txt").write_text("clean\n", encoding="utf-8")
            subprocess.run(
                ["git", "add", historical_name, "keep.txt"], cwd=repo, check=True
            )
            subprocess.run(["git", "commit", "-qm", "fixture base"], cwd=repo, check=True)
            subprocess.run(["git", "rm", "-q", historical_name], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "remove fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("fixture-casefold-content\n", encoding="utf-8")

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertRegex(
                combined,
                r"history blob [0-9a-f]+:<name suppressed>:1 \(rule 1\)",
            )
            self.assertNotIn(historical_name, combined)
            self.assertNotIn("FIXTURE-CASEFOLD-CONTENT", combined)

    def test_scrubber_casefolds_history_only_tree_name_without_cut_z(self):
        historical_name = "FIXTURE-CASEFOLD-TREE-NAME.txt"
        real_cut = shutil.which("cut")
        self.assertIsNotNone(real_cut)
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            (repo / historical_name).write_text("clean content\n", encoding="utf-8")
            subprocess.run(["git", "add", historical_name], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture base"], cwd=repo, check=True)
            subprocess.run(
                ["git", "mv", historical_name, "clean-name.txt"], cwd=repo, check=True
            )
            subprocess.run(["git", "commit", "-qm", "rename fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("fixture-casefold-tree-name\n", encoding="utf-8")
            fixture_bin = repo / "bin"
            fixture_bin.mkdir()
            cut_stub = fixture_bin / "cut"
            cut_stub.write_text(
                "#!/usr/bin/env bash\n"
                "for argument in \"$@\"; do\n"
                "  [[ \"$argument\" == -z ]] && exit 2\n"
                "done\n"
                f'exec "{real_cut}" "$@"\n',
                encoding="utf-8",
            )
            cut_stub.chmod(0o755)
            env = {**os.environ, "PATH": f"{fixture_bin}:{os.environ['PATH']}"}

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertRegex(
                combined, r"history tree [0-9a-f]+:[0-9]+ \(rule 1\)"
            )
            self.assertNotIn(historical_name, combined)

    def test_scrubber_tree_scan_does_not_require_cut_z(self):
        historical_name = "fixture-portable-tree-name.txt"
        real_cut = shutil.which("cut")
        self.assertIsNotNone(real_cut)
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            (repo / historical_name).write_text("clean content\n", encoding="utf-8")
            subprocess.run(["git", "add", historical_name], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture base"], cwd=repo, check=True)
            subprocess.run(
                ["git", "mv", historical_name, "clean-name.txt"], cwd=repo, check=True
            )
            subprocess.run(["git", "commit", "-qm", "rename fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("fixture-portable-tree-name\n", encoding="utf-8")
            fixture_bin = repo / "bin"
            fixture_bin.mkdir()
            cut_stub = fixture_bin / "cut"
            cut_stub.write_text(
                "#!/usr/bin/env bash\n"
                "for argument in \"$@\"; do\n"
                "  [[ \"$argument\" == -z ]] && exit 2\n"
                "done\n"
                f'exec "{real_cut}" "$@"\n',
                encoding="utf-8",
            )
            cut_stub.chmod(0o755)
            env = {**os.environ, "PATH": f"{fixture_bin}:{os.environ['PATH']}"}

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertRegex(
                combined, r"history tree [0-9a-f]+:[0-9]+ \(rule 1\)"
            )
            self.assertNotIn(historical_name, combined)

    def test_scrubber_suppresses_matching_tracked_and_blob_file_names(self):
        matching_name = "notes-acme-holding.txt"
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            (repo / matching_name).write_text(
                "Contact ACME-Holding today\n", encoding="utf-8"
            )
            subprocess.run(["git", "add", matching_name], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("acme-holding\n", encoding="utf-8")

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertIn("tracked <name suppressed>:1 (rule 1)", combined)
            self.assertRegex(
                combined,
                r"history blob [0-9a-f]+:<name suppressed>:1 \(rule 1\)",
            )
            self.assertNotIn(matching_name, combined)

    def test_scrubber_uses_available_utf8_locale_for_non_ascii_casefold(self):
        locale_result = subprocess.run(
            ["locale", "-a"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=10, check=False,
        )
        casefold_locale = None
        for candidate in locale_result.stdout.splitlines():
            if "utf8" not in candidate.lower() and "utf-8" not in candidate.lower():
                continue
            probe_env = {**os.environ, "LC_ALL": candidate}
            probe = subprocess.run(
                ["grep", "-Eqi", "--", "müller"], input="MÜLLER\n",
                env=probe_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, timeout=10, check=False,
            )
            if probe.returncode == 0:
                casefold_locale = candidate
                break
        if casefold_locale is None:
            self.skipTest("no installed UTF-8 locale provides Unicode case folding")

        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            (repo / "letter.txt").write_text(
                "Briefkopf MÜLLER-TREUHAND AG\n", encoding="utf-8"
            )
            subprocess.run(["git", "add", "letter.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("müller-treuhand\n", encoding="utf-8")

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertIn("tracked letter.txt:1 (rule 1)", combined)
            self.assertNotIn("MÜLLER-TREUHAND", combined)

    def test_scrubber_rejects_nul_bearing_tracked_content(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            (repo / "logo.bin").write_bytes(
                b"PNGHDR\x00\x01\nContact ACME-Holding today\n"
            )
            subprocess.run(["git", "add", "logo.bin"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("acme-holding\n", encoding="utf-8")

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertIn("tracked logo.bin:2 (rule 1)", combined)
            self.assertNotIn("ACME-Holding", combined)

    def test_scrubber_rejects_nul_bearing_history_only_blob(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            (repo / "logo.bin").write_bytes(
                b"PNGHDR\x00\x01\nContact ACME-Holding today\n"
            )
            (repo / "keep.txt").write_text("clean\n", encoding="utf-8")
            subprocess.run(["git", "add", "logo.bin", "keep.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture base"], cwd=repo, check=True)
            subprocess.run(["git", "rm", "-q", "logo.bin"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "remove binary"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("acme-holding\n", encoding="utf-8")

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertRegex(
                combined,
                r"history blob [0-9a-f]+:logo\.bin:2 \(rule 1\)",
            )
            self.assertNotIn("ACME-Holding", combined)

    def test_scrubber_scans_historical_tree_entry_names_without_echoing_them(self):
        historical_name = "fixture-denied-tree-name.txt"
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            historical = repo / historical_name
            historical.write_text("clean content\n", encoding="utf-8")
            subprocess.run(["git", "add", historical_name], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture base"], cwd=repo, check=True)
            subprocess.run(
                ["git", "mv", historical_name, "clean-name.txt"], cwd=repo, check=True
            )
            subprocess.run(["git", "commit", "-qm", "rename fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("fixture-denied-tree-name\n", encoding="utf-8")

            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertRegex(
                combined, r"history tree [0-9a-f]+:[0-9]+ \(rule 1\)"
            )
            self.assertNotIn(historical_name, combined)

    def test_scrubber_uses_grep_casefold_and_word_boundaries_with_mawk(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "core.hooksPath", "/dev/null"],
                cwd=repo, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Fixture"], cwd=repo, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "fixture@example.invalid"],
                cwd=repo, check=True,
            )
            current = repo / "current.txt"
            current.write_text(
                "Contact ACME-Holding today\nthe acmeword here\n", encoding="utf-8"
            )
            subprocess.run(["git", "add", "current.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture"], cwd=repo, check=True)
            denylist = repo / "denylist"
            denylist.write_text("acme-holding\n\\bacmeword\\b\n", encoding="utf-8")

            mawk = shutil.which("mawk")
            if mawk is None:
                self.skipTest("mawk is not installed")
            fixture_bin = repo / "bin"
            fixture_bin.mkdir()
            os.symlink(mawk, fixture_bin / "awk")
            env = {**os.environ, "PATH": f"{fixture_bin}:{os.environ['PATH']}"}
            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            self.assertIn("tracked current.txt:1 (rule 1)", combined)
            self.assertIn("tracked current.txt:2 (rule 2)", combined)
            self.assertNotIn("ACME-Holding", combined)
            self.assertNotIn("acmeword", combined)

    def test_scrubber_suppresses_values_and_scans_history(self):
        historical_value = "fixture-private-marker-731"
        current_value = "fixture-current-marker-842"
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "core.hooksPath", "/dev/null"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Fixture"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "fixture@example.invalid"], cwd=repo, check=True)

            history = repo / "history.txt"
            current = repo / "current.txt"
            history.write_text(historical_value + "\n", encoding="utf-8")
            current.write_text("clean\n", encoding="utf-8")
            subprocess.run(["git", "add", "history.txt", "current.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture base"], cwd=repo, check=True)
            history.write_text("removed\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "remove historical marker"], cwd=repo, check=True)
            current.write_text(current_value + "\n", encoding="utf-8")

            denylist = repo / "denylist"
            denylist.write_text(
                "fixture-private-marker-[0-9]+\nfixture-current-marker-[0-9]+\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                ["bash", str(SCRUB), str(denylist)], cwd=repo,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=30, check=False,
            )
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1)
            if historical_value in combined or current_value in combined:
                self.fail("scrubber exposed a matched fixture value")
            self.assertRegex(
                combined,
                r"history blob [0-9a-f]+:history\.txt:1 \(rule 1\)",
            )
            self.assertIn("tracked current.txt:1 (rule 2)", combined)
            self.assertIn("matched values suppressed", combined)


if __name__ == "__main__":
    unittest.main()
