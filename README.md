# Official Samsung One UI 9.0 (Android 17) Port — Infinix Note 30 (`X6833B`)

[![Download Latest Release](https://img.shields.io/github/v/release/Rimsovannara/oneui8_port_infinix_X6833B?label=Download%20One%20UI%209.0&style=for-the-badge&color=1428A0)](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/releases/latest)
[![Build Status](https://img.shields.io/github/actions/workflow/status/Rimsovannara/oneui8_port_infinix_X6833B/Build%20OneUI8%20Port.yml?style=for-the-badge&label=CI%20Build)](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/actions)

100% clean **Official Samsung One UI 9.0 (Android 17, SDK `37.0`)** port from **Galaxy A16 4G (`SM-A165F` / exact 1:1 `MT6789` Helio G99 twin)** for **Infinix Note 30 (`X6833B`)**, built directly from Samsung's official FUS server via `samloader-rs` with zero third-party repacks.

---

## ROM Details

| Item | Value |
| :--- | :--- |
| **Target** | Infinix Note 30 (`X6833B`, `MT6789`) |
| **Donor** | Official Galaxy A16 4G (`SM-A165F`, `EUX`, `A165FXXSCEZK1`) |
| **Android** | Android 17.0 (`CP2A.260605.016`, One UI `9.0` / `90000`, SDK `37.0`) |
| **SoC Match** | **1:1 Helio G99 (`MT6789`) + Mali-G57 MC2** |
| **Base Vendor** | Stock XOS 14 (`VNDK 31`, Linux `5.10.209`) |
| **Partitions** | `system` (+ `optics`/`prism`), `product`, `system_ext` |
| **GApps** | Full Official GMS + Play Store included |
| **Status** | Live-verified on `X6833B` (`r17`, clean direct boot + multi-reboot verified, `sys.boot_completed=1`, SELinux Enforcing, **0 crashes**, real battery `⚡100` / USB charging `online:4`, zero KnoxGuard lock, Galaxy Themes DB fixed, True 120 Hz, `NVT-ts` touch, 12-bit IPS LCD + ALS, Wi-Fi, BT, Audio, One UI Home & SecSetupWizard) |

---

## Quick Flash Guide

1. Download all split `.zip.000`–`.zip.002` parts from [**Releases**](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/releases/latest) and join them (`cat *.zip.* > OneUI9-X6833B.zip` or 7-Zip).
2. Boot **OrangeFox / PBRP / SHRP / TWRP**.
3. Flash the ZIP (updates `system`, `product`, `system_ext` on the active slot only — stock `vendor` and `boot` are untouched).
4. First install: **Wipe → Format Data → `yes`**.
5. Tap **Reboot → System**. *(Tip: on MultiBoot first boot, press Power OFF → ON once if touch needs `NVT-ts` wake.)*

---

<details>
<summary><b>Technical Adaptations for X6833B (MT6789 / Linux 5.10)</b></summary>

- **Official Samsung FUS Source:** Downloads & decrypts `SM-A165F` (`EUX`, `A165FXXSCEZK1`) directly from Samsung's official FUS server via `samloader-rs` and unpacks `super.img`, `optics.img`, and `prism.img`.
- **Native `/optics` & `/prism` Integration:** Merges Samsung's CSC partitions directly into `system.img` root so regional configs and overlays load without fstab modifications.
- **Non-Samsung TEE & RescueParty Safety:** Strips Knox, VaultKeeper, Proca, CASS, TIMA, Defex, HDM, FMM, `fabric_crypto`, `sveservice`, and `SamsungDeviceHealthManagerService` (`sdhms`), disables `KnoxGuardSeService` lockscreen in `services.jar` (prevents false "Device Services uninstalled" lock), and patches Samsung `/system/bin/keystore2` `get_rot_value()` `ISehKeyMintExtension` panic for clean 2nd-boot FBE `/data` decryption.
- **AArch64 `ISehVibrator` Fix:** Redirects 19 Samsung-only `ISehVibrator` null-dereference methods in `libvibratorservice.so` to compiled `HalWrapper::unsupported()` (preserving BTI) while keeping standard AOSP `IVibrator` working.
- **SELinux Enforcing & Linux `5.10.209` Compatibility:** Patches `libutils.so` (`epoll_pwait2` → `epoll_pwait`), patches `libsurfaceflinger.so` (HWC 2.3), injects official `com.android.vndk.v31.apex`, reconciles `31.0.cil` + `genfscon`, adds Samsung init socket labels + `user=oem_*` `seapp_contexts` (QuickShare/scloud/scpm), creates & labels `/data/overlays` (`misc_user_data_file`) for Galaxy Themes Service (`ThemeDatabase.db`), adds `audio_effects_sec.xml` (`audioserver`), maps `/dev/block/persistent` → `/dev/block/by-name/frp` (`ro.frp.pst`), and repacks EROFS with `-E noinline_data` for Linux 5.10 symlink compatibility.
- **Real Battery & Charging Fix (`services.jar`):** Patches `BatteryService.processValuesLocked` to derive `mBatteryOnline` from `mPlugType` when non-Samsung MTK Health HAL reports `0`, eliminating `⚡0` and false "Not charging" popups.
- **X6833B Hardware Tuning:** Signed `X6833BFrameworkResOverlay.apk` (12-bit IPS LCD backlight curve, AOD off), `/system/usr/idc/mtk-tpd.idc`, `460 DPI`, True 120 Hz SurfaceFlinger tuning, Mali-G57 Skia Vulkan HWUI, and NXP HIDL 1.2 NFC fix.

</details>

---

*Port maintained and live-verified on real `X6833B` hardware by **RimSovannra**.*
