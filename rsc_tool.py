#!/usr/bin/env python3
"""
Unpack, inspect, verify, and repack iGPSPORT BSC300T `.rsc` firmware packages.

Zero external dependencies (Python 3 standard library only; macOS/Linux/Windows).

Examples:
  python3 rsc_tool.py info BSC300T_v1.39.rsc
  python3 rsc_tool.py verify BSC300T_v1.39.rsc
  python3 rsc_tool.py unpack BSC300T_v1.39.rsc -o extracted/
  python3 rsc_tool.py repack BSC300T_v1.39.rsc BSC300T_v1.39_custom.rsc \\
      --replace BSC300T_APP.bin=extracted/BSC300T_APP_custom.bin
"""

import argparse
import hashlib
import os
import re
import struct
import sys

KEY_MASK = b"220222"


def unpack_rsc(rsc_bytes):
    """Verify checksum and decrypt an iGPSPORT BSC300T `HD` `.rsc` package."""
    if len(rsc_bytes) < 16 or rsc_bytes[:2] != b"HD":
        raise ValueError(f"Not a BSC300T HD .rsc package (magic={rsc_bytes[:4]!r})")

    hdr_total = struct.unpack("<H", rsc_bytes[2:4])[0]
    if rsc_bytes[4:6] != b"CK":
        raise ValueError("Missing CK checksum tag")
    ck = struct.unpack("<I", rsc_bytes[6:10])[0]
    actual_ck = sum(rsc_bytes[10:]) & 0xFFFFFFFF
    if actual_ck != ck:
        raise ValueError(f"CK checksum mismatch: header=0x{ck:08x}, computed=0x{actual_ck:08x}")

    pos = 10
    if rsc_bytes[pos : pos + 2] != b"OS":
        raise ValueError(f"Missing OS tag at 0x{pos:x}")
    os_len = struct.unpack("<H", rsc_bytes[pos + 2 : pos + 4])[0]
    raw_os = rsc_bytes[pos + 4 : pos + 4 + os_len]
    pos += 4 + os_len

    if rsc_bytes[pos : pos + 2] != b"SC":
        raise ValueError(f"Missing SC tag at 0x{pos:x}")
    sc_len = struct.unpack("<H", rsc_bytes[pos + 2 : pos + 4])[0]
    raw_sc = rsc_bytes[pos + 4 : pos + 4 + sc_len]
    pos += 4 + sc_len

    header_after_ck = rsc_bytes[10:pos]  # verbatim OS + SC TLV blocks
    os_key = bytes(raw_os[i] ^ KEY_MASK[i % 6] for i in range(os_len))
    sc_key = bytes((raw_sc[i] ^ KEY_MASK[(os_len + i) % 6]) & 7 for i in range(sc_len))

    pay = rsc_bytes[pos:]
    dec = bytearray(len(pay))
    for i, b in enumerate(pay):
        r = sc_key[i % sc_len]
        dec[i] = (((b >> r) | (b << (8 - r))) & 0xFF) ^ os_key[i % os_len]
    dec = bytes(dec)

    if dec[:2] != b"PT":
        raise ValueError(f"Missing PT archive header after decryption (got {dec[:4]!r})")
    pt_len = struct.unpack("<H", dec[2:4])[0]
    pt_path = dec[4 : 4 + pt_len]
    p = 4 + pt_len

    entries = []
    while dec[p : p + 2] == b"NM":
        nlen = struct.unpack("<H", dec[p + 2 : p + 4])[0]
        name = dec[p + 4 : p + 4 + nlen].decode("ascii")
        p += 4 + nlen
        if dec[p : p + 2] != b"AD":
            raise ValueError(f"Missing AD offset tag after entry {name!r}")
        end_off = struct.unpack("<I", dec[p + 2 : p + 6])[0]
        p += 6
        entries.append((name, end_off))

    data_base = p
    if pos + data_base != hdr_total:
        raise ValueError(f"HD header length mismatch: outer+inner={pos + data_base}, HD={hdr_total}")

    files = []
    prev = 0
    for name, end_off in entries:
        if end_off < prev or data_base + end_off > len(dec):
            raise ValueError(f"Invalid AD range for {name!r}: {prev}..{end_off}")
        files.append((name, dec[data_base + prev : data_base + end_off]))
        prev = end_off

    if data_base + prev != len(dec):
        raise ValueError(f"Trailing bytes in payload: accounted={data_base + prev}, total={len(dec)}")

    return {
        "hdr_total": hdr_total,
        "ck": ck,
        "header_after_ck": header_after_ck,
        "os_key": os_key,
        "sc_key": sc_key,
        "pt_path": pt_path,
        "files": files,
    }


