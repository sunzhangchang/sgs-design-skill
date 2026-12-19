from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import install as skill_installer
from sgs_preflight.cli import main as cli_main
from sgs_preflight.validate import validate_skill


class ValidatorTestCase(unittest.TestCase):
    def test_repo_passes_validation_strictly(self) -> None:
        result = validate_skill(ROOT)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(0, result["counts"]["error"])
        self.assertEqual(0, result["counts"]["warning"])
        self.assertEqual("sanguosha-general-designer", result["skill_name"])
        self.assertGreater(result["checked_links"], 10)

    def test_cli_validate_json(self) -> None:
        output = StringIO()
        with redirect_stdout(output):
            exit_code = cli_main(["--root", str(ROOT), "validate", "--strict", "--format", "json"])
        self.assertEqual(0, exit_code)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual("sanguosha-general-designer", payload["skill_name"])

    def test_validator_rejects_bad_frontmatter_and_broken_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "Bad_Name"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                "---\n"
                "name: Bad_Name\n"
                "description: >\n"
                "  A <bad> description.\n"
                "unknown-key: 123\n"
                "---\n\n"
                "# Body\n\n"
                "See [missing](references/missing.md).\n"
                "Ignore `[code](references/not-checked.md)`.\n",
                encoding="utf-8",
            )
            result = validate_skill(skill_dir)
            self.assertFalse(result["ok"])
            codes = {item["code"] for item in result["findings"]}
            self.assertIn("SV005", codes)
            self.assertIn("SV007", codes)
            self.assertIn("SV010", codes)
            self.assertIn("SV012", codes)

    def test_validator_warns_on_dir_name_mismatch_and_long_description(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "repo-alias"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                "---\n"
                "name: valid-skill\n"
                f"description: {'a' * 550}\n"
                "---\n\n"
                "# Valid Body\n",
                encoding="utf-8",
            )
            result = validate_skill(skill_dir)
            self.assertTrue(result["ok"])
            codes = {item["code"] for item in result["findings"]}
            self.assertIn("SV008", codes)
            self.assertIn("SV010", codes)


