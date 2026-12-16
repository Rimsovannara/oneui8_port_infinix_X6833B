#!/usr/bin/env python3
"""Official Samsung One UI 8 (Galaxy A16 4G SM-A165F / MT6789) -> Infinix Note 30 (X6833B) Porting Engine.

Adapts Samsung's official Galaxy A16 4G (exact 1:1 MediaTek Helio G99 MT6789 + Mali-G57 MC2 twin!)
firmware directly from Samsung Official FUS (system, product, system_ext, optics, prism) for
Infinix Note 30 (X6833B / Android 12 VNDK 31 vendor / Linux 5.10.209):
  1. Removes Samsung Knox / VaultKeeper / Proca / CASS / TIMA / HDM / FMM non-Samsung-TEE crashers
     and preloaded sponsor stubs while preserving 100% of authentic Samsung One UI + GMS.
  2. Merges optics/ and prism/ directly into system.img root (/optics, /prism) so Samsung CSC
     configs, ringtones, carrier overlays, and regional assets mount natively with zero fstab edits.
  3. Patches build.props for X6833B (disables Knox/VaultKeeper/TIMA/Defex/SAKM, sets 460dpi,
     IPS LCD, Mali-G57 Skia Vulkan HWUI, True 120Hz SF pacing, VNDK 31, NXP NFC fix, MediaTek DSDS).
  4. Auto-detects 64-bit-only vs 64+32-bit donor and mirrors init.zygote64.rc if needed.
  5. Applies Linux 5.10 BPF/apexd/netd init shims & installs Helio G99 True 120Hz init.x6833b_oneui8.rc.
  6. Ensures SELinux 31.0.cil mapping exists, strips vendor-colliding genfscon rules, and remaps
     Samsung-vendor-only SELinux types in property/seapp/file/service contexts & .rc seclabels.
  7. Registers VNDK 31 in system_ext VINTF manifest & injects verified com.android.vndk.v31.apex.
  8. Patches 64-bit & 32-bit libutils.so (epoll_pwait2 -> epoll_pwait) & HWC 2.3 libsurfaceflinger.so.
  9. Compiles & installs signed X6833BFrameworkResOverlay.apk (12-bit IPS LCD backlight + auto-brightness).
 10. Syncs EROFS fs_config & file_contexts cleanly (preserving optics/prism metadata, 0 unlabeled files).
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patch_keystore2_seh import patch_keystore2_seh
from patch_libutils_epoll import patch_libutils
from patch_surfaceflinger_hwc import patch_surfaceflinger
from patch_vibrator_seh import patch_vibrator_seh

VNDK31_PACKAGE = "com.android.vndk.v31"
ONEUI8_MAX_SDK = 37


def log(msg: str) -> None:
    print(f"[port_oneui8] {msg}", flush=True)


def load_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def comment_props(prop_path: Path, patterns: list[str]) -> int:
    if not prop_path.exists():
        return 0
    lines = load_lines(prop_path)
    out = []
    changed = 0
    compiled = [re.compile(rf"^\s*({p})\s*=") for p in patterns]
    for line in lines:
        if any(rx.match(line) for rx in compiled):
            out.append(f"# [X6833B-port] {line}")
            changed += 1
        else:
            out.append(line)
    if changed:
        write_lines(prop_path, out)
    return changed


def set_props(prop_path: Path, updates: dict[str, str]) -> int:
    if not prop_path.exists():
        prop_path.parent.mkdir(parents=True, exist_ok=True)
        lines = []
    else:
        lines = load_lines(prop_path)
    seen = set()
    out = []
    for line in lines:
        m = re.match(r"^\s*([^#=\s]+)\s*=", line)
        if m and m.group(1) in updates:
            k = m.group(1)
            out.append(f"{k}={updates[k]}")
            seen.add(k)
        else:
            out.append(line)
    missing = [f"{k}={v}" for k, v in updates.items() if k not in seen]
    if missing:
        out.append("")
        out.append("# Added by Official Samsung One UI 8 X6833B port pipeline")
        out.extend(missing)
    write_lines(prop_path, out)
    return len(updates)


def copy_tree_merge(src: Path, dst: Path) -> int:
    count = 0
    if not src.exists():
        return 0
    for root, dirs, files in os.walk(src, followlinks=False):
        rel = Path(root).relative_to(src)
        target_dir = dst / rel
        if not target_dir.exists():
            target_dir.mkdir(parents=True, exist_ok=True)
            count += 1
        for d in dirs:
            sp = Path(root) / d
            dp = target_dir / d
            if sp.is_symlink():
                if dp.exists() or dp.is_symlink():
                    dp.unlink()
                os.symlink(os.readlink(sp), dp)
                count += 1
        for f in files:
            sp = Path(root) / f
            dp = target_dir / f
            if dp.exists() or dp.is_symlink():
                if dp.is_dir() and not dp.is_symlink():
                    shutil.rmtree(dp)
                else:
                    dp.unlink()
            if sp.is_symlink():
                os.symlink(os.readlink(sp), dp)
            else:
                shutil.copy2(sp, dp)
            count += 1
    return count


def detect_64bit_only(work_dir: Path) -> bool:
    return not (work_dir / "system" / "system" / "bin" / "app_process32").exists()


def apply_debloat(work_dir: Path, debloat_file: Path, stats: dict) -> None:
    if not debloat_file.exists():
        return
    removed = 0
    bytes_freed = 0
    for raw in load_lines(debloat_file):
        pat = raw.strip()
        if not pat or pat.startswith("#"):
            continue
        for m in glob.glob(str(work_dir / pat)):
            p = Path(m)
            if not (p.exists() or p.is_symlink()):
                continue
            if p.is_dir() and not p.is_symlink():
                for sub in p.rglob("*"):
                    if sub.is_file() and not sub.is_symlink():
                        bytes_freed += sub.stat().st_size
                shutil.rmtree(p)
            else:
                if p.is_file() and not p.is_symlink():
                    bytes_freed += p.stat().st_size
                p.unlink()
            removed += 1
    log(f"Debloat removed {removed} Samsung Knox/TEE/sponsor targets ({bytes_freed / 1048576:.1f} MiB)")
    stats["debloat_removed"] = removed
    stats["debloat_freed_mib"] = round(bytes_freed / 1048576, 1)


def merge_samsung_extra_partitions(work_dir: Path, stats: dict) -> list[str]:
    """Merge extracted optics/ and prism/ into system.img root (/optics, /prism)."""
    merged: list[str] = []
    sys_root = work_dir / "system"
    for extra in ("optics", "prism"):
        src = work_dir / extra
        if not src.is_dir():
            continue
        dst = sys_root / extra
        if dst.is_symlink():
            dst.unlink()
        dst.mkdir(parents=True, exist_ok=True)
        n = copy_tree_merge(src, dst)
        log(f"Merged {extra}/ -> system/{extra}/ ({n} entries)")
        merged.append(extra)
    stats["samsung_extra_merged"] = merged
    return merged


def patch_props(
    work_dir: Path,
    stats: dict,
    *,
    is_64bit_only: bool,
    performance_build: bool = True,
) -> None:
    sys_prop = work_dir / "system" / "system" / "build.prop"
    prod_prop = work_dir / "product" / "etc" / "build.prop"
    sext_prop = work_dir / "system_ext" / "etc" / "build.prop"

    drop_patterns = [
        r"ro\.security\.keystore\.keytype",
        r"ro\.security\.vaultkeeper\..*",
        r"ro\.security\.cass\..*",
        r"ro\.security\.iccc\..*",
        r"ro\.security\.defex\..*",
        r"ro\.config\.tima.*",
        r"ro\.config\.knox.*",
        r"ro\.config\.kap.*",
        r"ro\.config\.dmverity",
        r"ro\.config\.iccc_version",
        r"ro\.vendor\.radio\.5g",
        r"persist\.vendor\.vonr_setting_support",
        r"vendor\.zram\.disable",
        r"ro\.display\.udfps\..*",
        r"persist\.vendor\.mdlog\.need_dump",
        r"persist\.vendor\.MB\.wifisalog",
    ]
    c_total = (
        comment_props(sys_prop, drop_patterns)
        + comment_props(prod_prop, drop_patterns)
        + comment_props(sext_prop, drop_patterns)
    )

    sys_updates = {
        "ro.product.system.brand": "Infinix",
        "ro.product.system.manufacturer": "INFINIX",
        "ro.product.system.device": "Infinix-X6833B",
        "ro.product.system.model": "Infinix NOTE 30",
        "ro.product.system.name": "X6833B-GL",
        "ro.sf.lcd_density": "460",
        "ro.treble.enabled": "true",
        "ro.adb.secure": "0",
        "ro.debuggable": "0" if performance_build else "1",
        "ro.secure": "1",
        "persist.sys.usb.config": "mtp,adb",
        "persist.sys.disable_rescue": "true",
        "ro.control_privapp_permissions": "log",
        "ro.vndk.version": "31",
        "ro.product.vndk.version": "31",
        "ro.vendor.transsion.backlight_hal.optimization": "1",
        # Disable Samsung proprietary TEE / Knox / VaultKeeper / Defex / TIMA / KAP checks
        "ro.security.vaultkeeper.feature": "0",
        "ro.security.defex.ux": "0",
        "ro.config.tima": "0",
        "ro.config.knox": "0",
        "ro.config.iccc_version": "none",
        "ro.config.dmverity": "false",
        "ro.config.kap_default_on": "false",
        "ro.config.kap": "false",
        "ro.boot.warranty_bit": "0",
        "ro.warranty_bit": "0",
        "ro.fmp_config": "0",
        "ro.boot.fmp_config": "0",
        "security.ASKS.policy_version": "000000",
        "ro.csc.sales_code": "EUX",
        # MediaTek MT6789 Dual-SIM LTE/WCDMA/GSM RIL + NXP HIDL 1.2 NFC fix
        "persist.radio.multisim.config": "dsds",
        "ro.telephony.default_network": "9,9",
        "ro.nfc.get_caps_supported": "false",
        "ro.nfc.observe_mode_supported": "false",
        # Mali-G57 MC2 native Skia Vulkan HWUI + SkiaGL RenderEngine
        "ro.hwui.use_vulkan": "true",
        "debug.hwui.renderer": "skiavk",
        "debug.renderengine.backend": "skiagl",
        "debug.renderengine.blur_algorithm": "kawase",
        # True 120Hz (8.33ms period) SurfaceFlinger pacing + 2ms HWC min duration
        "vendor.debug.sf.hwc.min.duration": "2000000",
        "debug.sf.high_fps.hwc.min.duration": "2000000",
        "debug.sf.hwc.min.duration": "2000000",
        "debug.sf.late.app.duration": "6800000",
        "debug.sf.late.sf.duration": "5000000",
        "debug.sf.early.app.duration": "7300000",
        "debug.sf.early.sf.duration": "6000000",
        "debug.sf.earlyGl.app.duration": "7300000",
        "debug.sf.earlyGl.sf.duration": "7000000",
        "debug.sf.high_fps.early.app.duration": "7300000",
        "debug.sf.high_fps.early.sf.duration": "6000000",
        "debug.sf.high_fps.earlyGl.app.duration": "7300000",
        "debug.sf.high_fps.earlyGl.sf.duration": "7000000",
        "debug.sf.high_fps.late.app.duration": "6800000",
        "debug.sf.high_fps.late.sf.duration": "5000000",
        "debug.sf.default_idle_timer_ms": "3000",
        "debug.sf.set_idle_timer_ms": "3000",
        "debug.sf.disable_backpressure": "0",
        "debug.sf.enable_gl_backpressure": "1",
        "debug.hwui.initialize_gl_always": "1",
        "ro.surface_flinger.max_frame_buffer_acquired_buffers": "4",
        "ro.surface_flinger.has_wide_color_display": "false",
        "ro.surface_flinger.enable_frame_rate_override": "false",
        "ro.surface_flinger.use_content_detection_for_refresh_rate": "false",
        "ro.surface_flinger.uclamp.min": "350",
        "ro.surface_flinger.set_touch_timer_ms": "3000",
        "ro.surface_flinger.set_idle_timer_ms": "3000",
        "ro.surface_flinger.game_default_frame_rate_override": "120",
        "vendor.debug.sf.cpupolicy": "0",
        # LMK PSI responsiveness + USAP + LITTLE-core dex2oat
        "ro.lmk.psi_complete_stall_ms": "50",
        "ro.lmk.psi_partial_stall_ms": "70",
        "ro.lmk.thrashing_limit": "30",
        "ro.lmk.thrashing_limit_decay": "2",
        "ro.lmk.swap_free_low_percentage": "30",
        "ro.lmk.swap_compression_ratio": "3",
        "dalvik.vm.usap_pool_enabled": "true",
        "dalvik.vm.usap_pool_size_max": "3",
        "dalvik.vm.usap_pool_size_min": "1",
        "dalvik.vm.usap_refill_threshold": "1",
        "persist.device_config.runtime_native.usap_pool_enabled": "true",
        "dalvik.vm.dex2oat64.enabled": "true",
        "dalvik.vm.dex2oat-threads": "4",
        "dalvik.vm.background-dex2oat-threads": "2",
        "dalvik.vm.boot-dex2oat-threads": "4",
        "dalvik.vm.dex2oat-cpu-set": "0,1,2,3,4,5",
        "dalvik.vm.background-dex2oat-cpu-set": "0,1,2,3",
        "persist.dalvik.vm.dex2oat-threads": "4",
        "persist.vendor.mdlog.need_dump": "0",
        "persist.vendor.MB.wifisalog": "0",
        "persist.debug.perfetto.persistent_sysui_tracing_for_bugreport": "0",
        "persist.traced.enable": "0",
        "persist.debug.dalvik.vm.jdwp.enabled": "0",
        # MT6789 X6833B FRP partition is /dev/block/by-name/frp (not Samsung /dev/block/persistent)
        "ro.frp.pst": "/dev/block/by-name/frp",
    }
    if is_64bit_only:
        sys_updates.update({
            "ro.product.cpu.abilist": "arm64-v8a",
            "ro.product.cpu.abilist32": "",
            "ro.product.cpu.abilist64": "arm64-v8a",
            "ro.zygote": "zygote64",
        })
    set_props(sys_prop, sys_updates)

    prod_updates = {
        "ro.product.product.brand": "Infinix",
        "ro.product.product.manufacturer": "INFINIX",
        "ro.product.product.device": "Infinix-X6833B",
        "ro.product.product.model": "Infinix NOTE 30",
        "ro.sf.lcd_density": "460",
    }
    if is_64bit_only:
        prod_updates.update({
            "ro.product.product.cpu.abilist": "arm64-v8a",
            "ro.product.product.cpu.abilist32": "",
            "ro.product.product.cpu.abilist64": "arm64-v8a",
        })
    for k, v in sys_updates.items():
        if k.startswith((
            "ro.surface_flinger.", "ro.lmk.", "ro.hwui.", "ro.nfc.", "ro.sf.",
            "ro.security.", "ro.config.", "debug.sf.", "vendor.debug.sf.",
            "debug.hwui.", "debug.renderengine.", "dalvik.vm.",
        )) or k in {
            "persist.device_config.runtime_native.usap_pool_enabled",
            "persist.radio.multisim.config",
            "ro.telephony.default_network",
            "ro.debuggable",
            "ro.vendor.transsion.backlight_hal.optimization",
        }:
            prod_updates[k] = v
    set_props(prod_prop, prod_updates)

    if sext_prop.exists():
        set_props(sext_prop, {
            "ro.product.system_ext.device": "Infinix-X6833B",
            "ro.product.system_ext.model": "Infinix NOTE 30",
        })

    stats["is_64bit_only"] = is_64bit_only
    stats["build_profile"] = "performance" if performance_build else "debug"
    stats["props_commented"] = c_total
    log(f"Patched build.props (64bit_only={is_64bit_only}, commented {c_total} donor props)")


def patch_kernel510_init_shims(
    work_dir: Path, repo_dir: Path, stats: dict, *, is_64bit_only: bool
) -> None:
    rc_candidates: list[Path] = []
    for base in (
        work_dir / "system" / "system" / "etc" / "init",
        work_dir / "system_ext" / "etc" / "init",
        work_dir / "product" / "etc" / "init",
    ):
        if base.exists():
            for p in sorted(base.glob("*.rc")):
                if "bpf" in p.name.lower() or p.name in ("apexd.rc", "netd.rc", "vold.rc"):
                    rc_candidates.append(p)
    hw_init_rc = work_dir / "system" / "system" / "etc" / "init" / "hw" / "init.rc"
    if hw_init_rc.exists():
        rc_candidates.append(hw_init_rc)

    patched_rcs: list[str] = []
    for rc in rc_candidates:
        txt = rc.read_text(encoding="utf-8", errors="replace")
        orig = txt
        txt = re.sub(r"^\s*reboot_on_failure\b.*$", "    # [X6833B-5.10] disabled reboot_on_failure", txt, flags=re.M)
        if "bpf" in rc.name.lower():
            txt = re.sub(r"^\s*critical\b.*$", "    # [X6833B-5.10] disabled critical", txt, flags=re.M)
            txt = re.sub(
                r"^(\s*)wait_for_prop\s+bpf\.progs_loaded\s+1\s*$",
                r"\1# [X6833B-5.10] non-blocking fallback on Linux 5.10\n\1setprop bpf.progs_loaded 1",
                txt,
                flags=re.M,
            )
        if txt != orig:
            rc.write_text(txt, encoding="utf-8")
            patched_rcs.append(rc.relative_to(work_dir).as_posix())

    init_dir = work_dir / "system" / "system" / "etc" / "init"
    rc_src = repo_dir / "patches" / "init.x6833b_oneui8.rc"
    if rc_src.exists() and init_dir.exists():
        shutil.copy2(rc_src, init_dir / "init.x6833b_oneui8.rc")
        patched_rcs.append("system/system/etc/init/init.x6833b_oneui8.rc(added)")

    idc_dir = work_dir / "system" / "system" / "usr" / "idc"
    if idc_dir.exists():
        (idc_dir / "mtk-tpd.idc").write_text(
            "# Infinix Note 30 (X6833B) MediaTek internal capacitive touchscreen\n"
            "device.internal = 1\n"
            "touch.deviceType = touchScreen\n"
            "touch.orientationAware = 1\n",
            encoding="utf-8",
        )
        patched_rcs.append("system/system/usr/idc/mtk-tpd.idc(added)")

    etc_dir = work_dir / "system" / "system" / "etc"
    audio_fx = etc_dir / "audio_effects.xml"
    audio_fx_sec = etc_dir / "audio_effects_sec.xml"
    if audio_fx.exists() and not audio_fx_sec.exists():
        shutil.copy2(audio_fx, audio_fx_sec)
        patched_rcs.append("system/system/etc/audio_effects_sec.xml(from_audio_effects.xml)")

    if is_64bit_only:
        hw_init_dir = init_dir / "hw"
        for base_name in ("init", "drmserver"):
            src_64 = hw_init_dir / f"{base_name}.zygote64.rc"
            dst_64_32 = hw_init_dir / f"{base_name}.zygote64_32.rc"
            if src_64.exists():
                shutil.copy2(src_64, dst_64_32)
                patched_rcs.append(f"system/system/etc/init/hw/{base_name}.zygote64_32.rc(from_zygote64)")

    log(f"Applied Linux 5.10 init shims: {patched_rcs}")
    stats["patched_init_rcs"] = patched_rcs


def validate_vndk31_apex(apex: Path, build_tools_dir: Path | None) -> int:
    with zipfile.ZipFile(apex) as archive:
        required = {"AndroidManifest.xml", "apex_manifest.pb", "apex_payload.img"}
        if not required.issubset(archive.namelist()):
            raise RuntimeError(f"{apex} is not an uncompressed VNDK APEX")

    aapt2_name = "aapt2.exe" if os.name == "nt" else "aapt2"
    aapt2 = str(build_tools_dir / aapt2_name) if build_tools_dir else aapt2_name
    badging = subprocess.check_output([aapt2, "dump", "badging", str(apex)], text=True, encoding="utf-8")
    package = re.search(r"^package: name='([^']+)'", badging, re.MULTILINE)
    if package is None or package[1] != VNDK31_PACKAGE:
        raise RuntimeError(f"{apex} must contain package {VNDK31_PACKAGE}")
    sdk = re.search(r"^(?:minSdkVersion|sdkVersion):'([0-9]+)'$", badging, re.MULTILINE)
    if sdk is None:
        raise RuntimeError(f"{apex} must declare a numeric minimum SDK")
    min_sdk = int(sdk[1])
    if min_sdk > ONEUI8_MAX_SDK:
        raise RuntimeError(f"{apex} requires SDK {min_sdk}; exceeds {ONEUI8_MAX_SDK}")
    return min_sdk


def patch_vintf_vndk31(
    work_dir: Path, vndk31_apex: Path | None, stats: dict, build_tools_dir: Path | None = None
) -> None:
    for rel in ("system_ext/etc/vintf/manifest.xml", "system/system/etc/vintf/manifest.xml"):
        manifest = work_dir / rel
        if manifest.exists():
            txt = manifest.read_text(encoding="utf-8", errors="replace")
            if "<version>31</version>" not in txt and "</manifest>" in txt:
                block = "    <vendor-ndk>\n        <version>31</version>\n    </vendor-ndk>\n</manifest>"
                manifest.write_text(txt.replace("</manifest>", block, 1), encoding="utf-8")
                log(f"Added VNDK 31 to {rel}")
                stats["vintf_vndk31_added"] = rel
                break

    destination = work_dir / "system_ext" / "apex" / f"{VNDK31_PACKAGE}.apex"
    system_apex = work_dir / "system" / "system" / "apex" / destination.name
    existing = [apex for apex in (destination, system_apex) if apex.exists()]
    if len(existing) > 1:
        raise RuntimeError(f"Multiple copies of {destination.name} in donor images")
    if existing:
        stats["vndk31_apex_min_sdk"] = validate_vndk31_apex(existing[0], build_tools_dir)
        stats["vndk31_apex_injected"] = "already_present"
        return

    if vndk31_apex is not None:
        if not vndk31_apex.exists():
            raise FileNotFoundError(f"Supplied --vndk31-apex not found: {vndk31_apex}")
        min_sdk = validate_vndk31_apex(vndk31_apex, build_tools_dir)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(vndk31_apex, destination)
        log(f"Injected {destination.name} (minimum SDK {min_sdk}) into system_ext/apex/")
        stats["vndk31_apex_injected"] = True
        stats["vndk31_apex_bytes"] = destination.stat().st_size
        stats["vndk31_apex_min_sdk"] = min_sdk
    else:
        log("WARN: com.android.vndk.v31.apex missing and no --vndk31-apex supplied!")
        stats["vndk31_apex_injected"] = False


def patch_selinux_mapping_31(work_dir: Path, repo_dir: Path, stats: dict) -> None:
    sys_map = work_dir / "system" / "system" / "etc" / "selinux" / "mapping"
    injected: list[str] = []
    if sys_map.exists():
        cil31 = sys_map / "31.0.cil"
        compat31 = sys_map / "31.0.compat.cil"
        fallback_dir = repo_dir / "patches" / "selinux"
        if not cil31.exists() and (fallback_dir / "31.0.cil").exists():
            shutil.copy2(fallback_dir / "31.0.cil", cil31)
            injected.append("system/system/etc/selinux/mapping/31.0.cil")
        if not compat31.exists() and (fallback_dir / "31.0.compat.cil").exists():
            shutil.copy2(fallback_dir / "31.0.compat.cil", compat31)
            injected.append("system/system/etc/selinux/mapping/31.0.compat.cil")

    for part in ("system_ext", "product"):
        se_dir = work_dir / part / "etc" / "selinux"
        if (se_dir / f"{part}_sepolicy.cil").exists():
            mp = se_dir / "mapping"
            mp.mkdir(parents=True, exist_ok=True)
            # Empty Samsung's donor 31.0 mapping: Infinix X6833B vendor_sepolicy.cil never references
            # Samsung system_ext/product 31.0 types, whereas Samsung's expandtypeattribute statements
            # fail secilc (-2 / exit 254) against X6833B's vendor policy.
            cil_p = mp / "31.0.cil"
            cil_p.write_text("", encoding="utf-8")
            injected.append(f"{part}/etc/selinux/mapping/31.0.cil(emptied)")
            if part == "system_ext":
                comp_p = mp / "31.0.compat.cil"
                comp_p.write_text("", encoding="utf-8")
                injected.append(f"{part}/etc/selinux/mapping/31.0.compat.cil(emptied)")

    log(f"SELinux 31.0 mapping check: injected={injected}")
    stats["selinux_mapping_31_injected"] = injected


def patch_libutils_for_kernel510(work_dir: Path, stats: dict) -> None:
    patched: list[str] = []
    for rel in ("system/system/lib64/libutils.so", "system/system/lib/libutils.so"):
        lib = work_dir / rel
        if not lib.exists():
            continue
        if patch_libutils(lib):
            patched.append(rel)
        elif b"epoll_pwait2" in lib.read_bytes():
            if rel.endswith("lib64/libutils.so"):
                raise RuntimeError(f"64-bit {lib} imports epoll_pwait2 but lacks pollOnceNs!")
            log(f"WARN: 32-bit {lib} references epoll_pwait2 without pollOnceNs")
    log(f"libutils.so patch result: {patched}")
    stats["libutils_patched"] = patched


def patch_surfaceflinger_for_hwc23(work_dir: Path, stats: dict) -> None:
    candidates = [
        work_dir / "system" / "system" / "lib64" / "libsurfaceflinger.so",
        work_dir / "system_ext" / "lib64" / "libsurfaceflinger.so",
        work_dir / "system" / "system" / "bin" / "surfaceflinger",
    ]
    for sf_lib in candidates:
        if not sf_lib.exists():
            continue
        if patch_surfaceflinger(sf_lib):
            rel = sf_lib.relative_to(work_dir).as_posix()
            log(f"Patched {rel} for HWC 2.3 getDisplayConnectionType")
            stats["surfaceflinger_patched"] = rel
            return
    log("INFO: HidlComposer::getDisplayConnectionType not present in surfaceflinger binaries; skipped")
    stats["surfaceflinger_patched"] = "not_needed"


def install_x6833b_overlays(work_dir: Path, repo_dir: Path, build_tools_dir: Path | None, stats: dict) -> None:
    overlays_dir = repo_dir / "overlays"
    framework_res = work_dir / "system" / "system" / "framework" / "framework-res.apk"
    out_dir = work_dir / "product" / "overlay"
    if not framework_res.exists():
        raise FileNotFoundError(f"framework-res.apk not found: {framework_res}")
    cmd = [
        sys.executable,
        str(repo_dir / "scripts" / "build_overlays.py"),
        "--overlays-dir", str(overlays_dir),
        "--framework-res", str(framework_res),
        "--out-dir", str(out_dir),
    ]
    if build_tools_dir:
        cmd.extend(["--tools-dir", str(build_tools_dir)])
    subprocess.run(cmd, check=True)
    apk = out_dir / "X6833BFrameworkResOverlay.apk"
    if not apk.exists():
        raise RuntimeError(f"Expected overlay missing: {apk}")
    log(f"Installed X6833B overlay: {apk.name}")
    stats["x6833b_overlays"] = [apk.name]


_ERE_SPECIAL = re.compile(r"([.\\+*?\[\]^$(){}|])")
_GENFSCON_RX = re.compile(r'^\s*\(genfscon\s+(\S+)\s+"?([^\s"]+)"?\s+')
_CIL_TYPE_RX = re.compile(r"\((?:type|typealias)\s+([^\s()]+)\)")
_OBJ_CTX_RX = re.compile(r"u:object_r:([^:\s]+):s0")
_SECLABEL_RX = re.compile(r"^(\s*)seclabel\s+u:r:([^:\s]+):s0\s*$")


def escape_fc_path(path: str) -> str:
    return _ERE_SPECIAL.sub(r"\\\1", path)


def unescape_fc_path(pat: str) -> str:
    return re.sub(r"\\(.)", r"\1", pat)


def is_valid_selinux_ctx(ctx: str) -> bool:
    c = ctx.strip()
    if not c or any(ch.isspace() for ch in c) or not c.startswith("u:object_r:"):
        return False
    low = c.lower()
    return "unlabeled" not in low and "<<none>>" not in low


def patch_selinux_genfscon_conflicts(work_dir: Path, repo_dir: Path, stats: dict) -> None:
    vendor_table = repo_dir / "config" / "x6833b_vendor_genfscon.txt"
    if not vendor_table.exists():
        return
    vendor_keys: set[tuple[str, str]] = set()
    for ln in load_lines(vendor_table):
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split(None, 1)
        if len(parts) == 2:
            vendor_keys.add((parts[0], parts[1]))

    cil_candidates = [
        work_dir / "system_ext" / "etc" / "selinux" / "system_ext_sepolicy.cil",
        work_dir / "product" / "etc" / "selinux" / "product_sepolicy.cil",
        work_dir / "system" / "system" / "etc" / "selinux" / "plat_sepolicy.cil",
    ]
    plat_selinux = work_dir / "system" / "system" / "etc" / "selinux"
    if plat_selinux.exists():
        cil_candidates.extend(sorted(plat_selinux.glob("plat_sepolicy_genfs_*.cil")))

    removed_entries: list[str] = []
    for cil in cil_candidates:
        if not cil.exists():
            continue
        lines = load_lines(cil)
        kept: list[str] = []
        file_removed = 0
        for ln in lines:
            m = _GENFSCON_RX.match(ln)
            if m and (m.group(1), m.group(2)) in vendor_keys:
                removed_entries.append(f"{cil.relative_to(work_dir).as_posix()}:{m.group(1)}:{m.group(2)}")
                file_removed += 1
                continue
            kept.append(ln)
        if file_removed:
            write_lines(cil, kept)
            log(f"Stripped {file_removed} vendor-conflicting genfscon rule(s) from {cil.relative_to(work_dir).as_posix()}")
    stats["selinux_genfscon_conflicts_removed"] = removed_entries


def collect_defined_selinux_types(work_dir: Path, repo_dir: Path) -> set[str]:
    donor_cils = [
        work_dir / "system" / "system" / "etc" / "selinux" / "plat_sepolicy.cil",
        work_dir / "system" / "system" / "etc" / "selinux" / "mapping" / "31.0.cil",
        work_dir / "system" / "system" / "etc" / "selinux" / "mapping" / "31.0.compat.cil",
        work_dir / "system_ext" / "etc" / "selinux" / "system_ext_sepolicy.cil",
        work_dir / "system_ext" / "etc" / "selinux" / "mapping" / "31.0.cil",
        work_dir / "system_ext" / "etc" / "selinux" / "mapping" / "31.0.compat.cil",
        work_dir / "product" / "etc" / "selinux" / "product_sepolicy.cil",
        work_dir / "product" / "etc" / "selinux" / "mapping" / "31.0.cil",
        work_dir / "product" / "etc" / "selinux" / "mapping" / "31.0.compat.cil",
    ]
    present_cils = [p for p in donor_cils if p.exists()]
    if not present_cils:
        return set()
    defined: set[str] = set()
    for cil in present_cils:
        defined.update(_CIL_TYPE_RX.findall(cil.read_text(encoding="utf-8", errors="replace")))
    vendor_types_file = repo_dir / "config" / "x6833b_vendor_types.txt"
    if vendor_types_file.exists():
        for ln in load_lines(vendor_types_file):
            s = ln.strip()
            if s and not s.startswith("#"):
                defined.add(s)
    return defined


def sanitize_selinux_contexts_and_rc(work_dir: Path, repo_dir: Path, stats: dict) -> set[str]:
    defined = collect_defined_selinux_types(work_dir, repo_dir)
    if not defined:
        return set()

    se_dirs = [
        work_dir / "system" / "system" / "etc" / "selinux",
        work_dir / "system_ext" / "etc" / "selinux",
        work_dir / "product" / "etc" / "selinux",
    ]
    prop_remapped: list[str] = []
    seapp_remapped: list[str] = []
    other_ctx_remapped: list[str] = []
    rc_seclabels_removed: list[str] = []

    for se_dir in se_dirs:
        if not se_dir.exists():
            continue
        for pc in sorted(se_dir.glob("*property_contexts*")):
            if not pc.is_file():
                continue
            lines = load_lines(pc)
            out: list[str] = []
            changed = 0
            for ln in lines:
                s = ln.strip()
                if not s or s.startswith("#"):
                    out.append(ln)
                    continue

                def _fix_prop(m: re.Match[str]) -> str:
                    nonlocal changed
                    t = m.group(1)
                    if t not in defined:
                        changed += 1
                        prop_remapped.append(f"{pc.relative_to(work_dir).as_posix()}:{t}")
                        return "u:object_r:exported_default_prop:s0"
                    return m.group(0)

                out.append(_OBJ_CTX_RX.sub(_fix_prop, ln))
            if changed:
                write_lines(pc, out)
                log(f"Remapped {changed} undefined property context(s) in {pc.relative_to(work_dir).as_posix()}")

        for sc in sorted(se_dir.glob("*seapp_contexts*")):
            if not sc.is_file():
                continue
            lines = load_lines(sc)
            out = []
            changed = 0
            for ln in lines:
                s = ln.strip()
                if not s or s.startswith("#"):
                    out.append(ln)
                    continue

                def _fix_seapp(m: re.Match[str]) -> str:
                    nonlocal changed
                    key, val = m.group(1), m.group(2)
                    if val not in defined:
                        changed += 1
                        fb = "app_data_file" if key == "type" else "untrusted_app"
                        seapp_remapped.append(f"{sc.relative_to(work_dir).as_posix()}:{key}={val}->{fb}")
                        return f"{key}={fb}"
                    return m.group(0)

                out.append(re.sub(r"\b(type|domain)=([^\s]+)", _fix_seapp, ln))
            if sc.name == "plat_seapp_contexts" and not any("user=oem_*" in l for l in out):
                # Samsung One UI assigns OEM UIDs 5000-5999 (oem_5004..oem_5026: scloud, scpm, sharelive/QuickShare,
                # beaconmanager, ipsgeofence, cmh, etc.) whose seapp rules live in Samsung's vendor_seapp_contexts.
                # Provide standard prefix rules so Zygote selinux_android_setcontext() succeeds on non-Samsung vendor.
                out.extend([
                    "user=oem_* seinfo=platform isPrivApp=true domain=priv_app type=privapp_data_file levelFrom=user",
                    "user=oem_* seinfo=platform domain=platform_app type=app_data_file levelFrom=user",
                    "user=oem_* isPrivApp=true domain=priv_app type=privapp_data_file levelFrom=user",
                    "user=oem_* domain=untrusted_app type=app_data_file levelFrom=user",
                ])
                changed += 4
                seapp_remapped.append("plat_seapp_contexts:added_user=oem_*_rules")
            if changed:
                write_lines(sc, out)
                log(f"Remapped {changed} undefined seapp context(s) in {sc.relative_to(work_dir).as_posix()}")

        for glob_pat, fallback_type in (
            ("*file_contexts*", "system_file"),
            ("*_service_contexts*", "default_android_service"),
            ("*hwservice_contexts*", "default_android_hwservice"),
        ):
            for cf in sorted(se_dir.glob(glob_pat)):
                if not cf.is_file():
                    continue
                lines = load_lines(cf)
                out = []
                changed = 0
                for ln in lines:
                    s = ln.strip()
                    if not s or s.startswith("#"):
                        out.append(ln)
                        continue

                    def _fix_obj(m: re.Match[str]) -> str:
                        nonlocal changed
                        t = m.group(1)
                        if t not in defined:
                            changed += 1
                            other_ctx_remapped.append(f"{cf.relative_to(work_dir).as_posix()}:{t}->{fallback_type}")
                            return f"u:object_r:{fallback_type}:s0"
                        return m.group(0)

                    out.append(_OBJ_CTX_RX.sub(_fix_obj, ln))
                if changed:
                    write_lines(cf, out)
                    log(f"Remapped {changed} undefined context(s) in {cf.relative_to(work_dir).as_posix()}")

    for init_base in (
        work_dir / "system" / "system" / "etc" / "init",
        work_dir / "system_ext" / "etc" / "init",
        work_dir / "product" / "etc" / "init",
    ):
        if not init_base.exists():
            continue
        for rc in sorted(init_base.rglob("*.rc")):
            lines = load_lines(rc)
            out = []
            changed = 0
            for ln in lines:
                m = _SECLABEL_RX.match(ln)
                if m and m.group(2) not in defined:
                    changed += 1
                    rc_seclabels_removed.append(f"{rc.relative_to(work_dir).as_posix()}:{m.group(2)}")
                    out.append(f"{m.group(1)}# [X6833B-port] removed undefined seclabel u:r:{m.group(2)}:s0")
                    continue
                out.append(ln)
            if changed:
                write_lines(rc, out)
                log(f"Removed {changed} undefined seclabel(s) in {rc.relative_to(work_dir).as_posix()}")

    # Ensure every `socket <name>` declared in system/system_ext/product init/*.rc has an explicit
    # file_contexts entry (Samsung ships napproxyd/imsd/perfmond/etc. in vendor_file_contexts;
    # without them, init falls back to socket_device which SELinux enforcing denies, causing netd
    # to fail NapProxyListener and restart zygote every 5s).
    plat_fc = work_dir / "system" / "system" / "etc" / "selinux" / "plat_file_contexts"
    added_socket_contexts: list[str] = []
    if plat_fc.is_file():
        known_fc_text = "\n".join(
            cf.read_text(encoding="utf-8", errors="replace")
            for cf in (
                plat_fc,
                work_dir / "system_ext" / "etc" / "selinux" / "system_ext_file_contexts",
                work_dir / "product" / "etc" / "selinux" / "product_file_contexts",
            )
            if cf.is_file()
        )
        rc_sockets: set[str] = set()
        for init_base in (
            work_dir / "system" / "system" / "etc" / "init",
            work_dir / "system_ext" / "etc" / "init",
            work_dir / "product" / "etc" / "init",
        ):
            if not init_base.exists():
                continue
            for rc in sorted(init_base.rglob("*.rc")):
                for ln in load_lines(rc):
                    m_sock = re.match(r"^\s*socket\s+([A-Za-z0-9_.-]+)\s+", ln)
                    if m_sock:
                        rc_sockets.add(m_sock.group(1))
        plat_fc_lines = load_lines(plat_fc)
        for sock_name in sorted(rc_sockets):
            sock_path = f"/dev/socket/{sock_name}"
            if re.search(rf"^{re.escape(sock_path)}(?:\s|\()", known_fc_text, flags=re.M):
                continue
            plat_fc_lines.append(f"{sock_path}\tu:object_r:dnsproxyd_socket:s0")
            added_socket_contexts.append(sock_name)
        if not re.search(r"^/data/overlays\(", known_fc_text, flags=re.M):
            plat_fc_lines.append("/data/overlays(/.*)?\tu:object_r:system_app_data_file:s0")
            added_socket_contexts.append("/data/overlays")
        if added_socket_contexts:
            write_lines(plat_fc, plat_fc_lines)
            log(f"Added {len(added_socket_contexts)} missing context(s) to plat_file_contexts: {added_socket_contexts}")

    # Ensure Samsung framework-written vendor/system properties missing from X6833B vendor_property_contexts
    # are writable by system_server under SELinux Enforcing (prevents SemWifiApChipInfo RuntimeException crash!).
    plat_pc = work_dir / "system" / "system" / "etc" / "selinux" / "plat_property_contexts"
    added_prop_contexts: list[str] = []
    if plat_pc.is_file():
        pc_lines = load_lines(plat_pc)
        pc_text = "\n".join(pc_lines)
        samsung_extra_props = (
            ("vendor.wifi.dualconcurrent.interface", "u:object_r:exported_system_prop:s0 exact string"),
            ("persist.audio.sales_code", "u:object_r:audio_prop:s0 exact string"),
            ("service.camera.running", "u:object_r:exported_system_prop:s0 exact string"),
        )
        for prop_key, prop_ctx in samsung_extra_props:
            if not re.search(rf"^{re.escape(prop_key)}\s+", pc_text, flags=re.M):
                pc_lines.append(f"{prop_key}\t{prop_ctx}")
                added_prop_contexts.append(prop_key)
        if added_prop_contexts:
            write_lines(plat_pc, pc_lines)
            log(f"Added {len(added_prop_contexts)} Samsung property context(s) to plat_property_contexts: {added_prop_contexts}")

    # Allow SystemUI (platform_app) to write Samsung lockscreen/QS properties under SELinux Enforcing
    # (prevents SystemUI RuntimeException crash on sys.locksecured & sys.tile.lazy_booted!).
    sysext_pc = work_dir / "system_ext" / "etc" / "selinux" / "system_ext_property_contexts"
    if sysext_pc.is_file():
        spc_lines = load_lines(sysext_pc)
        spc_text = "\n".join(spc_lines)
        sysui_prop_type = "aod_prop" if "aod_prop" in defined else "config_prop"
        for prop_key in ("sys.locksecured", "sys.tile.lazy_booted"):
            if not re.search(rf"^{re.escape(prop_key)}\s+", spc_text, flags=re.M):
                spc_lines.append(f"{prop_key}\tu:object_r:{sysui_prop_type}:s0 exact string")
                added_prop_contexts.append(f"system_ext:{prop_key}->{sysui_prop_type}")
        if any(x.startswith("system_ext:") for x in added_prop_contexts):
            write_lines(sysext_pc, spc_lines)
            log(f"Added SystemUI writable properties to system_ext_property_contexts ({sysui_prop_type})")

    stats["selinux_property_contexts_remapped"] = prop_remapped
    stats["selinux_seapp_contexts_remapped"] = seapp_remapped
    stats["selinux_other_contexts_remapped"] = other_ctx_remapped
    stats["rc_undefined_seclabels_removed"] = rc_seclabels_removed
    stats["selinux_socket_contexts_added"] = added_socket_contexts
    stats["selinux_property_contexts_added"] = added_prop_contexts
    return defined


def load_extra_metadata(work_dir: Path, merged_parts: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    cfg_dir = work_dir / "config"
    extra_fs: dict[str, str] = {}
    extra_fc: dict[str, str] = {}
    for pname in merged_parts:
        for ln in load_lines(cfg_dir / f"{pname}_fs_config"):
            parts = ln.strip().split(None, 1)
            if len(parts) != 2:
                continue
            norm = parts[0].lstrip("/")
            if norm == pname or norm == "":
                extra_fs[pname] = parts[1]
            elif norm.startswith(f"{pname}/"):
                extra_fs[norm] = parts[1]
            else:
                extra_fs[f"{pname}/{norm}"] = parts[1]
        for ln in load_lines(cfg_dir / f"{pname}_file_contexts"):
            parts = ln.strip().split()
            if len(parts) < 2 or ln.strip().startswith("#"):
                continue
            norm = unescape_fc_path(parts[0]).lstrip("/")
            if norm == pname or norm == "":
                extra_fc[pname] = parts[-1]
            elif norm.startswith(f"{pname}/"):
                extra_fc[norm] = parts[-1]
            else:
                extra_fc[f"{pname}/{norm}"] = parts[-1]
    return extra_fs, extra_fc


def sync_erofs_configs(
    work_dir: Path,
    part: str,
    extra_fs: dict[str, str],
    extra_fc: dict[str, str],
    defined_types: set[str] | None = None,
) -> tuple[Path, Path]:
    cfg_dir = work_dir / "config"
    fs_cfg = cfg_dir / f"{part}_fs_config"
    fc_cfg = cfg_dir / f"{part}_file_contexts"
    part_dir = work_dir / part

    existing_fs: dict[str, str] = {}
    for ln in load_lines(fs_cfg):
        s = ln.strip()
        if s:
            existing_fs[s.split()[0]] = s

    existing_fc = load_lines(fc_cfg)
    sanitized_fc: list[str] = []
    fc_exact: set[str] = set()
    fc_unescaped: set[str] = set()
    for ln in existing_fc:
        s = ln.strip()
        if not s or s.startswith("#"):
            sanitized_fc.append(ln)
            continue
        parts = s.split()
        pat = parts[0]
        if len(parts) >= 2 and defined_types:
            m_ctx = _OBJ_CTX_RX.search(parts[-1])
            if m_ctx and m_ctx.group(1) not in defined_types:
                ln = f"{pat} u:object_r:system_file:s0"
        sanitized_fc.append(ln)
        fc_exact.add(pat)
        fc_unescaped.add(unescape_fc_path(pat))
    existing_fc = sanitized_fc

    walk_entries: list[tuple[str, Path]] = []
    for root, dirs, files in os.walk(part_dir, followlinks=False):
        dirs.sort()
        files.sort()
        rel_root = Path(root).relative_to(part_dir)
        for name in dirs + files:
            rel = (rel_root / name).as_posix()
            walk_entries.append((rel, Path(root) / name))

    sample_rels = [rel for rel, _ in walk_entries[:200]]
    fs_templates = [
        ("slash_rel", lambda r: f"/{r}"),
        ("slash_part_rel", lambda r: f"/{part}/{r}"),
        ("bare_rel", lambda r: r),
        ("bare_part_rel", lambda r: f"{part}/{r}"),
    ]
    fs_scores = {name: sum(1 for r in sample_rels if fn(r) in existing_fs) for name, fn in fs_templates}
    best_fs_name, best_fs_fn = max(fs_templates, key=lambda kv: fs_scores[kv[0]])

    fc_templates = [
        ("slash_rel", lambda r: f"/{r}"),
        ("slash_part_rel", lambda r: f"/{part}/{r}"),
    ]
    fc_scores = {name: sum(1 for r in sample_rels if fn(r) in fc_unescaped) for name, fn in fc_templates}
    best_fc_name, best_fc_fn = max(fc_templates, key=lambda kv: fc_scores[kv[0]])

    mount_point = f"/{part}" if "part_rel" in best_fs_name else "/"
    mkfs_opts_file = cfg_dir / f"{part}_mkfs_options"
    if mkfs_opts_file.exists():
        m = re.search(r"--mount-point[=\s]+(\S+)", mkfs_opts_file.read_text(encoding="utf-8", errors="replace"))
        if m:
            mount_point = m.group(1).strip('"\'')
    elif (cfg_dir / f"{part}_mount_point").exists():
        mp_txt = (cfg_dir / f"{part}_mount_point").read_text(encoding="utf-8").strip()
        if mp_txt:
            mount_point = mp_txt
    (cfg_dir / f"{part}_mount_point").write_text(mount_point + "\n", encoding="utf-8")

    new_fs_lines: list[str] = []
    seen_keys: set[str] = set()
    for hk in ("/", "/lost+found", part, f"/{part}", f"{part}/lost+found", f"/{part}/lost+found"):
        if hk in existing_fs and hk not in seen_keys:
            new_fs_lines.append(existing_fs[hk])
            seen_keys.add(hk)
    if "/" not in seen_keys:
        new_fs_lines.insert(0, "/ 0 0 0755")
        seen_keys.add("/")
    if mount_point != "/" and mount_point not in seen_keys and mount_point.lstrip("/") not in seen_keys:
        new_fs_lines.append(f"{mount_point} 0 0 0755")
        seen_keys.add(mount_point)

    matched_fs = 0
    fallback_fs = 0
    added_fc = 0
    for rel, full in walk_entries:
        fs_key = best_fs_fn(rel)
        if fs_key in existing_fs:
            new_fs_lines.append(existing_fs[fs_key])
            matched_fs += 1
        elif part == "system" and rel in extra_fs:
            new_fs_lines.append(f"{fs_key} {extra_fs[rel]}")
            matched_fs += 1
        else:
            if full.is_symlink():
                uid_gid_mode = "0 0 0644"
            elif full.is_dir():
                uid_gid_mode = "0 2000 0755" if rel.endswith("/bin") or rel == "bin" else "0 0 0755"
            elif "/bin/" in f"/{rel}" or rel.endswith(".sh"):
                uid_gid_mode = "0 2000 0755"
            else:
                uid_gid_mode = "0 0 0644"
            new_fs_lines.append(f"{fs_key} {uid_gid_mode}")
            fallback_fs += 1

        fc_raw = best_fc_fn(rel)
        if fc_raw not in fc_unescaped:
            fc_pat = "/" + escape_fc_path(fc_raw.lstrip("/"))
            if fc_pat not in fc_exact:
                cand_ctx = extra_fc.get(rel, "") if part == "system" else ""
                cand_valid = is_valid_selinux_ctx(cand_ctx)
                if cand_valid and defined_types:
                    m_ctx = _OBJ_CTX_RX.search(cand_ctx)
                    cand_valid = bool(m_ctx and m_ctx.group(1) in defined_types)
                if cand_valid:
                    ctx = cand_ctx
                elif part == "system" and "/" not in rel:
                    ctx = "u:object_r:rootfs:s0"
                elif "/lib/" in f"/{rel}" or "/lib64/" in f"/{rel}" or rel.endswith(".so"):
                    ctx = "u:object_r:system_lib_file:s0"
                else:
                    ctx = "u:object_r:system_file:s0"
                existing_fc.append(f"{fc_pat} {ctx}")
                fc_exact.add(fc_pat)
                fc_unescaped.add(fc_raw)
                added_fc += 1

    total_entries = len(walk_entries)
    hit_pct = (100.0 * matched_fs / total_entries) if total_entries else 100.0
    log(
        f"Synced {part} EROFS configs: preserved {matched_fs}/{total_entries} ({hit_pct:.1f}%), "
        f"+{fallback_fs} fallback fs_config, +{added_fc} file_contexts, mp={mount_point}"
    )
    if existing_fs and total_entries >= 50 and hit_pct < 80.0:
        raise RuntimeError(f"fs_config match rate for {part} is only {hit_pct:.1f}%! Refusing to pack.")

    write_lines(fs_cfg, new_fs_lines)
    write_lines(fc_cfg, existing_fc)
    return fs_cfg, fc_cfg


def patch_battery_online_in_services(work_dir: Path, apktool_jar: Path | None, stats: dict) -> None:
    """Fix One UI '⚡0' battery icon & 'Not charging (incompatible charger)' popup on non-Samsung HALs.

    On Infinix X6833B (standard AOSP/MTK health HAL without vendor.samsung.hardware.health),
    SehHealthInfo.batteryOnline remains 0 (BatteryManager.BATTERY_ONLINE_INCOMPATIBLE_CHARGER),
    which makes One UI SystemUI show '⚡0' and pop up 'The connected charger is incompatible'.
    Patch BatteryService.processValuesLocked() to derive standard BATTERY_ONLINE_* (NONE=1, TA=3,
    USB=4, WIRELESS=10) from mPlugType whenever batteryOnline == 0, and remove stale services.odex/vdex.
    """
    services_jar = work_dir / "system" / "system" / "framework" / "services.jar"
    if not apktool_jar or not apktool_jar.is_file() or not services_jar.is_file():
        stats["battery_online_patched"] = False
        return

    tmp_root = work_dir / "_services_patch_tmp"
    dec_dir = tmp_root / "dec"
    rebuilt_jar = tmp_root / "services_rebuilt.jar"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    tmp_root.mkdir(parents=True, exist_ok=True)

    try:
        subprocess.run(
            ["java", "-jar", str(apktool_jar), "d", "-f", "--no-res", "-o", str(dec_dir), str(services_jar)],
            check=True,
        )
        bs_smali = dec_dir / "smali" / "com" / "android" / "server" / "BatteryService.smali"
        if not bs_smali.is_file():
            raise RuntimeError(f"BatteryService.smali not found in {dec_dir}")

        src = bs_smali.read_text(encoding="utf-8")
        anchor_rx = re.compile(
            r"(    iget-object (?P<seh>v\d+), (?P<this>v\d+), Lcom/android/server/BatteryService;->mSehHealthInfo:Lvendor/samsung/hardware/health/SehHealthInfo;\s+"
            r"invoke-static \{(?P=seh)\}, Lcom/android/server/BatteryService;->plugType\(Lvendor/samsung/hardware/health/SehHealthInfo;\)I\s+"
            r"move-result (?P<plug>v\d+)\s+"
            r"iput (?P=plug), (?P=this), Lcom/android/server/BatteryService;->mPlugType:I)"
        )
        m = anchor_rx.search(src)
        if not m:
            raise RuntimeError("Failed to locate mPlugType anchor in BatteryService.processValuesLocked")

        seh = m.group("seh")
        plug = m.group("plug")
        inject = (
            f"{m.group(1)}\n\n"
            f"    iget v2, {seh}, Lvendor/samsung/hardware/health/SehHealthInfo;->batteryOnline:I\n\n"
            f"    if-nez v2, :cond_x6833b_online_ok\n\n"
            f"    const/4 v2, 0x1\n\n"
            f"    const/4 v5, 0x1\n\n"
            f"    if-ne {plug}, v5, :cond_x6833b_chk_usb\n\n"
            f"    const/4 v2, 0x3\n\n"
            f"    goto :cond_x6833b_set_online\n\n"
            f"    :cond_x6833b_chk_usb\n"
            f"    const/4 v5, 0x2\n\n"
            f"    if-ne {plug}, v5, :cond_x6833b_chk_wl\n\n"
            f"    const/4 v2, 0x4\n\n"
            f"    goto :cond_x6833b_set_online\n\n"
            f"    :cond_x6833b_chk_wl\n"
            f"    const/4 v5, 0x4\n\n"
            f"    if-ne {plug}, v5, :cond_x6833b_set_online\n\n"
            f"    const/16 v2, 0xa\n\n"
            f"    :cond_x6833b_set_online\n"
            f"    iput v2, {seh}, Lvendor/samsung/hardware/health/SehHealthInfo;->batteryOnline:I\n\n"
            f"    :cond_x6833b_online_ok"
        )
        bs_smali.write_text(src[: m.start()] + inject + src[m.end() :], encoding="utf-8")

        # Disable Samsung KnoxGuardSeService ("Your phone is locked because Device Services
        # was uninstalled without authorization" KNOXGUARD lockscreen when KnoxGuard APK is pruned):
        # 1) Skip StartKnoxGuard in SystemServer (same branch Samsung uses for FactoryBinary).
        # 2) Stub KnoxGuard Utils.setRemoteLockToLockscreen(..., Z)V -> return-void.
        kg_disabled = False
        sys_srv_smali = dec_dir / "smali" / "com" / "android" / "server" / "SystemServer.smali"
        if sys_srv_smali.is_file():
            ss_src = sys_srv_smali.read_text(encoding="utf-8")
            kg_rx = re.compile(
                r'(    if-nez v\d+, (?P<lbl>:cond_\w+)\s+const-string(?:/jumbo)? v\d+, "StartKnoxGuard")'
            )
            m_kg = kg_rx.search(ss_src)
            if m_kg:
                lbl = m_kg.group("lbl")
                patched_block = re.sub(
                    r"^    if-nez v\d+, :cond_\w+",
                    f"    goto/16 {lbl}",
                    m_kg.group(1),
                    count=1,
                )
                sys_srv_smali.write_text(
                    ss_src[: m_kg.start()] + patched_block + ss_src[m_kg.end() :],
                    encoding="utf-8",
                )
                kg_disabled = True
        for kg_utils in dec_dir.glob("smali*/com/samsung/android/knoxguard/service/utils/Utils.smali"):
            ku_src = kg_utils.read_text(encoding="utf-8")
            lock_rx = re.compile(
                r"(\.method public static setRemoteLockToLockscreen\([^)]+Landroid/os/Bundle;Z\)V\s+\.locals \d+\s+)(.*?)(\.end method)",
                flags=re.S,
            )
            if lock_rx.search(ku_src):
                ku_src = lock_rx.sub(r"\1    return-void\n\3", ku_src, count=1)
                kg_utils.write_text(ku_src, encoding="utf-8")
                kg_disabled = True
        stats["knoxguard_disabled"] = kg_disabled
        log(f"Disabled Samsung KnoxGuardSeService lockscreen in services.jar: {kg_disabled}")

        subprocess.run(
            ["java", "-jar", str(apktool_jar), "b", "-f", "-o", str(rebuilt_jar), str(dec_dir)],
            check=True,
        )

        with zipfile.ZipFile(rebuilt_jar, "r") as zr:
            dex_names = sorted(
                (n for n in zr.namelist() if re.fullmatch(r"classes\d*\.dex", n)),
                key=lambda n: 1 if n == "classes.dex" else int(n[7:-4]),
            )
            if not dex_names:
                raise RuntimeError("Rebuilt services.jar contains no classes*.dex entries")
            rebuilt_dexes = {n: zr.read(n) for n in dex_names}

        all_dex_blob = b"".join(rebuilt_dexes.values())
        for required_cls in (
            b"Lcom/android/server/BatteryService;",
            b"Lcom/android/server/utils/TimingsTraceAndSlog;",
        ):
            if required_cls not in all_dex_blob:
                raise RuntimeError(f"Rebuilt services.jar missing required class {required_cls!r} (dexes={dex_names})")

        patched_jar = tmp_root / "services_patched.jar"
        orig_dex_date = (2009, 1, 1, 0, 0, 0)
        with zipfile.ZipFile(services_jar, "r") as zin, zipfile.ZipFile(patched_jar, "w") as zout:
            for item in zin.infolist():
                if re.fullmatch(r"classes\d*\.dex", item.filename):
                    orig_dex_date = item.date_time
                    continue
                zout.writestr(item, zin.read(item.filename))
            for dex_name in dex_names:
                zi = zipfile.ZipInfo(dex_name, date_time=orig_dex_date)
                zi.compress_type = zipfile.ZIP_STORED
                zout.writestr(zi, rebuilt_dexes[dex_name])
        aligned_jar = tmp_root / "services_aligned.jar"
        zipalign_bin = shutil.which("zipalign")
        if zipalign_bin:
            subprocess.run([zipalign_bin, "-f", "-p", "4", str(patched_jar), str(aligned_jar)], check=True)
            shutil.copy2(aligned_jar, services_jar)
        else:
            shutil.copy2(patched_jar, services_jar)

        # Remove stale precompiled oat/vdex/prof for services.jar so ART compiles patched bytecode
        fw_dir = services_jar.parent
        removed_oat: list[str] = []
        for stale in (
            fw_dir / "oat" / "arm64" / "services.odex",
            fw_dir / "oat" / "arm64" / "services.vdex",
            fw_dir / "oat" / "arm64" / "services.art",
            fw_dir / "services.jar.prof",
            fw_dir / "services.jar.bprof",
        ):
            if stale.exists():
                stale.unlink()
                removed_oat.append(stale.name)

        log(
            f"Patched BatteryService.processValuesLocked() batteryOnline fallback in services.jar "
            f"(dexes={dex_names}, removed oat: {removed_oat})"
        )
        stats["battery_online_patched"] = True
        stats["services_dex_files"] = dex_names
        stats["services_oat_removed"] = removed_oat
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", required=True, type=Path)
    ap.add_argument("--repo-dir", required=True, type=Path)
    ap.add_argument("--build-tools-dir", type=Path, default=None)
    ap.add_argument("--vndk31-apex", type=Path, default=None)
    ap.add_argument("--apktool-jar", type=Path, default=None)
    ap.add_argument("--donor-version", default="SM-A165F-EUX")
    ap.add_argument("--skip-debloat", action="store_true")
    ap.add_argument("--performance-build", action="store_true")
    args = ap.parse_args()

    stats: dict = {"target": "Infinix-X6833B", "donor": args.donor_version}
    is_64bit_only = detect_64bit_only(args.work_dir)
    if not args.skip_debloat:
        apply_debloat(args.work_dir, args.repo_dir / "config" / "debloat.txt", stats)
    merged_extra = merge_samsung_extra_partitions(args.work_dir, stats)
    patch_props(args.work_dir, stats, is_64bit_only=is_64bit_only, performance_build=args.performance_build)
    patch_kernel510_init_shims(args.work_dir, args.repo_dir, stats, is_64bit_only=is_64bit_only)
    patch_selinux_mapping_31(args.work_dir, args.repo_dir, stats)
    patch_selinux_genfscon_conflicts(args.work_dir, args.repo_dir, stats)
    defined_types = sanitize_selinux_contexts_and_rc(args.work_dir, args.repo_dir, stats)
    patch_vintf_vndk31(args.work_dir, args.vndk31_apex, stats, args.build_tools_dir)
    patch_libutils_for_kernel510(args.work_dir, stats)
    patch_surfaceflinger_for_hwc23(args.work_dir, stats)
    patch_battery_online_in_services(args.work_dir, args.apktool_jar, stats)
    vib_lib = args.work_dir / "system" / "system" / "lib64" / "libvibratorservice.so"
    if vib_lib.exists():
        vib_patched = patch_vibrator_seh(vib_lib)
        log(f"Patched Samsung ISehVibrator AidlHalWrapper methods ({len(vib_patched)}): {vib_patched[:5]}...")
        stats["vibrator_seh_patched"] = vib_patched
    else:
        stats["vibrator_seh_patched"] = []
    ks2_bin = args.work_dir / "system" / "system" / "bin" / "keystore2"
    if ks2_bin.exists():
        ks2_patched = patch_keystore2_seh(ks2_bin)
        log(f"Patched Samsung keystore2 get_rot_value() ISehKeyMintExtension panic: {ks2_patched}")
        stats["keystore2_seh_patched"] = ks2_patched
    else:
        stats["keystore2_seh_patched"] = False
    install_x6833b_overlays(args.work_dir, args.repo_dir, args.build_tools_dir, stats)

    extra_fs, extra_fc = load_extra_metadata(args.work_dir, merged_extra)
    for part in ("system", "product", "system_ext"):
        if (args.work_dir / part).exists():
            sync_erofs_configs(args.work_dir, part, extra_fs, extra_fc, defined_types=defined_types)

    report_path = args.work_dir / "port_report.json"
    report_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    log(f"Porting step completed cleanly -> {report_path}")


if __name__ == "__main__":
    main()
