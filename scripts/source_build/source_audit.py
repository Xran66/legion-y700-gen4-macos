#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Public, secret-free source-build audit with the approved OnePlus DTB exception.

Never reads a device, vault, Apple inputs, or a setup-boot image.
"""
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


def audit(stage: Path) -> tuple[list[str], list[str], str]:
    """Verify preparation; return errors, remaining prerequisites, and the approved exception."""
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
    # Owner approved reusing this one pinned upstream binary input. It remains an explicit
    # exception, not a source-generated output. A future source implementation must replace
    # both this statement and the exception record in the staged code/workflow.
    exception = (
        "erhai-abl.dtb: owner-approved explicit exception to use only this packaging DTB from "
        "the pinned upstream OnePlus setup-boot image (DTB SHA-256 "
        "589c53702c3e15bef08a018f46ac177aa5f84331dab1a917c2d285a52f7c4668). It is not compiled from "
        "source and is not verified for TB322FC. All other inputs follow the documented source/missing-input rules."
    )
    prerequisites = [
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
    print("APPROVED EXCEPTION:", exception)
    for problem in problems:
        print("ERROR:", problem)
    for prerequisite in prerequisites:
        print("PREREQUISITE:", prerequisite)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write("## Source-build readiness audit (approved OnePlus DTB exception)\n\n")
            summary.write("**No image was built. Prerequisites below are not a passing build. "
                          "The DTB exception is an explicitly approved non-source input, not compiled output.**\n\n")
            summary.write(f"- APPROVED EXCEPTION: {exception}\n")
            for prerequisite in prerequisites:
                summary.write(f"- PREREQUISITE: {prerequisite}\n")
            for problem in problems:
                summary.write(f"- ERROR: {problem}\n")
    return problems, prerequisites, exception


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--expect-prerequisites", action="store_true",
                       help="exit 0 only if the known remaining prerequisites are accurately reported")
    group.add_argument("--expect-blocked", action="store_true",
                       help="deprecated alias for --expect-prerequisites")
    args = parser.parse_args()
    problems, prerequisites, exception = audit(args.stage)
    if problems:
        return 1
    expect_prerequisites = args.expect_prerequisites or args.expect_blocked
    if expect_prerequisites and not prerequisites:
        print("UNEXPECTED: the audit no longer reports its reviewed prerequisite set; inspect and update the workflow.")
        return 3
    if not exception:
        print("UNEXPECTED: the approved DTB exception was not reported.")
        return 3
    # Prerequisites are expected outside this public audit; passing is not a build.
    return 0 if expect_prerequisites else 1


if __name__ == "__main__":
    sys.exit(main())
