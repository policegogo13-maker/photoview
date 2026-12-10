# -*- coding: utf-8 -*-
"""포토뷰 인쇄 창 (알씨처럼)

- 미리보기를 보면서 프린터 · 용지 · 방향을 고른다
- 배치 방식
    · 한 장에 여러 장: 1 · 2 · 4 · 6 · 8 · 9 · 12 · 16 · 20 · 30장
    · 크기 지정: 증명사진 · 여권 · 명함판 · 4×6 인치 … 또는 직접 mm 입력 (한 장을 같은 사진으로 채우기 가능)
    · 배율: 원본의 몇 % (기준 DPI) — 실제 치수로 인쇄
- 맞춤(전체 보이기) / 채우기(잘라서 꽉), 자동 회전, 여백 · 간격, 파일 이름, 자르는 선, 사진마다 매수, 인쇄 매수
"""
import math
import os
import threading

import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageTk, ImageWin

import win32con
import win32gui
import win32print
import win32ui

GRID_COUNTS = [1, 2, 4, 6, 8, 9, 12, 16, 20, 30]
GRID_SHAPE = {1: (1, 1), 2: (1, 2), 4: (2, 2), 6: (2, 3), 8: (2, 4), 9: (3, 3), 12: (3, 4),
              16: (4, 4), 20: (4, 5), 30: (5, 6)}      # 세로 용지 기준 (가로 칸 수, 세로 칸 수)
SIZES = [("증명사진 3×4cm", 30, 40), ("여권 3.5×4.5cm", 35, 45), ("명함판 5×7cm", 50, 70),
         ("3×5 인치 (8.9×12.7cm)", 89, 127), ("4×6 인치 (10×15cm)", 102, 152),
         ("5×7 인치 (13×18cm)", 127, 178), ("8×10 인치 (20×25cm)", 203, 254),
         ("A6 (10.5×14.8cm)", 105, 148), ("A5 (14.8×21cm)", 148, 210), ("직접 입력", 0, 0)]
FONT = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "malgun.ttf")
MM = 25.4

# 상큼한 파스텔 테마 (image_viewer 와 같은 색)
BG, PANEL, PANEL2 = "#f3f0f9", "#ffffff", "#ede8f7"
FG, FG_DIM, ACCENT = "#4b4560", "#9b94ad", "#8a6cf0"


# ───────────────────────── 프린터 ─────────────────────────
def printers():
    names = [p[2] for p in win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS, None, 1)]
    try:
        default = win32print.GetDefaultPrinter()
    except Exception:
        default = names[0] if names else None
    return names, default


