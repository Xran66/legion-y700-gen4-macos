#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Private, encrypted, per-device input handoff for the all-source elden Actions build.

This tool runs on the OWNER's computer, never on arbitrary GitHub-hosted runners. It reads
only the missing / different TB322FC runtime inputs via root ADB, in memory. Plaintext
bytes are not written to disk. The output is an age-encrypted directory outside the Git
tree, an identifier-free provenance record, and an X25519 private key that stays local.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib

REPO = Path(__file__).resolve().parents[2]
REQUIREMENTS = Path(__file__).resolve().parent / "requirements.json"
DEFAULT_VAULT = REPO.parent / "elden-private"
KEY_FILE = "firmware-identity.txt"
PUBLIC_FILE = "firmware-recipient.txt"
MANIFEST = "firmware-manifest.json"
PIN_OVERLAY = "device-pins.toml"
BLOB_DIR = "inputs"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SHA256 = re.compile(r"^([0-9a-f]{64})  (.+)$")
UNSAFE_PROP = re.compile(r"[\r\n\x00]")
IDENTIFIER_PROPERTY = re.compile(r"(serial|imei|meid|mac|android_id|gsf|boot_id|uuid)", re.I)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_requirements() -> dict:
    data = json.loads(REQUIREMENTS.read_text(encoding="utf-8"))
    assert data["schema"] == 1 and len(data["files"]) == 10
    seen = set()
    for item in data["files"]:
        target = item["target"]
        if item["name"] in seen or not target.startswith("firmware/vendor/"):
            raise ValueError("invalid firmware requirement manifest")
        if Path(target).name != item["name"] or item["device_group"] not in ("vendor", "wifi"):
            raise ValueError(f"unsafe firmware name or group: {item}")
        if not HEX64.fullmatch(load_pins()["firmware"][item["pin_key"]]):
            raise ValueError(f"invalid repository hash pin: {item['pin_key']}")
        seen.add(item["name"])
    return data


def load_pins() -> dict:
    return tomllib.loads((REPO / "config/elden_config.toml").read_text(encoding="utf-8"))


def age_encrypt(plain: bytes, recipient: str) -> bytes:
    import pyrage
    if not recipient.startswith("age1"):
        raise ValueError("invalid age recipient")
    return pyrage.encrypt(plain, [pyrage.x25519.Recipient.from_str(recipient)])


def age_decrypt(cipher: bytes, identity: str) -> bytes:
    import pyrage
    return pyrage.decrypt(cipher, [pyrage.x25519.Identity.from_str(identity)])


def initialize(vault: Path) -> None:
    """Create a fresh X25519 identity. Never automatically overwrite an existing vault."""
    import pyrage
    if vault.exists() and any(vault.iterdir()):
        raise SystemExit(f"Refusing to replace an existing non-empty vault: {vault}")
    vault.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = pyrage.x25519.Identity.generate()
    recipient = str(identity.to_public())
    key = str(identity) + "\n"
    (vault / KEY_FILE).write_text(key, encoding="ascii", newline="\n")
    (vault / PUBLIC_FILE).write_text(recipient + "\n", encoding="ascii", newline="\n")
    (vault / MANIFEST).write_text(json.dumps({"versions": {}, "files": {}}, indent=2) + "\n", encoding="utf-8")
    for path, mode in ((vault, 0o700), (vault / KEY_FILE, 0o600), (vault / PUBLIC_FILE, 0o644)):
        try:
            path.chmod(mode)
        except OSError:
            pass
    print(f"Created private vault: {vault}")
    print("Keep firmware-identity.txt offline. Do not put either file in Git, Actions secrets, logs or chat.")


def overlay_header() -> str:
    return (
        "# SPDX-License-Identifier: BSD-2-Clause-Patent\n"
        "# Generated from this device's owner-approved encrypted manifest; never commit this file.\n"
        "# Build-time SHA-256 certificates for the local source build, not upstream OnePlus pins.\n"
        "[firmware]\n"
    )


def adb(*args: str, text: bool = True) -> str | bytes:
    cmd = ["adb", *args]
    result = subprocess.run(cmd, capture_output=True, text=not text)
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace") if not text else result.stderr
        raise SystemExit(f"ADB failed ({' '.join(args[:2])}): {detail.strip()}")
    return result.stdout


