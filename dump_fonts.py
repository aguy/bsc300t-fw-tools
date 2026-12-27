#!/usr/bin/env python3
"""
Dynamically discover and dump all embedded LVGL v8 4-bpp bitmap fonts from an
iGPSPORT BSC300T `.rsc` firmware package or extracted `BSC300T_APP.bin`.

Outputs:
  - <out>/00_ALL_FONTS_OVERVIEW.png  (1:1 native pixel scale comparison)
  - <out>/font_XX_hYY_ZZg.png        (full glyph sheet per font)
  - <out>/fonts_manifest.json        (offsets, metrics, cmaps, glyph tables)

Zero external dependencies (Python 3 standard library only; macOS/Linux/Windows).

Examples:
  python3 dump_fonts.py BSC300T_v1.39.rsc -o fonts_v1.39/
  python3 dump_fonts.py BSC300T_v1.39_APP.bin -o fonts_v1.39/
"""

import argparse
import collections
import json
import os
import struct
import sys
import zlib

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import rsc_tool

FLASH_BASE = 0x10080000

# Minimal crisp 5x7 ASCII bitmap font (top-to-bottom rows, 5 MSB bits per row)
FONT5X7 = {
    " ": [0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
    "!": [0x04, 0x04, 0x04, 0x04, 0x04, 0x00, 0x04],
    '"': [0x0A, 0x0A, 0x00, 0x00, 0x00, 0x00, 0x00],
    "#": [0x0A, 0x1F, 0x0A, 0x0A, 0x1F, 0x0A, 0x00],
    "$": [0x04, 0x0F, 0x14, 0x0E, 0x05, 0x1E, 0x04],
    "%": [0x18, 0x19, 0x02, 0x04, 0x08, 0x13, 0x03],
    "&": [0x0C, 0x12, 0x14, 0x08, 0x15, 0x12, 0x0D],
    "'": [0x04, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00],
    "(": [0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02],
    ")": [0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08],
    "*": [0x00, 0x04, 0x15, 0x0E, 0x15, 0x04, 0x00],
    "+": [0x00, 0x04, 0x04, 0x1F, 0x04, 0x04, 0x00],
    ",": [0x00, 0x00, 0x00, 0x00, 0x04, 0x04, 0x08],
    "-": [0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00],
    ".": [0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C],
    "/": [0x01, 0x01, 0x02, 0x04, 0x08, 0x10, 0x10],
    "0": [0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E],
    "1": [0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E],
    "2": [0x0E, 0x11, 0x01, 0x06, 0x08, 0x10, 0x1F],
    "3": [0x0E, 0x11, 0x01, 0x06, 0x01, 0x11, 0x0E],
    "4": [0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02],
    "5": [0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E],
    "6": [0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E],
    "7": [0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08],
    "8": [0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E],
    "9": [0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C],
    ":": [0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x0C, 0x00],
    ";": [0x00, 0x04, 0x04, 0x00, 0x04, 0x04, 0x08],
    "<": [0x02, 0x04, 0x08, 0x10, 0x08, 0x04, 0x02],
    "=": [0x00, 0x00, 0x1F, 0x00, 0x1F, 0x00, 0x00],
    ">": [0x08, 0x04, 0x02, 0x01, 0x02, 0x04, 0x08],
    "?": [0x0E, 0x11, 0x01, 0x06, 0x04, 0x00, 0x04],
    "@": [0x0E, 0x11, 0x17, 0x15, 0x17, 0x10, 0x0E],
    "A": [0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11],
    "B": [0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E],
    "C": [0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E],
    "D": [0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C],
    "E": [0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F],
    "F": [0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10],
    "G": [0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F],
    "H": [0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11],
    "I": [0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E],
    "J": [0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C],
    "K": [0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11],
    "L": [0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F],
    "M": [0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11],
    "N": [0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11],
    "O": [0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E],
    "P": [0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10],
    "Q": [0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D],
    "R": [0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11],
    "S": [0x0E, 0x11, 0x10, 0x0E, 0x01, 0x11, 0x0E],
    "T": [0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04],
    "U": [0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E],
    "V": [0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04],
    "W": [0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11],
    "X": [0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11],
    "Y": [0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04],
    "Z": [0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F],
    "[": [0x0E, 0x08, 0x08, 0x08, 0x08, 0x08, 0x0E],
    "\\": [0x10, 0x10, 0x08, 0x04, 0x02, 0x01, 0x01],
    "]": [0x0E, 0x02, 0x02, 0x02, 0x02, 0x02, 0x0E],
    "^": [0x04, 0x0A, 0x11, 0x00, 0x00, 0x00, 0x00],
    "_": [0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1F],
    "`": [0x08, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00],
    "a": [0x00, 0x00, 0x0E, 0x01, 0x0F, 0x11, 0x0F],
    "b": [0x10, 0x10, 0x1E, 0x11, 0x11, 0x11, 0x1E],
    "c": [0x00, 0x00, 0x0E, 0x10, 0x10, 0x10, 0x0E],
    "d": [0x01, 0x01, 0x0F, 0x11, 0x11, 0x11, 0x0F],
    "e": [0x00, 0x00, 0x0E, 0x11, 0x1F, 0x10, 0x0E],
    "f": [0x06, 0x08, 0x1E, 0x08, 0x08, 0x08, 0x08],
    "g": [0x00, 0x0F, 0x11, 0x11, 0x0F, 0x01, 0x0E],
    "h": [0x10, 0x10, 0x1E, 0x11, 0x11, 0x11, 0x11],
    "i": [0x04, 0x00, 0x0C, 0x04, 0x04, 0x04, 0x0E],
    "j": [0x02, 0x00, 0x06, 0x02, 0x02, 0x12, 0x0C],
    "k": [0x10, 0x10, 0x12, 0x14, 0x18, 0x14, 0x12],
    "l": [0x0C, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E],
    "m": [0x00, 0x00, 0x1A, 0x15, 0x15, 0x15, 0x15],
    "n": [0x00, 0x00, 0x1E, 0x11, 0x11, 0x11, 0x11],
    "o": [0x00, 0x00, 0x0E, 0x11, 0x11, 0x11, 0x0E],
    "p": [0x00, 0x00, 0x1E, 0x11, 0x1E, 0x10, 0x10],
    "q": [0x00, 0x00, 0x0F, 0x11, 0x0F, 0x01, 0x01],
    "r": [0x00, 0x00, 0x16, 0x19, 0x10, 0x10, 0x10],
    "s": [0x00, 0x00, 0x0F, 0x10, 0x0E, 0x01, 0x1E],
    "t": [0x08, 0x08, 0x1E, 0x08, 0x08, 0x09, 0x06],
    "u": [0x00, 0x00, 0x11, 0x11, 0x11, 0x13, 0x0D],
    "v": [0x00, 0x00, 0x11, 0x11, 0x11, 0x0A, 0x04],
    "w": [0x00, 0x00, 0x11, 0x11, 0x15, 0x15, 0x0A],
    "x": [0x00, 0x00, 0x11, 0x0A, 0x04, 0x0A, 0x11],
    "y": [0x00, 0x00, 0x11, 0x11, 0x0F, 0x01, 0x0E],
    "z": [0x00, 0x00, 0x1F, 0x02, 0x04, 0x08, 0x1F],
    "{": [0x02, 0x04, 0x04, 0x08, 0x04, 0x04, 0x02],
    "|": [0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04],
    "}": [0x08, 0x04, 0x04, 0x02, 0x04, 0x04, 0x08],
    "~": [0x00, 0x00, 0x08, 0x15, 0x02, 0x00, 0x00],
}


class Canvas:
    """Minimal 24-bit RGB framebuffer with pure-Python lossless PNG export."""

    def __init__(self, width, height, bg=(18, 20, 26)):
        self.w = width
        self.h = height
        r, g, b = bg
        row = bytes([r, g, b]) * width
        self.buf = bytearray(row * height)

    def set_px(self, x, y, color):
        if 0 <= x < self.w and 0 <= y < self.h:
            idx = (y * self.w + x) * 3
            self.buf[idx] = color[0]
            self.buf[idx + 1] = color[1]
            self.buf[idx + 2] = color[2]

    def blend_px(self, x, y, fg, alpha_0_255):
        if alpha_0_255 == 0 or not (0 <= x < self.w and 0 <= y < self.h):
            return
        idx = (y * self.w + x) * 3
        if alpha_0_255 >= 255:
            self.buf[idx] = fg[0]
            self.buf[idx + 1] = fg[1]
            self.buf[idx + 2] = fg[2]
            return
        inv = 255 - alpha_0_255
        self.buf[idx] = (fg[0] * alpha_0_255 + self.buf[idx] * inv) // 255
        self.buf[idx + 1] = (fg[1] * alpha_0_255 + self.buf[idx + 1] * inv) // 255
        self.buf[idx + 2] = (fg[2] * alpha_0_255 + self.buf[idx + 2] * inv) // 255

    def fill_rect(self, x, y, w, h, color):
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.w, x + w)
        y1 = min(self.h, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes(color) * (x1 - x0)
        for yy in range(y0, y1):
            idx = (yy * self.w + x0) * 3
            self.buf[idx : idx + len(row)] = row

    def draw_hline(self, x, y, w, color):
        self.fill_rect(x, y, w, 1, color)

    def draw_rect_outline(self, x, y, w, h, color):
        self.fill_rect(x, y, w, 1, color)
        self.fill_rect(x, y + h - 1, w, 1, color)
        self.fill_rect(x, y, 1, h, color)
        self.fill_rect(x + w - 1, y, 1, h, color)

    def draw_text(self, x, y, text, color=(220, 226, 236), scale=1):
        cx = x
        for ch in text:
            rows = FONT5X7.get(ch, FONT5X7["?"])
            for ry, bits in enumerate(rows):
                for rx in range(5):
                    if (bits >> (4 - rx)) & 1:
                        if scale == 1:
                            self.set_px(cx + rx, y + ry, color)
                        else:
                            self.fill_rect(cx + rx * scale, y + ry * scale, scale, scale, color)
            cx += 6 * scale

    def save_png(self, path):
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)  # filter type 0 (None)
            raw.extend(self.buf[y * stride : (y + 1) * stride])

        def chunk(tag, data):
            crc = zlib.crc32(tag + data) & 0xFFFFFFFF
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

        ihdr = struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)
        idat = zlib.compress(bytes(raw), level=6)
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
        with open(path, "wb") as f:
            f.write(png)


