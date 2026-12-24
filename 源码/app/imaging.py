# -*- coding: utf-8 -*-
"""屏幕截图与图像识别：找图、找色、单点比色。

截图走 GDI BitBlt，比 PIL.ImageGrab 快，且不需要额外依赖。
坐标一律用物理像素（程序已声明 DPI 感知）。
"""

import ctypes
import ctypes.wintypes as wt
import os
import threading
import time

from . import win32 as w

try:
    import numpy as np
except ImportError:          # 极端情况下没有 numpy，找图功能退化
    np = None

try:
    from PIL import Image
except ImportError:
    Image = None

_grab_lock = threading.Lock()


def has_numpy():
    return np is not None


class Grabber:
    """复用屏幕 DC 的截图器，可跨线程调用（内部串行）。"""

    def __init__(self):
        self._hdc = None

    def _ensure(self):
        if self._hdc is None:
            self._hdc = w.user32.GetDC(0)
        return self._hdc

    def close(self):
        if self._hdc:
            w.user32.ReleaseDC(0, self._hdc)
            self._hdc = None

    def grab(self, x1, y1, x2, y2):
        """截取屏幕矩形，返回 (h, w, 3) 的 uint8 RGB 数组（自上而下）。"""
        if np is None:
            return None
        x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
        if x2 <= x1 or y2 <= y1:
            return None
        ww, hh = x2 - x1, y2 - y1
        with _grab_lock:
            src = self._ensure()
            if not src:
                return None
            mdc = w.gdi32.CreateCompatibleDC(src)
            if not mdc:
                return None
            bmp = w.gdi32.CreateCompatibleBitmap(src, ww, hh)
            if not bmp:
                w.gdi32.DeleteDC(mdc)
                return None
            old = w.gdi32.SelectObject(mdc, bmp)
            try:
                if not w.gdi32.BitBlt(mdc, 0, 0, ww, hh, src, x1, y1, w.SRCCOPY):
                    return None
                bi = w.BITMAPINFO()
                bi.bmiHeader.biSize = ctypes.sizeof(w.BITMAPINFOHEADER)
                bi.bmiHeader.biWidth = ww
                bi.bmiHeader.biHeight = -hh        # 负值 = 自上而下
                bi.bmiHeader.biPlanes = 1
                bi.bmiHeader.biBitCount = 32
                bi.bmiHeader.biCompression = 0
                buf = ctypes.create_string_buffer(ww * hh * 4)
                n = w.gdi32.GetDIBits(mdc, bmp, 0, hh, buf, ctypes.byref(bi),
                                      w.DIB_RGB_COLORS)
                if n == 0:
                    return None
                arr = np.frombuffer(buf.raw, dtype=np.uint8).reshape(hh, ww, 4)
                return arr[:, :, 2::-1].copy()      # BGRA -> RGB
            finally:
                w.gdi32.SelectObject(mdc, old)
                w.gdi32.DeleteObject(bmp)
                w.gdi32.DeleteDC(mdc)

    def grab_file(self, path, region=None):
        """读一张图片文件为 RGB 数组；region 给定时一并裁剪。"""
        if Image is None or np is None:
            return None
        try:
            im = Image.open(path).convert("RGB")
        except Exception:
            return None
        if region:
            im = im.crop(tuple(int(v) for v in region))
        return np.array(im)


_grabber = Grabber()


def grab(x1, y1, x2, y2):
    return _grabber.grab(x1, y1, x2, y2)


def _gray(arr):
    """转灰度，返回 int16 数组。用整数权重，快且够准。"""
    return (arr[:, :, 0].astype(np.int32) * 299
            + arr[:, :, 1].astype(np.int32) * 587
            + arr[:, :, 2].astype(np.int32) * 114) // 1000


def _downscale(g, factor):
    """按整数倍取平均缩小，用于粗搜。"""
    h, w = g.shape
    h2, w2 = h // factor, w // factor
    if h2 < 1 or w2 < 1:
        return g, 1
    g = g[:h2 * factor, :w2 * factor]
    g = g.reshape(h2, factor, w2, factor).mean(axis=(1, 3))
    return g, factor


