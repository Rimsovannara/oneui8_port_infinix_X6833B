#!/usr/bin/env python3
"""Unit tests for the Official Samsung One UI 8 (SM-A165F / MT6789) -> X6833B port pipeline."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "scripts"))

import lpunpack
import port_oneui8 as po


class TestOneUI8Port(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        (self.work / "system" / "system" / "bin").mkdir(parents=True)
        (self.work / "system" / "system" / "etc" / "init" / "hw").mkdir(parents=True)
        (self.work / "system" / "system" / "etc" / "selinux" / "mapping").mkdir(parents=True)
        (self.work / "system" / "system" / "priv-app" / "KnoxGuard").mkdir(parents=True)
        (self.work / "product" / "etc" / "selinux").mkdir(parents=True)
        (self.work / "system_ext" / "etc" / "vintf").mkdir(parents=True)
        (self.work / "system_ext" / "etc" / "selinux").mkdir(parents=True)
        (self.work / "optics" / "configs" / "carriers" / "EUX").mkdir(parents=True)
        (self.work / "prism" / "etc").mkdir(parents=True)
        (self.work / "config").mkdir(parents=True)

        (self.work / "system" / "system" / "bin" / "vaultkeeperd").write_bytes(b"ELF")
        (self.work / "system" / "system" / "priv-app" / "KnoxGuard" / "KnoxGuard.apk").write_bytes(b"PK")
        (self.work / "optics" / "configs" / "carriers" / "EUX" / "cscfeature.xml").write_text("<CSC/>", encoding="utf-8")
        (self.work / "prism" / "etc" / "carriers.txt").write_text("EUX\n", encoding="utf-8")
        (self.work / "system" / "system" / "build.prop").write_text(
            "ro.security.keystore.keytype=sakm\nro.config.knox=v30\n", encoding="utf-8"
        )
        (self.work / "product" / "etc" / "build.prop").write_text("ro.product.product.device=a16\n", encoding="utf-8")
        (self.work / "system_ext" / "etc" / "build.prop").write_text("ro.product.system_ext.device=a16\n", encoding="utf-8")
        (self.work / "system_ext" / "etc" / "vintf" / "manifest.xml").write_text(
            "<manifest version=\"1.0\" type=\"framework\">\n</manifest>\n", encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_debloat_and_optics_prism_merge(self) -> None:
        stats: dict = {}
        po.apply_debloat(self.work, REPO_DIR / "config" / "debloat.txt", stats)
        self.assertFalse((self.work / "system" / "system" / "bin" / "vaultkeeperd").exists())
        self.assertFalse((self.work / "system" / "system" / "priv-app" / "KnoxGuard").exists())
        merged = po.merge_samsung_extra_partitions(self.work, stats)
        self.assertEqual(merged, ["optics", "prism"])
        self.assertTrue((self.work / "system" / "optics" / "configs" / "carriers" / "EUX" / "cscfeature.xml").exists())
        self.assertTrue((self.work / "system" / "prism" / "etc" / "carriers.txt").exists())

    def test_props_disable_knox_and_vaultkeeper(self) -> None:
        stats: dict = {}
        po.patch_props(self.work, stats, is_64bit_only=False, performance_build=True)
        txt = (self.work / "system" / "system" / "build.prop").read_text(encoding="utf-8")
        self.assertIn("# [X6833B-port] ro.security.keystore.keytype=sakm", txt)
        self.assertIn("ro.security.vaultkeeper.feature=0", txt)
        self.assertIn("ro.config.knox=0", txt)
        self.assertIn("ro.nfc.get_caps_supported=false", txt)

    def test_lpunpack_synthetic_super(self) -> None:
        sup = self.work / "super.raw.img"
        payload = b"ONEUI8_SYSTEM_TEST_DATA" + b"\x00" * (1024 - 23)
        # Build minimal valid raw super image with 1 partition "system" at sector 64 (offset 32768)
        buf = bytearray(64 * 512 + len(payload))
        # Geometry at 4096
        struct.pack_into("<II", buf, 4096, lpunpack.LP_METADATA_GEOMETRY_MAGIC, 52)
        struct.pack_into("<III", buf, 4096 + 40, 65536, 2, 4096)
        # Header at 12288 (header_size=128)
        hdr_off = 12288
        header_size = 128
        # Partition entry (52 bytes) + Extent entry (24 bytes)
        part_entry = b"system".ljust(36, b"\x00") + struct.pack("<IIII", 0, 0, 1, 0)
        ext_entry = struct.pack("<QIQI", 2, lpunpack.LP_TARGET_TYPE_LINEAR, 64, 0)
        tables = part_entry + ext_entry
        struct.pack_into("<IHHI", buf, hdr_off, lpunpack.LP_METADATA_HEADER_MAGIC, 10, 0, header_size)
        struct.pack_into("<I", buf, hdr_off + 44, len(tables))
        struct.pack_into("<III", buf, hdr_off + 80, 0, 1, 52)
        struct.pack_into("<III", buf, hdr_off + 92, 52, 1, 24)
        buf[hdr_off + header_size : hdr_off + header_size + len(tables)] = tables
        buf[64 * 512 : 64 * 512 + len(payload)] = payload
        sup.write_bytes(buf)

        out = self.work / "lp_out"
        parts = lpunpack.unpack_super(sup, out, only_parts={"system"})
        self.assertEqual(parts, ["system"])
        self.assertEqual((out / "system.img").read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
