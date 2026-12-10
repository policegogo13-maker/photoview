# -*- coding: utf-8 -*-
"""포토뷰 추가 기능

인쇄 · 바탕화면 배경 · 글자 넣기 · 테두리/액자 · 수평 맞추기 · 모자이크/흐리게 · 일괄 변환 · 다른 앱으로 열기
"""
import ctypes
import glob
import math
import os
import subprocess
import sys
import threading
import time
import winreg

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps, ImageChops

APP_NAME = "포토뷰"
APP_DIR = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__)))
WORK_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "PhotoView")
PRINTABLE = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".bmp", ".gif", ".tif", ".tiff"}
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
FONTS = [("맑은 고딕 굵게", "malgunbd.ttf"), ("맑은 고딕", "malgun.ttf"),
         ("굴림", "gulim.ttc"), ("바탕", "batang.ttc"), ("궁서", "gungsuh.ttc"),
         ("Segoe UI 굵게", "segoeuib.ttf")]
SWATCHES = ["#ffffff", "#111111", "#ffd6e5", "#d6ecff", "#d9f5e6", "#e7dcff", "#fff1c9", "#ff6b6b"]


def _pythonw():
    d = os.path.dirname(sys.executable)
    p = os.path.join(d, "pythonw.exe")
    return p if os.path.exists(p) else sys.executable


def _flatten(im, color=(255, 255, 255)):
    if im.mode in ("RGBA", "LA"):
        bg = Image.new("RGB", im.size, color)
        bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[3])
        return bg
    return im.convert("RGB")


def _workdir(sub, keep_hours=12):
    d = os.path.join(WORK_DIR, sub)
    os.makedirs(d, exist_ok=True)
    now = time.time()
    for f in glob.glob(os.path.join(d, "*")):  # 오래된 임시 파일 정리
        try:
            if now - os.path.getmtime(f) > keep_hours * 3600:
                os.remove(f)
        except OSError:
            pass
    return d


def _hex_rgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _proxy(img, limit=1600):
    """미리보기용 축소본과 배율"""
    if max(img.size) <= limit:
        return img, 1.0
    p = img.copy()
    p.thumbnail((limit, limit), Image.BILINEAR)
    return p, p.width / img.width


# ═════════════════════ 인쇄 ═════════════════════
def print_images(app):
    """포토뷰 인쇄 창 (미리보기 · 여러 장 배치 · 크기 지정 · 배율)"""
    if app.img is None:
        return
    import print_dialog
    try:
        print_dialog.open_dialog(app)
    except Exception as ex:  # 프린터 정보를 못 읽는 PC 등: Windows 사진 인쇄 창으로
        app.flash(f"인쇄 창을 열 수 없어 Windows 사진 인쇄로 엽니다 ({ex})", 3500)
        print_wizard(app)


def print_wizard_paths(app, paths):
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--print", *paths]
    else:
        cmd = [_pythonw(), os.path.join(APP_DIR, "print_helper.py"), *paths]
    subprocess.Popen(cmd, cwd=APP_DIR, creationflags=0x08000000)
    app.flash(f"Windows 사진 인쇄 창을 여는 중… ({len(paths)}장)", 3000)


def print_wizard(app):
    if app.img is None:
        return
    idxs = []
    if app.files and app.index >= 0:
        if app.view_n > 1:
            s = app._page_start()
            idxs = list(range(s, min(len(app.files), s + app.view_n)))
        else:
            idxs = [app.index]
    d = _workdir("print")
    paths = []
    for i in idxs:
        p = app.files[i]
        ext = os.path.splitext(p)[1].lower()
        name = os.path.splitext(os.path.basename(p))[0]
        if i == app.index and (app.dirty or ext not in PRINTABLE):
            out = os.path.join(d, f"{name}_{int(time.time())}.png")
            _flatten(app.img).save(out)
            paths.append(out)
        elif ext in PRINTABLE:
            paths.append(p)
        else:
            try:
                with Image.open(p) as im:
                    out = os.path.join(d, f"{name}_{int(time.time())}.png")
                    _flatten(ImageOps.exif_transpose(im).convert("RGBA")).save(out)
                    paths.append(out)
            except Exception:
                pass
    if not paths:  # 붙여넣은 이미지처럼 파일이 없는 경우
        out = os.path.join(d, f"포토뷰_{int(time.time())}.png")
        _flatten(app.img).save(out)
        paths.append(out)
    if getattr(sys, "frozen", False):  # 설치판: 같은 exe 를 인쇄 모드로
        cmd = [sys.executable, "--print", *paths]
    else:
        cmd = [_pythonw(), os.path.join(APP_DIR, "print_helper.py"), *paths]
    subprocess.Popen(cmd, cwd=APP_DIR, creationflags=0x08000000)
    app.flash(f"인쇄 창을 여는 중… ({len(paths)}장)", 3000)