def discover_lv_font_offsets(app):
    """Dynamically locate all embedded lv_font_t structs across firmware versions."""
    end_va = FLASH_BASE + len(app)
    pair_offs = collections.defaultdict(list)
    for off in range(0, len(app) - 28, 4):
        fn1, fn2, lh_bl, _sub_ul, dsc = struct.unpack_from("<IIIII", app, off)
        if (FLASH_BASE < fn1 < end_va) and (fn1 & 1) and (FLASH_BASE < fn2 < end_va) and (fn2 & 1) and fn1 != fn2:
            lh = lh_bl & 0xFFFF
            bl = struct.unpack("<h", struct.pack("<H", (lh_bl >> 16) & 0xFFFF))[0]
            if 6 <= lh <= 200 and -50 <= bl <= 100 and (FLASH_BASE < dsc < end_va):
                doff = dsc - FLASH_BASE
                if doff + 24 <= len(app):
                    gb, gd, cm, kd = struct.unpack_from("<IIII", app, doff)
                    if (
                        (FLASH_BASE < gb < end_va)
                        and (FLASH_BASE < gd < end_va)
                        and (FLASH_BASE < cm < end_va)
                        and (kd == 0 or FLASH_BASE < kd < end_va)
                    ):
                        pair_offs[(fn1, fn2)].append(off)
    if not pair_offs:
        raise RuntimeError("No embedded LVGL lv_font_t structs found in binary")
    return max(pair_offs.items(), key=lambda kv: len(kv[1]))


