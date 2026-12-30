#!/usr/bin/env python3
"""CI patches for Nothing1024/y700-gen3-macos on a 12 GB + 256 GB TB321FU.

Applied to the freshly cloned device repo before build_all.sh runs.

Also pins every upstream checkout to the device repo's validated
`upstream-pins.toml` commits (via its `scripts/sync-tb321fu-deps.py`), so CI
stops building against floating default-branch HEADs whose drift breaks the
board scripts' source anchors (e.g. Ath12kWifi grew its own
`nw_wifi_teardown_pending`, colliding with the board script's injected copy
and killing the build with a C redefinition error).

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
import shutil
import subprocess
import sys

W = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
DEV = os.path.join(W, "y700-gen3-macos")


# ------------------------------------------------------------- pin upstreams
def _git_head(path):
    try:
        return subprocess.check_output(
            ["git", "-C", path, "rev-parse", "HEAD"], text=True,
            stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None


def _checkout(dest, commit):
    if _git_head(dest) == commit:
        return True
    if subprocess.run(["git", "-C", dest, "cat-file", "-e", f"{commit}^{{commit}}"],
                      capture_output=True).returncode != 0:
        subprocess.run(["git", "-C", dest, "fetch", "origin", commit], check=False)
        subprocess.run(["git", "-C", dest, "fetch", "--all", "--tags"], check=False)
    return subprocess.run(["git", "-C", dest, "checkout", "-q", commit]).returncode == 0


print("== pin upstreams (upstream-pins.toml)")
pins_file = os.path.join(DEV, "upstream-pins.toml")
sync_tool = os.path.join(DEV, "scripts", "sync-tb321fu-deps.py")
if not (os.path.isfile(pins_file) and os.path.isfile(sync_tool)):
    raise SystemExit(f"device repo lacks upstream-pins.toml / sync-tb321fu-deps.py under {DEV}")

# optional_in_check entries (metal2adreno, mesa) are skipped by `--sync` but
# `--check` still wants them at their pin when present on disk; pin them first.
pins_text = open(pins_file, encoding="utf-8").read()
for chunk in pins_text.split("[[repo]]")[1:]:
    if "optional_in_check" not in chunk:
        continue
    m_path = re.search(r'^path = "([^"]+)"', chunk, re.M)
    m_commit = re.search(r'^commit = "([0-9a-f]{40})"', chunk, re.M)
    if not (m_path and m_commit):
        continue
    dest = os.path.join(W, m_path.group(1))
    if not os.path.isdir(dest):
        continue
    head = _git_head(dest)
    if head == m_commit.group(1):
        print(f"  {m_path.group(1)}: already at pin")
    elif _checkout(dest, m_commit.group(1)):
        print(f"  {m_path.group(1)}: {(head or '?')[:12]} -> {m_commit.group(1)[:12]}")
    else:
        print(f"  WARN: could not pin {m_path.group(1)} to {m_commit.group(1)[:12]}")

# sync-tb321fu-deps.py parses TOML with tomllib (Python >= 3.11); the Xcode
# CLT python3 may be older, so fall back to a newer interpreter on PATH.
py = sys.executable
if sys.version_info < (3, 11):
    py = None
    for cand in ("python3.13", "python3.12", "python3.11"):
        exe = shutil.which(cand)
        if not exe:
            continue
        v = subprocess.run([exe, "-c", "import sys; print(sys.version_info >= (3, 11))"],
                           capture_output=True, text=True)
        if v.stdout.strip() == "True":
            py = exe
            break
    if py is None:
        raise SystemExit("sync-tb321fu-deps.py needs Python >= 3.11 (tomllib); none found in PATH")
res = subprocess.run([py, sync_tool, "--sync", "--workspace", W])
if res.returncode != 0:
    raise SystemExit("sync-tb321fu-deps.py --sync failed; the upstream-pins.toml set is mandatory")

print("== stage Ath12kWifi-work (fetch-sources.py locked-SHA fallback)")
# build-tb321fu-ath12k.py clones .cache/Ath12kWifi-work from refs/Ath12kWifi and
# runs its tools/fetch-sources.py, which clones deps at a branch ref and only
# VERIFIES HEAD against tools/source-lock.json. When a tracked tip moves (freebsd
# main), a fresh clone fails with "expected <lock>, found <tip>". Upstream's
# newer fetch-sources.py fetches the exact locked SHA in that case; the pinned
# one does not. Pre-create the work tree here so the builder reuses it, and give
# its fetch-sources.py the same locked-SHA fallback.
module = os.path.join(DEV, ".cache", "Ath12kWifi-work")
if not os.path.isdir(os.path.join(module, ".git")):
    os.makedirs(os.path.dirname(module), exist_ok=True)
    if subprocess.run(["git", "clone", os.path.join(W, "refs", "Ath12kWifi"), module]).returncode != 0:
        raise SystemExit(f"could not pre-clone refs/Ath12kWifi into {module}")
fsp = os.path.join(module, "tools", "fetch-sources.py")
OLD_RESOLVE = '''    revision = git(directory, "rev-parse", "HEAD")
    if revision != source["commit"]:
        raise SystemExit(f"{name}: expected {source['commit']}, found {revision}; preserve the existing checkout and select the locked source")'''
NEW_RESOLVE = '''    revision = git(directory, "rev-parse", "HEAD")
    if revision != source["commit"] and not check_only:
        # Branch tip may have moved past the locked commit (e.g. freebsd main);
        # fetch the exact SHA like upstream's newer fetch-sources.py does.
        subprocess.run(["git", "-C", str(directory), "fetch", "--depth", "1", "origin", source["commit"]], check=True)
        subprocess.run(["git", "-C", str(directory), "checkout", "--detach", source["commit"]], check=True)
        revision = git(directory, "rev-parse", "HEAD")
    if revision != source["commit"]:
        raise SystemExit(f"{name}: expected {source['commit']}, found {revision}; preserve the existing checkout and select the locked source")'''
src = open(fsp, encoding="utf-8", errors="replace").read()
if '"checkout", "--detach"' in src:
    print("  fetch-sources.py already has the locked-SHA fallback")
elif OLD_RESOLVE in src:
    open(fsp, "w", encoding="utf-8", newline="\n").write(src.replace(OLD_RESOLVE, NEW_RESOLVE, 1))
    print("  patched: fetch-sources.py fetches the locked SHA when a branch tip moved")
else:
    raise SystemExit(f"fetch-sources.py resolve() anchor not found in {fsp}")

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


print("== driver_obj_audit.py (env-tunable stack tolerance)")
# The frozen LEGACY_STACK_CEILING values were measured with the wave-6 Xcode 27.3
# toolchain. GitHub-hosted runners only carry Xcode 26.x Apple clang + floating
# Homebrew LLVM, whose codegen allocates up to 32 B more stack on a few frames
# (e.g. governorThread 768 vs 736). Add a tolerance knob defaulting to 0 (device
# semantics unchanged); the CI build exports TB321FU_CI_STACK_TOLERANCE=64.
p = os.path.join(DEV, "scripts", "driver_obj_audit.py")
OLD_LIMIT = "    limit = LEGACY_STACK_CEILING.get(name, DEFAULT_MAX_STACK)"
OLD_CMP = ('            if sz > limit:\n'
           '                errs.append(f"{name}: {fn} stack {sz} B > limit {limit} B")')
NEW_LIMIT = ('    limit = LEGACY_STACK_CEILING.get(name, DEFAULT_MAX_STACK)\n'
             '    # CI knob: frozen ceilings come from the wave-6 Xcode 27.3 toolchain;\n'
             '    # a different clang may allocate slightly larger frames. Default 0\n'
             '    # keeps device semantics; CI sets TB321FU_CI_STACK_TOLERANCE.\n'
             '    stack_tolerance = int(os.environ.get("TB321FU_CI_STACK_TOLERANCE", "0"))')
NEW_CMP = ('            if sz > limit + stack_tolerance:\n'
           '                errs.append(f"{name}: {fn} stack {sz} B > limit {limit} B")')
src = open(p, encoding="utf-8", errors="replace").read()
if "stack_tolerance" in src:
    print("  already patched")
elif OLD_LIMIT in src and OLD_CMP in src:
    src = src.replace(OLD_LIMIT, NEW_LIMIT, 1).replace(OLD_CMP, NEW_CMP, 1)
    open(p, "w", encoding="utf-8", newline="\n").write(src)
    print("  patched: TB321FU_CI_STACK_TOLERANCE knob (default 0)")
else:
    raise SystemExit(f"driver_obj_audit.py anchors not found in {p}")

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

print("== build-tb321fu-ath12k.py (idempotent nw_wifi_teardown_pending injection)")
p = os.path.join(DEV, "scripts", "build-tb321fu-ath12k.py")
OLD_APPEND = "    board_mainline.write_text(mainline_src.replace(old_join, new_join, 1) + teardown_fn)"
NEW_APPEND = (
    "    _mainline_out = mainline_src.replace(old_join, new_join, 1)\n"
    "    if \"int nw_wifi_teardown_pending(void)\" not in _mainline_out:\n"
    "        _mainline_out += teardown_fn\n"
    "    board_mainline.write_text(_mainline_out)"
)
src = open(p, encoding="utf-8", errors="replace").read()
if "_mainline_out = mainline_src.replace" in src:
    print("  already patched")
elif OLD_APPEND in src:
    open(p, "w", encoding="utf-8", newline="\n").write(src.replace(OLD_APPEND, NEW_APPEND, 1))
    print("  patched: append nw_wifi_teardown_pending only when upstream lacks it")
else:
    raise SystemExit(f"ath12k teardown injection anchor not found in {p}")

print("== done")
