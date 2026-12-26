#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Decrypt owner-selected device inputs into a throwaway source tree and bind all build pins.

Run on the private builder, never on a public runner. The private age identity and plaintext
remain outside the repository. Every path is fixed by requirements.json; no path comes from
the manifest. This is not a general-purpose TOML editor: it changes only exact pin entries.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tomllib

HERE = Path(__file__).resolve().parent
REQUIREMENTS = HERE / "requirements.json"


def load_req() -> dict:
    data = json.loads(REQUIREMENTS.read_text(encoding="utf-8"))
    assert data["schema"] == 1 and len(data["files"]) == 10
    return data


def replace_once(text: str, old: str, new: str, context: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"expected exactly one {old[:70]!r} in {context}, got {text.count(old)}")
    return text.replace(old, new, 1)


def replace_sha_in_block(text: str, block_prefix: str, marker: str, marker_value: str, key: str, new_sha: str,
                         context: str, *, require_board: str | None = None) -> str:
    """Replace SHA-256 in the one [[file]] block with matching path/name (and board where needed)."""
    blocks = text.split(block_prefix)
    matches = []
    for i, block in enumerate(blocks[1:], 1):
        if re.search(rf'(?m)^{re.escape(marker)}\s*=\s*"{re.escape(marker_value)}"\s*$', block) and (
                require_board is None or re.search(rf'(?m)^board\s*=\s*"{re.escape(require_board)}"\s*$', block)):
            matches.append(i)
    if len(matches) != 1:
        raise ValueError(f"{context}: expected one block with {marker}={marker_value!r}, got {len(matches)}")
    i = matches[0]
    block = blocks[i]
    if len(re.findall(rf'(?m)^{re.escape(key)}\s*=\s*"[0-9a-f]{{64}}"', block)) != 1:
        raise ValueError(f"{context}: missing {key} for {marker_value}")
    blocks[i] = re.sub(rf'(?m)^{re.escape(key)}\s*=\s*"[0-9a-f]{{64}}"', f'{key} = "{new_sha}"', block, count=1)
    return block_prefix.join(blocks)