def pack_rsc(meta, files):
    """Encrypt and package entries into a valid BSC300T `HD` `.rsc` container."""
    inner = bytearray()
    inner.extend(b"PT")
    inner.extend(struct.pack("<H", len(meta["pt_path"])))
    inner.extend(meta["pt_path"])

    cum = 0
    for name, blob in files:
        nb = name.encode("ascii")
        cum += len(blob)
        inner.extend(b"NM")
        inner.extend(struct.pack("<H", len(nb)))
        inner.extend(nb)
        inner.extend(b"AD")
        inner.extend(struct.pack("<I", cum))
    inner_hdr_len = len(inner)

    for _, blob in files:
        inner.extend(blob)

    os_key = meta["os_key"]
    sc_key = meta["sc_key"]
    os_len = len(os_key)
    sc_len = len(sc_key)

    enc = bytearray(len(inner))
    for i, b in enumerate(inner):
        x = b ^ os_key[i % os_len]
        r = sc_key[i % sc_len]
        enc[i] = ((x << r) | (x >> (8 - r))) & 0xFF

    body = meta["header_after_ck"] + bytes(enc)
    ck = sum(body) & 0xFFFFFFFF
    hdr_total = 10 + len(meta["header_after_ck"]) + inner_hdr_len
    if hdr_total > 0xFFFF:
        raise ValueError(f"Header length overflow: {hdr_total}")
    return b"HD" + struct.pack("<H", hdr_total) + b"CK" + struct.pack("<I", ck) + body


def detect_fw_version(app_bytes, fallback_name=""):
    """Extract short firmware version tag (e.g. 'v1.39') from BSC300T_APP.bin."""
    m = re.search(rb"\bV(\d+\.\d+)(?:-[a-zA-Z0-9]+)?\x00", app_bytes)
    if m:
        return "v" + m.group(1).decode("ascii")
    m2 = re.search(r"(\d+\.\d+)", os.path.basename(fallback_name))
    return "v" + m2.group(1) if m2 else "unknown"


def detect_fw_details(app_bytes):
    """Extract full version string and build date(s) from an ARM firmware image."""
    ver_m = re.search(rb"\b(V\d+\.\d+(?:-[a-zA-Z0-9]+)?)\x00", app_bytes)
    ver = ver_m.group(1).decode("ascii") if ver_m else None
    dates = sorted(
        set(
            m.group().decode("ascii")
            for m in re.finditer(rb"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+202\d\b", app_bytes)
        )
    )
    sp, rst = struct.unpack_from("<II", app_bytes, 0) if len(app_bytes) >= 8 else (0, 0)
    return {"version": ver, "build_dates": dates, "sp": sp, "reset_handler": rst}


def cmd_info(args):
    raw = open(args.rsc, "rb").read()
    meta = unpack_rsc(raw)
    print(f"File       : {args.rsc}")
    print(f"Size       : {len(raw):,} bytes (0x{len(raw):x})")
    print(f"SHA-256    : {hashlib.sha256(raw).hexdigest()}")
    print(
        f"Header     : HD total_hdr={meta['hdr_total']} (0x{meta['hdr_total']:x}), "
        f"CK=0x{meta['ck']:08x} [OK], OS={len(meta['os_key'])}B, SC={len(meta['sc_key'])}B"
    )
    print(f"Target path: {meta['pt_path'].decode('ascii', 'replace') or '(root of 1:/)'}")
    print(f"Entries ({len(meta['files'])}):")
    for name, blob in meta["files"]:
        sha = hashlib.sha256(blob).hexdigest()[:16]
        print(f"  - {name:20s}  {len(blob):10,d} B (0x{len(blob):06x})  sha256={sha}...")
        if name.endswith(".cfg"):
            print(f"      text   : {blob.decode('ascii', 'replace').strip()}")
        elif name.endswith(".bin") and len(blob) >= 64:
            info = detect_fw_details(blob)
            parts = [f"SP=0x{info['sp']:08x}", f"RST=0x{info['reset_handler']:08x}"]
            if info["version"]:
                parts.append(f"ver={info['version']}")
            if info["build_dates"]:
                parts.append(f"dates={', '.join(info['build_dates'])}")
            print(f"      image  : {' | '.join(parts)}")


