#!/usr/bin/env python3
"""
Replace iGPSPORT BSC300T embedded numeric display fonts (#1..#8) in-place inside
`BSC300T_APP.bin` and repack a checksum-verified custom `.rsc` firmware bundle.

Requires macOS (uses CoreFoundation / CoreText / CoreGraphics via Python ctypes,
with zero third-party packages). Original stock `.rsc` files are never modified.

Examples:
  python3 replace_numeric_fonts.py BSC300T_v1.39.rsc
  python3 replace_numeric_fonts.py BSC300T_v1.39.rsc --preset condensed -o out/
  python3 replace_numeric_fonts.py BSC300T_v1.39.rsc --preset compact -o out/
  python3 replace_numeric_fonts.py BSC300T_v1.39.rsc \\
      --font /path/to/MyFont.ttf --height-scale 0.90 --tracking 0.95 -o out/
"""

import argparse
import ctypes
import math
import os
import struct
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import dump_fonts
import rsc_tool

FLASH_BASE = 0x10080000

# Built-in macOS system font presets combining high-legibility features:
#   AAT (6, 0)  = Monospaced / tabular numbers (tnum) so live values don't jitter
#   AAT (35, 2) = Straight-sided 6 and 9 (ss01)
#   AAT (35, 6) = Vertically centered colon for 09:56 (ss03)
#   AAT (35,12) = High legibility set (ss06, includes slashed 0 on SFCompact)
#   OT  cv08=1  = Slashed zero on SFNS
PRESETS = {
    "semicondensed": {
        "label": "SF Pro SemiCondensed Medium (slashed 0, straight 6/9, centered :, tabular)",
        "path": "/System/Library/Fonts/SFNS.ttf",
        "ps_name": ".SFNS-SemiCondensedMedium",
        "aat": [(6, 0), (35, 2), (35, 6)],
        "ot": [("cv08", 1)],
        "height_scale": 0.91,
        "tracking": 0.94,
    },
    "condensed": {
        "label": "SF Pro Condensed Medium (slashed 0, straight 6/9, centered :, tabular)",
        "path": "/System/Library/Fonts/SFNS.ttf",
        "ps_name": ".SFNS-CondensedMedium",
        "aat": [(6, 0), (35, 2), (35, 6)],
        "ot": [("cv08", 1)],
        "height_scale": 0.98,
        "tracking": 0.97,
    },
    "compact": {
        "label": "SF Compact Medium High Legibility (slashed 0, centered :, tabular)",
        "path": "/System/Library/Fonts/SFCompact.ttf",
        "ps_name": ".SFCompact-Medium",
        "aat": [(6, 0), (35, 12), (35, 6)],
        "ot": [],
        "height_scale": 0.87,
        "tracking": 0.94,
    },
}


# ---------------------------------------------------------------------------
# macOS CoreFoundation / CoreText / CoreGraphics bindings (lazy-loaded)
# ---------------------------------------------------------------------------
class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


class CFRange(ctypes.Structure):
    _fields_ = [("location", ctypes.c_long), ("length", ctypes.c_long)]


