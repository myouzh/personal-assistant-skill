import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from skill_inventory import SOURCE, read_inventory


class SkillInventoryTest(unittest.TestCase):
    def test_source_and_native_copies(self):
        scratch = (
            Path(tempfile.gettempdir()) / "com.codex"
            if sys.platform == "win32"
            else Path("/tmp/com.codex")
        )
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as temp:
            root = Path(temp) / "项目"
            home = Path(temp) / "用户"
            manifest = root / SOURCE
            self.assertTrue(read_inventory(root, home)["message"])
            manifest.parent.mkdir(parents=True)
            shared = ".agents/skills/demo/SKILL.md"
            codex = ".codex/skills/demo/SKILL.md"
            alias = ".claude/skills/another-folder/SKILL.md"
            contents = f"共 1 个技能。\n| `$demo` | `~/{codex}`<br>`~/{shared}` |\n"
            manifest.write_text(contents, encoding="utf-8")
            for path, body in ((shared, "hello"), (codex, "hello"), (alias, "changed")):
                p = home / path
                p.parent.mkdir(parents=True)
                p.write_text(f"---\nname: demo\n---\n{body}", encoding="utf-8")
            [skill] = read_inventory(root, home)["skills"]
            self.assertEqual(skill["entry"], "~/" + shared)
            self.assertEqual(
                [c["status"] for c in skill["copies"]], ["说明一致", "说明一致", "说明不同"]
            )
            (home / shared).unlink()
            [updated] = read_inventory(root, home)["skills"]
            self.assertEqual(updated["entry"], "~/" + codex)
            self.assertEqual(updated["copies"][0]["status"], "无法读取")
            self.assertEqual(manifest.read_text(encoding="utf-8"), contents)
            manifest.write_text("共 0 个技能。\n", encoding="utf-8")
            self.assertEqual(read_inventory(root, home)["skills"], [])
            manifest.write_text("共 2 个技能。\n", encoding="utf-8")
            self.assertTrue(read_inventory(root, home)["message"])


if __name__ == "__main__":
    unittest.main()