class Printer:
    def __init__(self, name):
        self.name = name
        h = win32print.OpenPrinter(name)
        try:
            info = win32print.GetPrinter(h, 2)
            self.port = info["pPortName"]
            self.dm = info["pDevMode"]
            if self.dm is None:
                self.dm = win32print.DocumentProperties(0, h, name, None, None, 0)
        finally:
            win32print.ClosePrinter(h)
        try:
            self.paper_names = list(win32print.DeviceCapabilities(name, self.port, win32con.DC_PAPERNAMES))
            self.paper_ids = list(win32print.DeviceCapabilities(name, self.port, win32con.DC_PAPERS))
        except Exception:
            self.paper_names, self.paper_ids = [], []

    def _validate(self):
        h = win32print.OpenPrinter(self.name)
        try:
            win32print.DocumentProperties(0, h, self.name, self.dm, self.dm,
                                          win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
        except Exception:
            pass
        finally:
            win32print.ClosePrinter(h)

    def set(self, orientation=None, paper_id=None):
        if orientation:
            self.dm.Orientation = orientation          # 1 세로, 2 가로
            self.dm.Fields |= win32con.DM_ORIENTATION
        if paper_id:
            self.dm.PaperSize = paper_id
            self.dm.Fields |= win32con.DM_PAPERSIZE
        self._validate()

    def properties(self, hwnd):
        """프린터 드라이버 자체 설정 창 (품질 · 용지 종류 등)"""
        h = win32print.OpenPrinter(self.name)
        try:
            win32print.DocumentProperties(hwnd, h, self.name, self.dm, self.dm,
                                          win32con.DM_IN_PROMPT | win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
        finally:
            win32print.ClosePrinter(h)

    def geometry(self):
        """용지 · 인쇄 가능 영역 (mm) 과 해상도"""
        hdc = win32gui.CreateDC("WINSPOOL", self.name, self.dm)
        try:
            g = lambda i: win32print.GetDeviceCaps(hdc, i)
            dx, dy = g(88) or 300, g(90) or 300
            return dict(paper_w=g(110) / dx * MM, paper_h=g(111) / dy * MM,
                        off_x=g(112) / dx * MM, off_y=g(113) / dy * MM,
                        print_w=g(8) / dx * MM, print_h=g(10) / dy * MM,
                        dpi=min(dx, dy), horz=g(8), vert=g(10))
        finally:
            win32gui.DeleteDC(hdc)


# ───────────────────────── 사진 ─────────────────────────
class Source:
    """인쇄할 사진 하나 (파일 경로 또는 편집 중인 이미지)"""

    def __init__(self, path=None, img=None, name=None):
        self.path, self.img = path, img
        self.name = name or (os.path.basename(path) if path else "포토뷰")
        self._info = None

    def info(self):
        """(가로 px, 세로 px, DPI) — 디코딩 없이 머리만 읽는다"""
        if self._info:
            return self._info
        dpi = 0
        if self.img is not None:
            w, h = self.img.size
        else:
            try:
                with Image.open(self.path) as im:
                    w, h = im.size
                    d = im.info.get("dpi")
                    if d:
                        dpi = float(d[0])
                    if im.getexif().get(0x0112, 1) in (5, 6, 7, 8):   # 세로로 찍힌 사진
                        w, h = h, w
            except Exception:
                w, h = 1000, 1000
        self._info = (w, h, dpi)
        return self._info

    def load(self, maxpx):
        if self.img is not None:
            im = self.img.copy()
        else:
            im = Image.open(self.path)
            im.draft("RGB", (maxpx, maxpx))
            im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, "white")
            bg.paste(im, mask=im.split()[3])
            im = bg
        im = im.convert("RGB")
        if max(im.size) > maxpx:
            im.thumbnail((maxpx, maxpx), Image.LANCZOS)
        return im


# ───────────────────────── 배치 계산 ─────────────────────────
def _area(geo, margin):
    right_unp = geo["paper_w"] - geo["off_x"] - geo["print_w"]
    bottom_unp = geo["paper_h"] - geo["off_y"] - geo["print_h"]
    x0, y0 = max(margin, geo["off_x"]), max(margin, geo["off_y"])
    x1, y1 = geo["paper_w"] - max(margin, right_unp), geo["paper_h"] - max(margin, bottom_unp)
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def layout(sources, geo, o):
    """→ (쪽 목록, 안내 문구). 쪽 = [(Source, (x, y, w, h) mm)]"""
    ax, ay, aw, ah = _area(geo, o["margin"])
    gap = o["gap"]
    note = ""
    seq = [s for s in sources for _ in range(max(1, o["each"]))]
    pages = []
    mode = o["mode"]
    if mode == "grid":
        cols, rows = GRID_SHAPE[o["count"]]
        if geo["paper_w"] > geo["paper_h"]:
            cols, rows = rows, cols
        cw, ch = (aw - gap * (cols - 1)) / cols, (ah - gap * (rows - 1)) / rows
        cells = [(ax + c * (cw + gap), ay + r * (ch + gap), cw, ch) for r in range(rows) for c in range(cols)]
        for i in range(0, len(seq), len(cells)):
            pages.append(list(zip(seq[i:i + len(cells)], cells)))
        note = f"칸 크기 {cw / 10:.1f} × {ch / 10:.1f} cm"
    elif mode == "size":
        w, h = o["size_w"], o["size_h"]
        if w <= 0 or h <= 0:
            return [], "가로 · 세로 크기(mm)를 넣어 주세요"

        def fit(a, b):
            return max(0, int((aw + gap) // (a + gap))), max(0, int((ah + gap) // (b + gap)))
        c1, c2 = fit(w, h), fit(h, w)
        if c2[0] * c2[1] > c1[0] * c1[1]:       # 눕히면 더 많이 들어가면 눕힌다
            w, h, (cols, rows) = h, w, c2
        else:
            cols, rows = c1
        if cols * rows == 0:
            return [], "이 크기는 용지보다 큽니다 — 용지를 키우거나 방향을 바꿔 보세요"
        # 가운데 정렬
        ox = ax + (aw - (cols * w + (cols - 1) * gap)) / 2
        oy = ay + (ah - (rows * h + (rows - 1) * gap)) / 2
        cells = [(ox + c * (w + gap), oy + r * (h + gap), w, h) for r in range(rows) for c in range(cols)]
        if o["fill_page"]:
            for s in sources:
                pages.append([(s, c) for c in cells])
        else:
            for i in range(0, len(seq), len(cells)):
                pages.append(list(zip(seq[i:i + len(cells)], cells)))
        note = f"한 장에 {len(cells)}개"
    else:  # scale
        over = False
        for s in seq:
            pw, ph, fdpi = s.info()
            dpi = o["dpi"] if o["dpi"] > 0 else (fdpi if 30 <= fdpi <= 2400 else 300)
            w, h = pw / dpi * MM * o["scale"] / 100, ph / dpi * MM * o["scale"] / 100
            if w > aw + 0.5 or h > ah + 0.5:
                over = True
                if o["shrink"]:
                    z = min(aw / w, ah / h)
                    w, h = w * z, h * z
            pages.append([(s, (ax + (aw - w) / 2, ay + (ah - h) / 2, w, h))])
        if over:
            note += ("  · 용지보다 커서 줄였습니다" if o["shrink"] else "  · 용지보다 커서 잘립니다")
    return pages, note


def render_page(page, geo, o, dpi, preview=False, cache=None):
    """인쇄 가능 영역 전체를 그린 그림 (dpi 해상도)"""
    k = dpi / MM
    W, H = max(1, round(geo["print_w"] * k)), max(1, round(geo["print_h"] * k))
    canvas = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(canvas)
    cap_mm = 5.0 if o["captions"] else 0
    font = None
    if cap_mm:
        try:
            font = ImageFont.truetype(FONT, max(8, round(2.6 * k)))
        except Exception:
            font = ImageFont.load_default()
    exact = o["mode"] == "scale"
    for src, (x, y, w, h) in page:
        px, py = round((x - geo["off_x"]) * k), round((y - geo["off_y"]) * k)
        pw, ph = max(1, round(w * k)), max(1, round(h * k))
        bh = ph - round(cap_mm * k) if not exact else ph
        bh = max(1, bh)
        need = max(pw, bh) * (2 if o["fit"] == "fill" else 1)
        key = (id(src), min(need, 1400) if preview else need)
        im = cache.get(key) if cache is not None else None
        if im is None:
            try:
                im = src.load(min(need, 1400) if preview else max(need, 64))
            except Exception:
                im = None
            if cache is not None and im is not None:
                cache[key] = im
        if im is None:
            d.rectangle([px, py, px + pw, py + bh], outline="#d0c8e0")
            d.text((px + 4, py + 4), "✕ " + src.name, fill="#b0a8c0", font=font)
            continue
        if not exact and o["rotate"] and (im.width > im.height) != (pw > bh) and abs(pw - bh) > 2:
            im = im.rotate(90, expand=True)
        rs = Image.BILINEAR if preview else Image.LANCZOS
        if exact:
            im = im.resize((pw, bh), rs)
            canvas.paste(im, (px, py))
        elif o["fit"] == "fill":
            z = max(pw / im.width, bh / im.height)
            tw, th = max(pw, round(im.width * z)), max(bh, round(im.height * z))
            im = im.resize((tw, th), rs)
            l, t = (tw - pw) // 2, (th - bh) // 2
            canvas.paste(im.crop((l, t, l + pw, t + bh)), (px, py))
        else:
            z = min(pw / im.width, bh / im.height)
            tw, th = max(1, round(im.width * z)), max(1, round(im.height * z))
            im = im.resize((tw, th), rs)
            canvas.paste(im, (px + (pw - tw) // 2, py + (bh - th) // 2))
        if cap_mm and not exact:
            name = src.name
            while font and d.textlength(name, font=font) > pw and len(name) > 6:
                name = name[:len(name) // 2 - 2] + "…" + name[len(name) // 2 + 1:]
            d.text((px + pw / 2, py + bh + cap_mm * k / 2), name, fill="#555555", font=font, anchor="mm")
        if o["cutlines"] and not exact:
            lw = max(1, round(dpi / 200))
            d.rectangle([px, py, px + pw - 1, py + ph - 1], outline="#bdbdbd", width=lw)
    return canvas


# ───────────────────────── 인쇄 창 ─────────────────────────
class PrintDialog:
    def __init__(self, app, sources, scope_choices):
        self.app = app
        self.root = app.root
        self.scopes = scope_choices          # [(라벨, [Source])]
        self.cache = {}
        self.page_i = 0
        self.pages = []
        self.geo = None
        self.printer = None
        self._job = None
        self.busy = False

        o = dict(mode="grid", count=1, size_i=4, size_w=102, size_h=152, fill_page=False, scale=100, dpi=0,
                 shrink=True, fit="fit", rotate=True, margin=5, gap=3, captions=False, cutlines=False,
                 each=1, copies=1, orient=0, printer="", paper="")
        o.update(app.cfg.get("print_opts2", {}))
        self.o = o

        d = self.d = tk.Toplevel(self.root)
        d.title("인쇄")
        d.configure(bg=BG)
        d.transient(self.root)
        sc = getattr(app, "ui_scale", 1.0)
        d.geometry(f"{round(1060 * sc)}x{round(720 * sc)}")
        d.minsize(round(900 * sc), round(620 * sc))
        try:
            d.iconbitmap(app.root.iconbitmap() or "")
        except Exception:
            pass

        st = ttk.Style(d)
        st.configure("P.TLabelframe", background=PANEL, bordercolor=PANEL2, relief="solid")
        st.configure("P.TLabelframe.Label", background=PANEL, foreground=ACCENT, font=("Malgun Gothic", 10, "bold"))
        st.configure("Mode.TRadiobutton", font=("Malgun Gothic", 10, "bold"))

        # ── 왼쪽: 미리보기 ──
        left = tk.Frame(d, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(14, 6), pady=14)
        self.cv = tk.Canvas(left, bg=BG, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.refresh(later=True))
        self.cv.bind("<MouseWheel>", lambda e: self.turn(-1 if e.delta > 0 else 1))
        nav = tk.Frame(left, bg=BG)
        nav.pack(fill="x", pady=(8, 0))
        self.b_prev = self._pill(nav, "◀ 이전 쪽", lambda: self.turn(-1))
        self.b_prev.pack(side="left")
        self.page_lbl = tk.Label(nav, bg=BG, fg=FG, font=("Malgun Gothic", 10, "bold"))
        self.page_lbl.pack(side="left", expand=True)
        self.b_next = self._pill(nav, "다음 쪽 ▶", lambda: self.turn(1))
        self.b_next.pack(side="right")

        # ── 오른쪽: 설정 ──
        right = tk.Frame(d, bg=BG, width=round(400 * sc))
        right.pack(side="right", fill="y", padx=(6, 14), pady=14)
        right.pack_propagate(False)
        body = tk.Frame(right, bg=BG)
        body.pack(fill="both", expand=True)
        self.V = {}

        def var(key, kind=tk.StringVar):
            v = kind(value=o[key])
            v.trace_add("write", lambda *a: self.changed())
            self.V[key] = v
            return v

        # 프린터
        f = self._box(body, "🖨  프린터 · 용지")
        names, default = printers()
        if not names:
            tk.Label(f, text="설치된 프린터가 없습니다", bg=PANEL, fg="firebrick").pack(anchor="w")
        self.pr_var = tk.StringVar(value=o["printer"] if o["printer"] in names else (default or ""))
        cb = ttk.Combobox(f, textvariable=self.pr_var, values=names, state="readonly", width=34)
        cb.pack(fill="x")
        cb.bind("<<ComboboxSelected>>", lambda e: self.load_printer())
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", pady=(6, 0))
        self.paper_var = tk.StringVar()
        self.paper_cb = ttk.Combobox(row, textvariable=self.paper_var, state="readonly", width=22)
        self.paper_cb.pack(side="left")
        self.paper_cb.bind("<<ComboboxSelected>>", lambda e: self.apply_paper())
        self.orient = tk.IntVar(value=o["orient"] or 1)
        for t, v in (("세로", 1), ("가로", 2)):
            ttk.Radiobutton(row, text=t, value=v, variable=self.orient, command=self.apply_paper).pack(side="left", padx=(8, 0))
        tk.Button(f, text="프린터 세부 설정 (품질 · 용지 종류)…", command=self.printer_props, relief="flat",
                  bg=PANEL, fg=ACCENT, activebackground=PANEL2, cursor="hand2", bd=0,
                  font=("Malgun Gothic", 9, "underline")).pack(anchor="w", pady=(4, 0))

        # 인쇄할 사진
        f = self._box(body, "🖼  인쇄할 사진")
        self.scope = tk.IntVar(value=1 if app.view_n > 1 and len(self.scopes) > 1
                               and self.scopes[1][0].startswith("화면") else 0)
        for i, (label, _) in enumerate(self.scopes):
            ttk.Radiobutton(f, text=label, value=i, variable=self.scope, command=self.changed).pack(anchor="w")

        # 배치
        f = self._box(body, "📐  배치")
        self.mode = var("mode")
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x")
        ttk.Radiobutton(r, text="한 장에 여러 장", value="grid", variable=self.mode, style="Mode.TRadiobutton").pack(side="left")
        self.count = var("count", tk.IntVar)
        ttk.Combobox(r, textvariable=self.count, values=GRID_COUNTS, state="readonly", width=4).pack(side="left", padx=6)
        tk.Label(r, text="장씩", bg=PANEL, fg=FG).pack(side="left")
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x", pady=(4, 0))
        ttk.Radiobutton(r, text="크기 지정", value="size", variable=self.mode, style="Mode.TRadiobutton").pack(side="left")
        self.size_name = tk.StringVar(value=SIZES[min(o["size_i"], len(SIZES) - 1)][0])
        scb = ttk.Combobox(r, textvariable=self.size_name, values=[s[0] for s in SIZES], state="readonly", width=20)
        scb.pack(side="left", padx=6)
        scb.bind("<<ComboboxSelected>>", lambda e: self.pick_size())
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x", padx=(22, 0))
        self.size_w, self.size_h = var("size_w", tk.DoubleVar), var("size_h", tk.DoubleVar)
        ttk.Spinbox(r, from_=5, to=1000, increment=1, textvariable=self.size_w, width=6).pack(side="left")
        tk.Label(r, text="×", bg=PANEL, fg=FG).pack(side="left", padx=2)
        ttk.Spinbox(r, from_=5, to=1000, increment=1, textvariable=self.size_h, width=6).pack(side="left")
        tk.Label(r, text="mm", bg=PANEL, fg=FG_DIM).pack(side="left", padx=(2, 8))
        self.fill_page = var("fill_page", tk.BooleanVar)
        ttk.Checkbutton(r, text="한 장을 같은 사진으로", variable=self.fill_page).pack(side="left")
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x", pady=(4, 0))
        ttk.Radiobutton(r, text="배율", value="scale", variable=self.mode, style="Mode.TRadiobutton").pack(side="left")
        self.scale = var("scale", tk.DoubleVar)
        ttk.Spinbox(r, from_=1, to=1000, increment=5, textvariable=self.scale, width=5).pack(side="left", padx=(6, 2))
        tk.Label(r, text="%  기준", bg=PANEL, fg=FG).pack(side="left")
        self.dpi = var("dpi", tk.IntVar)
        ttk.Spinbox(r, from_=0, to=2400, increment=50, textvariable=self.dpi, width=5).pack(side="left", padx=2)
        tk.Label(r, text="DPI (0 = 파일 정보)", bg=PANEL, fg=FG_DIM).pack(side="left")
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x", padx=(22, 0))
        self.shrink = var("shrink", tk.BooleanVar)
        ttk.Checkbutton(r, text="용지보다 크면 줄이기", variable=self.shrink).pack(side="left")

        # 맞춤 · 꾸밈
        f = self._box(body, "✂  맞춤 · 여백")
        self.fit = var("fit")
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x")
        ttk.Radiobutton(r, text="사진 전체 보이기", value="fit", variable=self.fit).pack(side="left")
        ttk.Radiobutton(r, text="칸을 꽉 채우기 (가장자리 잘림)", value="fill", variable=self.fit).pack(side="left", padx=(8, 0))
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x", pady=(4, 0))
        self.rotate = var("rotate", tk.BooleanVar)
        self.captions = var("captions", tk.BooleanVar)
        self.cutlines = var("cutlines", tk.BooleanVar)
        ttk.Checkbutton(r, text="자동 회전", variable=self.rotate).pack(side="left")
        ttk.Checkbutton(r, text="파일 이름", variable=self.captions).pack(side="left", padx=8)
        ttk.Checkbutton(r, text="자르는 선", variable=self.cutlines).pack(side="left")
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x", pady=(4, 0))
        self.margin, self.gap = var("margin", tk.DoubleVar), var("gap", tk.DoubleVar)
        tk.Label(r, text="여백", bg=PANEL, fg=FG).pack(side="left")
        ttk.Spinbox(r, from_=0, to=50, increment=1, textvariable=self.margin, width=4).pack(side="left", padx=4)
        tk.Label(r, text="mm    사진 간격", bg=PANEL, fg=FG).pack(side="left")
        ttk.Spinbox(r, from_=0, to=30, increment=1, textvariable=self.gap, width=4).pack(side="left", padx=4)
        tk.Label(r, text="mm", bg=PANEL, fg=FG).pack(side="left")

        # 매수
        f = self._box(body, "📄  매수")
        r = tk.Frame(f, bg=PANEL); r.pack(fill="x")
        self.each, self.copies = var("each", tk.IntVar), var("copies", tk.IntVar)
        tk.Label(r, text="사진마다", bg=PANEL, fg=FG).pack(side="left")
        ttk.Spinbox(r, from_=1, to=99, textvariable=self.each, width=4).pack(side="left", padx=4)
        tk.Label(r, text="장씩     전체", bg=PANEL, fg=FG).pack(side="left")
        ttk.Spinbox(r, from_=1, to=99, textvariable=self.copies, width=4).pack(side="left", padx=4)
        tk.Label(r, text="부 인쇄", bg=PANEL, fg=FG).pack(side="left")

        # 아래: 안내 · 버튼
        self.note = tk.Label(right, bg=BG, fg=FG_DIM, anchor="w", justify="left", wraplength=round(380 * sc),
                             font=("Malgun Gothic", 9))
        self.note.pack(fill="x", pady=(6, 4))
        btns = tk.Frame(right, bg=BG)
        btns.pack(fill="x")
        self.go = self._pill(btns, "🖨  인쇄", self.do_print, accent=True)
        self.go.pack(side="right")
        self._pill(btns, "닫기", self.close).pack(side="right", padx=6)
        tk.Button(right, text="Windows 사진 인쇄 창으로 열기", command=self.wizard, relief="flat", bd=0,
                  bg=BG, fg=FG_DIM, activebackground=BG, cursor="hand2",
                  font=("Malgun Gothic", 8, "underline")).pack(anchor="e", pady=(6, 0))

        d.bind("<Escape>", lambda e: self.close())
        d.bind("<Prior>", lambda e: self.turn(-1))
        d.bind("<Next>", lambda e: self.turn(1))
        d.protocol("WM_DELETE_WINDOW", self.close)
        self.load_printer(first=True)
        d.grab_set()
        d.focus_set()

    # ── 꾸밈 도우미 ──
    def _box(self, parent, title):
        outer = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=PANEL2)
        outer.pack(fill="x", pady=(0, 8))
        tk.Label(outer, text=title, bg=PANEL, fg=ACCENT, font=("Malgun Gothic", 10, "bold")).pack(anchor="w", padx=10, pady=(6, 2))
        inner = tk.Frame(outer, bg=PANEL)
        inner.pack(fill="x", padx=12, pady=(0, 8))
        return inner

    def _pill(self, parent, text, cmd, accent=False):
        bg, fg, hov = (ACCENT, "white", "#a48cf5") if accent else (PANEL2, FG, "#e0d6fb")
        b = tk.Label(parent, text=text, bg=bg, fg=fg, padx=16, pady=7, cursor="hand2",
                     font=("Malgun Gothic", 10, "bold"))
        b.bind("<Button-1>", lambda e: cmd() if str(b.cget("state")) != "disabled" else None)
        b.bind("<Enter>", lambda e: b.configure(bg=hov) if str(b.cget("state")) != "disabled" else None)
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        return b

    # ── 프린터 ──
    def load_printer(self, first=False):
        name = self.pr_var.get()
        if not name:
            return
        try:
            self.printer = Printer(name)
        except Exception as ex:
            self.printer = None
            self.note.configure(text=f"프린터를 열 수 없습니다: {ex}", fg="firebrick")
            return
        p = self.printer
        self.paper_cb.configure(values=p.paper_names)
        want = self.o["paper"] if first else ""
        cur = None
        if want in p.paper_names:
            cur = want
        elif p.dm.PaperSize in p.paper_ids:
            cur = p.paper_names[p.paper_ids.index(p.dm.PaperSize)]
        self.paper_var.set(cur or "")
        if first and self.o["orient"]:
            self.orient.set(self.o["orient"])
        elif not first:
            self.orient.set(p.dm.Orientation or 1)
        self.apply_paper()

    def apply_paper(self):
        p = self.printer
        if not p:
            return
        pid = None
        n = self.paper_var.get()
        if n in p.paper_names:
            pid = p.paper_ids[p.paper_names.index(n)]
        try:
            p.set(orientation=self.orient.get(), paper_id=pid)
            self.geo = p.geometry()
        except Exception as ex:
            self.geo = None
            self.note.configure(text=f"용지 정보를 읽지 못했습니다: {ex}", fg="firebrick")
            return
        self.changed()

    def printer_props(self):
        if not self.printer:
            return
        try:
            self.printer.properties(self.d.winfo_id())
            self.orient.set(self.printer.dm.Orientation or 1)
            p = self.printer
            if p.dm.PaperSize in p.paper_ids:
                self.paper_var.set(p.paper_names[p.paper_ids.index(p.dm.PaperSize)])
            self.geo = p.geometry()
            self.changed()
        except Exception:
            pass

    def pick_size(self):
        n = self.size_name.get()
        for i, (name, w, h) in enumerate(SIZES):
            if name == n:
                self.o["size_i"] = i
                if w:
                    self.size_w.set(w)
                    self.size_h.set(h)
        self.mode.set("size")

    # ── 설정 읽기 ──
    def opts(self):
        o = dict(self.o)
        for k, v in self.V.items():
            try:
                o[k] = v.get()
            except (tk.TclError, ValueError):
                pass
        o["count"] = int(o["count"]) if int(o["count"]) in GRID_SHAPE else 1
        o["each"] = max(1, int(o["each"]))
        o["copies"] = max(1, int(o["copies"]))
        o["scale"] = max(1.0, float(o["scale"]))
        o["margin"], o["gap"] = max(0.0, float(o["margin"])), max(0.0, float(o["gap"]))
        o["orient"] = self.orient.get()
        o["printer"] = self.pr_var.get()
        o["paper"] = self.paper_var.get()
        return o

    def sources(self):
        return self.scopes[self.scope.get()][1]

    def changed(self):
        self.refresh(later=True)

    # ── 미리보기 ──
    def refresh(self, later=False):
        if later:
            if self._job:
                self.d.after_cancel(self._job)
            self._job = self.d.after(120, self.refresh)
            return
        self._job = None
        if not self.geo:
            return
        o = self.opts()
        self.pages, note = layout(self.sources(), self.geo, o)
        n = len(self.pages)
        self.page_i = max(0, min(self.page_i, n - 1))
        total = n * o["copies"]
        g = self.geo
        info = f"용지 {g['paper_w'] / 10:.1f} × {g['paper_h'] / 10:.1f} cm  ·  {n}쪽" + \
               (f" × {o['copies']}부 = {total}장" if o["copies"] > 1 else "")
        if o["mode"] == "scale" and self.pages:
            _, (_, _, w, h) = self.pages[self.page_i][0]
            note = f"이 쪽 사진 인쇄 크기 {w / 10:.1f} × {h / 10:.1f} cm" + note
        self.note.configure(text=info + ("\n" + note if note else ""), fg=FG_DIM)
        self.page_lbl.configure(text=f"{self.page_i + 1} / {n}쪽" if n else "인쇄할 쪽이 없습니다")
        self.draw()

    def draw(self):
        cv = self.cv
        cv.delete("all")
        g = self.geo
        cw, ch = max(50, cv.winfo_width()), max(50, cv.winfo_height())
        k = min((cw - 30) / g["paper_w"], (ch - 30) / g["paper_h"])   # px/mm
        PW, PH = g["paper_w"] * k, g["paper_h"] * k
        x0, y0 = (cw - PW) / 2, (ch - PH) / 2
        cv.create_rectangle(x0 + 5, y0 + 6, x0 + PW + 5, y0 + PH + 6, fill="#ddd6ee", outline="")  # 그림자
        cv.create_rectangle(x0, y0, x0 + PW, y0 + PH, fill="white", outline="#d6cfe6")
        if not self.pages:
            cv.create_text(cw / 2, ch / 2, text=self.note.cget("text").split("\n")[-1], fill=FG_DIM,
                           font=("Malgun Gothic", 11), width=PW - 20)
            return
        img = render_page(self.pages[self.page_i], g, self.opts(), dpi=k * MM, preview=True, cache=self.cache)
        self._tk = ImageTk.PhotoImage(img)
        cv.create_image(x0 + g["off_x"] * k, y0 + g["off_y"] * k, image=self._tk, anchor="nw")
        # 인쇄되지 않는 가장자리 표시
        cv.create_rectangle(x0 + g["off_x"] * k, y0 + g["off_y"] * k,
                            x0 + (g["off_x"] + g["print_w"]) * k, y0 + (g["off_y"] + g["print_h"]) * k,
                            outline="#e6dff5", dash=(3, 3))
        if len(self.cache) > 80:
            for key in list(self.cache)[:40]:
                del self.cache[key]

    def turn(self, d):
        if self.pages:
            self.page_i = max(0, min(len(self.pages) - 1, self.page_i + d))
            self.refresh()

    # ── 인쇄 ──
    def do_print(self):
        if self.busy or not self.pages or not self.printer:
            return
        o = self.opts()
        self.app.cfg["print_opts2"] = {k: v for k, v in o.items()}
        self.busy = True
        self.go.configure(state="disabled", bg="#cfc6ea")
        pages, geo, pr = list(self.pages), dict(self.geo), self.printer
        threading.Thread(target=self._print_job, args=(pages, geo, pr, o), daemon=True).start()

    def _ui(self, fn):
        try:
            self.d.after(0, fn)
        except Exception:
            pass

    def _print_job(self, pages, geo, pr, o):
        dc = None
        try:
            hdc = win32gui.CreateDC("WINSPOOL", pr.name, pr.dm)
            dc = win32ui.CreateDCFromHandle(hdc)
            dpi = min(geo["dpi"], 300)
            dc.StartDoc("포토뷰 인쇄")
            total = len(pages) * o["copies"]
            n = 0
            for c in range(o["copies"]):
                for page in pages:
                    n += 1
                    self._ui(lambda n=n: self.note.configure(text=f"인쇄 중… {n} / {total}쪽", fg=ACCENT))
                    img = render_page(page, geo, o, dpi=dpi)
                    dc.StartPage()
                    ImageWin.Dib(img).draw(dc.GetHandleOutput(), (0, 0, geo["horz"], geo["vert"]))
                    dc.EndPage()
            dc.EndDoc()
            self._ui(self._done)
        except Exception as ex:
            msg = str(ex)
            try:
                if dc:
                    dc.AbortDoc()
            except Exception:
                pass
            self._ui(lambda: self._fail(msg))
        finally:
            try:
                if dc:
                    dc.DeleteDC()
            except Exception:
                pass

    def _done(self):
        self.busy = False
        self.app.flash("인쇄를 보냈습니다", 2500)
        self.close()

    def _fail(self, msg):
        self.busy = False
        self.go.configure(state="normal", bg=ACCENT)
        self.note.configure(text=f"인쇄하지 못했습니다: {msg}", fg="firebrick")

    def wizard(self):
        paths = [s.path for s in self.sources() if s.path and s.img is None]
        if paths:
            import extras
            extras.print_wizard_paths(self.app, paths)
        self.close()

    def close(self):
        if self.busy:
            return
        try:
            self.app.cfg["print_opts2"] = self.opts()
        except Exception:
            pass
        self.d.grab_release()
        self.d.destroy()


def open_dialog(app):
    """현재 상태에 맞는 '인쇄할 사진' 선택지를 만들어 인쇄 창을 연다."""
    if app.img is None:
        return
    files = list(app.files)

    def src_for(i):
        if i == app.index and (app.dirty or not app.path):
            return Source(img=app.img, name=os.path.basename(app.path) if app.path else "붙여넣은 이미지")
        return Source(path=files[i])

    scopes = []
    cur = src_for(app.index) if files and 0 <= app.index < len(files) else \
        Source(img=app.img, name=os.path.basename(app.path) if app.path else "붙여넣은 이미지")
    scopes.append(("지금 사진만", [cur]))
    if app.view_n > 1 and files:
        s = app._page_start()
        idx = list(range(s, min(len(files), s + app.view_n)))
        if len(idx) > 1:
            scopes.append((f"화면에 보이는 사진 ({len(idx)}장)", [src_for(i) for i in idx]))
    if len(files) > 1:
        scopes.append((f"이 폴더의 사진 모두 ({len(files)}장)", [src_for(i) for i in range(len(files))]))
    PrintDialog(app, None, scopes)
