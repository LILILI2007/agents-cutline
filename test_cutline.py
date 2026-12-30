import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import cutline as c


class Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.child = self.root / "child"
        self.child.mkdir()
        self.top = self.root / "AGENTS.md"
        self.leaf = self.child / "AGENTS.md"
        self.override = self.root / "AGENTS.override.md"
        self.top.write_bytes(b"ROOT")
        self.mark = b"<!-- cutline:ship -->"
        self.leaf.write_bytes(b"LEAF\r\n" + self.mark + b"\nTAIL")

    def scan(self, budget=32768):
        return c.audit(self.root, "child", budget, ["ship"])

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", c.__file__, *args],
                              cwd=self.root, capture_output=True)

    def test_local_parent_only(self):
        self.top.write_bytes(self.mark)
        self.leaf.unlink()
        result = self.cli(".", "child", "--require-local", "ship", "--require", "ship", "--json")
        self.assertEqual(result.returncode, 1)
        root, child = json.loads(result.stdout)
        self.assertEqual(root["local_checks"]["ship"]["state"], "visible")
        self.assertEqual(child["local_checks"]["ship"]["state"], "absent")
        self.assertEqual(child["checks"]["ship"]["state"], "visible")

    def test_local_shared_name(self):
        self.top.write_bytes(self.mark)
        result = self.cli("child", "--require-local", "ship", "--json")
        self.assertEqual(result.returncode, 0)
        row, = json.loads(result.stdout)
        self.assertEqual(row["local_checks"]["ship"]["path"], "child/AGENTS.md")
        self.assertEqual(row["checks"], {})
        self.assertEqual(self.cli("child", "--require", "ship").returncode, 1)

    def test_local_budget(self):
        end = 4 + len(b"LEAF\r\n") + len(self.mark)
        for budget, status in [(end - 1, 1), (end, 0)]:
            result = self.cli("child", "--require-local", "ship", "--budget", str(budget),
                              "--only-required")
            self.assertEqual(result.returncode, status)
            self.assertIn(f"needs {end}".encode(), result.stdout)

    def test_local_fallback_shadowed(self):
        self.leaf.rename(self.child / "RULES.md")
        args = ("child", "--require-local", "ship", "--fallback", "RULES.md")
        self.assertEqual(self.cli(*args).returncode, 0)
        self.leaf.touch()
        self.assertEqual(self.cli(*args).returncode, 1)

    def test_local_duplicate(self):
        self.leaf.write_bytes(self.mark + b"\n" + self.mark)
        result = self.cli("child", "--require-local", "ship")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"ambiguous", result.stdout)

    def test_local_invalid(self):
        self.assertEqual(self.cli("--require-local", "bad name").returncode, 2)

    def message(self, body, role="user"):
        text = f"# AGENTS.md instructions for {self.child}\n\n<INSTRUCTIONS>\n{body}\n</INSTRUCTIONS>"
        return dict(type="message", role=role, content=[dict(type="input_text", text=text)])

    def prompt(self, messages, *args):
        path = self.root / "prompt.json"
        path.write_bytes(json.dumps(messages).encode("utf-8-sig"))
        return self.cli("child", "--prompt-input", path, *args)

    def test_global_and_project(self):
        body = "private\n\n--- project-doc ---\n\nROOT\n\n" + self.leaf.read_bytes().decode()
        result = self.prompt([self.message(body)], "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)[0]["prompt"], {"state": "match"})
        self.assertNotIn(b"private", result.stdout)

    def test_global_copy(self):
        self.top.write_bytes(b"  private\r\n")
        body = "private" + c.PROJECT_SEPARATOR + "  private\r\n\n\n" + self.leaf.read_bytes().decode()
        messages = [self.message(body)]
        self.assertEqual(self.prompt(messages).returncode, 0)
        result = self.prompt(messages, "--reject-global-copy", "--json",
                             "--require", "ship", "--only-required")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)[0]["prompt"],
                         dict(state="match", global_copies=["AGENTS.md"]))
        self.assertNotIn(b"private", result.stdout)

    def test_global_copy_skips_blank(self):
        self.top.write_bytes(b" ")
        self.leaf.write_bytes(b"private")
        body = "private" + c.PROJECT_SEPARATOR + "private"
        result = self.prompt([self.message(body)], "--reject-global-copy")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"child/AGENTS.md", result.stdout)
        self.assertNotIn(b"private", result.stdout)

    def test_global_copy_requires_full_match(self):
        self.top.write_bytes(b"ROOT more")
        body = "ROOT" + c.PROJECT_SEPARATOR + "ROOT"
        result = self.prompt([self.message(body)], "--reject-global-copy", "--budget", "4", "--json")
        self.assertEqual(json.loads(result.stdout)[0]["prompt"]["global_copies"], [])
        mismatch = self.prompt([self.message(body)], "--reject-global-copy", "--json")
        self.assertNotIn("global_copies", json.loads(mismatch.stdout)[0]["prompt"])

    def test_no_global_block(self):
        self.leaf.unlink()
        result = self.prompt([self.message("ROOT")], "--reject-global-copy", "--json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)[0]["prompt"]["global_copies"], [])
        self.assertEqual(self.cli("--reject-global-copy").returncode, 2)

    def test_middle_edit_with_visible_marker(self):
        body = "ROOT\n\nprivate\r\n" + self.mark.decode() + "\nTAIL"
        result = self.prompt([self.message(body)], "--json", "--only-required", "--require", "ship")
        self.assertEqual(result.returncode, 1)
        row, = json.loads(result.stdout)
        self.assertEqual(row["prompt"], dict(state="different", first_line=3))
        self.assertEqual(row["checks"]["ship"]["state"], "visible")
        self.assertNotIn(b"private", result.stdout + result.stderr)

    def test_missing_user_instructions(self):
        result = self.prompt([self.message("ROOT", "developer")])
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"prompt absent", result.stdout)

    def test_prompt_ambiguity(self):
        msg = self.message("private")
        for data in ([msg, msg], {}, [], [None], [dict(type="message", role="user")]):
            result = self.prompt(data)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)
            self.assertNotIn(b"private", result.stderr)
        self.assertEqual(self.prompt([msg], ".").returncode, 2)
        self.assertEqual(self.prompt([msg], "--budget", "0").returncode, 2)
        self.assertEqual(self.cli("--prompt-input", "prompt.json").returncode, 2)

    def test_prompt_truncation(self):
        result = self.prompt([self.message("ROOT")], "--budget", "4")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"prompt match", result.stdout)

    def test_prompt_invalid_json(self):
        for raw in (b"private", b'[{"type":"private","type":"message"}]', b"\xff"):
            (self.root / "prompt.json").write_bytes(raw)
            result = self.cli("--prompt-input", "prompt.json")
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"private", result.stdout + result.stderr)

    def test_submodule_boundary(self):
        (self.root / ".gitmodules").touch()
        (self.child / ".git").write_bytes(b"gitdir: ../private")
        self.top.write_bytes(b"<!-- cutline:outer -->")
        args = ("child", "--json", "--require", "outer", "--root-marker", ".gitmodules")
        outer = self.cli(*args)
        self.assertEqual(outer.returncode, 0)
        self.assertEqual(json.loads(outer.stdout)[0]["effective_root"], ".")
        inner = self.cli(*args, "--root-marker", ".git")
        self.assertEqual(inner.returncode, 1)
        row, = json.loads(inner.stdout)
        self.assertEqual((row["effective_root"], row["root_marker"]), ("child", ".git"))
        self.assertEqual(row["checks"]["outer"]["state"], "absent")
        self.assertEqual(row["full_bytes"], len(self.leaf.read_bytes()))

    def test_no_marker_uses_target(self):
        row = c.audit(self.root, "child", 100, [], markers=[".missing"])
        self.assertIsNone(row["root_marker"])
        self.assertEqual(row["effective_root"], "child")
        self.assertEqual(row["documents"][0]["path"], "child/AGENTS.md")

    def test_directory_marker_and_targets(self):
        (self.root / ".git").mkdir()
        (self.child / "local").mkdir()
        proc = self.cli(".", "child", "--root-marker", ".git", "--root-marker", "local", "--json")
        self.assertEqual([r["effective_root"] for r in json.loads(proc.stdout)], [".", "child"])

    def test_outside_boundary_not_read(self):
        self.top.write_bytes(b"\xff")
        (self.child / ".git").mkdir()
        self.assertEqual(self.cli("child", "--root-marker", ".git").returncode, 0)

    def test_invalid_root_marker(self):
        for marker in ("../bad", "a/b", "NUL", "."):
            self.assertEqual(self.cli("--root-marker", marker).returncode, 2)

    def test_exact(self):
        needed = 10 + len(self.mark)
        row = self.scan(needed)
        self.assertEqual(row["checks"]["ship"],
                         dict(path="child/AGENTS.md", line=2, needed=needed, state="visible"))
        self.assertTrue(c.failed(row, False))
        self.assertFalse(c.failed(row, True))
        self.assertEqual(self.scan(needed-1)["checks"]["ship"]["state"], "cut")

    def test_split(self):
        self.leaf.write_bytes("龙".encode())
        for budget in (5, 6):
            self.assertTrue(self.scan(budget)["documents"][1]["split_utf8"])
        self.assertFalse(self.scan(4)["documents"][1]["split_utf8"])
        self.assertFalse(self.scan(7)["documents"][1]["truncated"])

    def test_empty_override(self):
        for raw in (b"", b" \t\n"):
            self.override.write_bytes(raw)
            row = self.scan()
            self.assertEqual(row["documents"][0]["path"], self.override.name)
            self.assertEqual(row["full_bytes"], len(self.leaf.read_bytes()))

    def test_shadow(self):
        self.top.write_bytes(self.mark)
        self.override.write_bytes(b"override")
        self.leaf.unlink()
        self.assertEqual(self.scan()["checks"]["ship"]["state"], "absent")

    def test_duplicate_even_beyond_limit(self):
        self.top.write_bytes(self.mark)
        self.assertEqual(self.scan(len(self.mark))["checks"]["ship"]["state"], "ambiguous")

    def test_zero(self):
        row = self.scan(0)
        self.assertEqual(row["checks"]["ship"]["state"], "cut")
        self.assertTrue(all(d["charged"] == 0 for d in row["documents"]))

    def test_standalone(self):
        self.top.write_bytes(b"example " + self.mark)
        self.leaf.write_bytes(b"  " + self.mark + b" \r\n")
        self.assertEqual(self.scan()["checks"]["ship"]["state"], "visible")

    def test_huge(self):
        self.leaf.write_bytes(b"x" * (c.LIMIT + 1))
        with self.assertRaises(ValueError):
            self.scan()

    def test_bad_input(self):
        for flags in (("..",), ("missing",), (str(self.root),), ("--only-required",),
                      ("--budget", "-1"), ("--require", "a/b")):
            self.assertEqual(self.cli(*flags).returncode, 2)

    def test_invalid_utf8(self):
        self.top.write_bytes(b"\xff")
        self.assertEqual(self.cli().returncode, 2)

    def test_directory(self):
        self.override.mkdir()
        self.assertEqual(self.cli().returncode, 2)

    def test_matrix(self):
        result = self.cli(".", "child", "--require", "ship", "--json")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b"LEAF", result.stdout)
        self.assertEqual([row["checks"]["ship"]["state"] for row in json.loads(result.stdout)],
                         ["absent", "visible"])

    def test_only_required(self):
        flags = ("child", "--budget", str(10+len(self.mark)), "--require", "ship")
        self.assertEqual(self.cli(*flags).returncode, 1)
        self.assertEqual(self.cli(*flags, "--only-required").returncode, 0)

    def test_no_docs(self):
        self.top.unlink()
        self.assertEqual(self.cli().returncode, 0)
        self.assertEqual(self.cli("--require", "ship").returncode, 1)

    def test_fallback_per_directory(self):
        self.leaf.rename(self.child / "RULES.md")
        self.top.rename(self.root / "CLAUDE.md")
        (self.root / "RULES.md").write_bytes(b"\xff")
        row = c.audit(self.root, "child", 100, ["ship"], ["CLAUDE.md", "RULES.md"])
        self.assertEqual([d["path"] for d in row["documents"]], ["CLAUDE.md", "child/RULES.md"])
        self.assertEqual(row["documents"][0]["shadowed"], ["RULES.md"])
        self.assertEqual(row["checks"]["ship"]["needed"], 10 + len(self.mark))

    def test_empty_standard_hides_fallback(self):
        self.top.write_bytes(b"")
        (self.root / "CLAUDE.md").write_bytes(self.mark)
        result = self.cli("--fallback", "CLAUDE.md", "--require", "ship", "--json")
        self.assertEqual(result.returncode, 1)
        row, = json.loads(result.stdout)
        self.assertEqual(row["documents"][0]["shadowed"], ["CLAUDE.md"])
        self.assertEqual(row["checks"]["ship"]["state"], "absent")

    def test_invalid_names(self):
        for bad in ("", "..", "../secret", "a/b", "C:x", "nul.txt", "con", "a.", "a\\b"):
            with self.assertRaises(ValueError):
                c.candidates([bad])

    def test_fallback_priority(self):
        self.top.unlink()
        (self.root / "A.md").write_bytes(self.mark)
        (self.root / "B.md").write_bytes(b"other")
        for first, second, code in (("A.md", "B.md", 0), ("B.md", "A.md", 1)):
            result = self.cli("--fallback", first, "--fallback", second, "--require", "ship")
            self.assertEqual(result.returncode, code)
            self.assertIn(b"shadows", result.stdout)

    def test_deduplicate(self):
        self.assertEqual(c.candidates(["AGENTS.md", "A", "A"]), [*c.NAMES, "A"])

    def test_default(self):
        self.top.write_bytes(b"x" * 32768)
        self.assertEqual(self.cli().returncode, 0)
        self.assertEqual(self.cli("child").returncode, 1)


if __name__ == "__main__":
    unittest.main()