class CoreTextRasterizer:
    """Zero-dependency macOS CoreText + CoreGraphics 4-bpp glyph rasterizer."""

    def __init__(self):
        if sys.platform != "darwin":
            raise RuntimeError(
                "Font rasterization uses macOS CoreText/CoreGraphics via ctypes and requires macOS. "
                "(rsc_tool.py and dump_fonts.py work on all platforms.)"
            )
        vp = ctypes.c_void_p
        cf_idx = ctypes.c_long
        cg_float = ctypes.c_double

        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ct = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreText.framework/CoreText")
        cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")

        cf.CFURLCreateFromFileSystemRepresentation.argtypes = [vp, ctypes.c_char_p, cf_idx, ctypes.c_bool]
        cf.CFURLCreateFromFileSystemRepresentation.restype = vp
        cf.CFArrayGetCount.argtypes = [vp]
        cf.CFArrayGetCount.restype = cf_idx
        cf.CFArrayGetValueAtIndex.argtypes = [vp, cf_idx]
        cf.CFArrayGetValueAtIndex.restype = vp
        cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = vp
        cf.CFStringGetCString.argtypes = [vp, ctypes.c_char_p, cf_idx, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFNumberCreate.argtypes = [vp, cf_idx, vp]
        cf.CFNumberCreate.restype = vp
        cf.CFDictionaryCreate.argtypes = [vp, ctypes.POINTER(vp), ctypes.POINTER(vp), cf_idx, vp, vp]
        cf.CFDictionaryCreate.restype = vp
        cf.CFArrayCreate.argtypes = [vp, ctypes.POINTER(vp), cf_idx, vp]
        cf.CFArrayCreate.restype = vp
        cf.CFRelease.argtypes = [vp]
        cf.CFAttributedStringCreate.argtypes = [vp, vp, vp]
        cf.CFAttributedStringCreate.restype = vp

        ct.CTFontManagerCreateFontDescriptorsFromURL.argtypes = [vp]
        ct.CTFontManagerCreateFontDescriptorsFromURL.restype = vp
        ct.CTFontCreateWithFontDescriptor.argtypes = [vp, cg_float, vp]
        ct.CTFontCreateWithFontDescriptor.restype = vp
        ct.CTFontCopyPostScriptName.argtypes = [vp]
        ct.CTFontCopyPostScriptName.restype = vp
        ct.CTFontDescriptorCreateCopyWithAttributes.argtypes = [vp, vp]
        ct.CTFontDescriptorCreateCopyWithAttributes.restype = vp
        ct.CTLineCreateWithAttributedString.argtypes = [vp]
        ct.CTLineCreateWithAttributedString.restype = vp
        ct.CTLineGetGlyphRuns.argtypes = [vp]
        ct.CTLineGetGlyphRuns.restype = vp
        ct.CTRunGetGlyphs.argtypes = [vp, CFRange, ctypes.POINTER(ctypes.c_uint16)]
        ct.CTRunGetAdvances.argtypes = [vp, CFRange, ctypes.POINTER(CGSize)]
        ct.CTFontGetBoundingRectsForGlyphs.argtypes = [
            vp, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint16), ctypes.POINTER(CGRect), cf_idx
        ]
        ct.CTFontGetBoundingRectsForGlyphs.restype = CGRect
        ct.CTFontDrawGlyphs.argtypes = [vp, ctypes.POINTER(ctypes.c_uint16), ctypes.POINTER(CGPoint), ctypes.c_size_t, vp]

        cg.CGColorSpaceCreateDeviceGray.restype = vp
        cg.CGBitmapContextCreate.argtypes = [
            vp, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, vp, ctypes.c_uint32
        ]
        cg.CGBitmapContextCreate.restype = vp
        cg.CGContextSetGrayFillColor.argtypes = [vp, cg_float, cg_float]
        cg.CGContextFillRect.argtypes = [vp, CGRect]
        cg.CGContextSetAllowsAntialiasing.argtypes = [vp, ctypes.c_bool]
        cg.CGContextSetShouldAntialias.argtypes = [vp, ctypes.c_bool]
        cg.CGContextSetAllowsFontSmoothing.argtypes = [vp, ctypes.c_bool]
        cg.CGContextSetShouldSmoothFonts.argtypes = [vp, ctypes.c_bool]
        cg.CGContextRelease.argtypes = [vp]

        self.cf = cf
        self.ct = ct
        self.cg = cg
        self.vp = vp
        self.kCFStringEncodingUTF8 = 0x08000100
        self.kCFNumberIntType = 9
        self.kCFTypeDictionaryKeyCallBacks = vp.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
        self.kCFTypeDictionaryValueCallBacks = vp.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
        self.kCFTypeArrayCallBacks = vp.in_dll(cf, "kCFTypeArrayCallBacks")
        self.kCTFontAttributeName = vp.in_dll(ct, "kCTFontAttributeName").value
        self.kCTForegroundColorFromContextAttributeName = vp.in_dll(ct, "kCTForegroundColorFromContextAttributeName").value
        self.kCTFontFeatureSettingsAttribute = vp.in_dll(ct, "kCTFontFeatureSettingsAttribute").value
        self.kCTFontFeatureTypeIdentifierKey = vp.in_dll(ct, "kCTFontFeatureTypeIdentifierKey").value
        self.kCTFontFeatureSelectorIdentifierKey = vp.in_dll(ct, "kCTFontFeatureSelectorIdentifierKey").value
        self.kCTFontOpenTypeFeatureTag = vp.in_dll(ct, "kCTFontOpenTypeFeatureTag").value
        self.kCTFontOpenTypeFeatureValue = vp.in_dll(ct, "kCTFontOpenTypeFeatureValue").value
        self.kCFBooleanTrue = vp.in_dll(cf, "kCFBooleanTrue").value
        self.gray_cs = cg.CGColorSpaceCreateDeviceGray()

    def cfstr(self, s):
        return self.cf.CFStringCreateWithCString(None, s.encode("utf-8"), self.kCFStringEncodingUTF8)

    def py_cfstr(self, ref):
        buf = ctypes.create_string_buffer(256)
        self.cf.CFStringGetCString(ref, buf, 256, self.kCFStringEncodingUTF8)
        return buf.value.decode("utf-8", "replace")

    def cfint(self, v):
        iv = ctypes.c_int(v)
        return self.cf.CFNumberCreate(None, self.kCFNumberIntType, ctypes.byref(iv))

    def cfdict(self, pairs):
        n = len(pairs)
        ks = (self.vp * n)(*[k for k, _ in pairs])
        vs = (self.vp * n)(*[v for _, v in pairs])
        return self.cf.CFDictionaryCreate(
            None,
            ks,
            vs,
            n,
            ctypes.byref(self.kCFTypeDictionaryKeyCallBacks),
            ctypes.byref(self.kCFTypeDictionaryValueCallBacks),
        )

    def cfarr(self, items):
        n = len(items)
        arr = (self.vp * n)(*items)
        return self.cf.CFArrayCreate(None, arr, n, ctypes.byref(self.kCFTypeArrayCallBacks))

    def load_font(self, path, ps_name, size, aat_feats=(), ot_feats=()):
        encoded = os.path.abspath(path).encode("utf-8")
        url = self.cf.CFURLCreateFromFileSystemRepresentation(None, encoded, len(encoded), False)
        arr = self.ct.CTFontManagerCreateFontDescriptorsFromURL(url)
        if not arr or self.cf.CFArrayGetCount(arr) == 0:
            raise RuntimeError(f"Could not load font descriptors from {path}")

        desc = None
        for i in range(self.cf.CFArrayGetCount(arr)):
            d = self.cf.CFArrayGetValueAtIndex(arr, i)
            f0 = self.ct.CTFontCreateWithFontDescriptor(d, 40.0, None)
            got = self.py_cfstr(self.ct.CTFontCopyPostScriptName(f0))
            self.cf.CFRelease(f0)
            if ps_name is None or got == ps_name:
                desc = d
                break
        if desc is None:
            raise RuntimeError(f"PostScript face {ps_name!r} not found in {path}")

        fdicts = []
        for tid, sid in aat_feats:
            fdicts.append(
                self.cfdict([
                    (self.kCTFontFeatureTypeIdentifierKey, self.cfint(tid)),
                    (self.kCTFontFeatureSelectorIdentifierKey, self.cfint(sid)),
                ])
            )
        for tag, val in ot_feats:
            fdicts.append(
                self.cfdict([
                    (self.kCTFontOpenTypeFeatureTag, self.cfstr(tag)),
                    (self.kCTFontOpenTypeFeatureValue, self.cfint(val)),
                ])
            )
        if fdicts:
            desc = self.ct.CTFontDescriptorCreateCopyWithAttributes(
                desc, self.cfdict([(self.kCTFontFeatureSettingsAttribute, self.cfarr(fdicts))])
            )

        font = self.ct.CTFontCreateWithFontDescriptor(desc, size, None)
        self.cf.CFRelease(arr)
        self.cf.CFRelease(url)
        return font

    def release_font(self, font):
        self.cf.CFRelease(font)

    def rasterize_4bpp(self, font, ch, line_height, base_line, tracking=1.0):
        """
        Shape a character through CTLine/CTRun (honoring OpenType/AAT features),
        quantize to 4-bpp MSB-first LVGL format, and enforce strict vertical
        bounds within [-base_line .. line_height - base_line].
        """
        shape_str = "0:0" if ch == ":" else ch
        target_idx = 1 if ch == ":" else 0

        attrs = self.cfdict([
            (self.kCTFontAttributeName, font),
            (self.kCTForegroundColorFromContextAttributeName, self.kCFBooleanTrue),
        ])
        as_ = self.cf.CFAttributedStringCreate(None, self.cfstr(shape_str), attrs)
        line = self.ct.CTLineCreateWithAttributedString(as_)
        runs = self.ct.CTLineGetGlyphRuns(line)
        run = self.cf.CFArrayGetValueAtIndex(runs, 0)
        n_g = len(shape_str)
        gids = (ctypes.c_uint16 * n_g)()
        advs = (CGSize * n_g)()
        self.ct.CTRunGetGlyphs(run, CFRange(0, n_g), gids)
        self.ct.CTRunGetAdvances(run, CFRange(0, n_g), advs)
        gid = (ctypes.c_uint16 * 1)(gids[target_idx])
        raw_adv = advs[target_idx].width
        rect = CGRect()
        self.ct.CTFontGetBoundingRectsForGlyphs(font, 0, gid, ctypes.byref(rect), 1)
        self.cf.CFRelease(line)
        self.cf.CFRelease(as_)
        self.cf.CFRelease(attrs)

        if ch == " " or rect.size.width <= 0 or rect.size.height <= 0:
            return 0, 0, 0, 0, max(1.0, raw_adv * tracking), b""

        pad = 4
        x0 = math.floor(rect.origin.x) - pad
        y0 = math.floor(rect.origin.y) - pad
        x1 = math.ceil(rect.origin.x + rect.size.width) + pad
        y1 = math.ceil(rect.origin.y + rect.size.height) + pad
        cw, ch_px = max(1, x1 - x0), max(1, y1 - y0)

        buf = (ctypes.c_uint8 * (cw * ch_px))()
        ctx = self.cg.CGBitmapContextCreate(buf, cw, ch_px, 8, cw, self.gray_cs, 0)
        self.cg.CGContextSetAllowsAntialiasing(ctx, True)
        self.cg.CGContextSetShouldAntialias(ctx, True)
        self.cg.CGContextSetAllowsFontSmoothing(ctx, False)
        self.cg.CGContextSetShouldSmoothFonts(ctx, False)
        self.cg.CGContextSetGrayFillColor(ctx, 0.0, 1.0)
        self.cg.CGContextFillRect(ctx, CGRect(CGPoint(0, 0), CGSize(cw, ch_px)))
        self.cg.CGContextSetGrayFillColor(ctx, 1.0, 1.0)
        pos = (CGPoint * 1)(CGPoint(-x0, -y0))
        self.ct.CTFontDrawGlyphs(font, gid, pos, 1, ctx)
        self.cg.CGContextRelease(ctx)

        q = [(b * 15 + 127) // 255 for b in bytes(buf)]
        min_x, max_x, min_y, max_y = cw, -1, ch_px, -1
        for yy in range(ch_px):
            row_off = yy * cw
            for xx in range(cw):
                if q[row_off + xx] > 0:
                    if xx < min_x:
                        min_x = xx
                    if xx > max_x:
                        max_x = xx
                    if yy < min_y:
                        min_y = yy
                    if yy > max_y:
                        max_y = yy

        if max_x < min_x:
            return 0, 0, 0, 0, max(1.0, raw_adv * tracking), b""

        bw = max_x - min_x + 1
        bh = max_y - min_y + 1
        ofs_x = x0 + min_x
        ofs_y = y1 - 1 - max_y

        min_allowed_y = -base_line
        max_allowed_top = line_height - base_line
        if ofs_y < min_allowed_y:
            ofs_y = min_allowed_y
        if ofs_y + bh > max_allowed_top:
            shift_down = (ofs_y + bh) - max_allowed_top
            ofs_y = max(min_allowed_y, ofs_y - shift_down)
            if ofs_y + bh > max_allowed_top:
                trim = (ofs_y + bh) - max_allowed_top
                min_y += trim
                bh -= trim

        new_adv = raw_adv * tracking
        min_gap = 2.0 if line_height >= 45 else 1.0
        if new_adv < bw + min_gap:
            new_adv = float(bw) + min_gap
        delta = raw_adv - new_adv
        ofs_x = int(round(ofs_x - delta * 0.5))
        if ofs_x < 0 and ch != "-":
            ofs_x = 0

        nibbles = []
        for yy in range(min_y, min_y + bh):
            row_off = yy * cw
            for xx in range(min_x, max_x + 1):
                nibbles.append(q[row_off + xx])
        if len(nibbles) & 1:
            nibbles.append(0)
        packed = bytes((nibbles[i] << 4) | nibbles[i + 1] for i in range(0, len(nibbles), 2))

        ofs_x = max(-128, min(127, ofs_x))
        ofs_y = max(-128, min(127, ofs_y))
        return bw, bh, ofs_x, ofs_y, new_adv, packed


# ---------------------------------------------------------------------------
# In-place LVGL Font Patcher (Fonts #1..#8, version-independent)
# ---------------------------------------------------------------------------
def patch_app_fonts(orig_app, rasterizer, font_path, ps_name, aat_feats, ot_feats, height_scale, tracking):
    orig_fonts = dump_fonts.parse_fonts(orig_app)
    if len(orig_fonts) < 9:
        raise RuntimeError(f"Expected >= 9 embedded LVGL fonts, found {len(orig_fonts)}")

    pool_start = orig_fonts[0]["bitmap_offset"]
    pool_end = orig_fonts[8]["bitmap_offset"]
    pool_budget = pool_end - pool_start
    for i in range(8):
        f_end = orig_fonts[i]["bitmap_offset"] + orig_fonts[i]["bitmap_size"]
        next_start = orig_fonts[i + 1]["bitmap_offset"]
        if not (f_end <= next_start and next_start - f_end <= 4):
            raise RuntimeError(
                f"Non-contiguous font bitmap pool between Font #{i+1} (end 0x{f_end:x}) and #{i+2} (start 0x{next_start:x})"
            )

    f_ref = rasterizer.load_font(font_path, ps_name, 100.0, aat_feats, ot_feats)
    _, dh100, _, _, _, _ = rasterizer.rasterize_4bpp(f_ref, "0", 200, 30, 1.0)
    rasterizer.release_font(f_ref)
    if dh100 <= 0:
        raise RuntimeError("Failed to measure reference digit '0' height")

    patched = bytearray(orig_app)
    pool_cursor = pool_start
    report = []
    modified_ranges = [(pool_start, pool_end)]

    for idx in range(8):
        finfo = orig_fonts[idx]
        lh = finfo["line_height"]
        bl = finfo["base_line"]

        orig_digit_hs = [g["box_h"] for g in finfo["glyphs"] if "0" <= g["char"] <= "9"]
        orig_dh = sum(orig_digit_hs) / len(orig_digit_hs)
        target_dh = orig_dh * height_scale
        if bl == 0:
            target_dh = min(target_dh, lh - 1.0)

        pt_size = 100.0 * (target_dh / dh100)
        ct_font = rasterizer.load_font(font_path, ps_name, pt_size, aat_feats, ot_feats)

        bmp_start = pool_cursor
        bmp_data = bytearray()
        gd_off = finfo["glyph_dsc_offset"]
        gd_size = (finfo["max_gid"] + 1) * 8
        modified_ranges.append((gd_off, gd_off + gd_size))

        # Preserve LVGL reserved gid=0 as all zeros
        patched[gd_off : gd_off + 8] = b"\x00" * 8

        seen_gids = set()
        digit_advs = []
        orig_digit_advs = [g["adv_w"] for g in finfo["glyphs"] if "0" <= g["char"] <= "9"]

        for g in finfo["glyphs"]:
            gid = g["gid"]
            assert gid not in seen_gids and 1 <= gid <= finfo["max_gid"]
            seen_gids.add(gid)

            bw, bh, ox, oy, adv, pk = rasterizer.rasterize_4bpp(ct_font, g["char"], lh, bl, tracking)
            bidx = len(bmp_data)
            bmp_data.extend(pk)

            adv_fp16 = int(round(adv * 16.0))
            assert bidx <= 0xFFFFF, f"bitmap_index overflow in Font #{idx+1}"
            assert 0 <= adv_fp16 <= 0xFFF, f"adv_w overflow in Font #{idx+1}"
            word0 = (bidx & 0xFFFFF) | ((adv_fp16 & 0xFFF) << 20)
            struct.pack_into("<IBBbb", patched, gd_off + gid * 8, word0, bw, bh, ox, oy)

            if "0" <= g["char"] <= "9":
                digit_advs.append(adv)

        rasterizer.release_font(ct_font)

        if pool_cursor + len(bmp_data) > pool_end:
            raise RuntimeError(
                f"Bitmap pool overflow at Font #{idx+1}: need {pool_cursor + len(bmp_data) - pool_start:,} B > {pool_budget:,} B. "
                f"Try lowering --height-scale slightly."
            )

        patched[bmp_start : bmp_start + len(bmp_data)] = bmp_data
        pool_cursor += len(bmp_data)

        # Update 24-byte lv_font_fmt_txt_dsc_t while preserving SRAM cache pointer at +0x14 verbatim
        dsc_off = finfo["dsc_offset"]
        modified_ranges.append((dsc_off, dsc_off + 24))
        _, orig_gd, orig_cm, _, _, orig_fl, orig_cache = struct.unpack_from("<IIIIHHI", orig_app, dsc_off)
        new_fl = orig_fl & ~(1 << 13)
        struct.pack_into(
            "<IIIIHHI",
            patched,
            dsc_off,
            FLASH_BASE + bmp_start,
            orig_gd,
            orig_cm,
            0,  # kern_dsc = NULL (avoid stale condensed kerning)
            0,  # kern_scale = 0
            new_fl,
            orig_cache,
        )

        report.append({
            "index": idx + 1,
            "pt_size": round(pt_size, 2),
            "bmp_offset": bmp_start,
            "bmp_size": len(bmp_data),
            "orig_bmp_size": finfo["bitmap_size"],
            "new_digit_adv": round(sum(digit_advs) / len(digit_advs), 1),
            "orig_digit_adv": round(sum(orig_digit_advs) / len(orig_digit_advs), 1),
        })

    if pool_cursor < pool_end:
        patched[pool_cursor:pool_end] = b"\x00" * (pool_end - pool_cursor)

    # Assert zero unintended bytes changed anywhere outside modified_ranges
    allowed = bytearray(len(orig_app))
    for a, b in modified_ranges:
        allowed[a:b] = b"\x01" * (b - a)
    for i in range(len(orig_app)):
        if patched[i] != orig_app[i] and not allowed[i]:
            raise AssertionError(f"Unintended byte modification at 0x{i:06x}")

    return bytes(patched), report, pool_cursor - pool_start, pool_budget


# ---------------------------------------------------------------------------
# Visual Before/After + Simulated 240x320 BSC300T Ride Screen Preview
# ---------------------------------------------------------------------------
def draw_ride_screen(cv, app_bytes, fonts, x0, y0, title):
    sw, sh = 240, 320
    cv.draw_text(x0, y0 - 14, title, color=(150, 215, 255), scale=1)
    cv.fill_rect(x0 - 2, y0 - 2, sw + 4, sh + 4, (70, 82, 102))
    cv.fill_rect(x0, y0, sw, sh, (10, 12, 16))

    cv.fill_rect(x0, y0, sw, 26, (22, 27, 36))
    cv.draw_hline(x0, y0 + 26, sw, (55, 65, 82))
    status_font = fonts[12] if len(fonts) > 12 else fonts[1]
    dump_fonts.render_string(cv, app_bytes, status_font, "09:56", x0 + 8, y0 + 18, fg=(220, 230, 240))
    dump_fonts.render_string(cv, app_bytes, status_font, "GPS  87%", x0 + 165, y0 + 18, fg=(110, 235, 145))

    def centered_text(f, text, bx, bw, baseline_y, fg=(255, 255, 255)):
        tw = sum(f["by_cp"][ord(c)]["adv_w"] for c in text if ord(c) in f["by_cp"])
        tx = int(round(bx + (bw - tw) / 2.0))
        dump_fonts.render_string(cv, app_bytes, f, text, tx, baseline_y, fg=fg)

    cv.draw_text(x0 + 10, y0 + 33, "SPEED", color=(140, 155, 175), scale=1)
    dump_fonts.render_string(cv, app_bytes, fonts[1], "km/h", x0 + 190, y0 + 48, fg=(140, 155, 175))
    centered_text(fonts[0], "30.8", x0, sw, y0 + 122, fg=(255, 255, 255))
    cv.draw_hline(x0, y0 + 136, sw, (55, 65, 82))

    cv.fill_rect(x0 + 120, y0 + 136, 1, 184, (55, 65, 82))
    cv.draw_text(x0 + 8, y0 + 143, "POWER (W)", color=(255, 195, 85), scale=1)
    centered_text(fonts[5], "268", x0, 120, y0 + 206, fg=(255, 225, 130))

    cv.draw_text(x0 + 128, y0 + 143, "HEART RATE", color=(255, 110, 115), scale=1)
    centered_text(fonts[5], "160", x0 + 120, 120, y0 + 206, fg=(255, 135, 140))
    cv.draw_hline(x0, y0 + 218, sw, (55, 65, 82))

    cv.draw_text(x0 + 8, y0 + 224, "TIME", color=(140, 155, 175), scale=1)
    centered_text(fonts[2], "01:40:25", x0, 120, y0 + 262, fg=(235, 242, 250))

    cv.draw_text(x0 + 128, y0 + 224, "DISTANCE", color=(140, 155, 175), scale=1)
    centered_text(fonts[2], "50.6 km", x0 + 120, 120, y0 + 262, fg=(235, 242, 250))
    cv.draw_hline(x0, y0 + 272, sw, (55, 65, 82))

    cv.draw_text(x0 + 8, y0 + 278, "CADENCE", color=(120, 210, 255), scale=1)
    centered_text(fonts[3], "90", x0, 120, y0 + 314, fg=(150, 225, 255))

    cv.draw_text(x0 + 128, y0 + 278, "GRADE / TEMP", color=(140, 235, 160), scale=1)
    centered_text(fonts[1], "+6.0% 24°", x0 + 120, 120, y0 + 309, fg=(165, 240, 180))


def generate_before_after_preview(orig_app, custom_app, fw_ver, preset_label, pool_used, pool_budget, out_path):
    orig_fonts = dump_fonts.parse_fonts(orig_app)
    cust_fonts = dump_fonts.parse_fonts(custom_app)

    samples = [
        "30.8 09:56 ENSW",
        "20.5 km/h  160 bpm  345w  24°",
        "20.5 km/h  160 bpm  345w  24°",
        "0123456789 . 30.8 :%",
        "0123456789 . 30.8 :%",
        "30.8 km/h 160 bpm 268w",
        "30.8 09:56 +6.0 ENSW",
        "30.8 09:56 +6.0 ENSW",
    ]

    W = 1280
    header_h = 50
    mockup_h = 370
    rows_h = sum((orig_fonts[i]["line_height"] + 26) for i in range(8)) + 24
    H = header_h + mockup_h + rows_h + 20

    cv = dump_fonts.Canvas(W, H, bg=(14, 17, 23))
    cv.fill_rect(0, 0, W, header_h, (24, 30, 42))
    cv.draw_text(16, 10, f"BSC300T {fw_ver} NUMERIC FONTS #1..#8 : BEFORE vs AFTER (1:1 NATIVE PIXELS)", color=(110, 215, 255), scale=2)
    cv.draw_text(16, 32, f"Replacement: {preset_label}  |  Pool used: {pool_used:,} / {pool_budget:,} bytes", color=(165, 235, 185), scale=1)

    draw_ride_screen(cv, orig_app, orig_fonts, 260, header_h + 28, "BEFORE (Stock BSC300T)")
    draw_ride_screen(cv, custom_app, cust_fonts, 780, header_h + 28, "AFTER (Custom Readable)")

    y = header_h + mockup_h
    cv.draw_hline(12, y - 6, W - 24, (55, 68, 90))
    cv.draw_text(18, y + 2, "ORIGINAL (STOCK)", color=(255, 165, 125), scale=1)
    cv.draw_text(W // 2 + 12, y + 2, "CUSTOM REPLACEMENT", color=(130, 240, 175), scale=1)
    y += 16

    for i in range(8):
        of = orig_fonts[i]
        cf_ = cust_fonts[i]
        lh = of["line_height"]
        bl = of["base_line"]
        row_h = lh + 24

        bg = (20, 24, 33) if i % 2 == 0 else (17, 20, 28)
        cv.fill_rect(12, y, W - 24, row_h - 4, bg)
        cv.draw_rect_outline(12, y, W - 24, row_h - 4, (38, 46, 62))
        cv.fill_rect(W // 2, y, 1, row_h - 4, (45, 55, 74))

        cv.draw_text(18, y + 5, f"FONT #{i+1:02d} (h={lh}px bl={bl}px, {of['glyph_count']}g, orig {of['bitmap_size']:,}B)", color=(255, 185, 130), scale=1)
        cv.draw_text(W // 2 + 12, y + 5, f"FONT #{i+1:02d} (h={lh}px bl={bl}px, {cf_['glyph_count']}g, new {cf_['bitmap_size']:,}B)", color=(135, 240, 175), scale=1)

        bl_y = y + 18 + lh - bl
        cv.draw_hline(18, bl_y, W // 2 - 28, (65, 30, 35))
        cv.draw_hline(W // 2 + 12, bl_y, W // 2 - 28, (65, 30, 35))

        s = "".join(ch for ch in samples[i] if ord(ch) in of["by_cp"])
        dump_fonts.render_string(cv, orig_app, of, s, 20, bl_y, fg=(240, 244, 250))
        dump_fonts.render_string(cv, custom_app, cf_, s, W // 2 + 14, bl_y, fg=(245, 250, 255))
        y += row_h

    cv.save_png(out_path)


def main():
    ap = argparse.ArgumentParser(
        description="Replace BSC300T embedded numeric display fonts (#1..#8) and repack a verified custom .rsc"
    )
    ap.add_argument("rsc", help="Path to stock BSC300T .rsc firmware package")
    ap.add_argument("-o", "--out-dir", default=".", help="Directory for output binaries and previews (default: current directory)")
    ap.add_argument("--preset", choices=list(PRESETS.keys()), default="semicondensed", help="Built-in font preset (default: semicondensed)")
    ap.add_argument("--font", default=None, help="Custom TTF/OTF/TTC font file path (overrides preset)")
    ap.add_argument("--ps-name", default=None, help="PostScript face name inside TTC/variable font")
    ap.add_argument("--height-scale", type=float, default=None, help="Digit height scale vs stock (e.g. 0.91)")
    ap.add_argument("--tracking", type=float, default=None, help="Advance width multiplier (e.g. 0.94)")
    ap.add_argument("--extract-stock-app", action="store_true", help="Also write unmodified BSC300T_<ver>_APP.bin to --out-dir")
    ap.add_argument("--no-preview", action="store_true", help="Skip rendering Before/After PNG previews")
    args = ap.parse_args()

    cfg = dict(PRESETS[args.preset])
    if args.font:
        cfg["path"] = args.font
        cfg["ps_name"] = args.ps_name
        cfg["aat"] = []
        cfg["ot"] = []
        cfg["label"] = f"Custom font ({os.path.basename(args.font)})"
    if args.height_scale is not None:
        cfg["height_scale"] = args.height_scale
    if args.tracking is not None:
        cfg["tracking"] = args.tracking

    rasterizer = CoreTextRasterizer()

    rsc_in = os.path.abspath(args.rsc)
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)

    print(f"Loading stock package: {rsc_in}")
    orig_rsc = open(rsc_in, "rb").read()
    meta = rsc_tool.unpack_rsc(orig_rsc)

    # 1. Mandatory bit-exact repacker check on unmodified bundle
    if rsc_tool.pack_rsc(meta, meta["files"]) != orig_rsc:
        raise RuntimeError("Round-trip repack of unmodified .rsc did not match byte-for-byte!")
    print(f"  [OK] Bit-exact .rsc round-trip verified ({len(orig_rsc):,} bytes identical)")

    orig_dict = dict(meta["files"])
    if "BSC300T_APP.bin" not in orig_dict:
        raise ValueError("Input .rsc does not contain BSC300T_APP.bin")
    orig_app = orig_dict["BSC300T_APP.bin"]
    fw_ver = rsc_tool.detect_fw_version(orig_app, rsc_in)

    app_orig_out = os.path.join(out_dir, f"BSC300T_{fw_ver}_APP.bin")
    app_custom_out = os.path.join(out_dir, f"BSC300T_{fw_ver}_APP_custom.bin")
    rsc_custom_out = os.path.join(out_dir, f"BSC300T_{fw_ver}_custom.rsc")
    preview_dir = os.path.join(out_dir, f"fonts_{fw_ver}_custom")

    if os.path.abspath(rsc_custom_out) == rsc_in:
        raise ValueError("Refusing to overwrite input .rsc file; specify a different --out-dir.")

    if args.extract_stock_app:
        with open(app_orig_out, "wb") as f:
            f.write(orig_app)
        print(f"Extracted stock APP: {app_orig_out} ({len(orig_app):,} bytes)")

    if "BSC300T_BOOT.bin" in orig_dict:
        boot_ver = orig_dict.get("asset_version.cfg", b"").decode("ascii", "replace").strip()
        print(f"  [INFO] Package includes BSC300T_BOOT.bin ({len(orig_dict['BSC300T_BOOT.bin']):,} B, {boot_ver or 'no cfg'}) — preserved untouched.")

    print(f"Detected firmware {fw_ver}. Patching Fonts #1..#8 using: {cfg['label']}")
    print(f"  height_scale={cfg['height_scale']}, tracking={cfg['tracking']}")

    custom_app, report, pool_used, pool_budget = patch_app_fonts(
        orig_app,
        rasterizer,
        cfg["path"],
        cfg["ps_name"],
        cfg["aat"],
        cfg["ot"],
        cfg["height_scale"],
        cfg["tracking"],
    )
    assert len(custom_app) == len(orig_app)

    for r in report:
        print(
            f"  Font #{r['index']}: pt={r['pt_size']:5.2f}  "
            f"bmp@0x{r['bmp_offset']:06x} ({r['bmp_size']:6,d} B vs orig {r['orig_bmp_size']:6,d} B)  "
            f"digit_adv={r['new_digit_adv']:4.1f} (orig {r['orig_digit_adv']:4.1f})"
        )
    print(f"  Total bitmap pool used: {pool_used:,} / {pool_budget:,} B ({pool_budget - pool_used:,} B spare)")

    with open(app_custom_out, "wb") as f:
        f.write(custom_app)
    print(f"Wrote {app_custom_out} ({len(custom_app):,} bytes)")

    new_files = [(name, custom_app if name == "BSC300T_APP.bin" else blob) for name, blob in meta["files"]]
    custom_rsc = rsc_tool.pack_rsc(meta, new_files)
    assert len(custom_rsc) == len(orig_rsc)
    with open(rsc_custom_out, "wb") as f:
        f.write(custom_rsc)
    print(f"Wrote {rsc_custom_out} ({len(custom_rsc):,} bytes)")

    # 2. Full read-back round-trip verification of generated .rsc
    verify_meta = rsc_tool.unpack_rsc(open(rsc_custom_out, "rb").read())
    verify_dict = dict(verify_meta["files"])
    assert list(verify_dict.keys()) == list(orig_dict.keys())
    for name, orig_blob in meta["files"]:
        expected = custom_app if name == "BSC300T_APP.bin" else orig_blob
        assert verify_dict[name] == expected
    print(f"  [OK] Round-trip verification of {os.path.basename(rsc_custom_out)} passed (CK=0x{verify_meta['ck']:08x}, only Fonts #1..#8 modified)")

    if not args.no_preview:
        os.makedirs(preview_dir, exist_ok=True)
        ba_path = os.path.join(preview_dir, "00_BEFORE_AFTER_COMPARISON.png")
        generate_before_after_preview(orig_app, custom_app, fw_ver, cfg["label"], pool_used, pool_budget, ba_path)
        print(f"Wrote {ba_path}")

        custom_fonts = dump_fonts.parse_fonts(custom_app)
        ov_path = os.path.join(preview_dir, "01_ALL_FONTS_OVERVIEW_CUSTOM.png")
        dump_fonts.dump_overview(custom_app, custom_fonts, ov_path, title_prefix=f"BSC300T {fw_ver} CUSTOM")
        print(f"Wrote {ov_path}")

        for i in range(8):
            font = custom_fonts[i]
            sp = os.path.join(preview_dir, f"font_{font['index']:02d}_h{font['line_height']:02d}_{font['glyph_count']}g_custom.png")
            dump_fonts.dump_font_sheet(custom_app, font, sp)
        print(f"Wrote individual custom glyph sheets in {preview_dir}/")

    print(f"\nDone! To install on your device, copy {os.path.basename(rsc_custom_out)} to the USB root renamed as BSC300T.rsc.")


if __name__ == "__main__":
    main()