def parse_fonts(app):
    """Parse all embedded LVGL v8 fmt_txt fonts from a BSC300T_APP.bin image."""
    (get_dsc_va, get_bmp_va), refs = discover_lv_font_offsets(app)
    fonts = []
    for idx, off in enumerate(refs):
        fn1, fn2, lh_bl, sub_ul, dsc_va, _fb_va, _ud_va = struct.unpack_from("<7I", app, off)
        assert fn1 == get_dsc_va and fn2 == get_bmp_va
        lh = lh_bl & 0xFFFF
        bl = struct.unpack("<h", struct.pack("<H", (lh_bl >> 16) & 0xFFFF))[0]
        subpx = sub_ul & 0x3
        ul_pos = struct.unpack("<b", bytes([(sub_ul >> 8) & 0xFF]))[0]
        ul_thick = struct.unpack("<b", bytes([(sub_ul >> 16) & 0xFF]))[0]

        dsc_off = dsc_va - FLASH_BASE
        gb_va, gd_va, cm_va, kd_va, _ks, flags = struct.unpack_from("<IIIIHH", app, dsc_off)
        cmap_num = flags & 0x1FF
        bpp = (flags >> 9) & 0xF
        kern_classes = (flags >> 13) & 1
        bmp_fmt = (flags >> 14) & 3

        gb_off = gb_va - FLASH_BASE
        gd_off = gd_va - FLASH_BASE
        cm_off = cm_va - FLASH_BASE

        cp_to_gid = {}
        cmaps_meta = []
        max_gid = 0
        for ci in range(cmap_num):
            co = cm_off + ci * 20
            r_start, r_len, gid_start, ulist_va, gofs_va, list_len, ctype = struct.unpack_from("<IHHIIHB", app, co)
            cmaps_meta.append({
                "range_start": r_start,
                "range_length": r_len,
                "glyph_id_start": gid_start,
                "list_length": list_len,
                "type": ctype,
            })
            if ctype == 2:  # FORMAT0_TINY
                for k in range(r_len):
                    gid = gid_start + k
                    cp_to_gid[r_start + k] = gid
                    max_gid = max(max_gid, gid)
            elif ctype == 0:  # FORMAT0_FULL
                gofs_off = gofs_va - FLASH_BASE
                for k in range(r_len):
                    ofs = app[gofs_off + k]
                    if k > 0 and ofs == 0:
                        continue
                    gid = gid_start + ofs
                    cp_to_gid[r_start + k] = gid
                    max_gid = max(max_gid, gid)
            elif ctype == 3:  # SPARSE_TINY
                ul_off = ulist_va - FLASH_BASE
                for k in range(list_len):
                    delta = struct.unpack_from("<H", app, ul_off + k * 2)[0]
                    gid = gid_start + k
                    cp_to_gid[r_start + delta] = gid
                    max_gid = max(max_gid, gid)
            elif ctype == 1:  # SPARSE_FULL
                ul_off = ulist_va - FLASH_BASE
                gofs_off = gofs_va - FLASH_BASE
                for k in range(list_len):
                    delta = struct.unpack_from("<H", app, ul_off + k * 2)[0]
                    ofs = struct.unpack_from("<H", app, gofs_off + k * 2)[0]
                    gid = gid_start + ofs
                    cp_to_gid[r_start + delta] = gid
                    max_gid = max(max_gid, gid)

        glyphs = []
        bmp_end = 0
        for cp in sorted(cp_to_gid.keys()):
            gid = cp_to_gid[cp]
            w, bw, bh, ox, oy = struct.unpack_from("<IBBbb", app, gd_off + gid * 8)
            bidx = w & 0xFFFFF
            adv_fp = w >> 20  # 1/16 px
            nbytes = (bw * bh * bpp + 7) // 8
            bmp_end = max(bmp_end, bidx + nbytes)
            glyphs.append({
                "cp": cp,
                "char": chr(cp) if 0x20 <= cp <= 0x10FFFF else "",
                "gid": gid,
                "bitmap_index": bidx,
                "adv_w": adv_fp / 16.0,
                "box_w": bw,
                "box_h": bh,
                "ofs_x": ox,
                "ofs_y": oy,
            })

        fonts.append({
            "index": idx + 1,
            "lv_font_offset": off,
            "lv_font_va": FLASH_BASE + off,
            "dsc_offset": dsc_off,
            "dsc_va": dsc_va,
            "bitmap_offset": gb_off,
            "bitmap_size": bmp_end,
            "glyph_dsc_offset": gd_off,
            "cmaps_offset": cm_off,
            "kern_dsc_offset": (kd_va - FLASH_BASE) if kd_va else None,
            "line_height": lh,
            "base_line": bl,
            "subpx": subpx,
            "underline_position": ul_pos,
            "underline_thickness": ul_thick,
            "bpp": bpp,
            "bitmap_format": bmp_fmt,
            "kern_classes": kern_classes,
            "cmap_num": cmap_num,
            "max_gid": max_gid,
            "glyph_count": len(glyphs),
            "cmaps": cmaps_meta,
            "glyphs": glyphs,
            "by_cp": {g["cp"]: g for g in glyphs},
        })
    return fonts


