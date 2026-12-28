#!/usr/bin/env python3
"""CI patches for Nothing1024/y700-gen3-macos on a 12 GB + 256 GB TB321FU.

Applied to the freshly cloned device repo before build_all.sh runs.

Geometry source of truth: a live GPT read from THIS tablet over firehose/EDL
(`fh_loader --sendxml` of a 6-sector read at LUN0 LBA 0), not the 512 GB defaults
and not the userdata-size shorthand:

    alternate_lba    = 60884991      (backup GPT, i.e. disk last LBA)
    last_usable_lba  = 60884986
    disk             = 60884992 x 4 KiB = 232.26 GiB  (249.4 GB, 256 GB class)
    userdata (sda16) = 3613096 .. 60884986   (57271891 x 4 KiB = 218.475 GiB)

32 GiB carve for sda17, taking the tail of userdata and honouring the
`(first & 255) == 0` 1 MiB alignment that tb321fuLatchUnixnuFirst() enforces:

    raw first        = 60884986 - 8388608 + 1 = 52496379
    aligned first    = (52496379 // 256) * 256 = 52496128   (0x03210700)
    last             = 60884986                             (0x03A107FA)
    blocks           = 8388859  (32.001 GiB)
    userdata shrinks to 3613096 .. 52496127 (186.474 GiB)

ARM encoding of the new first LBA, for the gate1 instruction assertions:
    mov  w8, #1792        (0x0700)
    movk w8, #801, lsl 16 (0x0321)
"""
import os
import re
import sys

W = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
DEV = os.path.join(W, "y700-gen3-macos")

# ---------------------------------------------------------------- vendor blobs
# name -> (sha256, bytes) measured on a ZUXOS 1.1.10.138 12+256 TB321FU.
ACTUAL = {
    "staged/adreno/a750_sqe.fw": ("a739a1ef14e4418c5a1f1e1da444deb71aeeb4a31370ab41a4dddf378ab5683d", 85044),
    "staged/adreno/a750_zap.mbn": ("81aa0c0306c724177f209de1cb26bfb755b47973a1a43703d583618bb1267169", 12088),
    "staged/novatek/novatek_ts_boe_fw.bin": ("3be605c63988ab49e5896107f28097e4ef2132527097a71a6b034ae72cd38d9c", 196608),
    "staged/novatek/novatek_ts_csot_fw.bin": ("d668c0cdc69dccb007db8eab4a70ff003fb0e400284760731edd5b737203f5d5", 196608),
    "staged/vpu/vpu33_4v.mbn": ("06b5309d138ebde87917a7c4b590a537ff1b5660ba521e874995443026b1d6d0", 2339528),
    "staged/wcn7850/Data20.msc": ("27a99ffef54d3af5958441c54ff27a2db29d38c6403b9f4505c4e8fa2eb54967", 1274052),
    "staged/wcn7850/amss20.bin": ("b96b0b22a03d5f4157184b9ec3b7c2ebdf6e8027f95ebce550bc7758f0cb31e0", 6422592),
}
ACTUAL.update({
    "staged/wcn7850/bdwlan_prc_kirby.elf": ("51cf071cb73ed722bf9efea81d21e0270846eb65d6d57cd129ccbfab8cabeb27", 88860),
    "staged/wcn7850/phy_ucode20.elf": ("7f269130c3d0a209e5c51f54c3bf40062e582d72242bc99dc73d45f1475ca270", 299660),
    "staged/wcn7850/regdb.bin": ("84b55a5691d02b78b96face90b2ba69718a2e617434ffb888a4943b9d2ada5a5", 24278),
})
DROP = ("staged/bluetooth/hmtbtfw20.tlv", "staged/bluetooth/hmtbtfw20.ver",
        "staged/bluetooth/hmtnv20.b0202", "staged/bluetooth/hmtnv20.b104",
        "staged/bluetooth/hmtnv20_Kirby_prc.bin",
        "staged/lpass/adsp.mbn", "staged/lpass/adsp_dtb.mbn")