# ═════════════════════ 바탕화면 배경 ═════════════════════
def set_wallpaper(app):
    if app.img is None:
        return
    if not messagebox.askyesno(APP_NAME, "이 사진을 바탕화면 배경으로 설정할까요?\n(화면에 꽉 차게 맞춥니다)"):
        return
    d = _workdir("wallpaper", keep_hours=24 * 365)
    for f in glob.glob(os.path.join(d, "*")):
        try:
            os.remove(f)
        except OSError:
            pass
    out = os.path.join(d, f"wallpaper_{int(time.time())}.jpg")  # 원본을 옮기거나 지워도 배경은 유지
    _flatten(app.img).save(out, "JPEG", quality=95)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ, "10")   # 채우기
            winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, "0")
        ok = ctypes.windll.user32.SystemParametersInfoW(20, 0, out, 3)       # SPI_SETDESKWALLPAPER
    except Exception:
        ok = False
    app.flash("바탕화면 배경으로 설정했습니다" if ok else "배경 설정에 실패했습니다", 2500)


# ═════════════════════ 다른 앱으로 열기 · 경로 복사 ═════════════════════
def open_with(app):
    if app.path and os.path.exists(app.path):
        subprocess.Popen(["rundll32.exe", "shell32.dll,OpenAs_RunDLL", os.path.normpath(app.path)])


def copy_path(app):
    if app.path:
        app.root.clipboard_clear()
        app.root.clipboard_append(os.path.normpath(app.path))
        app.flash("파일 경로를 복사했습니다")


