# -*- coding: utf-8 -*-
"""포토뷰 아이콘 세트 — 외부 파일 없이 코드로 그리는 선(line) 스타일 아이콘.
24단위 격자에 4배 크기로 그린 뒤 축소해서 가장자리가 매끄럽다."""
import math

from PIL import Image, ImageDraw, ImageFont, ImageOps

SS = 4  # 슈퍼샘플링 배율


class _Pen:
    def __init__(self, size, color, width=1.8):
        self.k = size * SS / 24.0
        self.img = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)
        self.c = color
        self.w = width

    def P(self, x, y):
        return (x * self.k, y * self.k)

    def _dot(self, x, y, w=None):
        r = (w or self.w) * self.k / 2
        cx, cy = self.P(x, y)
        self.d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=self.c)

    def line(self, *pts, w=None, closed=False):
        pts = list(pts) + ([pts[0]] if closed else [])
        ww = max(1, round((w or self.w) * self.k))
        self.d.line([self.P(*p) for p in pts], fill=self.c, width=ww, joint="curve")
        for p in pts:
            self._dot(*p, w=w)

    def rect(self, x0, y0, x1, y1, r=2, w=None, fill=False):
        ww = max(1, round((w or self.w) * self.k))
        box = [*self.P(x0, y0), *self.P(x1, y1)]
        if fill:
            self.d.rounded_rectangle(box, radius=r * self.k, fill=self.c)
        else:
            self.d.rounded_rectangle(box, radius=r * self.k, outline=self.c, width=ww)

    def circle(self, cx, cy, r, w=None, fill=False):
        box = [*self.P(cx - r, cy - r), *self.P(cx + r, cy + r)]
        if fill:
            self.d.ellipse(box, fill=self.c)
        else:
            self.d.ellipse(box, outline=self.c, width=max(1, round((w or self.w) * self.k)))

    def poly(self, *pts):
        self.d.polygon([self.P(*p) for p in pts], fill=self.c)

    def arc(self, cx, cy, r, a0, a1, w=None, head=False):
        ww = max(1, round((w or self.w) * self.k))
        box = [*self.P(cx - r, cy - r), *self.P(cx + r, cy + r)]
        self.d.arc(box, a0, a1, fill=self.c, width=ww)
        for a in (a0, a1):
            self._dot(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)), w)
        if head:  # 시계 방향 끝에 화살촉
            t = math.radians(a1)
            tx, ty = cx + r * math.cos(t), cy + r * math.sin(t)
            dx, dy = -math.sin(t), math.cos(t)  # 진행 방향
            for s in (1, -1):
                ang = math.atan2(dy, dx) + math.pi + s * math.radians(40)
                self.line((tx, ty), (tx + 4.2 * math.cos(ang), ty + 4.2 * math.sin(ang)), w=w)

    def text(self, cx, cy, s, size):
        try:
            f = ImageFont.truetype("segoeuib.ttf", int(size * self.k))
        except OSError:
            f = ImageFont.load_default()
        x, y = self.P(cx, cy)
        self.d.text((x, y), s, font=f, fill=self.c, anchor="mm")

    def sparkle(self, cx, cy, r):
        q = r * 0.28
        self.poly((cx, cy - r), (cx + q, cy - q), (cx + r, cy), (cx + q, cy + q),
                  (cx, cy + r), (cx - q, cy + q), (cx - r, cy), (cx - q, cy - q))


# ───────── 아이콘 정의 ─────────
def _open(p):
    p.line((3, 18.5), (3, 6), (9, 6), (11, 8.5), (19, 8.5), (19, 11))
    p.line((3, 18.5), (6.5, 11), (21.5, 11), (18, 18.5), closed=True)


def _folder(p):
    p.line((3, 6), (9, 6), (11, 8.5), (21, 8.5), (21, 19), (3, 19), closed=True)
    p.line((12, 11.5), (12, 16.5)); p.line((9.5, 14), (14.5, 14))


def _save(p):
    p.line((4, 4), (16.5, 4), (20, 7.5), (20, 20), (4, 20), closed=True)
    p.line((8, 4), (8, 9), (15, 9), (15, 4))
    p.rect(7.5, 13.5, 16.5, 20, r=1)


def _save_as(p):
    p.line((3, 3), (13.5, 3), (16.5, 6), (16.5, 10))
    p.line((3, 3), (3, 17), (10, 17))
    p.line((6.5, 3), (6.5, 7), (12.5, 7), (12.5, 3))
    p.line((13, 21), (13, 18.5), (19.5, 12), (22, 14.5), (15.5, 21), closed=True)