class InstallerTestCase(unittest.TestCase):
    def test_resolve_targets_user_and_project_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / "home"
            project = base / "project"
            custom_dsh = base / "custom-dsh"
            custom_codex = base / "custom-codex"

            user_all = skill_installer.resolve_targets(
                skill_name="sanguosha-general-designer",
                targets=["all"],
                scope="user",
                home=home,
                env={"DSH_HOME": str(custom_dsh)},
            )
            self.assertEqual(
                [
                    home / ".agents" / "skills" / "sanguosha-general-designer",
                    home / ".gemini" / "config" / "skills" / "sanguosha-general-designer",
                    custom_dsh / "skills" / "sanguosha-general-designer",
                ],
                [item.skill_dir for item in user_all],
            )

            project_all = skill_installer.resolve_targets(
                skill_name="sanguosha-general-designer",
                targets=["all"],
                scope="project",
                project=project,
                home=home,
                env={},
            )
            self.assertEqual(1, len(project_all))
            self.assertEqual(
                project.resolve() / ".agents" / "skills" / "sanguosha-general-designer",
                project_all[0].skill_dir,
            )

            deduped = skill_installer.resolve_targets(
                skill_name="sanguosha-general-designer",
                targets=["codex", "agents", "codex-home"],
                scope="user",
                home=home,
                env={"CODEX_HOME": str(custom_codex)},
            )
            self.assertEqual(2, len(deduped))
            self.assertEqual(("codex", "agents"), deduped[0].labels)
            self.assertEqual(custom_codex / "skills" / "sanguosha-general-designer", deduped[1].skill_dir)

    def test_copy_install_status_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest_root = Path(tmp) / "skills"
            targets = skill_installer.resolve_targets(
                skill_name="sanguosha-general-designer",
                targets=[],
                scope="user",
                custom_dests=[dest_root],
            )
            dest = targets[0].skill_dir

            dry = skill_installer.install_skill(ROOT, targets, mode="copy", dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertFalse(dest.exists())

            installed = skill_installer.install_skill(ROOT, targets, mode="copy")
            self.assertTrue(installed["ok"], installed)
            self.assertTrue((dest / "SKILL.md").exists())
            self.assertTrue((dest / "agents" / "openai.yaml").exists())
            self.assertTrue((dest / "config" / "preflight.json").exists())
            self.assertTrue((dest / "scripts" / "preflight.py").exists())
            self.assertFalse((dest / ".git").exists())
            self.assertFalse((dest / ".codex").exists())
            self.assertFalse((dest / "tests").exists())
            self.assertFalse((dest / "README.md").exists())
            self.assertFalse(any(dest.rglob("__pycache__")))
            self.assertFalse(any(dest.rglob("*.pyc")))

            # Installed copy must pass strict validation and preflight doctor.
            copied_validation = validate_skill(dest)
            self.assertTrue(copied_validation["ok"], copied_validation["findings"])
            self.assertEqual(0, copied_validation["counts"]["warning"])

            doctor_out = StringIO()
            with redirect_stdout(doctor_out):
                doctor_rc = cli_main(["--root", str(dest), "doctor", "--format", "json"])
            self.assertEqual(0, doctor_rc)
            self.assertTrue(json.loads(doctor_out.getvalue())["ok"])

            # Second install without --force must refuse to overwrite.
            second = skill_installer.install_skill(ROOT, targets, mode="copy", force=False)
            self.assertFalse(second["ok"])
            self.assertEqual("skipped", second["results"][0]["status"])

            status = skill_installer.inspect_status(ROOT, targets)
            self.assertEqual("copied", status["results"][0]["status"])
            self.assertTrue(status["results"][0]["valid"])

            removed = skill_installer.uninstall_skill(ROOT, targets)
            self.assertTrue(removed["ok"], removed)
            self.assertFalse(dest.exists())

    def test_link_install_and_safe_uninstall_preserves_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_source = base / "sanguosha-general-designer"
            fake_source.mkdir()
            (fake_source / "SKILL.md").write_text(
                "---\nname: sanguosha-general-designer\ndescription: test skill\n---\n\n# Body\n",
                encoding="utf-8",
            )
            marker = fake_source / "keep.txt"
            marker.write_text("do not delete", encoding="utf-8")

            dest_root = base / "target-skills"
            targets = skill_installer.resolve_targets(
                skill_name="sanguosha-general-designer",
                targets=[],
                scope="user",
                custom_dests=[dest_root],
            )
            dest = targets[0].skill_dir

            installed = skill_installer.install_skill(fake_source, targets, mode="link")
            self.assertTrue(installed["ok"], installed)
            self.assertIn(installed["results"][0]["link_kind"], {"symlink", "junction"})
            self.assertTrue((dest / "SKILL.md").exists())

            status = skill_installer.inspect_status(fake_source, targets)
            self.assertEqual("linked", status["results"][0]["status"])
            self.assertTrue(status["results"][0]["valid"])

            removed = skill_installer.uninstall_skill(fake_source, targets)
            self.assertTrue(removed["ok"], removed)
            self.assertFalse(dest.exists())
            self.assertTrue(marker.exists())
            self.assertEqual("do not delete", marker.read_text(encoding="utf-8"))

    def test_refuses_self_overwrite_and_nested_install(self) -> None:
        self_targets = skill_installer.resolve_targets(
            skill_name=ROOT.name,
            targets=[],
            scope="user",
            custom_dests=[ROOT.parent],
        )
        self_result = skill_installer.install_skill(ROOT, self_targets, mode="copy", force=True)
        self.assertFalse(self_result["ok"])
        self.assertEqual("error", self_result["results"][0]["status"])

        nested_targets = skill_installer.resolve_targets(
            skill_name=ROOT.name,
            targets=["all"],
            scope="project",
            project=ROOT,
        )
        nested_result = skill_installer.install_skill(ROOT, nested_targets, mode="copy", force=True)
        self.assertFalse(nested_result["ok"])
        self.assertEqual("error", nested_result["results"][0]["status"])


if __name__ == "__main__":
    unittest.main()
