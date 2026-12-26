#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Fetch the immutable upstream source archive, then create a patched source-only staging tree.

Nothing here downloads a precompiled product. The archive and the repository patch series
are byte-checked before use. Patch line endings are normalized only in scratch copies:
the shipped Windows worktree has CRLF, while the pinned upstream files use LF.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
UPSTREAM_URL = "https://github.com/yzddmr6/onepluspad-2pro-macos/archive/c5dee36fa8637bc6b558168fc0609f5ae8750547.tar.gz"
UPSTREAM_SHA256 = "9b722c38ef3342a2b68ca79bb13f5e44c3ac6ce70f30c41a0389e00d4f5274eb"
UPSTREAM_ROOT = "onepluspad-2pro-macos-c5dee36fa8637bc6b558168fc0609f5ae8750547"
SERIES_SHA256 = {
    "01-board-and-pins.patch": "0046bdbc33f437303d2b8972bc04962febe13a3816022d10c67315b153eef5b3",
    "02-display-dpu-backlight.patch": "47255ab4b6bf755be3e0819bfeace3f2363971981a49ad3899e729d4a68835d0",
    "03-touch-pen-vkbd.patch": "a36e6b4625f553288ea62d013a448b993f5619dff8bf35fafc7b34786b170379",
    "04-audio-aw88461-mic.patch": "5c4c27db445f5f742e8efdf030aac976a631b93a6dbfbcbd1c8220505b49074a",
    "05-power-charge-thermal.patch": "4efb8ce9475780c206b89d6e1afcf8cfcfaab1a25dc8dfcb42e1fc798b241ef7",
    "06-wifi-bt-usb-dp-gpu.patch": "2ed1ce56f0e8f16a9a7047e7afe23a3882df69a496954460592d0c203c2573c5",
    "07-haptics-camera-ota-ufs.patch": "ff7a6af8208939a451919c6e38d19c1d71440a9bccfb011b2320f6af517b276e",
    "08-build-tools-and-signing.patch": "10c292b2aac2c43fca7afa6cbdcfa3f3d033a2ff7acea892a150edf978d4a3c8",
}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(*command: str | Path, cwd: Path | None = None) -> None:
    subprocess.run([str(x) for x in command], cwd=cwd, check=True)


def apply_lf_patch(worktree: Path, patch: Path) -> None:
    """The patch bytes' LF form was audited against the upstream tree; git apply needs LF."""
    with tempfile.TemporaryDirectory(prefix="elden-patch-") as tmp:
        copy = Path(tmp) / patch.name
        copy.write_bytes(patch.read_bytes().replace(b"\r\n", b"\n"))
        run("git", "-c", "core.autocrlf=false", "-C", worktree, "apply", "--check", copy)
        run("git", "-c", "core.autocrlf=false", "-C", worktree, "apply", copy)


def obtain(archive: Path) -> Path:
    if archive.exists():
        if sha256(archive) != UPSTREAM_SHA256:
            raise SystemExit(f"Refusing: {archive} is not the pinned upstream archive")
        return archive
    archive.parent.mkdir(parents=True, exist_ok=True)
    part = archive.with_suffix(archive.suffix + ".partial")
    print(f"Downloading pinned upstream source archive ({archive.name})...", flush=True)
    try:
        with urllib.request.urlopen(UPSTREAM_URL, timeout=120) as response, part.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        if sha256(part) != UPSTREAM_SHA256:
            raise SystemExit("Refusing: downloaded upstream archive SHA-256 mismatch")
        part.replace(archive)
    finally:
        part.unlink(missing_ok=True)
    return archive


def prepare(destination: Path, source_archive: Path | None = None) -> Path:
    """Create a fresh worktree outside the repository and apply the full fork series."""
    if destination.exists():
        raise SystemExit(f"Refusing to reuse an existing source tree: {destination}")
    destination = destination.resolve()
    # Upstream writes build products outside its source. Refuse any overlap with the fork.
    if destination.is_relative_to(REPO) or destination == REPO:
        raise SystemExit("Refusing: staged upstream source must be outside the fork checkout")
    archive = obtain((source_archive or (REPO.parent / "work-source-archive" / "upstream-c5dee36.tar.gz")).resolve())
    destination.mkdir(parents=True)
    print("Extracting pinned source archive", flush=True)
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        if len(members) != 2803:
            raise SystemExit("Unexpected number of entries in the pinned source archive")
        for member in members:
            name = Path(member.name)
            if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                raise SystemExit(f"Refusing unsafe archive member: {member.name}")
            if name.parts[0] != UPSTREAM_ROOT:
                raise SystemExit(f"Unexpected archive root: {member.name}")
        tar.extractall(destination, filter="data")
    root = destination / UPSTREAM_ROOT
    # A worktree root without its own .git still permits `git -C ROOT apply`; initialize a
    # reviewer-only object database for the upstream tree, not a remote or a source change.
    run("git", "-C", root, "init", "-q")
    run("git", "-c", "core.autocrlf=false", "-C", root, "add", "-A")
    run("git", "-c", "core.autocrlf=false", "-C", root, "-c", "user.name=Source Audit", "-c", "user.email=source-audit@invalid",
        "commit", "-q", "-m", "pinned upstream c5dee36 source archive")
    patch_dir = REPO / "patches/v0.15.0-elden"
    actual = {p.name for p in patch_dir.glob("*.patch")}
    if actual != set(SERIES_SHA256):
        raise SystemExit(f"Unexpected elden patch series: {sorted(actual)}")
    for name in sorted(SERIES_SHA256):
        patch = patch_dir / name
        if hashlib.sha256(patch.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != SERIES_SHA256[name]:
            raise SystemExit(f"Elden patch changed: {name}")
        apply_lf_patch(root, patch)
    shutil.copytree(REPO / "boards/elden", root / "boards/elden")
    (root / "config").mkdir(exist_ok=True)
    shutil.copyfile(REPO / "config/elden_config.toml", root / "config/elden_config.toml")
    shutil.copyfile(HERE / "erhaistatus-source.lock.toml", root / "pins/erhaistatus-source.lock.toml")
    print("Applied all eight upstream-compatible elden patches; copied boards/elden", flush=True)
    for patch in sorted((HERE / "patches").glob("*.patch")):
        print(f"Applying fork build patch: {patch.name}", flush=True)
        apply_lf_patch(root, patch)
    (root / "config").mkdir(exist_ok=True)
    shutil.copyfile(REPO / "config/elden_config.toml", root / "config/elden_config.toml")
    run("git", "-C", root, "add", "-A")
    run("git", "-C", root, "-c", "user.name=Source Audit", "-c", "user.email=source-audit@invalid",
        "commit", "-q", "-m", "source-only Actions staging: elden patches and build profile")
    return root


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--archive", type=Path, help="pre-downloaded source tar.gz; SHA-256 is checked")
    args = parser.parse_args()
    print(prepare(args.destination, args.archive))
    return 0


if __name__ == "__main__":
    sys.exit(main())