def _prev(p):
    p.line((15, 5), (8, 12), (15, 19), w=2.2)


def _next(p):
    p.line((9, 5), (16, 12), (9, 19), w=2.2)


def _zoom(p, plus):
    p.circle(10.5, 10.5, 6.5)
    p.line((15.3, 15.3), (20.5, 20.5), w=2.4)
    p.line((7.5, 10.5), (13.5, 10.5))
    if plus:
        p.line((10.5, 7.5), (10.5, 13.5))


def _picture(p):
    """사진 한 장 (액자 + 산 + 해) — 앱 아이콘에 사용"""
    p.rect(3, 5, 21, 19, r=2)
    p.line((6, 16), (10, 11), (13, 14.5), (15, 12.5), (18, 16))
    p.circle(15.5, 8.8, 1.3, fill=True)


def _fit(p):
    # 네 모서리에서 가운데로 모이는 화살표 = 창에 맞춤
    for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
        ox, oy = 12 - sx * 9, 12 - sy * 9        # 바깥 모서리
        ix, iy = 12 - sx * 3.5, 12 - sy * 3.5    # 안쪽 끝
        p.line((ox, oy), (ix, iy))
        p.line((ix - sx * 0.2, iy - sy * 3.8), (ix, iy), (ix - sx * 3.8, iy - sy * 0.2))


def _actual(p):
    p.rect(2.5, 5, 21.5, 19, r=2.5)
    p.text(12, 12.2, "1:1", 9.5)


def _rot_r(p):
    # 위쪽에서 시계 방향으로 도는 화살표
    p.arc(12, 13, 7.5, -35, 268)
    p.poly((11.0, 1.8), (16.8, 5.5), (11.0, 9.2))


def _rot_l(p):
    _rot_r(p)


def _flip_h(p):
    for y in (3, 7, 11, 15, 19):
        p.line((12, y), (12, y + 1.5), w=1.6)
    p.line((9, 6), (9, 18), (3, 18), closed=True)
    p.poly((15, 6), (15, 18), (21, 18))


def _crop(p):
    p.line((7, 2.5), (7, 17), (21.5, 17))
    p.line((2.5, 7), (17, 7), (17, 21.5))


def _resize(p):
    p.rect(3, 12, 12, 21, r=1.5)
    p.line((12, 12), (20.5, 3.5))
    p.line((14.5, 3.5), (20.5, 3.5), (20.5, 9.5))
    p.line((3, 8.5), (3, 4.5), (5, 3), w=1.4)
    p.line((16, 21), (19.5, 21), (21, 19.5), w=1.4)


def _adjust(p):
    # 해님 = 밝기·색 보정
    p.circle(12, 12, 4.3)
    p.d.pieslice([*p.P(7.7, 7.7), *p.P(16.3, 16.3)], 90, 270, fill=p.c)
    for k in range(8):
        a = math.radians(k * 45)
        p.line((12 + 7 * math.cos(a), 12 + 7 * math.sin(a)),
               (12 + 9.5 * math.cos(a), 12 + 9.5 * math.sin(a)))


def _sliders(p):
    for y, x in ((6, 15), (12, 8), (18, 13)):
        p.line((3, y), (21, y), w=1.5)
        p.circle(x, y, 2.4, fill=True)


def _print(p):
    # 프린터: 위로 종이, 몸통, 아래로 사진이 나오는 모습
    p.line((7, 8), (7, 3), (17, 3), (17, 8))
    p.rect(3, 8, 21, 16.5, r=2.2)
    p.circle(17.5, 11.3, 1.1, fill=True)
    p.line((7, 14), (7, 21), (17, 21), (17, 14))
    p.line((9.5, 17.5), (14.5, 17.5), w=1.5)


def _text(p):
    p.line((5, 5.5), (19, 5.5), w=2.6)
    p.line((12, 5.5), (12, 19.5), w=2.6)
    p.line((9, 19.5), (15, 19.5), w=2.0)


def _decorate(p):
    p.line((3.5, 5.5), (14.5, 5.5), w=2.5)
    p.line((9, 5.5), (9, 19.5), w=2.5)
    p.line((6.5, 19.5), (11.5, 19.5), w=1.9)
    p.sparkle(17.8, 13.5, 4.6)
    p.sparkle(19.5, 4.5, 2.2)


def _mosaic(p):
    for r in range(3):
        for c in range(3):
            x, y = 3.5 + c * 6, 3.5 + r * 6
            p.rect(x, y, x + 5, y + 5, r=1.1, fill=(r + c) % 2 == 0, w=1.4)


