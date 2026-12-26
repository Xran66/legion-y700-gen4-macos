#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Host-side tests. They use synthetic bytes only; no device, Apple input, or image build."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
REPO = TOOLS.parents[1]
sys.path.insert(0, str(TOOLS))

# Windows developers may have portable Git outside PATH. The workflow runs on
# Ubuntu, where git is already on PATH. Fail if neither provides it.
if not any((Path(p) / ("git.exe" if os.name == "nt" else "git")).is_file()
           for p in os.environ["PATH"].split(os.pathsep)):
    raise RuntimeError("git must be on PATH for the patch staging tests")

import apply_pins
import fwvault
import prepare_source


class SyntheticDeviceTests(unittest.TestCase):
    """Exercise the TWRP collection state machine without ADB or a tablet."""

    @staticmethod
    def _data(item: dict, slot: str) -> bytes:
        return hashlib.shake_256(f"synthetic:{item['name']}:{slot}".encode()).digest(item["expected_bytes"])

    def _observed_lines(self, req: dict) -> tuple[str, str]:
        vendor, wifi = [], []
        for item in req["files"]:
            if item["device_group"] == "vendor":
                for slot in "ab":
                    vendor.append(f"{fwvault.sha256(self._data(item, slot))}  /tmp/elden-fw-vendor-{slot}/firmware/{item['name']}")
            else:
                wifi.append(f"{fwvault.sha256(self._data(item, 'modem_b'))}  /firmware/image/peach/{item['name']}")
        return "\n".join(vendor) + "\n", "\n".join(wifi) + "\n"

    def test_probe_keeps_full_sources_and_ignores_unapproved_paths(self) -> None:
        req = json.loads((TOOLS / "requirements.json").read_text(encoding="utf-8"))
        vendor, wifi = self._observed_lines(req)
        # An extra, unrelated hash line must not become a selectable firmware candidate.
        with mock.patch.object(fwvault, "shell", side_effect=[vendor + "BAD LINE\n", wifi]):
            observed = fwvault.list_candidates(req)
        self.assertEqual(len(observed), 14)
        self.assertIn("vendor_a:/firmware/gen80000_zap.mbn", [x["source"] for x in observed.values()])
        self.assertIn("vendor_b:/firmware/gen80000_zap.mbn", [x["source"] for x in observed.values()])
        self.assertTrue(all(x["source"].startswith(("vendor_a:", "vendor_b:")) or x["source"].startswith("modem_b:")
                            for x in observed.values()))

    def test_selection_records_bytes_and_read_plaintext_rechecks_selected_candidate(self) -> None:
        req = json.loads((TOOLS / "requirements.json").read_text(encoding="utf-8"))
        vendor, wifi = self._observed_lines(req)
        with mock.patch.object(fwvault, "shell", side_effect=[vendor, wifi]):
            observed = fwvault.list_candidates(req)
        answers = io.StringIO("1\n" * len(req["files"]))
        answers.isatty = lambda: True
        with mock.patch.object(fwvault.sys, "stdin", answers), mock.patch("builtins.input", side_effect=lambda *_: answers.readline()):
            records, accepted = fwvault.select_inputs(req, observed)
        self.assertEqual(len(accepted), 10)
        self.assertEqual(set(records), {x["target"] for x in req["files"]})
        self.assertTrue(all("bytes" in x and "sha256" in x and ":/" in x["source"] for x in records.values()))
        zap = next(item for item in req["files"] if item["name"] == "gen80000_zap.mbn")
        chosen = next(c for i, c in accepted if i["name"] == zap["name"])
        self.assertEqual(chosen["bytes"], zap["expected_bytes"])
        self.assertEqual(chosen["source"], "vendor_a:/firmware/gen80000_zap.mbn")
        with mock.patch.object(fwvault, "adb", return_value=self._data(zap, "a")), \
             mock.patch.object(fwvault, "shell", return_value=""):
            self.assertEqual(fwvault.read_plaintext(zap, chosen, req), self._data(zap, "a"))

    def test_end_to_end_synthetic_collection_encrypts_and_verifies(self) -> None:
        req = json.loads((TOOLS / "requirements.json").read_text(encoding="utf-8"))
        vendor, wifi = self._observed_lines(req)

        def fake_adb(*args: str, text: bool = True):
            script = args[1]
            if "/firmware/image/peach/" in script:
                name = re.search(r"/firmware/image/peach/([^'\"]+)", script).group(1)
                item = next(x for x in req["files"] if x["name"] == name)
                return self._data(item, "modem_b")
            slot = re.search(r"elden-fw-vendor-([ab])", script).group(1)
            name = re.search(r"/firmware/([^'\"]+)", script).group(1)
            item = next(x for x in req["files"] if x["name"] == name)
            return self._data(item, slot)

        def fake_shell(script: str) -> str:
            if "sha256sum" in script:
                return vendor if "elden-fw-vendor" in script else wifi
            # The mount cleanup after a vendor read must be tolerant of an idempotent call.
            return ""

        with tempfile.TemporaryDirectory() as td:
            vault = Path(td) / "private"
            fwvault.initialize(vault)
            answers = io.StringIO("1\n" * len(req["files"]))
            answers.isatty = lambda: True
            with mock.patch.object(fwvault, "require_twrp"), \
                 mock.patch.object(fwvault, "shell", side_effect=fake_shell), \
                 mock.patch.object(fwvault, "provenance", return_value={"schema": 1, "properties": {}}), \
                 mock.patch.object(fwvault, "adb", side_effect=fake_adb), \
                 mock.patch.object(fwvault.sys, "stdin", answers), \
                 mock.patch("builtins.input", side_effect=lambda *_: answers.readline()):
                fwvault.collect(vault, False)
            manifest = json.loads((vault / fwvault.MANIFEST).read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["files"]), 10)
            self.assertTrue(all("sha256" in x and "ciphertext" in x for x in manifest["files"].values()))
            self.assertEqual(set(json.loads((vault / fwvault.MANIFEST).read_text(encoding="utf-8"))["files"]),
                             {x["target"] for x in req["files"]})
            for record in manifest["files"].values():
                self.assertNotEqual((vault / record["ciphertext"]).read_bytes()[:16], self._data(
                    next(x for x in req["files"] if x["name"] == record["name"]), "a")[:16])
            # Age decrypts in RAM and checks the exact byte/digest selected during collection.
            fwvault.verify_vault(vault, True)
            self.assertTrue((vault / fwvault.PIN_OVERLAY).is_file())
            for record in manifest["files"].values():
                self.assertNotIn(self._data(next(x for x in req["files"] if x["name"] == record["name"]), "a"),
                                 (vault / record["ciphertext"]).read_bytes())


