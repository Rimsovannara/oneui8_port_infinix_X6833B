#!/usr/bin/env python3
"""Patch Samsung /system/bin/keystore2 get_rot_value() ISehKeyMintExtension panic.

On non-Samsung devices (e.g. Infinix Note 30 X6833B), vendor does not expose
Samsung's proprietary `vendor.samsung.hardware.keymint.ISehKeyMintExtension`.
On second boot, vold (KeyStorage) queries keystore2's `get_rot_value()` before
decrypting `/metadata/vold/metadata_encryption/key`. Samsung's keystore2 calls
`.expect("In get_rot_value::SehKeyMintExtension must be present.")`, triggering
a Rust panic (SIGABRT) that kills keystore2, causes `decryptWithKeystoreKey` to
fail, and forces init to reboot into recovery.

This patcher locates the exact AArch64 panic block in `get_rot_value()` via
ADRP+ADD cross-reference to `"In get_rot_value::SehKeyMintExtension must be present."`
and replaces the panic block with a clean `Ok(Vec::new())` return (`cap=0`,
`ptr=1`, `len=0` -> branch to the function's own `stp x25, x21, [x19]; str x22,
[x19, #0x10]` return store), so vold receives an empty ROT value and proceeds
normally with standard AOSP KeyMint decryption on every boot.
"""

from __future__ import annotations

import struct
from pathlib import Path

PANIC_NEEDLE = b"In get_rot_value::SehKeyMintExtension must be present."
# Exact epilogue store in get_rot_value():
#   stp x25, x21, [x19]       -> 0xA9005679
#   str x22, [x19, #0x10]     -> 0xF9000A76
RET_STORE_PAIR = struct.pack("<2I", 0xA9005679, 0xF9000A76)


def _parse_load_segments(data: bytes) -> list[tuple[int, int, int, int]]:
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("Not a little-endian 64-bit ELF binary")
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
    segs: list[tuple[int, int, int, int]] = []
    for i in range(e_phnum):
        p_type, p_flags, p_off, p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_align = (
            struct.unpack_from("<IIQQQQQQ", data, e_phoff + i * e_phentsize)
        )
        if p_type == 1:  # PT_LOAD
            segs.append((p_off, p_vaddr, p_filesz, p_flags))
    return segs


def _off_to_va(segs: list[tuple[int, int, int, int]], off: int) -> int | None:
    for po, pv, ps, _pf in segs:
        if po <= off < po + ps:
            return pv + (off - po)
    return None


def _va_to_off(segs: list[tuple[int, int, int, int]], va: int) -> int | None:
    for po, pv, ps, _pf in segs:
        if pv <= va < pv + ps:
            return po + (va - pv)
    return None


def patch_keystore2_seh(path: Path) -> bool:
    """Patch get_rot_value() panic in Samsung keystore2. Returns True if patched."""
    raw = bytearray(path.read_bytes())
    str_off = raw.find(PANIC_NEEDLE)
    if str_off == -1:
        return False

    segs = _parse_load_segments(raw)
    target_va = _off_to_va(segs, str_off)
    if target_va is None:
        return False

    target_page = target_va & ~0xFFF
    target_lo12 = target_va & 0xFFF

    xref_va: int | None = None
    for po, pv, ps, pf in segs:
        if not (pf & 1):  # PF_X
            continue
        for o in range(po, po + ps - 8, 4):
            insn = struct.unpack_from("<I", raw, o)[0]
            if (insn & 0x9F000000) != 0x90000000:  # ADRP
                continue
            pc = pv + (o - po)
            immlo = (insn >> 29) & 3
            immhi = (insn >> 5) & 0x7FFFF
            imm = (immhi << 2) | immlo
            if imm & (1 << 20):
                imm -= 1 << 21
            if ((pc & ~0xFFF) + (imm << 12)) != target_page:
                continue
            rd = insn & 31
            for k in range(1, 6):
                i2 = struct.unpack_from("<I", raw, o + 4 * k)[0]
                if (i2 & 0xFFC00000) == 0x91000000:  # ADD Xd, Xn, #imm12
                    if ((i2 >> 5) & 31) == rd and ((i2 >> 10) & 0xFFF) == target_lo12:
                        xref_va = pc
                        break
            if xref_va is not None:
                break
        if xref_va is not None:
            break

    if xref_va is None:
        return False

    xref_off = _va_to_off(segs, xref_va)
    assert xref_off is not None

    # The panic basic block starts either at xref_va - 4 (ldr x8, [sp, #0x30])
    # or at xref_va itself; find the `cbz x20, <panic_va>` within the preceding 0x300 bytes.
    panic_va: int | None = None
    search_start = max(0, xref_off - 0x300)
    for o in range(search_start, xref_off, 4):
        insn = struct.unpack_from("<I", raw, o)[0]
        # CBZ Xt, label: sf=1 (bit31), op=0 (bit24), 0110100 in bits 30..24 -> 0xB4000000
        if (insn & 0xFF000000) == 0xB4000000:
            imm19 = (insn >> 5) & 0x7FFFF
            if imm19 & (1 << 18):
                imm19 -= 1 << 19
            pc = _off_to_va(segs, o)
            assert pc is not None
            dst = pc + (imm19 << 2)
            if dst in (xref_va, xref_va - 4):
                panic_va = dst
                break

    if panic_va is None:
        panic_va = xref_va - 4

    panic_off = _va_to_off(segs, panic_va)
    assert panic_off is not None

    # Find the function's own `stp x25, x21, [x19]; str x22, [x19, #0x10]` return store
    ret_search_start = max(0, panic_off - 0x200)
    ret_off = raw.find(RET_STORE_PAIR, ret_search_start, panic_off)
    if ret_off == -1:
        raise RuntimeError(f"Could not locate get_rot_value return store near 0x{panic_va:x}")
    ret_va = _off_to_va(segs, ret_off)
    assert ret_va is not None

    # Patch panic block with clean Ok(Vec::new()):
    #   mov x25, xzr      ; cap = 0 (not Err niche 0x8000000000000000)
    #   mov x21, #1       ; ptr = NonNull::<u8>::dangling()
    #   mov x22, xzr      ; len = 0
    #   b   ret_va        ; store Result<Vec<u8>> to [x19] and return cleanly
    rel_words = (ret_va - (panic_va + 12)) // 4
    b_insn = 0x14000000 | (rel_words & 0x03FFFFFF)
    patch = struct.pack("<4I", 0xAA1F03F9, 0xD2800035, 0xAA1F03F6, b_insn)
    raw[panic_off : panic_off + 16] = patch
    path.write_bytes(raw)
    return True


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <path/to/keystore2>")
        sys.exit(2)
    ok = patch_keystore2_seh(Path(sys.argv[1]))
    print(f"patch_keystore2_seh({sys.argv[1]}) -> {ok}")
    sys.exit(0 if ok else 1)