def cmd_verify(args):
    raw = open(args.rsc, "rb").read()
    meta = unpack_rsc(raw)
    repacked = pack_rsc(meta, meta["files"])
    if repacked != raw:
        print("FAIL: Round-trip repack does not match original byte-for-byte!", file=sys.stderr)
        sys.exit(1)
    print(f"OK: {args.rsc} verified (CK=0x{meta['ck']:08x}, {len(meta['files'])} entries, bit-exact round-trip across {len(raw):,} bytes)")


def cmd_unpack(args):
    raw = open(args.rsc, "rb").read()
    meta = unpack_rsc(raw)
    os.makedirs(args.out, exist_ok=True)
    for name, blob in meta["files"]:
        if os.path.basename(name) != name or name in ("", ".", ".."):
            raise ValueError(f"Refusing unsafe archive entry name: {name!r}")
        out_path = os.path.join(args.out, name)
        with open(out_path, "wb") as f:
            f.write(blob)
        print(f"Extracted {out_path} ({len(blob):,} bytes)")


def cmd_repack(args):
    tpl_path = os.path.abspath(args.template)
    out_path = os.path.abspath(args.output)
    if tpl_path == out_path:
        raise ValueError("Refusing to overwrite template .rsc in place; choose a different output path.")

    raw = open(tpl_path, "rb").read()
    meta = unpack_rsc(raw)

    # Mandatory bit-exact self-test on unmodified template first
    if pack_rsc(meta, meta["files"]) != raw:
        raise RuntimeError("Bit-exact round-trip check failed on template .rsc")

    replacements = {}
    for spec in args.replace or []:
        if "=" not in spec:
            raise ValueError(f"Invalid --replace value {spec!r}; expected ENTRY_NAME=LOCAL_PATH")
        entry_name, local_path = spec.split("=", 1)
        replacements[entry_name] = open(local_path, "rb").read()

    known = {name for name, _ in meta["files"]}
    unknown = set(replacements) - known
    if unknown:
        raise ValueError(f"Unknown entry name(s) for --replace: {sorted(unknown)} (valid: {sorted(known)})")

    new_files = [(name, replacements.get(name, blob)) for name, blob in meta["files"]]
    out_bytes = pack_rsc(meta, new_files)

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(out_bytes)

    # Read back from disk and verify round-trip integrity
    check_meta = unpack_rsc(open(out_path, "rb").read())
    for (n1, b1), (n2, b2) in zip(new_files, check_meta["files"]):
        assert n1 == n2 and b1 == b2
    print(f"Wrote {out_path} ({len(out_bytes):,} bytes, CK=0x{check_meta['ck']:08x}) [verified]")


def main():
    ap = argparse.ArgumentParser(description="Inspect, verify, unpack, and repack iGPSPORT BSC300T .rsc firmware packages")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_info = sub.add_parser("info", help="Show .rsc header, checksum, and embedded file metadata")
    p_info.add_argument("rsc", help="Path to BSC300T .rsc package")
    p_info.set_defaults(func=cmd_info)

    p_ver = sub.add_parser("verify", help="Verify checksum, decryption, and bit-exact round-trip repack")
    p_ver.add_argument("rsc", help="Path to BSC300T .rsc package")
    p_ver.set_defaults(func=cmd_verify)

    p_unp = sub.add_parser("unpack", help="Extract all entries from a .rsc package")
    p_unp.add_argument("rsc", help="Path to BSC300T .rsc package")
    p_unp.add_argument("-o", "--out", default="extracted", help="Output directory (default: ./extracted)")
    p_unp.set_defaults(func=cmd_unpack)

    p_rep = sub.add_parser("repack", help="Repack a .rsc package using a stock template")
    p_rep.add_argument("template", help="Stock .rsc package to use as key/header template")
    p_rep.add_argument("output", help="Output custom .rsc path (must differ from template)")
    p_rep.add_argument(
        "--replace",
        action="append",
        metavar="ENTRY=PATH",
        help="Replace an archive entry (e.g. --replace BSC300T_APP.bin=my_app.bin); repeatable",
    )
    p_rep.set_defaults(func=cmd_repack)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
