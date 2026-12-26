#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Public, secret-free source-only audit. Never reads a device, vault, or Apple inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tomllib

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def audit(stage: Path) -> tuple[list[str], list[str]]:
    """Verify the source-only preparation and report the concrete remaining blockers."""
    problems: list[str] = []
    requirements = json.loads((HERE / "requirements.json").read_text(encoding="utf-8"))
    cfg = tomllib.loads((stage / "config/elden_config.toml").read_text(encoding="utf-8"))
    profile = cfg["profiles"][requirements["profile"]]
    forbidden = set(cfg["modules"]["banned_module_names"]) & set(profile["modules"])
    if forbidden:
        problems.append(f"profile contains banned modules: {sorted(forbidden)}")
    if len(profile["modules"]) != 30 or not profile.get("require_elden_aw88461"):
        problems.append("unexpected profile module list or audio policy")
    build = (stage / "tools/build").read_text(encoding="utf-8")
    if "SOURCE-ONLY BLOCKER: erhai-abl.dtb" not in build:
        problems.append("strict source-only DTB guard is missing from the staged builder")
    if "ELDEN_ALLOW_PINNED_ABL_DTB" not in build:
        problems.append("explicit packaging-DTB exception is missing")
    if "ELDEN_SOURCE_ONLY" not in build or "ELDEN_PROFILE" not in build:
        problems.append("strict source-only/profile hooks are missing")
    if "ELDEN_HIDPI_PORTRAIT" not in build:
        problems.append("display mode selection is missing")
    # This public audit is expected to identify an unresolved input source. It must not
    # claim the image can be built from source while the upstream packaging DTB comes
    # from a prebuilt setup-boot image. A changed future implementation must say so.
    blockers = [
        "erhai-abl.dtb: strict source-only mode is blocked. Upstream takes it from a prebuilt "
        "setup-boot image. Its build-erhai-abl-symbols.py needs device-specific vendor_boot.img "
        "and dtbo.img (and a mainline DTB). Explicit opt-in ELDEN_ALLOW_PINNED_ABL_DTB=1 permits "
        "only this packaging DTB from the pinned image; it is not a fully source-only build.",
        "Owner must confirm which hardware slot's GPU ZAP and VPU match their intended OS; "
        "the earlier read-only audit found different hashes in vendor_a for these two.",
        "Apple inputs (Xcode 26.5/26.1 SDKs, KDK 25F84, licensed IPSW members) are private and "
        "are not in GitHub, this fork, or the public source archive.",
        "A self-hosted x86_64 Linux runner with Docker+KVM and 75 GiB free output space is the "
        "only supported execution environment; standard GitHub-hosted runners are not qualified.",
    ]
    print("SOURCE-ONLY AUDIT")
    print(f"fork={REPO.name} board={requirements['board']} profile={requirements['profile']}")
    print("profile_modules=", len(profile["modules"]))
    print("firmware_inputs_expected=", len(requirements["files"]))
    print("compiled_from_source_outputs: none; this audit does not run the build")
    for problem in problems:
        print("ERROR:", problem)
    for blocker in blockers:
        print("BLOCKER:", blocker)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write("## Source-only readiness audit\n\n")
            summary.write("**No image was built. The following are unresolved blocking conditions, not a passing build.**\n\n")
            for blocker in blockers:
                summary.write(f"- {blocker}\n")
            for problem in problems:
                summary.write(f"- ERROR: {problem}\n")
    return problems, blockers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--expect-blocked", action="store_true", help="exit 0 only if the known blockers are accurately reported")
    args = parser.parse_args()
    problems, blockers = audit(args.stage)
    if problems:
        return 1
    if args.expect_blocked and not blockers:
        print("UNEXPECTED: the audit no longer reports its reviewed blocker set; inspect and update the workflow.")
        return 3
    # A non-blocked tree passed preparation checks, but this static audit is not a build.
    return 0 if args.expect_blocked else 1


if __name__ == "__main__":
    sys.exit(main())
