#!/usr/bin/env python3
"""Pure-Python Android Dynamic Partition (liblp) super.img unpacker.

Parses AOSP LpMetadataGeometry + LpMetadataHeader (major v10, minor 0/2) and extracts
requested logical partitions (e.g. system, product, system_ext, optics, prism) from a raw
(unsparsed) super.img with zero external binary dependencies.
"""

import argparse
import struct
from pathlib import Path

LP_METADATA_GEOMETRY_MAGIC = 0x616C4467
LP_METADATA_GEOMETRY_SIZE = 4096
LP_METADATA_HEADER_MAGIC = 0x414C5030
LP_SECTOR_SIZE = 512
LP_TARGET_TYPE_LINEAR = 0
LP_TARGET_TYPE_ZERO = 1


def read_lp_metadata(fp) -> tuple[list[dict], list[dict]]:
    fp.seek(LP_METADATA_GEOMETRY_SIZE)
    geom = fp.read(64)
    magic, struct_size = struct.unpack_from("<II", geom, 0)
    if magic != LP_METADATA_GEOMETRY_MAGIC:
        # Try backup geometry at 8192
        fp.seek(LP_METADATA_GEOMETRY_SIZE * 2)
        geom = fp.read(64)
        magic, struct_size = struct.unpack_from("<II", geom, 0)
        if magic != LP_METADATA_GEOMETRY_MAGIC:
            raise RuntimeError(f"Not a valid raw super.img (LP geometry magic=0x{magic:08x})")

    metadata_max_size, metadata_slot_count, logical_block_size = struct.unpack_from("<III", geom, 40)
    header_offset = LP_METADATA_GEOMETRY_SIZE * 3  # 4096 reserved + 4096 geom + 4096 backup geom = 12288

    fp.seek(header_offset)
    hdr = fp.read(256)
    h_magic, major, minor, header_size = struct.unpack_from("<IHHI", hdr, 0)
    if h_magic != LP_METADATA_HEADER_MAGIC:
        raise RuntimeError(f"Invalid LpMetadataHeader magic=0x{h_magic:08x} at offset {header_offset}")

    tables_size = struct.unpack_from("<I", hdr, 44)[0]
    # Table descriptors start at byte offset 80 in LpMetadataHeader:
    # magic(4) + major(2) + minor(2) + header_size(4) + header_checksum(32) + tables_size(4) + tables_checksum(32) = 80
    p_off, p_num, p_esz = struct.unpack_from("<III", hdr, 80)
    e_off, e_num, e_esz = struct.unpack_from("<III", hdr, 92)

    tables_base = header_offset + header_size
    fp.seek(tables_base)
    tables = fp.read(tables_size)

    partitions: list[dict] = []
    for i in range(p_num):
        base = p_off + i * p_esz
        name_raw = tables[base : base + 36]
        name = name_raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")
        attrs, first_ext, num_exts, group_idx = struct.unpack_from("<IIII", tables, base + 36)
        partitions.append({
            "name": name,
            "attributes": attrs,
            "first_extent_index": first_ext,
            "num_extents": num_exts,
            "group_index": group_idx,
        })

    extents: list[dict] = []
    for i in range(e_num):
        base = e_off + i * e_esz
        num_sectors, target_type, target_data, target_source = struct.unpack_from("<QIQI", tables, base)
        extents.append({
            "num_sectors": num_sectors,
            "target_type": target_type,
            "target_data": target_data,
            "target_source": target_source,
        })

    return partitions, extents


def unpack_super(super_img: Path, out_dir: Path, only_parts: set[str] | None = None) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    chunk_bytes = 4 * 1024 * 1024

    with super_img.open("rb") as fp:
        partitions, extents = read_lp_metadata(fp)
        print(f"[lpunpack] Found {len(partitions)} logical partitions in {super_img.name}:", flush=True)
        for part in partitions:
            pname = part["name"]
            total_sectors = sum(
                extents[part["first_extent_index"] + j]["num_sectors"]
                for j in range(part["num_extents"])
            )
            total_bytes = total_sectors * LP_SECTOR_SIZE
            print(f"  - {pname}: {total_bytes / 1048576:.1f} MiB ({part['num_extents']} extent(s))", flush=True)
            if total_bytes == 0:
                continue
            base_name = pname[:-2] if pname.endswith(("_a", "_b")) else pname
            if only_parts is not None and pname not in only_parts and base_name not in only_parts:
                continue

            out_path = out_dir / f"{base_name}.img"
            if out_path.exists():
                continue  # Prefer first non-empty slot (e.g. _a over _b)

            with out_path.open("wb") as out_fp:
                for j in range(part["num_extents"]):
                    ext = extents[part["first_extent_index"] + j]
                    remaining = ext["num_sectors"] * LP_SECTOR_SIZE
                    if ext["target_type"] == LP_TARGET_TYPE_LINEAR:
                        fp.seek(ext["target_data"] * LP_SECTOR_SIZE)
                        while remaining > 0:
                            buf = fp.read(min(chunk_bytes, remaining))
                            if not buf:
                                raise EOFError(f"Unexpected EOF reading {pname}")
                            out_fp.write(buf)
                            remaining -= len(buf)
                    elif ext["target_type"] == LP_TARGET_TYPE_ZERO:
                        zeros = b"\x00" * min(chunk_bytes, remaining)
                        while remaining > 0:
                            n = min(len(zeros), remaining)
                            out_fp.write(zeros[:n])
                            remaining -= n
                    else:
                        raise RuntimeError(f"Unsupported extent target_type={ext['target_type']} in {pname}")

            print(f"[lpunpack] Extracted {pname} -> {out_path} ({total_bytes / 1048576:.1f} MiB)", flush=True)
            extracted.append(base_name)
    return extracted


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("super_img", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--partitions", default="", help="Comma-separated partition names to extract (empty = all)")
    args = ap.parse_args()
    only = {p.strip() for p in args.partitions.split(",") if p.strip()} or None
    unpack_super(args.super_img, args.out_dir, only_parts=only)


if __name__ == "__main__":
    main()
