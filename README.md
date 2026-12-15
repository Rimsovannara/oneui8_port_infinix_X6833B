# Official Samsung One UI 8 Port — Infinix Note 30 (`X6833B`)

[![Download Latest Release](https://img.shields.io/github/v/release/Rimsovannara/oneui8_port_infinix_X6833B?label=Download%20One%20UI%208&style=for-the-badge&color=1428A0)](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/releases/latest)
[![Build Status](https://img.shields.io/github/actions/workflow/status/Rimsovannara/oneui8_port_infinix_X6833B/Build%20OneUI8%20Port.yml?style=for-the-badge&label=CI%20Build)](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/actions)

100% clean **Official Samsung One UI 8** port from **Galaxy A16 4G (`SM-A165F` / `MT6789` Helio G99 twin)** for **Infinix Note 30 (`X6833B`)**, built directly from Samsung's official FUS server via `samloader-rs` with zero third-party repacks.

---

## ROM Details

| Item | Value |
| :--- | :--- |
| **Target** | Infinix Note 30 (`X6833B`, `MT6789`) |
| **Donor** | Official Galaxy A16 4G (`SM-A165F`, `EUX`, Samsung FUS) |
| **SoC Match** | **1:1 Helio G99 (`MT6789`) + Mali-G57 MC2** |
| **Base Vendor** | Stock XOS 14 (`VNDK 31`, Linux `5.10.209`) |
| **Partitions** | `system` (+ `optics`/`prism`), `product`, `system_ext` |
| **GApps** | Full Official GMS + Play Store included |

---

## Quick Flash Guide

1. Download the latest ZIP from [**Releases**](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/releases/latest).
2. Boot **OrangeFox / PBRP / SHRP / TWRP**.
3. Flash the ZIP (updates `system`, `product`, `system_ext` on the active slot only — stock `vendor` and `boot` are untouched).
4. First install: **Wipe → Format Data → `yes`**.
5. Tap **Reboot → System**.

---

<details>
<summary><b>Technical Adaptations for X6833B (MT6789 / Linux 5.10)</b></summary>

- **Official Samsung FUS Source:** Downloads & decrypts `SM-A165F` (`EUX`) directly from Samsung's official FUS server via `samloader-rs` and unpacks `super.img`, `optics.img`, and `prism.img`.
- **Native `/optics` & `/prism` Integration:** Merges Samsung's CSC partitions directly into `system.img` root so regional configs and overlays load without fstab modifications.
- **Non-Samsung TEE Safety:** Strips Knox, VaultKeeper, Proca, CASS, TIMA, Defex, HDM, and FMM services that crash on non-Samsung TrustZone, keeping standard Android KeyMint intact.
- **Linux `5.10.209` Compatibility:** Patches `libutils.so` (`epoll_pwait2` → `epoll_pwait`), patches `libsurfaceflinger.so` (HWC 2.3), injects official `com.android.vndk.v31.apex`, and applies SELinux `31.0.cil` + `genfscon` + context reconciliation.
- **X6833B Hardware Tuning:** Signed `X6833BFrameworkResOverlay.apk` (12-bit IPS LCD backlight curve, AOD off), `460 DPI`, true 120 Hz SurfaceFlinger pacing, Mali-G57 Skia Vulkan HWUI, and NXP HIDL 1.2 NFC fix.

</details>