def _frame(p):
    p.rect(2.5, 2.5, 21.5, 21.5, r=3)
    p.rect(6.5, 6.5, 17.5, 15.5, r=1.2, w=1.5)
    p.line((8, 14), (10.5, 11), (12.5, 13), (13.5, 12), (16, 14), w=1.3)


def _level(p):
    # 수평계: 기울어진 사진을 바로 세우는 느낌
    p.rect(2.5, 8.5, 21.5, 15.5, r=3.5)
    p.circle(12, 12, 2.0, fill=True)
    p.line((8.3, 9.5), (8.3, 14.5), w=1.4); p.line((15.7, 9.5), (15.7, 14.5), w=1.4)
    p.line((2.5, 20), (21.5, 20), w=1.4)


def _wallpaper(p):
    p.rect(2.5, 3.5, 21.5, 16.5, r=2)
    p.line((12, 16.5), (12, 20.5)); p.line((7.5, 20.5), (16.5, 20.5))
    p.line((5.5, 14), (9.5, 9), (12.5, 12.5), (14.5, 10.5), (18.5, 14), w=1.4)


def _paste(p):
    p.rect(4.5, 4.5, 19.5, 21.5, r=2)
    p.rect(8.5, 2.5, 15.5, 6.8, r=1.3, fill=True)
    p.line((8, 11.5), (16, 11.5), w=1.5); p.line((8, 15), (16, 15), w=1.5); p.line((8, 18.5), (13, 18.5), w=1.5)


def _sort(p):
    p.line((3, 6), (13, 6)); p.line((3, 12), (10.5, 12)); p.line((3, 18), (8, 18))
    p.line((18, 4.5), (18, 19.5)); p.line((15, 16.5), (18, 19.5), (21, 16.5))


def _batch(p):
    p.rect(7, 2.5, 21, 13.5, r=1.8, w=1.5)
    p.rect(4.8, 4.8, 18.8, 15.8, r=1.8, w=1.5)
    p.rect(2.5, 7, 16.5, 18, r=1.8)
    p.line((5, 15.5), (8.5, 11.5), (11, 14), (12.5, 12.5), (14.5, 15.5), w=1.3)
    p.line((16.5, 21.5), (21.5, 21.5)); p.line((19.5, 19.5), (21.5, 21.5), (19.5, 23.0))


def _openwith(p):
    p.rect(3, 3, 14, 14, r=2)
    p.line((10, 21), (21, 21), (21, 10))
    p.line((11, 13), (20, 4)); p.line((15, 4), (20, 4), (20, 9))


def _more(p):
    for x in (6, 12, 18):
        p.circle(x, 12, 2.1, fill=True)


def _effects(p):
    p.line((3.5, 20.5), (15, 9), w=2.2)
    p.sparkle(18, 6, 3.6)
    p.sparkle(9, 5, 2.0)
    p.sparkle(19.5, 15, 1.8)


def _upscale(p):
    p.rect(2.5, 13, 10.5, 21, r=1.5, w=1.6)
    p.line((9, 15), (15.5, 8.5), w=1.6)
    p.line((11, 8.5), (15.5, 8.5), (15.5, 13), w=1.6)
    p.sparkle(18.5, 5.5, 4.5)
    p.sparkle(19.5, 17.5, 2.4)


def _undo(p):
    p.line((5, 9), (14.5, 9))
    p.arc(14.5, 14, 5, 270, 450)
    p.line((14.5, 19), (8, 19))
    p.line((9, 5), (5, 9), (9, 13))


def _slides(p):
    p.rect(2.5, 4.5, 21.5, 19.5, r=2.5)
    p.poly((10, 8.5), (10, 15.5), (16, 12))


def _fullscreen(p):
    p.line((3, 9), (3, 3), (9, 3)); p.line((15, 3), (21, 3), (21, 9))
    p.line((21, 15), (21, 21), (15, 21)); p.line((9, 21), (3, 21), (3, 15))
    p.line((3, 3), (8.5, 8.5), w=1.4); p.line((21, 21), (15.5, 15.5), w=1.4)


def _info(p):
    p.circle(12, 12, 9)
    p.circle(12, 7.6, 1.3, fill=True)
    p.line((12, 11), (12, 17), w=2.2)


def _delete(p):
    p.line((3.5, 6.5), (20.5, 6.5))
    p.line((9, 6.5), (9.5, 3.5), (14.5, 3.5), (15, 6.5))
    p.line((5.5, 6.5), (6.8, 20.5), (17.2, 20.5), (18.5, 6.5))
    p.line((10, 10.5), (10, 16.5), w=1.5); p.line((14, 10.5), (14, 16.5), w=1.5)