def patch_repo_pins(root: Path, files: dict[str, dict]) -> None:
    """Update exact source manifests, never replacing the OnePlus denylist hashes."""
    by_name = {v["name"]: v for v in files.values()}
    # 1. elden_config.toml is the release verifier's pin source.
    config_path = root / "config/elden_config.toml"
    text = config_path.read_text(encoding="utf-8")
    req = load_req()
    for item in req["files"]:
        selected = files[item["target"]]["sha256"]
        text = re.sub(rf'(?m)^({re.escape(item["pin_key"])}\s*=\s*)"[0-9a-f]{{64}}"',
                      lambda m: f'{m.group(1)}"{selected}"', text, count=1)
    cfg = tomllib.loads(text)
    for item in req["files"]:
        if cfg["firmware"][item["pin_key"]] != files[item["target"]]["sha256"]:
            raise ValueError(f"config pin patch did not take: {item['pin_key']}")
    config_path.write_text(text, encoding="utf-8")

    # 2. vendor-firmware.lock.toml: build-time GPU video and touch staging.
    lock_path = root / "pins/vendor-firmware.lock.toml"
    text = lock_path.read_text(encoding="utf-8")
    vendor_lock_names = {
        "gen80000_zap.mbn": None,
        "vpu35_4v.mbn": "Sm8750Video-elden/vpu35_4v.mbn",
        "novatek_ts_csot_3k_fw.bin": "novatek/novatek_ts_csot_3k_fw.bin",
        "amss20.bin": "WCN7860/amss20.bin",
        "phy_ucode20.elf": "WCN7860/phy_ucode20.elf",
        "aux_ucode20.elf": "WCN7860/aux_ucode20.elf",
        "bdwlan.elf": "WCN7860/bdwlan.elf",
        "regdb.bin": "WCN7860/regdb.bin",
        "qdss_trace_config_v2.cfg": "WCN7860/qdss_trace_config_v2.cfg",
    }
    for name, member in vendor_lock_names.items():
        if member is None:
            # GPU ZAP's source pin lives in StockFirmware.h, not in vendor-firmware.lock.toml.
            continue
        text = replace_sha_in_block(text, "[[file]]", "path", member, "sha256",
                                   by_name[name]["sha256"], "pins/vendor-firmware.lock.toml")
    lock_path.write_text(text, encoding="utf-8")
    parsed = tomllib.loads(text)
    for name, member in vendor_lock_names.items():
        if member is not None:
            rec, = [x for x in parsed["file"] if x["path"] == member]
            if rec["size"] != by_name[name]["bytes"] or rec["sha256"] != by_name[name]["sha256"]:
                raise ValueError(f"vendor lock mismatch for {name}")

    # 3. audio.lock.toml: the board-scoped elden AW88461 pin used by aw-profile.py.
    audio_path = root / "pins/audio.lock.toml"
    text = audio_path.read_text(encoding="utf-8")
    text = replace_sha_in_block(text, "[[file]]", "name", "aw882xx_acf.bin", "sha256",
                               by_name["aw882xx_acf.bin"]["sha256"], "pins/audio.lock.toml", require_board="elden")
    audio_path.write_text(text, encoding="utf-8")
    # The old board-scoped record must not be chosen by aw-profile.py.
    entries = [x for x in tomllib.loads(text)["file"] if x.get("board") == "elden"]
    assert len(entries) == 1 and entries[0]["name"] == "aw882xx_acf.bin"
    assert entries[0]["sha256"] == by_name["aw882xx_acf.bin"]["sha256"]

    # 4. boards/erhai/board.toml (the patched shared board): all six WCN pins and the SBL digest.
    board_path = root / "boards/erhai/board.toml"
    text = board_path.read_text(encoding="utf-8")
    for name in ("amss20.bin", "phy_ucode20.elf", "aux_ucode20.elf", "bdwlan.elf", "regdb.bin", "qdss_trace_config_v2.cfg"):
        selected = by_name[name]
        text = replace_sha_in_block(text, "[[wifi.firmware]]", "name", name, "sha256",
                                   selected["sha256"], "boards/erhai/board.toml")
        if name == "amss20.bin":
            # The WCN firmware's loader is the first 512 KiB; WifiHw.h gets this digest via board-header.py.
            plain = Path(selected["plain"]) if "plain" in selected else None
            if plain is not None:
                sbl = hashlib.sha256(plain.read_bytes()[:512 * 1024]).hexdigest()
                text = replace_sha_in_block(text, "[[wifi.firmware]]", "name", name, "sbl_sha256",
                                           sbl, "boards/erhai/board.toml")
                selected["sbl_sha256"] = sbl
    board_path.write_text(text, encoding="utf-8")
    wifi = tomllib.loads(text)["wifi"]["firmware"]
    for name in ("amss20.bin", "phy_ucode20.elf", "aux_ucode20.elf", "bdwlan.elf", "regdb.bin", "qdss_trace_config_v2.cfg"):
        rec, = [x for x in wifi if x["name"] == name]
        if rec["sha256"] != by_name[name]["sha256"] or rec["size"] != by_name[name]["bytes"]:
            raise ValueError(f"board wifi pin mismatch for {name}")

    # 5. StockFirmware.h: four compiled GPU pins. Only the selected ZAP changes.
    stock = root / "drivers/soc/gpu/erhai/StockFirmware.h"
    text = stock.read_text(encoding="utf-8")
    zap = by_name["gen80000_zap.mbn"]
    octets = ", ".join(f"0x{x:02x}" for x in bytes.fromhex(zap["sha256"]))
    pattern = r'(\{"gen80000_zap\.mbn",\s*12088,\s*\{)([^}]*)(\}\})'
    matches = re.findall(pattern, text)
    if len(matches) != 1:
        raise ValueError("StockFirmware.h: exactly one gen80000_zap entry required")
    text = re.sub(pattern, lambda m: m.group(1) + octets + m.group(3), text, count=1)
    stock.write_text(text, encoding="utf-8")

    # 6. Touch's compiled-in digest (not generated from a lock at build time).
    touch = root / "drivers/board/erhai/touch/ErhaiBoard.h"
    text = touch.read_text(encoding="utf-8")
    touch_octets = ", ".join(f"0x{x:02x}" for x in bytes.fromhex(by_name["novatek_ts_csot_3k_fw.bin"]["sha256"]))
    touch_pattern = r'(constexpr uint8_t digest\[\]\s*=\s*\{)([^}]*)(\};)'
    if len(re.findall(touch_pattern, text, re.S)) != 1:
        raise ValueError("ErhaiBoard.h: exactly one digest table required")
    text = re.sub(touch_pattern, lambda m: m.group(1) + "\n    " + touch_octets + "\n" + m.group(3), text, count=1, flags=re.S)
    touch.write_text(text, encoding="utf-8")