def shell(script: str) -> str:
    return str(adb("shell", script)).strip()


def require_twrp() -> None:
    boot = shell("getprop ro.bootmode; getprop ro.product.device; getprop ro.product.model")
    values = [x.strip() for x in boot.splitlines() if x.strip()]
    if not any(x in ("recovery", "twrp") for x in values) or "TB322FC" not in values:
        raise SystemExit("REFUSING: expected TB322FC in TWRP recovery mode (booted Android is not touched).")
    identity = shell("id -u; id -Z")
    if not identity.startswith("0") or "u:r:su:" not in identity:
        raise SystemExit("REFUSING: TWRP ADB shell is not in the root (su) SELinux domain.")


def properties(names: tuple[str, ...]) -> dict[str, str]:
    output = {}
    for name in names:
        if IDENTIFIER_PROPERTY.search(name):
            raise ValueError("device identifiers are not allowed in the provenance record")
        value = shell(f"getprop '{name}'")
        if not UNSAFE_PROP.search(value) and len(value) <= 256:
            output[name] = value
    return output


def provenance() -> dict:
    return {
        "schema": 1,
        "created_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "properties": properties((
            "ro.product.device", "ro.product.model", "ro.build.display.id",
            "ro.vendor.build.fingerprint", "ro.boot.slot_suffix", "ro.build.version.security_patch",
        )),
        "note": "TWRP properties may describe the recovery environment and do not certify a stock ZUXOS version. "
                "Each selected input is bound to the SHA-256 recorded in files.",
    }


def list_candidates(req: dict) -> dict[str, dict]:
    """Return only the known candidate names. Do not search unrelated vendor data."""
    result = {}
    vendor_names = " ".join(f["name"] for f in req["files"] if f["device_group"] == "vendor")
    wifi_names = " ".join(f["name"] for f in req["files"] if f["device_group"] == "wifi")
    vendor_script = (
        "for s in a b; do d=/tmp/elden-fw-vendor-$s; mkdir -p \"$d\" || continue; "
        "if mountpoint -q \"$d\" || mount -t ext4 -o ro,noload,norecovery /dev/block/mapper/vendor$s \"$d\"; then "
        "for n in " + vendor_names + "; do sha256sum \"$d/firmware/$n\" 2>/dev/null || true; done; "
        "umount \"$d\" 2>/dev/null || true; fi; rmdir \"$d\" 2>/dev/null || true; done"
    )
    # TWRP mounts the readable modem image here. Do not duplicate hashes for symlinked alternate slots.
    wifi_script = (
        "d=/firmware/image/peach; for n in " + wifi_names + "; do "
        "sha256sum \"$d/$n\" 2>/dev/null || true; done"
    )
    for group, out in (("vendor", shell(vendor_script)), ("wifi", shell(wifi_script))):
        for line in out.splitlines():
            match = SHA256.fullmatch(line.strip())
            if not match:
                continue
            digest, path = match.groups()
            if group == "vendor":
                vendor_match = re.fullmatch(r"/tmp/elden-fw-vendor-([ab])/firmware/[^/]+", path)
                if not vendor_match:
                    raise SystemExit("REFUSING: vendor lookup returned an unexpected path")
                slot = vendor_match.group(1)
                key = "vendor_" + slot
                source = f"vendor_{slot}:/firmware/{Path(path).name}"
            else:
                if path != f"/firmware/image/peach/{Path(path).name}":
                    raise SystemExit("REFUSING: Wi-Fi lookup returned an unexpected path")
                key = "modem_b"
                source = f"modem_b:/firmware/image/peach/{Path(path).name}"
            result[f"{key}:{Path(path).name}"] = {"sha256": digest, "source": source}
    return result