class SourceAuditTests(unittest.TestCase):
    def test_requirements_are_the_ten_missing_only_inputs(self) -> None:
        req = json.loads((TOOLS / "requirements.json").read_text(encoding="utf-8"))
        self.assertEqual(req["profile"], "gpu_touch_wifi_usb_s4b6b_dpuflip")
        self.assertEqual(len(req["files"]), 10)
        self.assertEqual(len({x["target"] for x in req["files"]}), 10)
        self.assertTrue(all(x["target"].startswith("firmware/vendor/") for x in req["files"]))
        for x in req["files"]:
            self.assertRegex(x["pin_key"], r"^(zap_mbn|vpu35_mbn|touch_fw|wifi_[a-z_]+|aw88461_acf)_sha256$")
            self.assertGreater(x["expected_bytes"], 0)
        # The three unchanged Adreno files are not requirements for the device.
        self.assertNotIn("gen80000_gmu.bin", [x["name"] for x in req["files"]])
        self.assertNotIn("gen80000_sqe.fw", [x["name"] for x in req["files"]])
        self.assertNotIn("gen80000_aqe.fw", [x["name"] for x in req["files"]])

    def test_patch_hashes_match_audited_lf_forms(self) -> None:
        for name, expected in prepare_source.SERIES_SHA256.items():
            data = (REPO / "patches/v0.15.0-elden" / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected, name)
        attrs = (REPO / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.patch -text", attrs)
        self.assertIn("*.age binary", attrs)

    def test_lf_copy_applies_without_changing_the_source_patch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "work"
            root.mkdir()
            (root / "a.txt").write_bytes(b"one\ntwo\n")
            patch = Path(td) / "x.patch"
            patch.write_bytes(
                b"diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n"
                b"@@ -1,2 +1,2 @@\n one\n-two\n+three\n".replace(b"\n", b"\r\n")
            )
            original = patch.read_bytes()
            prepare_source.apply_lf_patch(root, patch)
            self.assertEqual((root / "a.txt").read_bytes(), b"one\nthree\n")
            self.assertEqual(patch.read_bytes(), original)

    def test_patch_01_compiles_status_from_source_not_zip(self) -> None:
        p = (TOOLS / "patches/01-compile-status-from-source.patch").read_text(encoding="utf-8")
        self.assertIn("materialize_erhaistatus", p)
        self.assertIn("erhaistatus-source.lock.toml", p)
        self.assertIn("build.py", p)
        self.assertIn("-        archive.extractall(root / 'Applications')", p)
        self.assertNotIn("\n+        archive.extractall(root / 'Applications')", p)
        self.assertIn("erhaistatus_build", p)

    def test_patch_02_has_the_blocker_and_one_run_docker_guard(self) -> None:
        p = (TOOLS / "patches/02-source-only-and-elden-profile.patch").read_text(encoding="utf-8")
        for word in ("SOURCE-ONLY BLOCKER", "ELDEN_ALLOW_PINNED_ABL_DTB", "ELDEN_HIDPI_PORTRAIT",
                     "ELDEN_SOURCE_IMAGE_RECORD", "--no-cache", "--pull", "extra_boot_args"):
            self.assertIn(word, p)
        self.assertIn("'--file', '-'", p)
        self.assertIn("'--tag', tag,", p)
        self.assertIn("receipt['image_id']", p)
        self.assertIn("'dockerfile_sha256': dockerfile_sha", p)
        self.assertNotIn("ERHAI_PULL_IMAGE=1", p)
        command_lines = [line for line in p.splitlines()
                         if not line.lstrip().startswith("#") and line.startswith("+")]
        self.assertTrue(command_lines)
        self.assertTrue(all("--prebuilt" not in line for line in command_lines))

    def test_pin_updater_changes_only_the_exact_blocks(self) -> None:
        text = (
            "[[file]]\nname = \"aw88261_acf.bin\"\nsha256 = \"" + "a" * 64 + "\"\n\n"
            "[[file]]\nboard = \"elden\"\nname = \"aw882xx_acf.bin\"\nsha256 = \"" + "b" * 64 + "\"\n"
        )
        out = apply_pins.replace_sha_in_block(
            text, "[[file]]", "name", "aw882xx_acf.bin", "sha256", "c" * 64, "test",
            require_board="elden",
        )
        self.assertIn("a" * 64, out)
        self.assertIn("c" * 64, out)
        self.assertNotIn("b" * 64, out)

    def test_vault_init_and_age_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td) / "private"
            fwvault.initialize(vault)
            identity = (vault / fwvault.KEY_FILE).read_text(encoding="ascii").strip()
            recipient = (vault / fwvault.PUBLIC_FILE).read_text(encoding="ascii").strip()
            data = b"synthetic-only-not-firmware-" * 128
            ct = fwvault.age_encrypt(data, recipient)
            self.assertNotIn(data[:40], ct)
            self.assertEqual(fwvault.age_decrypt(ct, identity), data)
            with self.assertRaises(Exception):
                fwvault.age_decrypt(ct, str(fwvault.pyrage.x25519.Identity.generate()))
            # Never overwrite an existing non-empty vault.
            with self.assertRaises(SystemExit):
                fwvault.initialize(vault)

    def test_rendered_hashes_only_and_no_plaintext_in_manifest(self) -> None:
        req = json.loads((TOOLS / "requirements.json").read_text(encoding="utf-8"))
        fake = {x["target"]: {"name": x["name"], "bytes": x["expected_bytes"], "sha256": "0" * 64}
                for x in req["files"]}
        text = fwvault.render_overlay(req, {"files": fake})
        parsed = tomllib.loads(text)["firmware"]
        self.assertEqual(len(parsed), 10)
        self.assertTrue(all(v == "0" * 64 for v in parsed.values()))

    def test_self_hosted_workflow_has_no_uploads_or_secrets_or_prebuilt(self) -> None:
        wf = (REPO / ".github/workflows/source-build.yml").read_text(encoding="utf-8")
        self.assertNotIn("upload-artifact", wf)
        self.assertNotIn("${{ secrets.", wf)
        command_lines = [line for line in wf.splitlines()
                         if not line.lstrip().startswith("#") and "python3 tools/build" in line]
        self.assertTrue(command_lines)
        self.assertTrue(all("--prebuilt" not in line for line in command_lines))
        self.assertNotIn("/prebuilt/v", wf)
        self.assertNotIn("ERHAI_PULL_IMAGE", wf)
        self.assertIn("workflow_dispatch", wf)
        self.assertIn("self-hosted, linux, x64, elden-source", wf)
        self.assertIn("EXPLICIT EXCEPTION", wf)
        self.assertIn("ELDEN_RECIPE_PATH", wf)
        self.assertNotIn("ELDEN_HIDPI_PORTRAIT:", wf)
        self.assertIn("ELDEN_DISK_MIB", wf)
        verifier_lines = [line.strip() for line in wf.splitlines() if "scripts/verify_release.py" in line]
        self.assertTrue(verifier_lines)
        self.assertNotIn("--strict-caution", wf)
        self.assertIn("--profile gpu_touch_wifi_usb_s4b6b_dpuflip", wf)
        self.assertIn('sha256sum "$OUT/BOOT.BIN" "$OUT/erhai-esp.fd"', wf)
        self.assertIn("all reused build, compiler and Git caches removed", wf)
        self.assertIn("actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683", wf)
        self.assertIn("allow_pinned_abl_dtb:", wf)
        block = wf.split("allow_pinned_abl_dtb:", 1)[1].split("disk_gib:", 1)[0]
        self.assertIn('default: "yes"', block)
        self.assertIn('"no"', block)
        self.assertIn("PRIVATE-APPROVED-SOURCE-BUILD", wf)
        audit = (REPO / ".github/workflows/source-audit.yml").read_text(encoding="utf-8")
        self.assertIn("--expect-prerequisites", audit)

    def test_readme_has_source_only_audit_pointer(self) -> None:
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("SOURCE_BUILD_ACTIONS.md", readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