def materialize(stage: Path, vault: Path, req: dict) -> dict[str, dict]:
    """Decrypt only the ten known paths into the private staging tree; hash every write."""
    import pyrage
    manifest = json.loads((vault / "firmware-manifest.json").read_text(encoding="utf-8"))
    identity = (vault / "firmware-identity.txt").read_text(encoding="ascii").strip()
    expected = {item["target"]: item for item in req["files"]}
    if set(manifest.get("files", {})) != set(expected):
        raise SystemExit("Vault must contain exactly the ten inputs required by requirements.json")
    result = {}
    for target, item in expected.items():
        rec = manifest["files"][target]
        if rec["name"] != item["name"] or rec["bytes"] != item["expected_bytes"]:
            raise SystemExit(f"Vault metadata does not match requirement: {item['name']}")
        blob = vault / rec["ciphertext"]
        if hashlib.sha256(blob.read_bytes()).hexdigest() != rec["ciphertext_sha256"]:
            raise SystemExit(f"Ciphertext checksum mismatch: {item['name']}")
        inline = pyrage.decrypt(blob.read_bytes(), [pyrage.x25519.Identity.from_str(identity)])
        if len(inline) != item["expected_bytes"] or hashlib.sha256(inline).hexdigest() != rec["sha256"]:
            raise SystemExit(f"Decrypted firmware does not match its owner-selected manifest: {item['name']}")
        dest = stage / item["target"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Replace atomically only after verification. This is the throwaway private source tree.
        temporary = dest.with_name(dest.name + ".private-partial")
        temporary.write_bytes(inline)
        temporary.replace(dest)
        result[target] = {"name": item["name"], "sha256": rec["sha256"], "bytes": len(inline), "plain": str(dest)}
        del inline
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True, help="throwaway upstream source tree outside the fork")
    parser.add_argument("--vault", type=Path, required=True, help="local private age vault transferred only to this host")
    parser.add_argument("--pins-only", action="store_true", help="do not decrypt binaries; only re-pin a stage using vault metadata")
    args = parser.parse_args()
    stage, vault = args.stage.resolve(), args.vault.resolve()
    repo = HERE.parents[1].resolve()
    if stage == repo or stage.is_relative_to(repo):
        raise SystemExit("Refusing: firmware must not be decrypted inside the fork checkout")
    req = load_req()
    manifest = json.loads((vault / "firmware-manifest.json").read_text(encoding="utf-8"))
    if args.pins_only:
        for item in req["files"]:
            rec = manifest["files"][item["target"]]
            actual = stage / item["target"]
            if not actual.is_file() or hashlib.sha256(actual.read_bytes()).hexdigest() != rec["sha256"]:
                raise SystemExit(f"--pins-only: input missing or not the selected one: {item['name']}")
        records = {t: {"name": r["name"], "sha256": r["sha256"], "bytes": r["bytes"]} for t, r in manifest["files"].items()}
    else:
        records = materialize(stage, vault, req)
    patch_repo_pins(stage, records)
    for path in ("config/elden_config.toml", "boards/erhai/board.toml", "boards/elden/board.toml",
                 "pins/vendor-firmware.lock.toml", "pins/audio.lock.toml"):
        tomllib.loads((stage / path).read_text(encoding="utf-8"))
    print(f"Applied {len(records)} owner-selected firmware inputs and updated all exact source pins.")
    print("The old OnePlus ban pins were left untouched. No input bytes or private key were printed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