# ------------------------------------------------- 12+256 sda17 geometry (live)
OLD_LAST, NEW_LAST = 123365119, 60884986          # kUnixnuLast / board last_lba
OLD_FIRST32, NEW_FIRST32 = 114976512, 52496128    # 1 MiB aligned, see module docstring
OLD_FIRST150, NEW_FIRST150 = 84043520, 52496128   # no 150 GiB window on a 256 GB LUN0

# stream-tb321fu-sda17-root.py works in 512-byte sectors: 52496128 * 8
OLD_START_512, NEW_START_512 = "919812096", "419969024"

# gate1 asserts the compiled ARM mov/movk immediates of kUnixnuFirst.
ARM_PAIRS = [
    ("mov\\tw8, #26368", "mov\\tw8, #1792"),
    ("movk\\tw8, #1754", "movk\\tw8, #801"),
    ("0x06DA6700", "0x03210700"),
]


def patch(path, pairs, required=False):
    if not os.path.exists(path):
        print(f"  skip (absent): {path}")
        return
    text = open(path, encoding="utf-8", errors="replace").read()
    before = text
    for a, b in pairs:
        text = text.replace(a, b)
    if text != before:
        open(path, "w", encoding="utf-8", newline="\n").write(text)
        print(f"  patched: {path}")
    else:
        print(f"  unchanged: {path}")


print("== proprietary-files.txt")
pf = os.path.join(DEV, "proprietary-files.txt")
lines = open(pf, encoding="utf-8").read().splitlines()
out = []
for line in lines:
    if line.startswith("#") or not line.strip():
        out.append(line)
        continue
    rel = line.split("|", 1)[0]
    if rel in DROP:
        print(f"  dropped (absent on this tablet): {rel}")
        continue
    if rel in ACTUAL:
        sha, size = ACTUAL[rel]
        old = line
        parts = line.split("|")
        parts[1] = sha
        parts[2] = str(size)
        line = "|".join(parts)
        print(f"  hash {rel}: {old.split('|')[1][:12]} -> {sha[:12]} ({size} B)")
    out.append(line)
open(pf, "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")

print("== board.toml (sda17 geometry + data seed)")
patch(os.path.join(DEV, "board.toml"), [
    (f"first_lba = {OLD_FIRST150}\nlast_lba = {OLD_LAST}",
     f"first_lba = {NEW_FIRST32}\nlast_lba = {NEW_LAST}"),
    (f"first_lba = {OLD_FIRST32}", f"first_lba = {NEW_FIRST32}"),
    (f"last_lba = {OLD_LAST}", f"last_lba = {NEW_LAST}"),
    ("data_gib = 130", "data_gib = 13"),
])

print("== ShengUfs dual-boot patch constants")
patch(os.path.join(DEV, "patches", "shengufs-tb321fu-dualboot-zerocopy.patch"), [
    (f"kUnixnuLast = {OLD_LAST}", f"kUnixnuLast = {NEW_LAST}"),
    (f"kUnixnuLast = {OLD_LAST}u", f"kUnixnuLast = {NEW_LAST}u"),
    (str(OLD_LAST), str(NEW_LAST)),
    (str(OLD_FIRST32), str(NEW_FIRST32)),
    (str(OLD_FIRST150), str(NEW_FIRST150)),
])

print("== check / stream scripts constants")
for name in ("check-tb321fu-macos27-gate1.py", "check-tb321fu-prereqs.py",
             "stream-tb321fu-sda17-root.py", "build-tb321fu-source-storage.py"):
    p = os.path.join(DEV, "scripts", name)
    pairs = [(str(OLD_LAST), str(NEW_LAST)), (str(OLD_FIRST32), str(NEW_FIRST32)),
             (str(OLD_FIRST150), str(NEW_FIRST150))]
    if name == "stream-tb321fu-sda17-root.py":
        pairs.append((f"DEFAULT_32G_START_512 = {OLD_START_512}",
                      f"DEFAULT_32G_START_512 = {NEW_START_512}"))
        pairs.append((OLD_START_512, NEW_START_512))
    if name == "check-tb321fu-macos27-gate1.py":
        # gate1 disassembles native_ufs_part_find and asserts the mov/movk pair,
        # so the numeric replacement above is not enough on its own.
        pairs.extend(ARM_PAIRS)
    patch(p, pairs)

print("== done")