def _copy(p):
    p.rect(8, 8, 21, 21, r=2)
    p.line((16, 4.5), (16, 3), (3, 3), (3, 16), (4.5, 16))


def _compare(p):
    p.rect(3, 4, 21, 20, r=2)
    p.line((12, 2), (12, 22))
    p.d.rectangle([*p.P(3.8, 4.8), *p.P(12, 19.2)], fill=p.c)


def _rename(p):
    p.line((3, 7), (3, 17), (12, 17)); p.line((3, 7), (14, 7))
    p.line((6, 12), (9, 12), w=1.5)
    p.line((15, 4), (15, 20)); p.line((12.5, 4), (17.5, 4)); p.line((12.5, 20), (17.5, 20))
    p.line((21, 7), (21, 17))


def _reveal(p):
    p.line((3, 6), (9, 6), (11, 8.5), (21, 8.5), (21, 13))
    p.line((3, 6), (3, 19), (11, 19))
    p.circle(16, 16, 3.5)
    p.line((18.6, 18.6), (21.5, 21.5), w=2.0)


def _strip(p):
    p.rect(3, 4, 21, 13, r=1.5)
    for x in (3, 9.5, 16):
        p.rect(x, 16, x + 5, 20.5, r=1, fill=True)


def _help(p):
    p.circle(12, 12, 9)
    p.arc(12, 9.5, 3.2, 190, 400)
    p.line((14.6, 11.4), (12, 13.2), (12, 14.5))
    p.circle(12, 17.3, 1.3, fill=True)


def _quit(p):
    p.line((14, 3.5), (5, 3.5), (5, 20.5), (14, 20.5))
    p.line((10, 12), (21, 12)); p.line((17.5, 8.5), (21, 12), (17.5, 15.5))


def _filter_bw(p):
    p.circle(12, 12, 8.5)
    p.d.pieslice([*p.P(3.5, 3.5), *p.P(20.5, 20.5)], 90, 270, fill=p.c)


def _mini_pic(p, x0, y0, x1, y1):
    """작은 사진 칸: 테두리 + 산 모양"""
    p.rect(x0, y0, x1, y1, r=1.6)
    w, h = x1 - x0, y1 - y0
    p.poly((x0 + w * .12, y1 - h * .14), (x0 + w * .40, y0 + h * .42), (x0 + w * .62, y1 - h * .30),
           (x0 + w * .74, y0 + h * .58), (x1 - w * .12, y1 - h * .14))


def _view1(p):
    _mini_pic(p, 3, 4.5, 21, 19.5)
    p.circle(15.8, 8.6, 1.4, fill=True)


def _view2(p):
    _mini_pic(p, 2, 6, 11.2, 18)
    _mini_pic(p, 12.8, 6, 22, 18)


def _view4(p):
    for x, y in ((2.5, 3.5), (13, 3.5), (2.5, 13), (13, 13)):
        _mini_pic(p, x, y, x + 8.5, y + 7.5)


def app_icon(size=256):
    """앱 아이콘: 파란 둥근 사각형 + 사진 그림 + 금색 반짝이"""
    S = size * SS
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / S
        gd.line([(0, y), (S, y)], fill=(int(86 - 46 * t), int(150 - 60 * t), int(250 - 50 * t), 255))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([S * .05, S * .05, S * .95, S * .95], radius=S * .22, fill=255)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    im.paste(grad, (0, 0), mask)
    g = _Pen(size, "#ffffff", width=2.1)
    _picture(g)
    gi = g.img.resize((int(S * .7), int(S * .7)), Image.LANCZOS)
    im.alpha_composite(gi, (int(S * .14), int(S * .17)))
    s = _Pen(size, "#ffd36b")
    s.sparkle(18.6, 5.6, 4.0)
    im.alpha_composite(s.img)
    return im.resize((size, size), Image.LANCZOS)


def save_app_ico(path):
    app_icon(256).save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