def select_inputs(req: dict, observed: dict[str, dict]) -> tuple[dict, list]:
    """Choose the evidence set; mismatch is a decision for the owner, not a silent replacement."""
    records = {}
    accepted = []
    for item in sorted(req["files"], key=lambda f: f["rank"]):
        name = item["name"]
        choices = [v for k, v in observed.items() if Path(k.split(":", 1)[1]).name == name]
        choices.sort(key=lambda v: v["source"])
        if not choices:
            records[item["target"]] = {"name": name, "status": "missing"}
            print(f"MISSING  {name}")
            continue
        print(f"OBSERVED {name} -> {item['target']}")
        for index, value in enumerate(choices, 1):
            print(f"  [{index}] {value['sha256']}  {value['source']}")
        if not sys.stdin.isatty():
            raise SystemExit("Interactive authorization required; refusing to choose firmware non-interactively.")
        while True:
            answer = input(f"Select {name} [1-{len(choices)}], or skip: ").strip()
            if answer.lower() in ("s", "skip", ""):
                break
            if answer.isdigit() and 1 <= int(answer) <= len(choices):
                # The device-side read is checked again against this declared byte
                # count and the observed digest before any vault byte is written.
                chosen = dict(choices[int(answer) - 1], bytes=item["expected_bytes"])
                records[item["target"]] = {"name": name, "bytes": item["expected_bytes"], "sha256": chosen["sha256"], "source": chosen["source"]}
                accepted.append((item, chosen))
                break
    return records, accepted


def read_plaintext(item: dict, choice: dict, req: dict) -> bytes:
    """Re-read the authorized candidate and check that it is the exact bytes that were selected."""
    if int(choice.get("bytes", -1)) != item["expected_bytes"]:
        raise SystemExit(f"REFUSING: {item['name']} size does not match {req['board']} requirement")
    src = choice["source"]
    valid_vendor = {f"vendor_{slot}:/firmware/{item['name']}" for slot in "ab"}
    valid_wifi = {f"modem_{slot}:/firmware/image/peach/{item['name']}" for slot in "ab"}
    if src not in (valid_vendor if item["device_group"] == "vendor" else valid_wifi):
        raise SystemExit(f"REFUSING: source is not the approved mount path for {item['name']}")
    if item["device_group"] == "vendor":
        slot = src.split(":", 1)[0][-1]
        path = f"/tmp/elden-fw-vendor-{slot}/firmware/{item['name']}"
        script = (
            f"d=/tmp/elden-fw-vendor-{slot}; mkdir -p \"$d\" || exit 1; "
            f"if ! mountpoint -q \"$d\"; then mount -t ext4 -o ro,noload,norecovery /dev/block/mapper/vendor{slot} \"$d\" || exit 1; fi; "
            f"cat '{path}'"
        )
        try:
            data = bytes(adb("exec-out", script, text=False))
        finally:
            shell(f"umount /tmp/elden-fw-vendor-{slot} 2>/dev/null || true; rmdir /tmp/elden-fw-vendor-{slot} 2>/dev/null || true")
    else:
        slot = src.split(":", 1)[0][-1]
        if slot != "b":
            raise SystemExit("REFUSING: this TWRP session exposes the active modem at modem_b only")
        data = bytes(adb("exec-out", f"cat '/firmware/image/peach/{item['name']}'", text=False))
    if len(data) != item["expected_bytes"] or sha256(data) != choice["sha256"]:
        raise SystemExit(f"REFUSING: {item['name']} changed or is incomplete during the read; vault not written")
    return data


