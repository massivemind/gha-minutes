import os
import pathlib
import subprocess
import tempfile
import textwrap
import unittest


ROOT = pathlib.Path(__file__).parents[2]
SNIPPET = ROOT / "snippets" / "path-scoped-required-job.yml"
DEPENDABOT_SNIPPET = ROOT / "snippets" / "dependabot-marker.yml"
CANCELLATION_SNIPPET = ROOT / "snippets" / "cancel-on-failure.yml"


def extract_run_block(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    marker = next(index for index, line in enumerate(lines) if line.strip() == "run: |")
    indent = len(lines[marker]) - len(lines[marker].lstrip()) + 2
    block = []
    for line in lines[marker + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        block.append(line[indent:] if line.strip() else "")
    return textwrap.dedent("\n".join(block)) + "\n"


class PathScopedSnippetTests(unittest.TestCase):
    def _classify_rename(self, old_path, new_path):
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "core.hooksPath", "/dev/null"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Fixture"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "fixture@example.invalid"], cwd=repo, check=True)
            source = repo / old_path
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text("content\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
            base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
            target = repo / new_path
            target.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "mv", old_path, new_path], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qam", "rename"], cwd=repo, check=True)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
            output = repo / "github-output"
            env = {
                **os.environ, "EVENT_NAME": "push", "BEFORE": base, "HEAD_SHA": head,
                "PR_BASE": "", "GITHUB_OUTPUT": str(output),
            }
            subprocess.run(["bash", "-euo", "pipefail", "-c", extract_run_block(SNIPPET)],
                           cwd=repo, env=env, check=True)
            return output.read_text(encoding="utf-8").strip()

    def test_renames_out_of_and_into_expensive_paths_stay_expensive(self):
        self.assertEqual(self._classify_rename("docs/core.md", "src/core.py"), "expensive=true")
        self.assertEqual(self._classify_rename("src/core.py", "docs/core.md"), "expensive=true")


class DependabotSnippetTests(unittest.TestCase):
    def test_dependabot_snippet_never_skips_required_check(self):
        text = DEPENDABOT_SNIPPET.read_text(encoding="utf-8")
        required = text.split("  required-tests:\n", 1)[1].split(
            "\n  dependabot-marker:\n", 1
        )[0]
        self.assertNotIn("    if:", required)
        self.assertIn("Required tests always run", text)
        self.assertIn("additional NON-REQUIRED work", text)
        self.assertIn("Required tests ran", text)
        marker = text.split("  dependabot-marker:\n", 1)[1]
        self.assertIn("    needs: required-tests", marker)
        self.assertIn("needs.required-tests.result == 'success'", marker)


class CancellationSnippetTests(unittest.TestCase):
    def test_cancellation_snippet_declares_whole_run_scope(self):
        text = CANCELLATION_SNIPPET.read_text(encoding="utf-8")
        self.assertIn("CANCELS THE ENTIRE WORKFLOW RUN", text)
        self.assertIn("unrelated required checks in a separate workflow", text)
        self.assertIn("every unfinished job", text)
        self.assertIn("Cancel the entire workflow run", text)


if __name__ == "__main__":
    unittest.main()