_DRAW = {
    "view1": _view1, "view2": _view2, "view4": _view4,
    "open": _open, "folder": _folder, "save": _save, "save_as": _save_as,
    "prev": _prev, "next": _next,
    "zoom_in": lambda p: _zoom(p, True), "zoom_out": lambda p: _zoom(p, False),
    "fit": _fit, "actual": _actual,
    "rot_r": _rot_r, "rot_l": _rot_l, "flip_h": _flip_h, "flip_v": _flip_h,
    "crop": _crop, "resize": _resize, "adjust": _adjust, "effects": _effects,
    "upscale": _upscale, "undo": _undo, "redo": _undo,
    "slides": _slides, "fullscreen": _fullscreen, "info": _info, "delete": _delete,
    "copy": _copy, "compare": _compare, "rename": _rename, "reveal": _reveal,
    "strip": _strip, "help": _help, "quit": _quit, "bw": _filter_bw,
    "more": _more, "sliders": _sliders, "print": _print,
    "text": _text, "decorate": _decorate, "mosaic": _mosaic, "frame": _frame, "level": _level,
    "wallpaper": _wallpaper, "paste": _paste, "sort": _sort, "batch": _batch, "openwith": _openwith,
}
_MIRROR = {"rot_l", "redo"}
_ROT90 = {"flip_v"}


def render(name, size=24, color="#e8e8ea", width=1.8):
    p = _Pen(size, color, width)
    _DRAW[name](p)
    im = p.img
    if name in _MIRROR:
        im = ImageOps.mirror(im)
    if name in _ROT90:
        im = im.rotate(90)
    return im.resize((size, size), Image.LANCZOS)


NAMES = list(_DRAW)


# ───────── 귀여운 컬러 타일 아이콘 (툴바용) ─────────
_PEACH, _MINT, _SKY, _PERI = "#ffa25e", "#3fcf9a", "#56a8ff", "#7f86ff"
_TEAL, _PINK, _GOLD, _LILAC = "#2fc0cf", "#ff76ad", "#ffb820", "#a585ff"
_CORAL, _GRAY = "#ff6b6b", "#b7b0c9"

TILE_COLOR = {
    "open": _PEACH, "folder": _PEACH, "save": _PEACH, "save_as": _PEACH, "print": _PEACH,
    "prev": _MINT, "next": _MINT,
    "view1": _SKY, "view2": _SKY, "view4": _SKY,
    "zoom_in": _PERI, "zoom_out": _PERI, "fit": _PERI, "actual": _PERI,
    "rot_l": _TEAL, "rot_r": _TEAL, "flip_h": _TEAL, "flip_v": _TEAL,
    "crop": _PINK, "resize": _PINK, "adjust": _PINK, "effects": _PINK, "decorate": _PINK,
    "upscale": _GOLD,
    "undo": _LILAC, "redo": _LILAC, "compare": _LILAC,
    "slides": _SKY, "fullscreen": _SKY, "info": _SKY, "delete": _CORAL,
    "more": _GRAY,
}


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def tile(name, size=36, disabled=False):
    """둥근 사탕 같은 색 타일 위에 흰색 그림. 기능별로 색이 달라 한눈에 구분된다."""
    S = size * SS
    base = _hex("#d9d4e4" if disabled else TILE_COLOR.get(name, _GRAY))
    top = _mix(base, (255, 255, 255), 0.28)
    bot = _mix(base, (0, 0, 0), 0.06)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # 아래쪽 살짝 그림자
    sh = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sh).rounded_rectangle([S * .06, S * .10, S * .94, S * .98], radius=S * .30, fill=70)
    shadow = Image.new("RGBA", (S, S), _mix(base, (60, 40, 90), 0.55) + (0,))
    shadow.putalpha(sh)
    if not disabled:
        im.alpha_composite(shadow)
    # 세로 그라데이션 몸통
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        gd.line([(0, y), (S, y)], fill=_mix(top, bot, y / S) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([S * .05, S * .04, S * .95, S * .92], radius=S * .30, fill=255)
    im.paste(grad, (0, 0), mask)
    # 윗부분 반짝 광택
    gl = Image.new("L", (S, S), 0)
    ImageDraw.Draw(gl).rounded_rectangle([S * .12, S * .08, S * .88, S * .40], radius=S * .18, fill=60)
    shine = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    shine.putalpha(gl)
    im.alpha_composite(shine)
    # 흰 그림
    g = _Pen(size, "#ffffff", width=2.3)
    _DRAW[name](g)
    gi = g.img
    if name in _MIRROR:
        gi = ImageOps.mirror(gi)
    if name in _ROT90:
        gi = gi.rotate(90)
    k = 0.64
    gi = gi.resize((int(S * k), int(S * k)), Image.LANCZOS)
    off = int(S * (1 - k) / 2)
    im.alpha_composite(gi, (off, int(off - S * 0.02)))
    if name == "upscale" and not disabled:  # 업스케일은 별 반짝이 하나 더
        s = _Pen(size, "#fff7c2")
        s.sparkle(20.6, 3.6, 3.0)
        im.alpha_composite(s.img)
    return im.resize((size, size), Image.LANCZOS)
