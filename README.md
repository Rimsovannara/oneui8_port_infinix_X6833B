# Samsung One UI 9.0 (Android 17) — Infinix Note 30 (`X6833B`)

[![Download Latest](https://img.shields.io/github/v/release/Rimsovannara/oneui8_port_infinix_X6833B?label=Download%20One%20UI%209.0&style=for-the-badge&color=1428A0)](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/releases/latest)
[![CI Build](https://img.shields.io/github/actions/workflow/status/Rimsovannara/oneui8_port_infinix_X6833B/Build%20OneUI8%20Port.yml?style=for-the-badge&label=CI%20Build)](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/actions)

100% clean **Official Samsung One UI 9.0 (Android 17, SDK `37`)** ported from **Galaxy A16 4G (`SM-A165F`)** — an exact 1:1 **Helio G99 (`MT6789`)** hardware twin — for **Infinix Note 30 (`X6833B`)**. Built directly from Samsung Official FUS via `samloader-rs` with zero third-party repacks.

---

## Specs

| Item | Value |
| :--- | :--- |
| **Device** | Infinix Note 30 (`X6833B`) |
| **Donor** | Galaxy A16 4G (`SM-A165F` / `EUX`) |
| **OS** | Android 17 / One UI `9.0` (`90000`) |
| **SoC** | Helio G99 (`MT6789`) + Mali-G57 MC2 |
| **Vendor** | Stock XOS 14 (`VNDK 31`, Linux `5.10.209`) |
| **GApps** | Official GMS + Play Store |
| **Status** | Live-verified (`r17`, `SELinux Enforcing`) |

### Verified Working on `X6833B`
- Clean direct boot & multi-reboot FBE unlock (`keystore2` fixed)
- True **120 Hz** (`1080×2460`), `NVT-ts` touch, 12-bit IPS LCD + ALS
- Real battery **`%` & USB/AC charging** (no `⚡0` or "Not charging" popup)
- Zero crashes (no KnoxGuard lock, Galaxy Themes DB, QuickShare, scloud, Audio)
- Wi-Fi, Bluetooth, Audio, Camera, One UI Home & Setup Wizard

---

## Quick Flash

1. Download all `.zip.000`–`.zip.002` parts from [**Releases**](https://github.com/Rimsovannara/oneui8_port_infinix_X6833B/releases/latest) and join them (`cat *.zip.* > OneUI9-X6833B.zip` or 7-Zip).
2. Boot **OrangeFox / PBRP / SHRP / TWRP**.
3. Flash the ZIP (updates `system`, `product`, `system_ext` on active slot; stock `vendor` & `boot` stay untouched).
4. First install: **Wipe → Format Data → `yes`**.
5. Tap **Reboot → System**. *(If touch sleeps on first boot, press Power OFF → ON once to wake `NVT-ts`.)*

---

<details>
<summary><b>Technical Adaptations (MT6789 / Linux 5.10)</b></summary>

- **Official FUS Source:** Pulls & decrypts `SM-A165F` (`EUX`, `A165FXXSCEZK1`) directly from Samsung FUS and merges `/optics` + `/prism` into `system.img`.
- **Non-Samsung TEE & Multi-Reboot Safety:** Removes Knox/TEE crashers (`VaultKeeper`, `Proca`, `CASS`, `TIMA`, `HDM`, `FMM`, `fabric_crypto`, `sveservice`, `sdhms`), disables `KnoxGuardSeService` lockscreen in `services.jar`, and patches `/system/bin/keystore2` `get_rot_value()` `ISehKeyMintExtension` panic for clean 2nd-boot FBE `/data` decryption.
- **Battery & Charging (`services.jar`):** Patches `BatteryService.processValuesLocked` to derive `mBatteryOnline` from `mPlugType` on non-Samsung MTK Health HALs.
- **Linux `5.10.209` & SELinux Enforcing:** Patches `libutils.so` (`epoll_pwait2` → `epoll_pwait`), `libsurfaceflinger.so` (HWC 2.3), 19 `ISehVibrator` methods in `libvibratorservice.so`, injects `com.android.vndk.v31.apex`, reconciles `31.0.cil` + `genfscon`, adds Samsung init socket labels, `user=oem_*` `seapp_contexts`, `/data/overlays` (`misc_user_data_file`) for Galaxy Themes, `audio_effects_sec.xml`, `/dev/block/persistent` → `/dev/block/by-name/frp`, and EROFS `-E noinline_data` for Linux 5.10 symlinks.
- **X6833B Tuning:** Signed `X6833BFrameworkResOverlay.apk` (12-bit IPS backlight, AOD off), `mtk-tpd.idc`, `460 DPI`, True 120 Hz SurfaceFlinger tuning, Mali-G57 Skia Vulkan HWUI, and NXP HIDL 1.2 NFC fix.

</details>

---

*Ported, maintained, and live-verified on real `X6833B` hardware by **RimSovannra**.*
