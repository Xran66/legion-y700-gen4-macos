#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Regression guard for the user-owned Actions entry points (no binaries or network)."""
import sys
from pathlib import Path
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts/source_build"))
import verify_release
import source_audit


class SourceActionsGate(unittest.TestCase):
    def test_selected_profile_enables_caution_modules_as_warnings_only(self) -> None:
        cfg = tomllib.loads((ROOT / "config/elden_config.toml").read_text(encoding="utf-8"))
        warnings = cfg["modules"]["caution_bundle_ids"]
        self.assertEqual(len(warnings), 5)
        target = cfg["profiles"]["gpu_touch_wifi_usb_s4b6b_dpuflip"]
        self.assertTrue(set(warnings) <= set(target["required_bundle_ids"]))
        workflow = (ROOT / ".github/workflows/source-build.yml").read_text(encoding="utf-8")
        command = workflow.split("scripts/verify_release.py", 1)[1].split("# disk.img", 1)[0]
        self.assertNotIn("--strict-caution", command)
        self.assertIn("--profile gpu_touch_wifi_usb_s4b6b_dpuflip", command)

    def test_private_artifacts_go_to_retained_output_not_throwaway_temp(self) -> None:
        workflow = (ROOT / ".github/workflows/source-build.yml").read_text(encoding="utf-8")
        self.assertIn("ELDEN_PRIVATE_OUTPUT_ROOT", workflow)
        self.assertIn("output = output_root / run_name", workflow)
        self.assertIn("ELDEN_ALLOW_PINNED_ABL_DTB: ${{ inputs.allow_pinned_abl_dtb", workflow)
        self.assertNotIn('--output "$ELDEN_WORK/out"', workflow)
        self.assertIn("JOB_STATUS", workflow)
        self.assertIn('if os.environ.get("JOB_STATUS") != "success":', workflow)

    def test_source_build_docs_do_not_embed_developer_home_paths(self) -> None:
        docs = (ROOT / "docs/SOURCE_BUILD_ACTIONS.md").read_text(encoding="utf-8")
        for forbidden in ("/Users/", "/home/"):
            self.assertNotIn(forbidden, docs)

    def test_workflow_defaults_to_owner_approved_dtb_exception(self) -> None:
        workflow = (ROOT / ".github/workflows/source-build.yml").read_text(encoding="utf-8")
        block = workflow.split("allow_pinned_abl_dtb:", 1)[1].split("disk_gib:", 1)[0]
        self.assertIn('default: "yes"', block)
        self.assertIn('"no"', block)
        self.assertIn("PRIVATE-APPROVED-SOURCE-BUILD", workflow)
        self.assertNotIn('confirm_source_build:\n        description: "Type PRIVATE-FULL-SOURCE', workflow)

    def test_audit_distinguishes_approved_exception_from_prerequisites(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td) / "stage"
            (stage / "config").mkdir(parents=True)
            (stage / "tools").mkdir()
            (stage / "config/elden_config.toml").write_text(
                (ROOT / "config/elden_config.toml").read_text(encoding="utf-8"), encoding="utf-8")
            (stage / "tools/build").write_text(
                "SOURCE-ONLY BLOCKER: erhai-abl.dtb ELDEN_ALLOW_PINNED_ABL_DTB "
                "ELDEN_SOURCE_ONLY ELDEN_PROFILE ELDEN_HIDPI_PORTRAIT\n", encoding="utf-8")
            problems, prerequisites, exception = source_audit.audit(stage)
        self.assertEqual(problems, [])
        self.assertEqual(len(prerequisites), 3)
        self.assertIn("owner-approved explicit exception", exception)
        self.assertIn("not compiled from source", exception)
        self.assertNotIn("erhai-abl.dtb", "\n".join(prerequisites))


if __name__ == "__main__":
    unittest.main(verbosity=2)