def blit_glyph(canvas, app, font, g, x0, y0, fg=(255, 255, 255)):
    bpp = font["bpp"]
    maxv = (1 << bpp) - 1
    boff = font["bitmap_offset"] + g["bitmap_index"]
    bw, bh = g["box_w"], g["box_h"]
    bitpos = 0
    for y in range(bh):
        for x in range(bw):
            byte_i = bitpos >> 3
            bit_i = bitpos & 7
            val = (app[boff + byte_i] >> (8 - bpp - bit_i)) & maxv
            bitpos += bpp
            if val:
                canvas.blend_px(x0 + x, y0 + y, fg, (val * 255) // maxv)


def render_string(canvas, app, font, text, x_start, baseline_y, fg=(255, 255, 255)):
    cx = float(x_start)
    by_cp = font["by_cp"]
    for ch in text:
        g = by_cp.get(ord(ch))
        if g is None:
            continue
        gx = int(round(cx)) + g["ofs_x"]
        gy = baseline_y - g["ofs_y"] - g["box_h"]
        blit_glyph(canvas, app, font, g, gx, gy, fg=fg)
        cx += g["adv_w"]
    return int(round(cx))


def dump_overview(app, fonts, out_path, title_prefix="BSC300T_APP.bin"):
    samples = [
        "128.4 09:56 +3.2 ENSW",
        "28.5 km/h 172 bpm 345w 24°C",
        "28.5 km/h 172 bpm 345w 24°C",
        "0123456789 . 28.5 :%",
        "0123456789 . 28.5 :%",
        "28.5 km/h 172 bpm 345w",
        "28.5 09:56 +3.2 ENSW",
        "28.5 09:56 +3.2 ENSW",
        "Speed 28.5 km/h Cadence Power ABCabc 0123456789",
        "Speed 28.5 km/h Cadence Power ABCabc 0123456789",
        "Speed 28.5 km/h ABCabc 0123456789",
        "28.5 km/h ABC 0123",
        "Montserrat 14: Speed 28.5 km/h ABCabc 0123456789 \uf001\uf00c\uf00d\uf011\uf013\uf015\uf017",
        "Montserrat 18: Speed 28.5 km/h ABCabc 0123456789 \uf001\uf00c\uf00d\uf011\uf013\uf015\uf017",
    ]
    width = 1120
    pad_x = 18
    header_h = 46
    row_pad_top = 20
    row_pad_bot = 14
    total_h = header_h + 12 + sum(f["line_height"] + row_pad_top + row_pad_bot for f in fonts) + 16

    cv = Canvas(width, total_h, bg=(15, 18, 24))
    cv.fill_rect(0, 0, width, header_h, (26, 32, 44))
    cv.draw_text(pad_x, 10, f"{title_prefix} - ALL {len(fonts)} EMBEDDED LVGL FONTS (1:1 NATIVE PIXEL SCALE)", color=(110, 215, 255), scale=2)
    cv.draw_text(pad_x, 30, "Red guide = baseline | Blue guide = line_height box | See individual font_XX_*.png for full glyph sets", color=(150, 165, 185), scale=1)

    y = header_h + 12
    for idx, f in enumerate(fonts):
        sample = samples[idx] if idx < len(samples) else "0123456789 ABCabc"
        lh = f["line_height"]
        bl = f["base_line"]
        row_h = row_pad_top + lh + row_pad_bot

        card_bg = (22, 26, 35) if f["index"] % 2 == 1 else (18, 22, 30)
        cv.fill_rect(10, y, width - 20, row_h - 4, card_bg)
        cv.draw_rect_outline(10, y, width - 20, row_h - 4, (40, 48, 64))

        label = (
            f"FONT #{f['index']:02d}  |  lv_font@0x{f['lv_font_offset']:06x}  |  "
            f"h={lh}px bl={bl}px  |  {f['glyph_count']} glyphs  |  "
            f"bmp@0x{f['bitmap_offset']:06x} ({f['bitmap_size']:,} B)"
        )
        cv.draw_text(pad_x, y + 6, label, color=(255, 205, 95), scale=1)

        top_y = y + row_pad_top
        baseline_y = top_y + lh - bl
        cv.draw_hline(pad_x, top_y, width - 2 * pad_x, (35, 50, 74))
        cv.draw_hline(pad_x, top_y + lh, width - 2 * pad_x, (35, 50, 74))
        cv.draw_hline(pad_x, baseline_y, width - 2 * pad_x, (95, 36, 42))

        filtered = "".join(ch for ch in sample if ord(ch) in f["by_cp"])
        render_string(cv, app, f, filtered, pad_x + 4, baseline_y, fg=(245, 248, 255))
        y += row_h

    cv.save_png(out_path)


def dump_font_sheet(app, font, out_path):
    glyphs = font["glyphs"]
    lh = font["line_height"]
    bl = font["base_line"]
    max_bw = max((g["box_w"] for g in glyphs), default=12)

    cell_w = max(max_bw + 16, 56)
    label_h = 18
    cell_h = lh + label_h + 10

    n = len(glyphs)
    if n <= 20:
        cols = min(n, 10)
    elif n <= 40:
        cols = 10
    elif n <= 300:
        cols = 16
    else:
        cols = 24

    rows = (n + cols - 1) // cols
    margin = 14
    header_h = 44
    width = max(margin * 2 + cols * cell_w, 640)
    height = header_h + margin * 2 + rows * cell_h

    cv = Canvas(width, height, bg=(14, 17, 22))
    cv.fill_rect(0, 0, width, header_h, (24, 30, 42))
    title = (
        f"FONT #{font['index']:02d} | lv_font@0x{font['lv_font_offset']:06x} | "
        f"h={lh}px bl={bl}px bpp={font['bpp']} | {n} glyphs | bmp@0x{font['bitmap_offset']:06x} ({font['bitmap_size']:,}B)"
    )
    cv.draw_text(margin, 10, title, color=(110, 215, 255), scale=1)
    sub = f"dsc@0x{font['dsc_offset']:06x} | gdsc@0x{font['glyph_dsc_offset']:06x} | cmaps@0x{font['cmaps_offset']:06x} ({font['cmap_num']}) | red line = baseline"
    cv.draw_text(margin, 26, sub, color=(155, 170, 190), scale=1)

    for i, g in enumerate(glyphs):
        col = i % cols
        row = i // cols
        cx = margin + col * cell_w
        cy = header_h + margin + row * cell_h

        cv.fill_rect(cx + 1, cy + 1, cell_w - 2, cell_h - 2, (21, 25, 34))
        cv.draw_rect_outline(cx + 1, cy + 1, cell_w - 2, cell_h - 2, (38, 45, 60))

        glyph_top = cy + 4
        baseline_y = glyph_top + lh - bl
        cv.draw_hline(cx + 2, baseline_y, cell_w - 4, (75, 32, 38))

        gx = cx + (cell_w - g["box_w"]) // 2
        gy = baseline_y - g["ofs_y"] - g["box_h"]
        blit_glyph(cv, app, font, g, gx, gy, fg=(245, 248, 255))

        cp = g["cp"]
        if 0x20 <= cp <= 0x7E:
            lbl = f"{cp:04X} '{chr(cp)}'"
        else:
            lbl = f"U+{cp:04X}"
        cv.draw_text(cx + 4, cy + cell_h - label_h + 4, lbl, color=(165, 185, 210), scale=1)

    cv.save_png(out_path)


def load_app_bytes(input_path):
    """Accept either a `.rsc` firmware package or an extracted `BSC300T_APP.bin`."""
    raw = open(input_path, "rb").read()
    if raw[:2] == b"HD" and raw[4:6] == b"CK":
        meta = rsc_tool.unpack_rsc(raw)
        files = dict(meta["files"])
        if "BSC300T_APP.bin" not in files:
            raise ValueError(f"No BSC300T_APP.bin found inside {input_path}")
        return files["BSC300T_APP.bin"]
    return raw


def main():
    ap = argparse.ArgumentParser(description="Dump all embedded LVGL fonts from a BSC300T .rsc or APP .bin")
    ap.add_argument("input", help="Path to BSC300T .rsc package or extracted BSC300T_APP.bin")
    ap.add_argument("-o", "--out", default=None, help="Output directory (default: ./fonts_<version>)")
    args = ap.parse_args()

    app = load_app_bytes(args.input)
    fw_ver = rsc_tool.detect_fw_version(app, args.input)
    out_dir = args.out or os.path.join(os.getcwd(), f"fonts_{fw_ver}")
    os.makedirs(out_dir, exist_ok=True)

    fonts = parse_fonts(app)
    print(f"Parsed {len(fonts)} embedded LVGL fonts from {args.input} (firmware {fw_ver})")

    overview_path = os.path.join(out_dir, "00_ALL_FONTS_OVERVIEW.png")
    dump_overview(app, fonts, overview_path, title_prefix=f"BSC300T {fw_ver}")
    print(f"  Wrote {overview_path}")

    manifest = []
    for font in fonts:
        fname = f"font_{font['index']:02d}_h{font['line_height']:02d}_{font['glyph_count']}g.png"
        fpath = os.path.join(out_dir, fname)
        dump_font_sheet(app, font, fpath)
        print(f"  Wrote {fpath} ({font['glyph_count']} glyphs, h={font['line_height']}px)")

        entry = {k: v for k, v in font.items() if k != "by_cp"}
        entry["sheet_file"] = fname
        manifest.append(entry)

    manifest_path = os.path.join(out_dir, "fonts_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(f"  Wrote {manifest_path}")


if __name__ == "__main__":
    main()
