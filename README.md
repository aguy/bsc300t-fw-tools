# iGPSPORT BSC300T Firmware & Font Tools

Zero-dependency Python 3 tools to inspect, unpack, repack, dump, and replace the embedded LVGL v8 bitmap fonts in **iGPSPORT BSC300T** `.rsc` firmware packages.

![Before and After numeric font replacement on BSC300T v1.39](docs/before_after_v1.39.png)

## Why?

The stock BSC300T firmware uses ultra-condensed, narrow numeric display fonts for ride metrics (speed, power, heart rate, cadence, time, distance) where `0`, `6`, `8`, and `9` can be hard to distinguish at a glance while riding.

These tools dynamically locate the embedded LVGL v8 font tables across firmware versions, replace the 8 numeric display fonts (`#1`–`#8`) in-place with crisp, high-legibility tabular glyphs (slashed `0`, straight-sided `6`/`9`, vertically centered `:`), and repack a checksum-verified `.rsc` firmware bundle.

## Tools Included

| Script | Platform | Description |
| --- | --- | --- |
| [`rsc_tool.py`](rsc_tool.py) | macOS / Linux / Windows | Inspect (`info`), verify (`verify`), extract (`unpack`), and rebuild (`repack`) BSC300T `HD` `.rsc` firmware packages. |
| [`dump_fonts.py`](dump_fonts.py) | macOS / Linux / Windows | Dynamically discover all embedded LVGL v8 4-bpp fonts from a `.rsc` or `BSC300T_APP.bin` and export 1:1 native-pixel PNG preview sheets + `fonts_manifest.json`. |
| [`replace_numeric_fonts.py`](replace_numeric_fonts.py) | macOS | Rasterize replacement glyphs via macOS CoreText/CoreGraphics (`ctypes`), patch Fonts `#1`–`#8` in-place, run round-trip integrity checks, and generate Before/After + 240×320 ride screen mockups. |

## Requirements

- **Python 3.8+**
- **Zero third-party packages** (`pip install` is not required; PNG rendering uses stdlib `zlib`).
- **macOS** is required only for `replace_numeric_fonts.py` (which calls the system `CoreFoundation`, `CoreText`, and `CoreGraphics` frameworks directly via `ctypes`). `rsc_tool.py` and `dump_fonts.py` run on any OS.

## Tested Firmware Versions

Font addresses and `.rsc` keystream lengths are discovered dynamically rather than hardcoded. Tested end-to-end against stock packages:

| Firmware | Package Contents | Embedded LVGL Fonts | Numeric Pool (`#1`–`#8`) | Notes |
| --- | --- | --- | --- | --- |
| `v1.24` | `asset_version.cfg`, `BSC300T_APP.bin`, `BSC300T_BOOT.bin` (v102) | 14 | 63,340 B | Bit-exact round-trip & patched verification |
| `v1.35` | `BSC300T_APP.bin` | 14 | 66,824 B | Added `%` / `:` glyphs in Fonts `#1`, `#4`, `#5` |
| `v1.39` | `asset_version.cfg`, `BSC300T_APP.bin`, `BSC300T_BOOT.bin` (v104) | 14 | 66,824 B | Bootloader v104 audited (no signature / secondary CRC) |

> **Note:** No proprietary iGPSPORT firmware binaries are included in this repository. Supply your own stock `BSC300T.rsc` file.

## Usage

### 1. Inspect and verify a stock `.rsc` package

```bash
python3 rsc_tool.py info BSC300T_v1.39.rsc
python3 rsc_tool.py verify BSC300T_v1.39.rsc
```

`verify` checks the `CK` checksum, decrypts the archive, re-encrypts it, and asserts byte-for-byte equality with the original file.

### 2. Dump all embedded LVGL fonts

Accepts either a `.rsc` package directly or an extracted `BSC300T_APP.bin`:

```bash
python3 dump_fonts.py BSC300T_v1.39.rsc -o fonts_stock/
```

Outputs inside `fonts_stock/`:
- `00_ALL_FONTS_OVERVIEW.png` — 1:1 native-pixel overview of all embedded fonts with baseline and `line_height` guides
- `font_XX_hYY_ZZg.png` — full glyph contact sheet for each font
- `fonts_manifest.json` — flash offsets, metrics, cmaps, and per-glyph descriptors

### 3. Replace numeric display fonts `#1`–`#8` (macOS)

Default preset (`semicondensed` — SF Pro SemiCondensed Medium with slashed `0`, straight `6`/`9`, vertically centered `:`, and tabular figures):

```bash
python3 replace_numeric_fonts.py BSC300T_v1.39.rsc -o out/
```

This writes (never modifying your input file):
- `out/BSC300T_v1.39_custom.rsc` — checksum-verified custom firmware package
- `out/BSC300T_v1.39_APP_custom.bin` — patched application binary
- `out/fonts_v1.39_custom/00_BEFORE_AFTER_COMPARISON.png` — 1:1 native-pixel Before/After comparison and simulated 240×320 BSC300T ride screen
- `out/fonts_v1.39_custom/01_ALL_FONTS_OVERVIEW_CUSTOM.png` & individual `font_01..08_*_custom.png` sheets

#### Presets and custom fonts

