#!/usr/bin/env python3
"""
Patch Samsung libvibratorservice.so for non-Samsung Android devices (e.g. Infinix X6833B).

Samsung's AidlHalWrapper assumes vendor.samsung.hardware.vibrator.ISehVibrator exists
whenever the standard AOSP AIDL IVibrator HAL is present, dereferencing a null ISehVibrator*
pointer in system_server during VibratorManagerService.<init> (SIGSEGV at supportsHapticEngine+64).

Every Samsung-only AidlHalWrapper method has an exact 1:1 base-class implementation in
android::vibrator::HalWrapper within the same binary that returns HalResult::unsupported()
using the exact compiled ABI. This patcher redirects those Samsung-only AidlHalWrapper methods
via an AArch64 relative branch (preserving leading `bti c`) to their matching HalWrapper base
method while leaving all standard AOSP AIDL IVibrator methods (on/off/performEffect/etc.) intact.
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

BTI_C = 0xD503245F
AIDL_PREFIX = "_ZN7android8vibrator14AidlHalWrapper"
BASE_PREFIX = "_ZN7android8vibrator10HalWrapper"

# Samsung-only ISehVibrator methods on AidlHalWrapper (exclude standard AOSP IVibrator methods)
SEH_METHOD_TOKENS = (
    "supportsHapticEngine",
    "supportsPrebakedHapticPattern",
    "supportsEnhancedSamsungHapticPattern",
    "supportsAmplitudeControl",
    "supportsFrequencyControl",
    "supportsFolderStatusSetting",
    "supportsFolderTentModeStatusSetting",
    "supportsHasFeature",
    "hasFeature",
    "setAmplitudeEi",  # Samsung int overload; leaves AOSP setAmplitudeEf (float) intact!
    "setFrequencyType",
    "performHapticEngine",
    "performCommonInputff",
    "performPrebakedHapticPattern",
    "getNumberOfPrebakedHapticPattern",
    "setForceTouchAmplitude",
    "setFolderStatus",
    "setFolderTentModeStatus",
    "getAmplitudeList",
)


def _is_seh_suffix(suffix: str) -> bool:
    return any(tok in suffix for tok in SEH_METHOD_TOKENS)


def _encode_b(from_va: int, to_va: int) -> int:
    delta = to_va - from_va
    if delta % 4 != 0 or not (-(1 << 27) <= delta < (1 << 27)):
        raise ValueError(f"Branch out of AArch64 B range: {from_va:#x} -> {to_va:#x}")
    return 0x14000000 | ((delta >> 2) & 0x03FFFFFF)


def _parse_elf64_aarch64(data: bytes) -> tuple[list[tuple[int, int, int]], dict[str, tuple[int, int]]]:
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("Not a 64-bit little-endian ELF")
    e_machine = struct.unpack_from("<H", data, 18)[0]
    if e_machine != 183:  # EM_AARCH64
        raise ValueError(f"Expected EM_AARCH64 (183), got {e_machine}")

    e_phoff, e_shoff = struct.unpack_from("<QQ", data, 32)
    e_phentsize, e_phnum, e_shentsize, e_shnum = struct.unpack_from("<HHHH", data, 54)

    loads: list[tuple[int, int, int]] = []
    for i in range(e_phnum):
        p_type, _p_flags, p_offset, p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_align = (
            struct.unpack_from("<IIQQQQQQ", data, e_phoff + i * e_phentsize)
        )
        if p_type == 1 and p_filesz > 0:
            loads.append((p_vaddr, p_filesz, p_offset))

    secs = [
        struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize)
        for i in range(e_shnum)
    ]
    syms: dict[str, tuple[int, int]] = {}
    for _name, sh_type, _flags, _addr, sh_offset, sh_size, sh_link, _info, _align, sh_entsize in secs:
        if sh_type not in (2, 11) or sh_entsize == 0:  # SHT_SYMTAB or SHT_DYNSYM
            continue
        str_off = secs[sh_link][4]
        for off in range(sh_offset, sh_offset + sh_size, sh_entsize):
            st_name, _info, _other, _shndx, st_value, st_size = struct.unpack_from("<IBBHQQ", data, off)
            if st_value == 0:
                continue
            end = data.index(b"\x00", str_off + st_name)
            sym_name = data[str_off + st_name : end].decode("utf-8", "replace")
            syms[sym_name] = (st_value, st_size)
    return loads, syms


def _vaddr_to_offset(loads: list[tuple[int, int, int]], va: int) -> int:
    for p_vaddr, p_filesz, p_offset in loads:
        if p_vaddr <= va < p_vaddr + p_filesz:
            return p_offset + (va - p_vaddr)
    raise ValueError(f"Virtual address {va:#x} not mapped in any PT_LOAD")


def patch_vibrator_seh(lib_path: Path) -> list[str]:
    raw = bytearray(lib_path.read_bytes())
    loads, syms = _parse_elf64_aarch64(bytes(raw))

    patched: list[str] = []
    for sym, (aidl_va, aidl_sz) in sorted(syms.items()):
        if not sym.startswith(AIDL_PREFIX):
            continue
        suffix = sym[len(AIDL_PREFIX) :]
        if not _is_seh_suffix(suffix):
            continue
        base_sym = BASE_PREFIX + suffix
        if base_sym not in syms:
            continue
        base_va, _ = syms[base_sym]
        if aidl_sz < 8:
            continue

        fo = _vaddr_to_offset(loads, aidl_va)
        first_insn = struct.unpack_from("<I", raw, fo)[0]
        if first_insn == BTI_C:
            branch_va = aidl_va + 4
            branch_fo = fo + 4
        else:
            branch_va = aidl_va
            branch_fo = fo

        b_insn = _encode_b(branch_va, base_va)
        struct.pack_into("<I", raw, branch_fo, b_insn)
        patched.append(f"{suffix}@{aidl_va:#x}->HalWrapper@{base_va:#x}")

    if patched:
        lib_path.write_bytes(bytes(raw))
    return patched


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <path/to/libvibratorservice.so>", file=sys.stderr)
        return 2
    p = Path(sys.argv[1])
    patched = patch_vibrator_seh(p)
    print(f"Patched {len(patched)} Samsung ISehVibrator method(s) in {p}:")
    for item in patched:
        print(f"  - {item}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