def _match_region(hay_g, tmp_g):
    """在灰度图上滑动比对，返回 (score 图, 最小位置)。

    score 用平均绝对差：0 是完全一致，越小越像。
    """
    th, tw = tmp_g.shape
    hh, ww = hay_g.shape
    if th > hh or tw > ww:
        return None, None
    try:
        from numpy.lib.stride_tricks import sliding_window_view
    except ImportError:
        return None, None
    win = sliding_window_view(hay_g, (th, tw))          # (oh, ow, th, tw)
    diff = win - tmp_g
    score = np.abs(diff).mean(axis=(2, 3))
    idx = int(np.argmin(score))
    oy, ox = divmod(idx, score.shape[1])
    return score, (ox, oy)


def find_image(region, template, similarity=0.9):
    """在 region 里找 template。

    region: (x1, y1, x2, y2)
    template: 模板 RGB 数组，或图片文件路径
    similarity: 0~1，越大越严格
    返回全屏坐标 (x, y) 中心点，找不到返回 None。
    """
    if np is None:
        return None
    if isinstance(template, str):
        template = _grabber.grab_file(template)
        if template is None:
            return None
    x1, y1, x2, y2 = region
    hay = grab(x1, y1, x2, y2)
    if hay is None or template is None:
        return None
    th, tw = template.shape[:2]
    if th <= 0 or tw <= 0 or th > hay.shape[0] or tw > hay.shape[1]:
        return None

    hay_g = _gray(hay)
    tmp_g = _gray(template)

    # 区域较大时先降采样粗搜，再回原图精修
    factor = 1
    if hay.shape[0] * hay.shape[1] > 300 * 300:
        factor = 2 if hay.shape[0] * hay.shape[1] < 1200 * 1200 else 4
    if factor > 1:
        big, f2 = _downscale(hay_g, factor)
        small, f3 = _downscale(tmp_g, factor)
        if big.shape[0] >= small.shape[0] and big.shape[1] >= small.shape[1]:
            _, pos = _match_region(big, small)
            if pos is None:
                return None
            cx, cy = pos[0] * factor, pos[1] * factor
            pad = factor * 2 + 2
            rx1 = max(0, cx - pad)
            ry1 = max(0, cy - pad)
            rx2 = min(hay.shape[1], cx + tw + pad)
            ry2 = min(hay.shape[0], cy + th + pad)
            sub = hay_g[ry1:ry2, rx1:rx2]
            if sub.shape[0] >= th and sub.shape[1] >= tw:
                _, pos2 = _match_region(sub, tmp_g)
                if pos2:
                    cx, cy = rx1 + pos2[0], ry1 + pos2[1]
        else:
            factor = 1

    if factor == 1:
        score, pos = _match_region(hay_g, tmp_g)
        if pos is None:
            return None
        cx, cy = pos
    else:
        # 精修一遍
        rx1 = max(0, cx - 2)
        ry1 = max(0, cy - 2)
        rx2 = min(hay.shape[1], cx + tw + 2)
        ry2 = min(hay.shape[0], cy + th + 2)
        sub = hay_g[ry1:ry2, rx1:rx2]
        if sub.shape[0] >= th and sub.shape[1] >= tw:
            _, pos2 = _match_region(sub, tmp_g)
            if pos2:
                cx, cy = rx1 + pos2[0], ry1 + pos2[1]

    # 用最佳位置的差值判定相似度（0~255 -> 0~1）
    th_ = hay_g[cy:cy + th, cx:cx + tw]
    if th_.shape != tmp_g.shape:
        return None
    mad = float(np.abs(th_.astype(np.int32) - tmp_g.astype(np.int32)).mean())
    sim = 1.0 - mad / 255.0
    if sim < similarity:
        return None
    return (x1 + cx + tw // 2, y1 + cy + th // 2)


def parse_color(text):
    """把 '#RRGGBB' / 'RRGGBB' / 'R,G,B' / '0xRRGGBB' 解析成 (r,g,b)。"""
    if not text:
        return None
    s = str(text).strip()
    if "," in s:
        parts = [p.strip() for p in s.split(",")]
        if len(parts) >= 3:
            try:
                return tuple(max(0, min(255, int(p))) for p in parts[:3])
            except ValueError:
                return None
    s = s.lower().replace("0x", "").lstrip("#")
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except ValueError:
            return None
    return None


def find_color(region, rgb, tolerance=12):
    """在区域里找最接近指定颜色的像素，返回全屏坐标。"""
    if np is None or not rgb:
        return None
    x1, y1, x2, y2 = region
    arr = grab(x1, y1, x2, y2)
    if arr is None or arr.size == 0:
        return None
    tr, tg, tb = rgb
    d = (np.abs(arr[:, :, 0].astype(np.int16) - tr)
         + np.abs(arr[:, :, 1].astype(np.int16) - tg)
         + np.abs(arr[:, :, 2].astype(np.int16) - tb))
    mask = d <= tolerance * 3
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    return (x1 + int(xs[0]), y1 + int(ys[0]))


def match_color(x, y, rgb, tolerance=12):
    """单点比色。"""
    if np is None or not rgb:
        return False
    arr = grab(int(x), int(y), int(x) + 1, int(y) + 1)
    if arr is None or arr.size == 0:
        return False
    px = arr[0, 0]
    tr, tg, tb = rgb
    d = (abs(int(px[0]) - tr) + abs(int(px[1]) - tg) + abs(int(px[2]) - tb))
    return d <= tolerance * 3


# ---------------- 文字识别 ----------------

_ocr_engine = None
_ocr_tried = False


def ocr_available():
    """Windows 自带 OCR 是否可用。"""
    global _ocr_engine, _ocr_tried
    if _ocr_tried:
        return _ocr_engine is not None
    _ocr_tried = True
    try:
        from winsdk.windows.media.ocr import OcrEngine
        from winsdk.windows.globalization import Language
        lang = Language("zh-Hans-CN")
        eng = OcrEngine.try_create_from_language(lang)
        if eng is None:
            eng = OcrEngine.try_create_from_user_profile_languages()
        _ocr_engine = eng
    except Exception:
        _ocr_engine = None
    return _ocr_engine is not None


def ocr_text(region, scale=3):
    """识别区域里的文字，失败返回空串。

    用的是 Windows 自带 OCR（Windows.Media.Ocr），不需要额外模型。
    注意它会在汉字之间插空格，比对前要自己先去掉。
    """
    if np is None or Image is None:
        return ""
    if not ocr_available():
        return ""
    x1, y1, x2, y2 = [int(v) for v in region]
    if x2 <= x1 or y2 <= y1:
        return ""
    arr = grab(x1, y1, x2, y2)
    if arr is None:
        return ""
    try:
        import asyncio
        from winsdk.windows.graphics.imaging import (
            SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode)
        from winsdk.windows.storage.streams import DataWriter

        im = Image.fromarray(arr)
        if scale != 1:
            im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
        rgba = im.convert("RGBA")
        writer = DataWriter()
        writer.write_bytes(rgba.tobytes())
        buf = writer.detach_buffer()
        sb = SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.RGBA8, rgba.width, rgba.height,
            BitmapAlphaMode.PREMULTIPLIED)

        async def _run():
            return await _ocr_engine.recognize_async(sb)

        result = asyncio.run(_run())
        return result.text or ""
    except Exception:
        return ""


def norm_text(s):
    """去掉所有空白，便于和 OCR 结果比对（OCR 会在汉字间插空格）。"""
    if not s:
        return ""
    return "".join(s.split()).replace("\u3000", "")


def _lev(a, b):
    """两个短串的编辑距离。字串都很短，直接算就行。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def text_hit(want, got):
    """判断找到的文字里是否包含要找的那串。

    Windows 的文字识别不是逐字都对：实测「单人挑战」会被认成「单人挑占」，
    偶尔还会吃掉一个字。整串严格比对的话，一个字错就整步判失败，
    宏就会一直走失败分支。所以三个字以上允许一个字以内的差异，
    两个字的目标仍要求严格命中（放宽了太容易误中）。
    """
    w = norm_text(want)
    g = norm_text(got)
    if not w or not g:
        return False
    if w in g:
        return True
    n = len(w)
    if n < 3:
        return False
    allow = 1 if n <= 6 else max(2, int(n * 0.3))
    for L in range(max(1, n - 2), n + 3):
        if L > len(g):
            continue
        for i in range(0, len(g) - L + 1):
            if _lev(w, g[i:i + L]) <= allow:
                return True
    return False