```bash
# Narrower SF Pro Condensed Medium preset
python3 replace_numeric_fonts.py BSC300T_v1.39.rsc --preset condensed -o out/

# SF Compact Medium High Legibility preset
python3 replace_numeric_fonts.py BSC300T_v1.39.rsc --preset compact -o out/

# Any custom TTF / OTF / TTC font file
python3 replace_numeric_fonts.py BSC300T_v1.39.rsc \
    --font /path/to/MyFont.ttf \
    --height-scale 0.90 \
    --tracking 0.95 \
    -o out/
```

Run `python3 replace_numeric_fonts.py --help` for all options (`--ps-name`, `--extract-stock-app`, `--no-preview`).

### 4. Manual unpack & repack

If you want to inspect or patch binaries manually:

```bash
# Extract entries (asset_version.cfg, BSC300T_APP.bin, optional BSC300T_BOOT.bin)
python3 rsc_tool.py unpack BSC300T_v1.39.rsc -o extracted/

# Repack using the stock .rsc as header/key template
python3 rsc_tool.py repack BSC300T_v1.39.rsc BSC300T_v1.39_custom.rsc \
    --replace BSC300T_APP.bin=extracted/BSC300T_APP_custom.bin
```

## Flashing onto the BSC300T

The BSC300T bootloader checks the root of its USB Mass Storage volume for `BSC300T.rsc` at startup.

1. Charge the device above **50%**.
2. Connect the BSC300T to your computer with a USB-C data cable so it mounts as a USB drive (e.g. `/Volumes/IGPSPORT` on macOS).
3. Copy your custom `.rsc` to the **root** of the drive **renamed back to `BSC300T.rsc`** (do not keep the `_v1.39_custom` suffix on the device). On macOS, using Terminal avoids Finder metadata clutter and ensures buffers flush cleanly:
   ```bash
   cp out/BSC300T_v1.39_custom.rsc /Volumes/IGPSPORT/BSC300T.rsc
   sync
   diskutil eject /Volumes/IGPSPORT
   ```
4. Unplug the USB cable (power the unit on if it does not reboot automatically).
5. The BSC300T unpacks `BSC300T.rsc`, verifies the `CK` checksum, flashes `BSC300T_APP.bin`, removes the update file, and reboots with the new fonts.

### Reverting to stock / recovery

- To revert, copy your original stock `.rsc` to the USB root renamed as `BSC300T.rsc`, eject, and unplug.
- The bootloader also supports flashing an uncompressed `BSC300T_APP.bin` placed directly at the USB root (`0:/BSC300T_APP.bin`) as a fallback.

## Technical Overview

### Platform

- **SoC:** SiFli `SF32LB55x` dual-core ARM Cortex-M33 (`BOOT` at `0x10020000`, `APP` at `0x10080000`)
- **Software stack:** RT-Thread, LVGL v8 (14 embedded 4-bpp MSB-first fonts + external FreeType fonts), ST7789V 240×320 LCD

### `.rsc` (`HD`) Container Format

1. `0x00..0x03`: ASCII `"HD"` + `uint16` LE `total_header_size` (`outer_header_len + inner_table_len`).
2. `0x04..0x09`: ASCII `"CK"` + `uint32` LE unsigned byte-sum of `file[0x0a:]`.
3. `"OS"` (`uint16` len + XOR keystream) and `"SC"` (`uint16` len + bit-rotation keystream), masked continuously by the 6-byte ASCII key `"220222"`.
4. Obfuscated inner archive:
   - Decrypt: `plain[i] = ROR8(enc[i], sc[i % sc_len] & 7) ^ os[i % os_len]`
   - Encrypt: `enc[i] = ROL8(plain[i] ^ os[i % os_len], sc[i % sc_len] & 7)`
5. Plaintext inner layout: `"PT"` + path, repeated `"NM"` (ASCII filename) + `"AD"` (`uint32` LE cumulative end offset), followed by concatenated payloads (`asset_version.cfg`, `BSC300T_APP.bin`, and optionally `BSC300T_BOOT.bin`).

### Built-in Verification & Safety Invariants

Every run of `replace_numeric_fonts.py` enforces:
- **Bit-exact template self-test:** Repacks the unmodified stock `.rsc` first and asserts byte-for-byte equality with the input.
- **Strict byte isolation:** Verifies that zero bytes outside the Fonts `#1`–`#8` bitmap pool, glyph descriptor tables, and 24-byte `lv_font_fmt_txt_dsc_t` structs are modified (preserving `lv_font_t`, `cmaps`, `gid=0`, and the SRAM `cache` pointer at `dsc + 0x14` verbatim, while clearing stale kerning pointers/flags).
- **Vertical bounds clamping:** Clamps every rasterized glyph inside `[-base_line .. line_height - base_line]` so `base_line == 0` numeric widgets cannot clip or overrun rows.
- **Disk read-back check:** Re-reads the written `.rsc` from disk, verifies `CK` and decryption, and asserts that every untouched archive entry (`asset_version.cfg`, `BSC300T_BOOT.bin`) is byte-identical.

## Disclaimer

This project is an independent reverse-engineering and customization toolkit and is not affiliated with or endorsed by iGPSPORT. Flashing modified firmware carries inherent risk and may void your warranty — use at your own risk, always keep a backup of your stock `.rsc` file, and inspect any newly updated `BSC300T_BOOT.bin` in future firmware releases before flashing.

## License

[MIT](LICENSE)