def collect(vault: Path, propose_only: bool) -> None:
    if not (vault / KEY_FILE).is_file() or not (vault / PUBLIC_FILE).is_file():
        raise SystemExit(f"Initialize the vault first or choose its --vault directory: {vault}")
    recipient = (vault / PUBLIC_FILE).read_text(encoding="ascii").strip()
    if not recipient.startswith("age1"):
        raise SystemExit("Missing/invalid age recipient in private vault")
    req = load_requirements()
    require_twrp()
    print("Read-only ADB/TWRP collection. Only missing/different inputs listed in requirements.json are read.")
    print("The selected plaintext is held in RAM only, then encrypted directly into the private vault.")
    observed = list_candidates(req)
    if propose_only:
        for item in sorted(req["files"], key=lambda f: f["rank"]):
            choices = [v for k, v in observed.items() if Path(k.split(":", 1)[1]).name == item["name"]]
            print(f"{item['role']}: {item['name']} -> {item['target']}")
            for value in sorted(choices, key=lambda x: x["source"]):
                print(f"  {value['sha256']}  {value['source']}")
        return
    records, accepted = select_inputs(req, observed)
    if len(accepted) != len(records):
        raise SystemExit("REFUSING: every one of the 10 requirements must have an explicitly selected input.")
    # Provenance is assembled before writing accepted ciphertext.
    prov = provenance()
    manifest = {
        "schema": 1, "board": req["board"], "profile": req["profile"],
        "source_baseline": req["source_baseline"], "provenance": prov, "files": {},
    }
    blob_dir = vault / BLOB_DIR
    blob_dir.mkdir(exist_ok=True)
    # Plaintext only exists in RAM. No content is printed in logs.
    for item, chosen in accepted:
        plain = read_plaintext(item, chosen, req)
        name = item["name"]
        ciphertext = age_encrypt(plain, recipient)
        if age_decrypt(ciphertext, (vault / KEY_FILE).read_text(encoding="ascii").strip()) != plain:
            raise SystemExit("Age round-trip check failed; collection aborted")
        del plain
        target = blob_dir / safe_blob_name(name)
        staged = blob_dir / (safe_blob_name(name) + ".partial")
        staged.write_bytes(ciphertext)
        staged.replace(target)
        manifest["files"][item["target"]] = {
            "name": name, "bytes": item["expected_bytes"], "sha256": chosen["sha256"],
            "ciphertext": f"{BLOB_DIR}/{target.name}", "ciphertext_sha256": sha256(ciphertext),
            "source": chosen["source"],
    }
    (vault / MANIFEST).write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (vault / PIN_OVERLAY).write_text(render_overlay(req, manifest), encoding="utf-8")
    print(f"Saved {len(accepted)} age ciphertexts + manifest + pin overlay in {vault}; no plaintext file was created.")


def safe_blob_name(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name.startswith("."):
        raise ValueError("unsafe input filename")
    return name


def render_overlay(req: dict, manifest: dict) -> str:
    """Render only hashes into a local TOML overlay. Build inputs themselves stay in ciphertexts."""
    text = overlay_header()
    for item in sorted(req["files"], key=lambda f: f["rank"]):
        rec = manifest["files"][item["target"]]
        if rec["name"] != item["name"] or rec["bytes"] != item["expected_bytes"]:
            raise ValueError(f"manifest does not match {item['name']} requirement")
        digest = rec["sha256"]
        if not HEX64.fullmatch(digest):
            raise ValueError(f"invalid selected digest for {item['name']}")
        text += f'{item["pin_key"]} = "{digest}"\n'
    return text


def verify_vault(vault: Path, with_private: bool) -> None:
    manifest = json.loads((vault / MANIFEST).read_text(encoding="utf-8"))
    req = load_requirements()
    identity = (vault / KEY_FILE).read_text(encoding="ascii").strip() if with_private else None
    expected = {item["target"]: item for item in req["files"]}
    if set(manifest["files"]) != set(expected):
        raise SystemExit("Vault does not contain exactly the ten inputs required by the selected profile.")
    for target, item in expected.items():
        rec = manifest["files"][target]
        blob = vault / rec["ciphertext"]
        if rec["name"] != item["name"] or rec["bytes"] != item["expected_bytes"]:
            raise SystemExit(f"Invalid pin provenance for {rec['name']}")
        if sha256(blob.read_bytes()) != rec["ciphertext_sha256"]:
            raise SystemExit("Ciphertext SHA-256 mismatch")
        if with_private:
            plain = age_decrypt(blob.read_bytes(), identity)
            if len(plain) != item["expected_bytes"] or sha256(plain) != rec["sha256"]:
                raise SystemExit(f"Decrypted input does not match its manifest: {rec['name']}")
    print(f"Verified {len(expected)} encrypted inputs" + (", decrypted in RAM and hash-verified" if with_private else ", ciphertext hashes only"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create a new encrypted private vault outside the repository")
    sub.add_parser("probe", help="show missing/observed device hashes read-only; no write or selection")
    sub.add_parser("collect", help="explicitly select and age-encrypt required inputs from TWRP")
    ver = sub.add_parser("verify", help="check private vault integrity")
    ver.add_argument("--private", action="store_true", help="also decrypt in RAM and verify selected input hash")
    args = parser.parse_args()
    vault = args.vault.resolve()
    if args.command == "init":
        initialize(vault)
    elif args.command == "collect":
        collect(vault, False)
    elif args.command == "probe":
        require_twrp()
        print("Read-only TWRP probe (hashes only; no collection).")
        collect(vault, True)
    elif args.command == "verify":
        verify_vault(vault, args.private)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