# ═════════════════════ 모자이크 · 흐리게 ═════════════════════
def mosaic(im, box, strength=1.0):
    x0, y0, x1, y1 = box
    reg = im.crop(box)
    block = max(4, round(max(im.size) / 70 * strength))
    sw, sh = max(1, reg.width // block), max(1, reg.height // block)
    small = reg.resize((sw, sh), Image.BILINEAR)
    out = im.copy()
    out.paste(small.resize(reg.size, Image.NEAREST), (x0, y0))
    return out


def blur_area(im, box, strength=1.0):
    x0, y0, x1, y1 = box
    r = max(3, max(im.size) / 120 * strength)
    pad = int(r * 3)
    bx = (max(0, x0 - pad), max(0, y0 - pad), min(im.width, x1 + pad), min(im.height, y1 + pad))
    reg = im.crop(bx).filter(ImageFilter.GaussianBlur(r))
    reg = reg.crop((x0 - bx[0], y0 - bx[1], x0 - bx[0] + (x1 - x0), y0 - bx[1] + (y1 - y0)))
    out = im.copy()
    out.paste(reg, (x0, y0))
    return out


# ═════════════════════ 수평 맞추기 (자유 회전) ═════════════════════
def _max_inner_rect(w, h, ang):
    """w×h 사각형을 ang 라디안 돌렸을 때 안에 들어가는 가장 큰 축 정렬 사각형"""
    if w <= 0 or h <= 0:
        return 0, 0
    long_w = w >= h
    sl, ss = (w, h) if long_w else (h, w)
    sa, ca = abs(math.sin(ang)), abs(math.cos(ang))
    if ss <= 2 * sa * ca * sl or abs(sa - ca) < 1e-10:
        x = 0.5 * ss
        wr, hr = (x / sa, x / ca) if long_w else (x / ca, x / sa)
    else:
        c2 = ca * ca - sa * sa
        wr, hr = (w * ca - h * sa) / c2, (h * ca - w * sa) / c2
    return wr, hr


def rotate_free(im, deg, crop=True):
    if abs(deg) < 1e-6:
        return im.copy()
    fill = (0, 0, 0, 0) if im.mode == "RGBA" else (255, 255, 255)
    out = im.rotate(-deg, Image.BICUBIC, expand=True, fillcolor=fill)
    if crop:
        wr, hr = _max_inner_rect(im.width, im.height, math.radians(deg))
        wr, hr = int(wr) - 2, int(hr) - 2
        cx, cy = out.width / 2, out.height / 2
        out = out.crop((round(cx - wr / 2), round(cy - hr / 2), round(cx - wr / 2) + wr, round(cy - hr / 2) + hr))
    return out


def straighten_dialog(app):
    if app.img is None:
        return
    app._ensure_single()
    d, f = app._dialog("수평 맞추기 · 자유 회전")
    proxy, k = _proxy(app.img)
    ang = tk.DoubleVar(value=0.0)
    crop = tk.BooleanVar(value=True)
    job = [None]

    def preview(*_):
        if job[0]:
            d.after_cancel(job[0])
        job[0] = d.after(40, do_prev)

    def do_prev():
        job[0] = None
        app.set_preview(rotate_free(proxy, ang.get(), crop.get()), k, grid=True)

    ttk.Label(f, text="격자선을 보면서 사진 속 수평선(바다·건물)을 맞춰 보세요.", style="Dim.TLabel").grid(
        row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
    ttk.Label(f, text="각도").grid(row=1, column=0, sticky="w")
    ttk.Scale(f, from_=-45, to=45, variable=ang, length=320, command=preview).grid(row=1, column=1, columnspan=2, padx=8)
    val = ttk.Label(f, width=7)
    val.grid(row=1, column=3)
    ang.trace_add("write", lambda *a: val.configure(text=f"{ang.get():+.1f}°"))
    bf = ttk.Frame(f)
    bf.grid(row=2, column=1, columnspan=2, pady=6)
    for t, dv in (("◀ 1°", -1), ("◀ 0.1°", -0.1), ("0°", None), ("0.1° ▶", 0.1), ("1° ▶", 1)):
        ttk.Button(bf, text=t, width=7, command=lambda dv=dv: (
            ang.set(0 if dv is None else max(-45, min(45, round(ang.get() + dv, 1)))), preview())).pack(side="left", padx=2)
    ttk.Checkbutton(f, text="기울어서 생긴 빈 모서리 잘라내기", variable=crop, command=preview).grid(
        row=3, column=0, columnspan=4, sticky="w", pady=4)

    def close(apply):
        a, c = ang.get(), crop.get()
        app.clear_preview()
        d.destroy()
        if apply and abs(a) > 1e-6:
            app.apply_edit(lambda im: rotate_free(im, a, c), f"수평 맞추기 {a:+.1f}°")
    bb = ttk.Frame(f)
    bb.grid(row=4, column=0, columnspan=4, sticky="e", pady=(10, 0))
    ttk.Button(bb, text="취소", command=lambda: close(False)).pack(side="right", padx=4)
    ttk.Button(bb, text="적용", style="Accent.TButton", command=lambda: close(True)).pack(side="right")
    d.protocol("WM_DELETE_WINDOW", lambda: close(False))
    d.bind("<Return>", lambda e: close(True))
    d.bind("<Escape>", lambda e: close(False))
    d.bind("<Left>", lambda e: (ang.set(round(ang.get() - 0.1, 1)), preview()))
    d.bind("<Right>", lambda e: (ang.set(round(ang.get() + 0.1, 1)), preview()))
    ang.set(0.0)
    do_prev()
    app._center(d)


# ═════════════════════ 글자 넣기 ═════════════════════
_ANCHORS = {(0, 0): "la", (1, 0): "ma", (2, 0): "ra", (0, 1): "lm", (1, 1): "mm", (2, 1): "rm",
            (0, 2): "ld", (1, 2): "md", (2, 2): "rd"}


def draw_text(im, o):
    text = o["text"].strip("\n")
    if not text.strip():
        return im.copy()
    base = im.convert("RGBA")
    W, H = base.size
    size = max(8, round(min(W, H) * o["size"] / 100))
    try:
        font = ImageFont.truetype(os.path.join(FONT_DIR, o["font"]), size)
    except OSError:
        font = ImageFont.truetype(os.path.join(FONT_DIR, "malgun.ttf"), size)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)
    col, row = o["pos"]
    m = round(min(W, H) * 0.04)
    x = (m, W / 2, W - m)[col]
    y = (m, H / 2, H - m)[row]
    align = ("left", "center", "right")[col]
    a = round(255 * o["opacity"] / 100)
    rgb = _hex_rgb(o["color"])
    sw = max(1, size // 14) if o["outline"] else 0
    lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    stroke = (0, 0, 0, a) if lum > 140 else (255, 255, 255, a)
    if o.get("shadow"):
        off = max(1, size // 18)
        dr.multiline_text((x + off, y + off), text, font=font, fill=(0, 0, 0, round(a * 0.45)),
                          anchor=_ANCHORS[(col, row)], align=align, spacing=size * 0.2)
        layer = layer.filter(ImageFilter.GaussianBlur(max(1, size / 25)))
        dr = ImageDraw.Draw(layer)
    dr.multiline_text((x, y), text, font=font, fill=rgb + (a,), anchor=_ANCHORS[(col, row)], align=align,
                      spacing=size * 0.2, stroke_width=sw, stroke_fill=stroke)
    base.alpha_composite(layer)
    return base if im.mode == "RGBA" else base.convert("RGB")


def text_dialog(app):
    if app.img is None:
        return
    app._ensure_single()
    d, f = app._dialog("글자 넣기")
    proxy, k = _proxy(app.img)
    cfg = app.cfg.setdefault("text_opts", {})
    fonts = [(n, fn) for n, fn in FONTS if os.path.exists(os.path.join(FONT_DIR, fn))] or FONTS[:1]
    o = {"text": cfg.get("text", ""), "size": cfg.get("size", 6.0), "color": cfg.get("color", "#ffffff"),
         "opacity": cfg.get("opacity", 100.0), "pos": tuple(cfg.get("pos", (2, 2))),
         "outline": cfg.get("outline", True), "shadow": cfg.get("shadow", True),
         "font": cfg.get("font", fonts[0][1])}
    job = [None]

    def preview(*_):
        if job[0]:
            d.after_cancel(job[0])
        job[0] = d.after(80, do_prev)

    def do_prev():
        job[0] = None
        app.set_preview(draw_text(proxy, o), k)

    ttk.Label(f, text="넣을 글자 (여러 줄 가능)").grid(row=0, column=0, columnspan=3, sticky="w")
    txt = tk.Text(f, width=40, height=3, font=("Malgun Gothic", 11), relief="flat", bg="#ede8f7", fg="#4b4560",
                  insertbackground="#4b4560", padx=8, pady=6, wrap="word")
    txt.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(2, 10))
    txt.insert("1.0", o["text"] or "© 나의 사진")

    def on_text(e=None):
        o["text"] = txt.get("1.0", "end")
        preview()
    txt.bind("<KeyRelease>", on_text)

    ttk.Label(f, text="글꼴").grid(row=2, column=0, sticky="w")
    fv = tk.StringVar(value=next((n for n, fn in fonts if fn == o["font"]), fonts[0][0]))
    cb = ttk.Combobox(f, values=[n for n, _ in fonts], textvariable=fv, state="readonly", width=16)
    cb.grid(row=2, column=1, sticky="w", pady=3)
    cb.bind("<<ComboboxSelected>>", lambda e: (o.__setitem__("font", dict(fonts)[fv.get()]), preview()))

    def slider(row, label, key, lo, hi, fmt):
        ttk.Label(f, text=label).grid(row=row, column=0, sticky="w")
        v = tk.DoubleVar(value=o[key])
        lb = ttk.Label(f, width=6, style="Dim.TLabel")
        lb.grid(row=row, column=2, sticky="w")

        def ch(*_):
            o[key] = v.get()
            lb.configure(text=fmt(v.get()))
            preview()
        ttk.Scale(f, from_=lo, to=hi, variable=v, length=220, command=ch).grid(row=row, column=1, sticky="w", pady=3)
        lb.configure(text=fmt(v.get()))
    slider(3, "크기", "size", 1.5, 25, lambda x: f"{x:.1f}")
    slider(4, "불투명도", "opacity", 10, 100, lambda x: f"{x:.0f}%")

    ttk.Label(f, text="색").grid(row=5, column=0, sticky="w")
    cf = ttk.Frame(f)
    cf.grid(row=5, column=1, columnspan=2, sticky="w", pady=4)
    cur = tk.Label(cf, width=3, bg=o["color"], relief="solid", bd=1)

    def set_col(c):
        if c:
            o["color"] = c
            cur.configure(bg=c)
            preview()
    for c in SWATCHES:
        tk.Label(cf, width=2, bg=c, relief="solid", bd=1, cursor="hand2").pack(side="left", padx=1)
        cf.winfo_children()[-1].bind("<Button-1>", lambda e, c=c: set_col(c))
    ttk.Button(cf, text="다른 색…", command=lambda: set_col(
        colorchooser.askcolor(o["color"], parent=d, title="글자 색")[1])).pack(side="left", padx=(6, 4))
    cur.pack(side="left", padx=4)

    ttk.Label(f, text="위치").grid(row=6, column=0, sticky="nw", pady=4)
    pf = ttk.Frame(f)
    pf.grid(row=6, column=1, sticky="w", pady=4)
    pbtn = {}

    def set_pos(p):
        o["pos"] = p
        for q, b in pbtn.items():
            b.configure(bg="#8a6cf0" if q == p else "#ede8f7")
        preview()
    for r in range(3):
        for c in range(3):
            b = tk.Label(pf, width=4, height=1, bg="#ede8f7", cursor="hand2", relief="flat", bd=0)
            b.grid(row=r, column=c, padx=1, pady=1)
            b.bind("<Button-1>", lambda e, p=(c, r): set_pos(p))
            pbtn[(c, r)] = b
    of = ttk.Frame(f)
    of.grid(row=6, column=2, sticky="nw", pady=4)
    ov, sv = tk.BooleanVar(value=o["outline"]), tk.BooleanVar(value=o["shadow"])
    ttk.Checkbutton(of, text="외곽선", variable=ov, command=lambda: (o.__setitem__("outline", ov.get()), preview())).pack(anchor="w")
    ttk.Checkbutton(of, text="그림자", variable=sv, command=lambda: (o.__setitem__("shadow", sv.get()), preview())).pack(anchor="w")

    def close(apply):
        o["text"] = txt.get("1.0", "end")
        app.clear_preview()
        d.destroy()
        if apply:
            opts = dict(o)
            app.cfg["text_opts"] = {**opts, "pos": list(opts["pos"])}
            app.apply_edit(lambda im: draw_text(im, opts), "글자 넣기")
    bb = ttk.Frame(f)
    bb.grid(row=7, column=0, columnspan=3, sticky="e", pady=(12, 0))
    ttk.Button(bb, text="취소", command=lambda: close(False)).pack(side="right", padx=4)
    ttk.Button(bb, text="적용", style="Accent.TButton", command=lambda: close(True)).pack(side="right")
    d.protocol("WM_DELETE_WINDOW", lambda: close(False))
    d.bind("<Escape>", lambda e: close(False))
    set_pos(o["pos"])
    on_text()
    app._center(d)
    txt.focus_set()
    txt.tag_add("sel", "1.0", "end")


# ═════════════════════ 테두리 · 액자 ═════════════════════
def add_frame(im, o):
    W, H = im.size
    s = min(W, H)
    t = round(s * o["thick"] / 100)
    style = o["style"]
    if style == "polaroid":
        t = max(t, round(s * 0.04))
        top, side, bottom = t, t, round(t * 3.6)
    else:
        top = side = bottom = t
    col = _hex_rgb(o["color"]) + (255,)
    out = Image.new("RGBA", (W + 2 * side, H + top + bottom), col)
    photo = im.convert("RGBA")
    r_out = round(min(out.size) * o["radius"] / 100)
    if r_out > 0 and t > 0:  # 사진 모서리도 살짝 둥글게
        r_in = max(0, round(r_out * 0.6) - t // 3)
        if r_in > 0:
            m = Image.new("L", photo.size, 0)
            ImageDraw.Draw(m).rounded_rectangle([0, 0, W - 1, H - 1], radius=r_in, fill=255)
            photo.putalpha(ImageChops.multiply(photo.split()[3], m))
    out.alpha_composite(photo, (side, top))
    if r_out > 0:
        m = Image.new("L", out.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, out.width - 1, out.height - 1], radius=r_out, fill=255)
        out.putalpha(ImageChops.multiply(out.split()[3], m))
    if style == "polaroid" and o.get("caption", "").strip():
        dr = ImageDraw.Draw(out)
        fs = max(10, round(bottom * 0.32))
        try:
            font = ImageFont.truetype(os.path.join(FONT_DIR, "malgun.ttf"), fs)
        except OSError:
            font = ImageFont.load_default()
        lum = sum(c * w for c, w in zip(col, (0.299, 0.587, 0.114)))
        dr.text((out.width / 2, top + H + bottom / 2), o["caption"].strip(), font=font,
                fill=(70, 64, 90, 255) if lum > 140 else (245, 245, 245, 255), anchor="mm")
    if r_out == 0 and im.mode != "RGBA":
        return out.convert("RGB")
    return out


def frame_dialog(app):
    if app.img is None:
        return
    app._ensure_single()
    d, f = app._dialog("테두리 · 액자")
    proxy, k = _proxy(app.img)
    cfg = app.cfg.setdefault("frame_opts", {})
    o = {"style": cfg.get("style", "plain"), "thick": cfg.get("thick", 4.0), "color": cfg.get("color", "#ffffff"),
         "radius": cfg.get("radius", 0.0), "caption": cfg.get("caption", "")}
    job = [None]

    def preview(*_):
        if job[0]:
            d.after_cancel(job[0])
        job[0] = d.after(60, do_prev)

    def do_prev():
        job[0] = None
        app.set_preview(add_frame(proxy, o), k)

    ttk.Label(f, text="모양").grid(row=0, column=0, sticky="w")
    stv = tk.StringVar(value=o["style"])
    sf = ttk.Frame(f)
    sf.grid(row=0, column=1, columnspan=2, sticky="w", pady=4)
    cap_row = []

    def on_style():
        o["style"] = stv.get()
        for w in cap_row:
            (w.grid if o["style"] == "polaroid" else w.grid_remove)()
        preview()
    for t, v in (("테두리", "plain"), ("폴라로이드", "polaroid")):
        ttk.Radiobutton(sf, text=t, value=v, variable=stv, command=on_style).pack(side="left", padx=(0, 12))

    def slider(row, label, key, lo, hi, fmt):
        ttk.Label(f, text=label).grid(row=row, column=0, sticky="w")
        v = tk.DoubleVar(value=o[key])
        lb = ttk.Label(f, width=6, style="Dim.TLabel")
        lb.grid(row=row, column=2, sticky="w")

        def ch(*_):
            o[key] = v.get()
            lb.configure(text=fmt(v.get()))
            preview()
        ttk.Scale(f, from_=lo, to=hi, variable=v, length=240, command=ch).grid(row=row, column=1, sticky="w", pady=3)
        lb.configure(text=fmt(v.get()))
    slider(1, "두께", "thick", 0, 15, lambda x: f"{x:.1f}%")
    slider(2, "모서리 둥글게", "radius", 0, 30, lambda x: f"{x:.0f}%")

    ttk.Label(f, text="색").grid(row=3, column=0, sticky="w")
    cf = ttk.Frame(f)
    cf.grid(row=3, column=1, columnspan=2, sticky="w", pady=4)
    cur = tk.Label(cf, width=3, bg=o["color"], relief="solid", bd=1)

    def set_col(c):
        if c:
            o["color"] = c
            cur.configure(bg=c)
            preview()
    for c in SWATCHES:
        lb = tk.Label(cf, width=2, bg=c, relief="solid", bd=1, cursor="hand2")
        lb.pack(side="left", padx=1)
        lb.bind("<Button-1>", lambda e, c=c: set_col(c))
    ttk.Button(cf, text="다른 색…", command=lambda: set_col(
        colorchooser.askcolor(o["color"], parent=d, title="테두리 색")[1])).pack(side="left", padx=(6, 4))
    cur.pack(side="left", padx=4)

    cl = ttk.Label(f, text="아래 글씨")
    cl.grid(row=4, column=0, sticky="w")
    cv = tk.StringVar(value=o["caption"])
    ce = ttk.Entry(f, textvariable=cv, width=30)
    ce.grid(row=4, column=1, columnspan=2, sticky="w", pady=4)
    cv.trace_add("write", lambda *a: (o.__setitem__("caption", cv.get()), preview()))
    cap_row += [cl, ce]
    ttk.Label(f, text="※ 모서리를 둥글게 하면 바깥이 투명해집니다 (PNG로 저장하면 유지)",
              style="Dim.TLabel").grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def close(apply):
        app.clear_preview()
        d.destroy()
        if apply:
            opts = dict(o)
            app.cfg["frame_opts"] = opts
            app.apply_edit(lambda im: add_frame(im, opts), "테두리 · 액자")
    bb = ttk.Frame(f)
    bb.grid(row=6, column=0, columnspan=3, sticky="e", pady=(12, 0))
    ttk.Button(bb, text="취소", command=lambda: close(False)).pack(side="right", padx=4)
    ttk.Button(bb, text="적용", style="Accent.TButton", command=lambda: close(True)).pack(side="right")
    d.protocol("WM_DELETE_WINDOW", lambda: close(False))
    d.bind("<Escape>", lambda e: close(False))
    on_style()
    app._center(d)


# ═════════════════════ 일괄 변환 ═════════════════════
def _unique(path):
    if not os.path.exists(path):
        return path
    b, e = os.path.splitext(path)
    n = 1
    while os.path.exists(f"{b} ({n}){e}"):
        n += 1
    return f"{b} ({n}){e}"


def batch_convert(src, out_dir, o):
    with Image.open(src) as im:
        icc = im.info.get("icc_profile")
        exif = im.getexif()
        im = ImageOps.exif_transpose(im)
        if im.mode in ("P", "LA", "PA"):
            im = im.convert("RGBA")
        elif im.mode not in ("RGB", "RGBA", "L"):
            im = im.convert("RGB")
        if o["resize"]:
            L = int(o["long"])
            if max(im.size) > L:
                z = L / max(im.size)
                im = im.resize((max(1, round(im.width * z)), max(1, round(im.height * z))), Image.LANCZOS, reducing_gap=3.0)
    base, ext = os.path.splitext(os.path.basename(src))
    fmt = o["format"]
    ext = {"jpg": ".jpg", "png": ".png", "webp": ".webp"}.get(fmt, ext.lower())
    pil = {".jpg": "JPEG", ".jpeg": "JPEG", ".jpe": "JPEG", ".jfif": "JPEG", ".png": "PNG", ".webp": "WEBP",
           ".bmp": "BMP", ".gif": "GIF", ".tif": "TIFF", ".tiff": "TIFF"}.get(ext)
    if pil is None:
        ext, pil = ".png", "PNG"
    kw = {}
    if pil in ("JPEG", "BMP"):
        im = _flatten(im) if im.mode != "L" else im
    if pil in ("JPEG", "WEBP"):
        kw["quality"] = int(o["quality"])
    if pil in ("JPEG", "PNG", "WEBP", "TIFF"):
        if icc:
            kw["icc_profile"] = icc
        if not o["strip"] and exif is not None and len(exif):
            try:
                exif[0x0112] = 1
                kw["exif"] = exif.tobytes()
            except Exception:
                pass
    name = f"{o['prefix']}{base}{o['suffix']}{ext}"
    dst = os.path.join(out_dir, name)
    if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(src)):
        dst = os.path.join(out_dir, f"{o['prefix']}{base}{o['suffix'] or '_변환'}{ext}")
    dst = _unique(dst)
    im.save(dst, pil, **kw)
    return dst


def batch_dialog(app):
    files = list(app.files)
    if not files:
        return messagebox.showinfo(APP_NAME, "먼저 사진이 있는 폴더를 여세요.")
    d, f = app._dialog("일괄 변환 · 크기 줄이기")
    cfg = app.cfg.setdefault("batch_opts", {})
    src_dir = os.path.dirname(files[0])
    ttk.Label(f, text=f"대상: 지금 목록의 사진 {len(files)}장  (원본은 그대로 둡니다)").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
    rv = tk.BooleanVar(value=cfg.get("resize", True))
    lv = tk.StringVar(value=str(cfg.get("long", 1920)))
    ttk.Checkbutton(f, text="긴 변을 이 크기로 줄이기 (px)", variable=rv).grid(row=1, column=0, sticky="w")
    lf = ttk.Frame(f)
    lf.grid(row=1, column=1, columnspan=2, sticky="w")
    ttk.Entry(lf, textvariable=lv, width=7).pack(side="left")
    for n in (1080, 1920, 2560, 3840):
        ttk.Button(lf, text=str(n), width=5, command=lambda n=n: (lv.set(str(n)), rv.set(True))).pack(side="left", padx=2)

    ttk.Label(f, text="형식").grid(row=2, column=0, sticky="w", pady=6)
    fv = tk.StringVar(value=cfg.get("format", "jpg"))
    ff = ttk.Frame(f)
    ff.grid(row=2, column=1, columnspan=2, sticky="w")
    for t, v in (("원본 유지", "keep"), ("JPG", "jpg"), ("PNG", "png"), ("WebP", "webp")):
        ttk.Radiobutton(ff, text=t, value=v, variable=fv).pack(side="left", padx=(0, 10))
    ttk.Label(f, text="화질 (JPG·WebP)").grid(row=3, column=0, sticky="w")
    qv = tk.IntVar(value=cfg.get("quality", 90))
    qf = ttk.Frame(f)
    qf.grid(row=3, column=1, columnspan=2, sticky="w")
    ql = ttk.Label(qf, width=4, style="Dim.TLabel")
    ttk.Scale(qf, from_=40, to=100, variable=qv, length=200,
              command=lambda *a: ql.configure(text=str(int(qv.get())))).pack(side="left")
    ql.pack(side="left", padx=6)
    ql.configure(text=str(qv.get()))
    sv = tk.BooleanVar(value=cfg.get("strip", False))
    ttk.Checkbutton(f, text="촬영 정보(EXIF·위치) 지우기", variable=sv).grid(row=4, column=0, columnspan=3, sticky="w", pady=4)

    ttk.Label(f, text="파일 이름").grid(row=5, column=0, sticky="w")
    nf = ttk.Frame(f)
    nf.grid(row=5, column=1, columnspan=2, sticky="w")
    pv, xv = tk.StringVar(value=cfg.get("prefix", "")), tk.StringVar(value=cfg.get("suffix", ""))
    ttk.Label(nf, text="앞에").pack(side="left")
    ttk.Entry(nf, textvariable=pv, width=8).pack(side="left", padx=4)
    ttk.Label(nf, text="+ 원래이름 +  뒤에").pack(side="left")
    ttk.Entry(nf, textvariable=xv, width=8).pack(side="left", padx=4)

    ttk.Label(f, text="저장할 폴더").grid(row=6, column=0, sticky="w", pady=6)
    ov = tk.StringVar(value=os.path.join(src_dir, "변환됨"))
    of = ttk.Frame(f)
    of.grid(row=6, column=1, columnspan=2, sticky="w")
    ttk.Entry(of, textvariable=ov, width=36).pack(side="left")
    ttk.Button(of, text="찾아보기", command=lambda: ov.set(
        filedialog.askdirectory(parent=d, initialdir=src_dir) or ov.get())).pack(side="left", padx=4)

    pb = ttk.Progressbar(f, length=440, mode="determinate", maximum=len(files))
    pb.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(12, 2))
    st = ttk.Label(f, text="", style="Dim.TLabel")
    st.grid(row=8, column=0, columnspan=3, sticky="w")
    state = {"run": False, "stop": False, "done": 0, "fail": [], "out": None}

    def worker(opts, out_dir):
        for src in files:
            if state["stop"]:
                break
            try:
                batch_convert(src, out_dir, opts)
            except Exception as ex:
                state["fail"].append(f"{os.path.basename(src)}: {ex}")
            state["done"] += 1
        state["run"] = False

    def poll():
        pb.configure(value=state["done"])
        st.configure(text=f"{state['done']} / {len(files)}  처리 중…")
        if state["run"]:
            d.after(120, poll)
            return
        msg = f"완료: {state['done'] - len(state['fail'])}장 저장"
        if state["fail"]:
            msg += f", 실패 {len(state['fail'])}장"
        if state["stop"]:
            msg = "중지했습니다 · " + msg
        st.configure(text=msg)
        go.configure(text="폴더 열기", command=lambda: os.startfile(state["out"]), state="normal")
        stop.configure(text="닫기", command=d.destroy)
        if state["fail"]:
            messagebox.showwarning(APP_NAME, "변환하지 못한 파일:\n" + "\n".join(state["fail"][:12]), parent=d)

    def start():
        try:
            L = int(lv.get())
            assert L >= 16
        except Exception:
            return messagebox.showwarning(APP_NAME, "줄일 크기를 숫자로 입력하세요", parent=d)
        out_dir = ov.get().strip()
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as ex:
            return messagebox.showerror(APP_NAME, f"폴더를 만들 수 없습니다:\n{ex}", parent=d)
        opts = {"resize": rv.get(), "long": L, "format": fv.get(), "quality": int(qv.get()),
                "strip": sv.get(), "prefix": pv.get(), "suffix": xv.get()}
        app.cfg["batch_opts"] = opts
        state.update(run=True, out=out_dir)
        go.configure(state="disabled")
        stop.configure(text="중지", command=lambda: state.__setitem__("stop", True))
        threading.Thread(target=worker, args=(opts, out_dir), daemon=True).start()
        poll()

    bb = ttk.Frame(f)
    bb.grid(row=9, column=0, columnspan=3, sticky="e", pady=(10, 0))
    stop = ttk.Button(bb, text="닫기", command=d.destroy)
    stop.pack(side="right", padx=4)
    go = ttk.Button(bb, text="변환 시작", style="Accent.TButton", command=start)
    go.pack(side="right")
    d.protocol("WM_DELETE_WINDOW", lambda: (state.__setitem__("stop", True), d.destroy()))
    d.bind("<Escape>", lambda e: None if state["run"] else d.destroy())
    app._center(d)
