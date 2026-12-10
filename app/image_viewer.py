# -*- coding: utf-8 -*-
"""나만의 이미지 뷰어 & 편집기 (업스케일링 포함)

실행:  python image_viewer.py [이미지 파일 또는 폴더]
"""
import ctypes
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import queue
from ctypes import wintypes

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import numpy as np
from PIL import Image, ImageTk, ImageOps, ImageEnhance, ImageFilter

import extras
try:
    import dragout          # 사진을 다른 프로그램으로 끌어다 놓기
except Exception:
    dragout = None
import icons
import upscale
import winassoc
try:
    import updater          # GitHub 에서 새 버전 받기
except Exception:
    updater = None
from collections import OrderedDict

Image.MAX_IMAGE_PIXELS = None

APP_NAME = "포토뷰"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "settings.json")
EXTS = {".jpg", ".jpeg", ".jpe", ".png", ".bmp", ".gif", ".tif", ".tiff",
        ".webp", ".ico", ".jfif", ".tga", ".ppm", ".pcx"}
THUMB = 88
TILE_W = THUMB + 14
UNDO_LIMIT = 12

# 파스텔 테마 (밝고 부드러운 라벤더 톤)
BG = "#f3f0f9"        # 사진이 놓이는 바탕
PANEL = "#ffffff"     # 툴바 · 상태바 · 대화상자
PANEL2 = "#ede8f7"    # 입력칸 · 구분선
FG = "#4b4560"
FG_DIM = "#9b94ad"
ACCENT = "#8a6cf0"
HILITE = "#ff8a3d"    # 사진 위에 그리는 안내 글씨·자르기 선
HOVER_BG = "#f3eefd"
ACTIVE_BG = "#e6ddff"
PRESS_BG = "#d8caff"


# ───────────────────────── 유틸 ─────────────────────────
def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def human_size(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def normalize(im):
    """편집하기 쉬운 RGB / RGBA 로 통일"""
    if im.mode in ("RGB", "RGBA"):
        return im
    if im.mode in ("I;16", "I;16B", "I;16L", "I"):
        arr = np.asarray(im, dtype=np.float32)
        mx = arr.max() or 1
        return Image.fromarray((arr / mx * 255).astype(np.uint8)).convert("RGB")
    if im.mode == "F":
        arr = np.asarray(im)
        arr = (arr - arr.min()) / ((arr.max() - arr.min()) or 1)
        return Image.fromarray((arr * 255).astype(np.uint8)).convert("RGB")
    if im.mode in ("LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        return im.convert("RGBA")
    return im.convert("RGB")


def on_rgb(im, fn):
    """알파 채널은 그대로 두고 RGB 에만 fn 적용"""
    if im.mode == "RGBA":
        r, g, b, a = im.split()
        out = fn(Image.merge("RGB", (r, g, b)))
        out.putalpha(a)
        return out
    return fn(im)


def adjust_image(im, p):
    def f(rgb):
        if p["bright"] != 1:
            rgb = ImageEnhance.Brightness(rgb).enhance(p["bright"])
        if p["contrast"] != 1:
            rgb = ImageEnhance.Contrast(rgb).enhance(p["contrast"])
        if p["sat"] != 1:
            rgb = ImageEnhance.Color(rgb).enhance(p["sat"])
        if p["gamma"] != 1 or p["temp"] != 0:
            g = p["gamma"]
            t = p["temp"] / 100.0
            base = [255 * ((i / 255) ** (1 / g)) for i in range(256)]
            rk, bk = 1 + 0.18 * t, 1 - 0.18 * t
            lut = ([min(255, round(v * rk)) for v in base] + [round(v) for v in base]
                   + [min(255, round(v * bk)) for v in base])
            rgb = rgb.point(lut)
        if p["sharp"] != 1:
            rgb = ImageEnhance.Sharpness(rgb).enhance(p["sharp"])
        return rgb
    return on_rgb(im, f)


def sepia(rgb):
    g = ImageOps.grayscale(rgb)
    return ImageOps.colorize(g, "#2b1d0e", "#fff4dc", mid="#a07850")


def denoise(rgb):
    import cv2
    arr = cv2.fastNlMeansDenoisingColored(np.asarray(rgb), None, 5, 5, 7, 21)
    return Image.fromarray(arr)


def checker(w, h, s=10):
    yy, xx = np.mgrid[0:h, 0:w]
    m = ((xx // s + yy // s) % 2).astype(np.uint8)
    arr = np.where(m[..., None] == 1, np.uint8(236), np.uint8(214)).repeat(3, axis=2)
    return Image.fromarray(np.dstack([arr, np.full((h, w), 255, np.uint8)]), "RGBA")


# ───────────────────────── Windows 연동 ─────────────────────────
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", ctypes.c_uint),
                ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def send_to_recycle_bin(path):
    op = _SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0"
    op.fFlags = 0x40 | 0x10 | 0x4 | 0x400  # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if res != 0 or op.fAnyOperationsAborted:
        raise OSError(f"휴지통으로 보내지 못했습니다 (코드 {res})")


def copy_to_clipboard(im):
    buf = io.BytesIO()
    bg = im
    if im.mode == "RGBA":
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[3])
    bg.convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    u32.SetClipboardData.restype = ctypes.c_void_p
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    h = k32.GlobalAlloc(0x0002, len(data))
    p = k32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    k32.GlobalUnlock(h)
    if not u32.OpenClipboard(None):
        raise OSError("클립보드를 열 수 없습니다")
    try:
        u32.EmptyClipboard()
        u32.SetClipboardData(8, h)  # CF_DIB
    finally:
        u32.CloseClipboard()


class FileDrop:
    """탐색기에서 끌어다 놓은 파일을 받는다 (Win32 WM_DROPFILES, 추가 설치 불필요)."""
    WM_DROPFILES = 0x0233
    GWLP_WNDPROC = -4

    def __init__(self, root, on_drop):
        self.on_drop = on_drop
        u32, s32 = ctypes.windll.user32, ctypes.windll.shell32
        LRESULT = ctypes.c_ssize_t
        self.WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u32.GetParent.restype = wintypes.HWND
        u32.GetParent.argtypes = [wintypes.HWND]
        u32.SetWindowLongPtrW.restype = ctypes.c_void_p
        u32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        u32.CallWindowProcW.restype = LRESULT
        u32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        s32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_wchar_p, wintypes.UINT]
        s32.DragQueryFileW.restype = wintypes.UINT
        s32.DragFinish.argtypes = [ctypes.c_void_p]
        s32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        self.u32, self.s32 = u32, s32
        root.update_idletasks()
        self.hwnd = u32.GetParent(root.winfo_id()) or root.winfo_id()
        s32.DragAcceptFiles(self.hwnd, True)
        self._proc = self.WNDPROC(self._wndproc)  # 참조 유지 (GC 방지)
        self._old = u32.SetWindowLongPtrW(self.hwnd, self.GWLP_WNDPROC, ctypes.cast(self._proc, ctypes.c_void_p))

    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == self.WM_DROPFILES:
            try:
                n = self.s32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)
                files = []
                for i in range(n):
                    ln = self.s32.DragQueryFileW(wp, i, None, 0)
                    buf = ctypes.create_unicode_buffer(ln + 1)
                    self.s32.DragQueryFileW(wp, i, buf, ln + 1)
                    files.append(buf.value)
                self.s32.DragFinish(wp)
                self.on_drop(files)
            except Exception:
                pass
            return 0
        return self.u32.CallWindowProcW(self._old, hwnd, msg, wp, lp)


# ───────────────────────── 아이콘 툴바 위젯 ─────────────────────────
class Tooltip:
    def __init__(self, root):
        self.root, self.tw, self.job = root, None, None

    def schedule(self, w, text):
        self.cancel()
        self.job = self.root.after(450, lambda: self.show(w, text))

    def show(self, w, text):
        self.hide()
        if not w.winfo_ismapped():
            return
        tw = tk.Toplevel(self.root)
        tw.overrideredirect(True)
        tw.attributes("-topmost", True)
        tk.Label(tw, text=text, bg="#4b4560", fg="white", font=("Malgun Gothic", 10),
                 padx=10, pady=6, bd=0, justify="left", highlightthickness=0).pack()
        tw.update_idletasks()
        x = w.winfo_rootx() + (w.winfo_width() - tw.winfo_width()) // 2
        x = max(0, min(x, w.winfo_screenwidth() - tw.winfo_width() - 4))
        tw.geometry(f"+{x}+{w.winfo_rooty() + w.winfo_height() + 4}")
        self.tw = tw

    def cancel(self):
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        self.hide()

    def hide(self):
        if self.tw:
            self.tw.destroy()
            self.tw = None


class ToolButton(tk.Label):
    """아이콘 + 짧은 이름 버튼. 마우스를 올리면 강조되고 설명(단축키)이 뜬다."""
    HOVER, PRESS, ACTIVE = HOVER_BG, PRESS_BG, ACTIVE_BG
    ACC_FG = "#c27400"

    def __init__(self, master, app, key, label, tip, cmd, need, accent=False, hold=None):
        self.app, self.key, self.label, self.tip = app, key, label, tip
        self.cmd, self.need, self.hold = cmd, need, hold
        self.accent = accent
        self.enabled, self.active, self.compact, self.hover = True, False, False, False
        self.base_bg = "#fff6dc" if accent else PANEL
        sc = app.ui_scale
        self.full_w = round((70 if accent else 58) * sc)
        self.comp_w = round((48 if accent else 44) * sc)
        super().__init__(master, image=app.ic[key], text=label, compound="top",
                         bg=self.base_bg, fg=self.ACC_FG if accent else FG,
                         font=("Malgun Gothic", 9, "bold"),
                         width=self.full_w, padx=0, pady=5, cursor="hand2", bd=0,
                         highlightthickness=0)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)

    def _paint(self, pressed=False):
        if not self.enabled:
            bg = self.base_bg if self.accent else PANEL
        elif pressed:
            bg = self.PRESS
        elif self.hover:
            bg = "#ffecb3" if self.accent else self.HOVER
        elif self.active:
            bg = self.ACTIVE
        else:
            bg = self.base_bg
        self.configure(bg=bg)

    def _enter(self, e):
        self.hover = True
        self._paint()
        self.app.tooltip.schedule(self, self.tip if self.enabled else self.tip + "   (지금은 사용할 수 없음)")

    def _leave(self, e):
        self.hover = False
        self._paint()
        self.app.tooltip.cancel()
        if self.hold and self.enabled:
            self.hold[1](None)

    def _press(self, e):
        self.app.tooltip.cancel()
        if not self.enabled:
            return
        self._paint(pressed=True)
        if self.hold:
            self.hold[0](None)

    def _release(self, e):
        if not self.enabled:
            return
        self._paint()
        if self.hold:
            self.hold[1](None)
            return
        inside = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        if inside and self.cmd:
            self.cmd()

    def set_enabled(self, on):
        if on == self.enabled:
            return
        self.enabled = on
        self.configure(image=self.app.ic[self.key] if on else self.app.ic_dim[self.key],
                       fg=(self.ACC_FG if self.accent else FG) if on else "#c4bdd4",
                       cursor="hand2" if on else "arrow")
        self._paint()

    def set_active(self, on):
        if on != self.active:
            self.active = on
            self._paint()

    def set_compact(self, on):
        self.compact = on
        self.configure(text="" if on else self.label, width=self.comp_w if on else self.full_w)


# ───────────────────────── 앱 ─────────────────────────
class App:
    def __init__(self, root, start=None):
        self.root = root
        self.cfg = self._load_cfg()
        self.files, self.index = [], -1
        self.path = None
        self.img = None
        self.meta = {}
        self.undo, self.redo = [], []
        self.dirty = False
        self.zoom, self.fit = 1.0, True
        self.ox = self.oy = 0.0
        self.preview_src = None        # 보정 미리보기용 이미지
        self.preview_scale = None      # 미리보기가 크기를 바꾸는 편집일 때: 미리보기/원본 배율
        self.grid_overlay = False      # 수평 맞추기 중 격자선
        self.sel_purpose = "crop"      # 영역 선택 용도: crop / mosaic / blur
        self.crop_ratio = None         # 자르기 비율 (가로/세로), None = 자유
        self._selbar = None
        self.compare = False           # B 키를 누르는 동안 편집 전 이미지 표시
        self.crop_mode = False
        self.crop_rect = None          # 이미지 좌표 (x0,y0,x1,y1)
        self._drag = None
        self._tk_img = None
        self._render_job = None
        self.fullscreen = False
        self.slideshow_job = None
        self.thumb_gen = 0
        self.thumb_q = queue.Queue()
        self.thumb_imgs = {}
        self.show_strip = True
        # 사진 파일을 더블클릭해서 열었으면 바로 크게 보기, 그 밖에는 지난번 모드 그대로
        self.show_tree = bool(self.cfg.get("show_tree", False)) and not (start and os.path.isfile(start))
        self.grid_top = 0                  # 썸네일 모아보기 세로 스크롤 위치
        self._grid_cells = []
        self._grid_tk = {}
        self._gthumb = OrderedDict()       # 경로 → 모아보기용 썸네일 (PIL)
        self._grid_dirs = (None, [])       # (폴더, 그 안의 하위 폴더 목록) — 모아보기 폴더 칸
        self.grid_dir_sel = None           # 모아보기에서 고른 하위 폴더 번호
        self._grid_want = []
        self._grid_event = threading.Event()
        self._grid_ready = False
        threading.Thread(target=self._grid_worker, daemon=True).start()
        self.view_n = self.cfg.get("view_n", 1) if self.cfg.get("view_n") in (1, 2, 4) else 1
        self._drops = []
        self._dragging_out = False
        if dragout:
            try:
                dragout.init()
            except Exception:
                pass
        self._pane_cache = OrderedDict()   # 여러 장 보기용 축소 이미지
        self._proxy_cache = OrderedDict()
        self._cells = []
        self._tk_multi = []

        self._build_ui()
        self._bind_keys()
        self._set_window_icon()
        try:
            self.filedrop = FileDrop(self.root, self._on_drop_in)
        except Exception:
            self.filedrop = None
        try:  # 앱 폴더를 옮겼다면 연결 프로그램 경로 자동 갱신
            winassoc.refresh_if_moved(sorted(EXTS))
        except Exception:
            pass
        self.root.after(50, self._poll_thumbs)
        if updater and self.cfg.get("auto_update", True):
            self.root.after(4000, lambda: self.check_update(silent=True))
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        if start:
            self.root.after(100, lambda: self.open_path(start))
        else:
            self.render()

    # ---------- 설정 ----------
    def _load_cfg(self):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_cfg(self):
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    # ---------- UI ----------
    def _build_ui(self):
        r = self.root
        r.title(APP_NAME)
        r.configure(bg=BG)
        geo = self.cfg.get("geometry", "1280x820")
        r.geometry(geo)
        if self.cfg.get("zoomed"):
            r.state("zoomed")

        st = ttk.Style(r)
        st.theme_use("clam")
        st.configure(".", background=PANEL, foreground=FG, fieldbackground=PANEL2,
                     bordercolor=PANEL2, font=("Malgun Gothic", 10))
        st.configure("TLabel", background=PANEL, foreground=FG)
        st.configure("Dim.TLabel", foreground=FG_DIM)
        st.configure("TFrame", background=PANEL)
        st.configure("TCheckbutton", background=PANEL, foreground=FG)
        st.configure("TRadiobutton", background=PANEL, foreground=FG)
        st.map("TCheckbutton", background=[("active", PANEL)])
        st.map("TRadiobutton", background=[("active", PANEL)])
        st.configure("TButton", background=PANEL2, foreground=FG, padding=(10, 4), borderwidth=0)
        st.map("TButton", background=[("active", ACTIVE_BG), ("pressed", PRESS_BG)])
        st.configure("Accent.TButton", background=ACCENT, foreground="white")
        st.map("Accent.TButton", background=[("active", "#a48cf5"), ("disabled", "#cfc6ea")])
        st.configure("Horizontal.TScale", background=PANEL, troughcolor=PANEL2)
        st.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2, foreground=FG,
                     arrowcolor=FG)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL2)], background=[("readonly", PANEL2)],
               selectbackground=[("readonly", PANEL2)], selectforeground=[("readonly", FG)])
        r.option_add("*TCombobox*Listbox.background", PANEL2)
        r.option_add("*TCombobox*Listbox.foreground", FG)
        st.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL2)
        st.configure("TSpinbox", fieldbackground=PANEL2, foreground=FG, arrowcolor=FG)
        st.configure("TEntry", fieldbackground=PANEL2, foreground=FG, insertcolor=FG)

        self._make_icons()
        self._build_menu()
        self._build_toolbar()

        # 상태바
        self.status = tk.Frame(r, bg=PANEL, height=26)
        self.status.pack(side="bottom", fill="x")
        self.st_left = tk.Label(self.status, bg=PANEL, fg=FG, anchor="w", font=("Malgun Gothic", 9))
        self.st_left.pack(side="left", padx=8)
        self.st_right = tk.Label(self.status, bg=PANEL, fg=FG_DIM, anchor="e", font=("Malgun Gothic", 9))
        self.st_right.pack(side="right", padx=8)

        # 썸네일 띠
        self.strip_frame = tk.Frame(r, bg=PANEL)
        self.strip_frame.pack(side="bottom", fill="x")
        self.strip = tk.Canvas(self.strip_frame, bg=PANEL, height=THUMB + 18, highlightthickness=0,
                               xscrollincrement=1)
        self.strip.pack(side="top", fill="x")
        self.strip_sb = ttk.Scrollbar(self.strip_frame, orient="horizontal", command=self.strip.xview)
        self.strip_sb.pack(side="bottom", fill="x")
        self.strip.configure(xscrollcommand=self.strip_sb.set)
        self.strip.bind("<Button-1>", self._strip_click)
        self.strip.bind("<B1-Motion>", self._strip_motion)
        self.strip.bind("<MouseWheel>", lambda e: self.strip.xview_scroll(-e.delta // 2, "units"))

        # 메인 캔버스
        self.canvas = tk.Canvas(r, bg=BG, highlightthickness=0, cursor="arrow")
        self.canvas.pack(side="top", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.render(later=True))
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Double-Button-1>", self._double)
        self.canvas.bind("<Button-3>", self._context_menu)

        # 왼쪽 폴더 트리 (사진 더블클릭으로 열고 닫기)
        self._build_tree()
        self._build_addr()
        self._relayout()

    # ---------- 아이콘 ----------
    def _make_icons(self):
        sc = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        self.ui_scale = sc
        tb, mn = round(36 * sc), round(16 * sc)
        self.ic, self.ic_dim, self.ic_menu = {}, {}, {}
        for n in icons.NAMES:
            if n in icons.TILE_COLOR:  # 툴바: 색깔 타일 아이콘
                self.ic[n] = ImageTk.PhotoImage(icons.tile(n, tb))
                self.ic_dim[n] = ImageTk.PhotoImage(icons.tile(n, tb, disabled=True))
            # 메뉴는 Windows 기본(밝은) 배경이라 어두운 색으로
            self.ic_menu[n] = ImageTk.PhotoImage(
                icons.render(n, mn, "#c48a00" if n == "upscale" else "#3b3e46", width=1.9))
        self.ic_menu["_blank"] = ImageTk.PhotoImage(Image.new("RGBA", (mn, mn), (0, 0, 0, 0)))

    def _filters(self):
        E = self.apply_edit
        return [
            ("자동 레벨", "adjust", lambda: E(lambda im: on_rgb(im, lambda x: ImageOps.autocontrast(x, cutoff=0.5)), "자동 레벨")),
            ("히스토그램 평활화", None, lambda: E(lambda im: on_rgb(im, ImageOps.equalize), "평활화")),
            None,
            ("흑백", "bw", lambda: E(lambda im: on_rgb(im, lambda x: ImageOps.grayscale(x).convert("RGB")), "흑백")),
            ("세피아", None, lambda: E(lambda im: on_rgb(im, sepia), "세피아")),
            ("색 반전", None, lambda: E(lambda im: on_rgb(im, ImageOps.invert), "색 반전")),
            None,
            ("선명하게", "effects", lambda: E(lambda im: on_rgb(im, lambda x: x.filter(ImageFilter.UnsharpMask(2, 80, 2))), "선명하게")),
            ("흐리게", None, lambda: E(lambda im: on_rgb(im, lambda x: x.filter(ImageFilter.GaussianBlur(2))), "흐리게")),
            ("노이즈 제거", None, lambda: E(lambda im: on_rgb(im, denoise), "노이즈 제거")),
        ]

    def _add(self, m, label, cmd, accel=None, icon=None):
        kw = dict(label=label, command=cmd, image=self.ic_menu[icon or "_blank"], compound="left")
        if accel:
            kw["accelerator"] = accel
        m.add_command(**kw)

    def _fill_filters(self, m):
        for it in self._filters():
            if it is None:
                m.add_separator()
            else:
                self._add(m, it[0], it[2], icon=it[1])

    def _build_menu(self):
        mb = tk.Menu(self.root)
        mk = lambda: tk.Menu(mb, tearoff=0)
        A = self._add
        m = mk()
        A(m, "열기...", self.open_dialog, "Ctrl+O", "open")
        A(m, "폴더 열기...", self.open_folder_dialog, "Ctrl+Shift+O", "folder")
        m.add_separator()
        A(m, "저장", self.save, "Ctrl+S", "save")
        A(m, "다른 이름으로 저장...", self.save_as, "Ctrl+Shift+S", "save_as")
        A(m, "인쇄...", self.print_images, "Ctrl+P", "print")
        A(m, "일괄 변환 · 크기 줄이기...", lambda: extras.batch_dialog(self), None, "batch")
        m.add_separator()
        A(m, "이름 바꾸기...", self.rename_file, "F2", "rename")
        A(m, "휴지통으로 삭제", self.delete_file, "Delete", "delete")
        A(m, "탐색기에서 보기", self.reveal, None, "reveal")
        A(m, "다른 앱으로 열기...", lambda: extras.open_with(self), None, "openwith")
        A(m, "파일 경로 복사", lambda: extras.copy_path(self), None, "copy")
        A(m, "바탕화면 배경으로 설정", lambda: extras.set_wallpaper(self), None, "wallpaper")
        A(m, "파일 정보", self.info_dialog, "I", "info")
        m.add_separator()
        A(m, "기본 이미지 뷰어로 설정...", self.set_default_viewer, None, "fit")
        A(m, "기본 뷰어 등록 해제", self.unset_default_viewer)
        m.add_separator()
        A(m, "종료", self.quit, "Alt+F4", "quit")
        mb.add_cascade(label="파일", menu=m)

        m = mk()
        A(m, "실행 취소", self.do_undo, "Ctrl+Z", "undo")
        A(m, "다시 실행", self.do_redo, "Ctrl+Y", "redo")
        m.add_separator()
        A(m, "이미지 복사", self.copy_image, "Ctrl+C", "copy")
        A(m, "붙여넣기 (새 이미지)", self.paste_image, "Ctrl+V", "paste")
        m.add_separator()
        A(m, "자르기 모드", self.toggle_crop, "C", "crop")
        A(m, "크기 변경...", self.resize_dialog, "Ctrl+R", "resize")
        m.add_separator()
        A(m, "왼쪽으로 회전", self.rotate_left, "L", "rot_l")
        A(m, "오른쪽으로 회전", self.rotate_right, "R", "rot_r")
        A(m, "180° 회전", lambda: self.apply_edit(lambda im: im.rotate(180), "180° 회전"))
        A(m, "좌우 반전", self.flip_h, "H", "flip_h")
        A(m, "상하 반전", self.flip_v, "V", "flip_v")
        mb.add_cascade(label="편집", menu=m)

        m = mk()
        self._fill_decorate(m)
        mb.add_cascade(label="꾸미기", menu=m)

        m = mk()
        A(m, "밝기·대비·색상...", self.adjust_dialog, "Ctrl+E", "adjust")
        m.add_separator()
        self._fill_filters(m)
        mb.add_cascade(label="보정", menu=m)

        m = mk()
        A(m, "업스케일(해상도 높이기)...", self.upscale_dialog, "U", "upscale")
        A(m, "AI 모델 폴더 열기", self.open_model_dir, None, "folder")
        mb.add_cascade(label="업스케일", menu=m)

        m = mk()
        A(m, "한 장 보기", lambda: self.set_view(1), "Ctrl+1", "view1")
        A(m, "두 장 보기", lambda: self.set_view(2), "Ctrl+2", "view2")
        A(m, "네 장 보기", lambda: self.set_view(4), "Ctrl+4", "view4")
        m.add_separator()
        A(m, "창에 맞춤", self.zoom_fit, "0 / *", "fit")
        A(m, "실제 크기 (100%)", self.zoom_100, "1", "actual")
        A(m, "확대", lambda: self.zoom_by(1.25), "+", "zoom_in")
        A(m, "축소", lambda: self.zoom_by(0.8), "-", "zoom_out")
        m.add_separator()
        A(m, "전체 화면", self.toggle_fullscreen, "F11 / Enter", "fullscreen")
        A(m, "슬라이드쇼", self.toggle_slideshow, "F5", "slides")
        A(m, "썸네일 띠 보이기/숨기기", self.toggle_strip, "T", "strip")
        A(m, "폴더 트리 · 썸네일 모아보기", self.toggle_tree, "더블클릭 / F", "folder")
        m.add_separator()
        sm = tk.Menu(m, tearoff=0)
        self.sort_var = tk.StringVar(value=self.cfg.get("sort", "name"))
        for key, label in self.SORTS:
            sm.add_radiobutton(label=label, value=key, variable=self.sort_var,
                               command=lambda k=key: self.set_sort(k))
        m.add_cascade(label="정렬", menu=sm, image=self.ic_menu["sort"], compound="left")
        mb.add_cascade(label="보기", menu=m)

        m = mk()
        A(m, "단축키 안내", self.help_dialog, "F1", "help")
        m.add_separator()
        A(m, "업데이트 확인", lambda: self.check_update(silent=False))
        self.auto_update_var = tk.BooleanVar(value=self.cfg.get("auto_update", True))
        m.add_checkbutton(label="자동 업데이트 (시작할 때 확인)", variable=self.auto_update_var,
                          command=lambda: self.cfg.__setitem__("auto_update", self.auto_update_var.get()))
        ver = updater.local_version() if updater else 0
        m.add_command(label=f"포토뷰 버전 {ver}", state="disabled")
        mb.add_cascade(label="도움말", menu=m)
        self.root.config(menu=mb)
        self.menubar = mb

    # ---------- 아이콘 툴바 ----------
    def _build_toolbar(self):
        self.toolbar = tk.Frame(self.root, bg=PANEL)
        self.toolbar.pack(side="top", fill="x")
        self.tooltip = Tooltip(self.root)
        Z = self.zoom_by
        groups = [
            [("open", "열기", "이미지 열기  Ctrl+O", self.open_dialog, None),
             ("folder", "폴더", "폴더 통째로 열기  Ctrl+Shift+O", self.open_folder_dialog, None),
             ("save", "저장", "원본에 저장  Ctrl+S", self.save, "dirty"),
             ("save_as", "다른 이름", "다른 이름으로 저장  Ctrl+Shift+S", self.save_as, "img"),
             ("print", "인쇄", "인쇄  Ctrl+P\n(두 장·네 장 보기에서는 보이는 사진을 모두 인쇄)", self.print_images, "img")],
            [("prev", "이전", "이전 사진  ←  (휠 위)", self.prev, "prev"),
             ("next", "다음", "다음 사진  →  (휠 아래)", self.next, "next")],
            [("view1", "한 장", "한 장 보기  Ctrl+1", lambda: self.set_view(1), None),
             ("view2", "두 장", "두 장 나란히 보기  Ctrl+2", lambda: self.set_view(2), None),
             ("view4", "네 장", "네 장 바둑판 보기  Ctrl+4\n(사진 클릭 = 선택, 더블클릭 = 크게 보기)", lambda: self.set_view(4), None)],
            [("zoom_in", "확대", "확대  +  (Ctrl+휠)", lambda: Z(1.25), "img"),
             ("zoom_out", "축소", "축소  -  (Ctrl+휠)", lambda: Z(0.8), "img"),
             ("fit", "맞춤", "창 크기에 맞춤  0", self.zoom_fit, "img"),
             ("actual", "원본", "실제 크기 100%  1", self.zoom_100, "img")],
            [("rot_l", "왼쪽", "왼쪽으로 90° 회전  L", self.rotate_left, "img"),
             ("rot_r", "오른쪽", "오른쪽으로 90° 회전  R", self.rotate_right, "img"),
             ("flip_h", "좌우", "좌우 뒤집기  H", self.flip_h, "img"),
             ("flip_v", "상하", "상하 뒤집기  V", self.flip_v, "img")],
            [("crop", "자르기", "드래그로 영역 선택 → Enter  C", self.toggle_crop, "img"),
             ("resize", "크기", "크기 변경  Ctrl+R", self.resize_dialog, "img"),
             ("adjust", "보정", "밝기 · 대비 · 색상  Ctrl+E", self.adjust_dialog, "img"),
             ("effects", "효과", "흑백 · 세피아 · 선명하게 · 노이즈 제거 …", self.effects_menu, "img"),
             ("decorate", "꾸미기", "글자 넣기 · 모자이크 · 테두리/액자 · 수평 맞추기", self.decorate_menu, "img")],
            [("upscale", "업스케일", "✨ 해상도 높이기 (AI · 클래식)  U", self.upscale_dialog, "img")],
            [("undo", "취소", "실행 취소  Ctrl+Z", self.do_undo, "undo"),
             ("redo", "다시", "다시 실행  Ctrl+Y", self.do_redo, "redo"),
             ("compare", "비교", "누르고 있는 동안 편집 전 모습  B", None, "undo")],
            [("slides", "슬라이드", "슬라이드쇼  F5", self.toggle_slideshow, "multi"),
             ("fullscreen", "전체화면", "전체 화면  F11 · Enter", self.toggle_fullscreen, "img"),
             ("info", "정보", "파일 · 촬영 정보  I", self.info_dialog, "img"),
             ("delete", "삭제", "휴지통으로 보내기  Delete", self.delete_file, "img")],
        ]
        self.tool_buttons = {}
        self._tb_groups = []
        for gi, g in enumerate(groups):
            sep = tk.Frame(self.toolbar, bg=PANEL2, width=2) if gi else None
            btns = []
            for key, label, tip, cmd, need in g:
                hold = (self._compare_on, self._compare_off) if key == "compare" else None
                b = ToolButton(self.toolbar, self, key, label, tip, cmd, need,
                               accent=(key == "upscale"), hold=hold)
                b.req_full = b.winfo_reqwidth()
                btns.append(b)
                self.tool_buttons[key] = b
            self._tb_groups.append((sep, btns))
        # 창이 좁아서 숨겨진 버튼은 오른쪽 '더보기'에서 고른다
        self.more_btn = ToolButton(self.toolbar, self, "more", "더보기",
                                   "자리가 모자라 숨겨진 기능 보기", self._more_menu, None)
        self.more_btn.req_full = self.more_btn.winfo_reqwidth()
        self._tb_hidden = ()
        self._tb_state = None
        self._apply_toolbar(())
        self.toolbar.bind("<Configure>", self._fit_toolbar)
        self._update_tool_states()

    # 창이 좁아지면 덜 쓰는 버튼부터 '더보기'로 옮긴다 (아이콘과 이름은 항상 크게 유지)
    _HIDE_ORDER = ["actual", "zoom_out", "flip_v", "info", "folder", "compare", "save_as", "print",
                   "zoom_in", "redo", "flip_h", "fit", "slides", "fullscreen", "resize",
                   "view2", "rot_l", "effects", "delete", "view4", "view1", "crop", "rot_r"]

    def _tb_need(self, hidden):
        total, first = 12, True
        for sep, btns in self._tb_groups:
            vis = [b for b in btns if b.key not in hidden]
            if not vis:
                continue
            if not first:
                total += 14
            first = False
            total += sum(b.req_full + 2 for b in vis)
        if hidden:
            total += 14 + self.more_btn.req_full + 2
        return total

    def _apply_toolbar(self, hidden):
        state = tuple(hidden)
        if state == self._tb_state:
            return
        self._tb_state = state
        self._tb_hidden = state
        for w in self.toolbar.winfo_children():
            w.pack_forget()
        first = True
        for sep, btns in self._tb_groups:
            vis = [b for b in btns if b.key not in hidden]
            if not vis:
                continue
            if not first and sep is not None:
                sep.pack(side="left", fill="y", padx=6, pady=14)
            first = False
            for b in vis:
                b.pack(side="left", padx=1, pady=4)
        if hidden:
            self.more_btn.pack(side="right", padx=(1, 6), pady=4)

    def _fit_toolbar(self, e=None):
        avail = self.toolbar.winfo_width()
        if avail <= 1:
            return
        for n in range(len(self._HIDE_ORDER) + 1):
            hidden = tuple(self._HIDE_ORDER[:n])
            if self._tb_need(hidden) <= avail:
                break
        self._apply_toolbar(hidden)

    def _more_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        for sep, btns in self._tb_groups:
            items = [b for b in btns if b.key in self._tb_hidden and b.cmd]
            if not items:
                continue
            if m.index("end") is not None:
                m.add_separator()
            for b in items:
                m.add_command(label="  " + b.tip.splitlines()[0], image=self.ic_menu.get(b.key),
                              compound="left", command=b.cmd,
                              state="normal" if b.enabled else "disabled")
        b = self.more_btn
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _update_tool_states(self):
        if not hasattr(self, "tool_buttons"):
            return
        has = self.img is not None
        st = {None: True, "img": has, "dirty": has and self.dirty, "undo": bool(self.undo),
              "redo": bool(self.redo), "prev": self.index > 0,
              "next": 0 <= self.index < len(self.files) - 1, "multi": len(self.files) > 1}
        for b in self.tool_buttons.values():
            b.set_enabled(st.get(b.need, True))
        self.tool_buttons["crop"].set_active(self.crop_mode and self.sel_purpose == "crop")
        self.tool_buttons["decorate"].set_active(self.crop_mode and self.sel_purpose in ("mosaic", "blur"))
        self.tool_buttons["slides"].set_active(bool(self.slideshow_job))
        for n in (1, 2, 4):
            self.tool_buttons[f"view{n}"].set_active(self.view_n == n)

    def effects_menu(self):
        b = self.tool_buttons["effects"]
        m = tk.Menu(self.root, tearoff=0)
        self._fill_filters(m)
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _bind_keys(self):
        r = self.root
        b = r.bind
        b("<Right>", lambda e: self.next()); b("<Next>", lambda e: self.next())
        b("<space>", lambda e: self.next())
        b("<Left>", lambda e: self.prev()); b("<Prior>", lambda e: self.prev())
        b("<BackSpace>", lambda e: self.go_up() if self.show_tree else self.prev())
        b("<Up>", lambda e: self.show_tree and self._grid_move(-self._grid_cols))
        b("<Down>", lambda e: self.show_tree and self._grid_move(self._grid_cols))
        b("<Home>", lambda e: self.goto(0)); b("<End>", lambda e: self.goto(len(self.files) - 1))
        b("<Control-o>", lambda e: self.open_dialog())
        b("<Control-l>", lambda e: self._addr_focus())
        b("<Alt-d>", lambda e: self._addr_focus())
        b("<Control-O>", lambda e: self.open_folder_dialog())
        b("<Control-s>", lambda e: self.save())
        b("<Control-S>", lambda e: self.save_as())
        b("<Control-z>", lambda e: self.do_undo())
        b("<Control-y>", lambda e: self.do_redo())
        b("<Control-c>", lambda e: self.copy_image())
        b("<Control-a>", lambda e: self.select_all())
        b("<Control-r>", lambda e: self.resize_dialog())
        b("<Control-e>", lambda e: self.adjust_dialog())
        b("<Control-p>", lambda e: self.print_images())
        b("<Control-v>", lambda e: self.paste_image())
        b("<Control-t>", lambda e: extras.text_dialog(self))
        b("m", lambda e: self.mosaic_mode()); b("M", lambda e: self.mosaic_mode())
        for k in ("plus", "equal", "KP_Add"):
            b(f"<{k}>", lambda e: self.zoom_by(1.25))
        for k in ("minus", "KP_Subtract"):
            b(f"<{k}>", lambda e: self.zoom_by(0.8))
        b("0", lambda e: self.zoom_fit()); b("<KP_Multiply>", lambda e: self.zoom_fit())
        b("1", lambda e: self.zoom_100())
        b("<F11>", lambda e: self.toggle_fullscreen())
        b("<Return>", self._on_return)
        b("<Escape>", self._on_escape)
        b("<F5>", lambda e: self.toggle_slideshow())
        b("<F2>", lambda e: self.rename_file())
        b("<F1>", lambda e: self.help_dialog())
        b("<Delete>", lambda e: self.delete_file())
        for k, fn in (("r", self.rotate_right), ("l", self.rotate_left), ("h", self.flip_h),
                      ("v", self.flip_v), ("c", self.toggle_crop), ("u", self.upscale_dialog),
                      ("t", self.toggle_strip), ("i", self.info_dialog), ("f", self.toggle_tree)):
            b(k, lambda e, fn=fn: fn())
            b(k.upper(), lambda e, fn=fn: fn())
        b("<Control-Key-1>", lambda e: self.set_view(1))
        b("<Control-Key-2>", lambda e: self.set_view(2))
        b("<Control-Key-4>", lambda e: self.set_view(4))
        b("<KeyPress-b>", self._compare_on)
        b("<KeyRelease-b>", self._compare_off)

    # ---------- 파일 열기 / 탐색 ----------
    def open_dialog(self):
        types = [("이미지", " ".join("*" + e for e in sorted(EXTS))), ("모든 파일", "*.*")]
        p = filedialog.askopenfilename(title="이미지 열기", filetypes=types,
                                       initialdir=self.cfg.get("last_dir") or os.path.expanduser("~"))
        if p:
            self.open_path(p)

    def open_folder_dialog(self):
        d = filedialog.askdirectory(title="폴더 열기",
                                    initialdir=self.cfg.get("last_dir") or os.path.expanduser("~"))
        if d:
            self.open_path(d)

    def _scan(self, folder):
        try:
            names = [n for n in os.listdir(folder) if os.path.splitext(n)[1].lower() in EXTS]
        except OSError:
            names = []
        return self._sorted([os.path.join(folder, n) for n in names])

    SORTS = [("name", "이름순"), ("date_new", "최근 날짜순"), ("date_old", "오래된 날짜순"),
             ("size", "큰 파일순"), ("type", "형식순")]

    def _sorted(self, paths):
        mode = self.cfg.get("sort", "name")

        def mt(p):
            try:
                return os.path.getmtime(p)
            except OSError:
                return 0
        if mode == "date_new":
            return sorted(paths, key=mt, reverse=True)
        if mode == "date_old":
            return sorted(paths, key=mt)
        if mode == "size":
            return sorted(paths, key=lambda p: os.path.getsize(p) if os.path.exists(p) else 0, reverse=True)
        if mode == "type":
            return sorted(paths, key=lambda p: (os.path.splitext(p)[1].lower(), natural_key(os.path.basename(p))))
        return sorted(paths, key=lambda p: natural_key(os.path.basename(p)))

    def set_sort(self, mode):
        self.cfg["sort"] = mode
        self.sort_var.set(mode)
        if not self.files:
            return
        cur = self.path
        self.files = self._sorted(self.files)
        if cur in self.files:
            self.index = self.files.index(cur)
        self._rebuild_strip()
        self.render()
        self.update_status()
        self.flash(f"정렬: {dict(self.SORTS)[mode]}")

    # ---------- 붙여넣기 ----------
    def paste_image(self):
        try:
            from PIL import ImageGrab
            data = ImageGrab.grabclipboard()
        except Exception:
            data = None
        if isinstance(data, list):  # 탐색기에서 복사한 파일
            imgs = [p for p in data if os.path.splitext(p)[1].lower() in EXTS]
            if len(imgs) > 1:
                return self.open_files(imgs)
            if imgs:
                return self.open_path(imgs[0])
        if not isinstance(data, Image.Image):
            return self.flash("클립보드에 이미지가 없습니다")
        if not self.confirm_discard():
            return
        self._ensure_single()
        self.files, self.index, self.path = [], -1, None
        self.meta = {"format": "클립보드", "orig_size": data.size, "orig_mode": data.mode}
        self.img = normalize(data)
        self.undo.clear(); self.redo.clear()
        self.dirty = True
        self.fit = True
        self.crop_mode, self.crop_rect = False, None
        self._rebuild_strip()
        self.render()
        self.update_status()
        self.flash("붙여넣었습니다 — Ctrl+S 로 파일로 저장하세요", 3000)

    # ---------- 미리보기 (대화상자에서 사용) ----------
    def set_preview(self, im, scale=None, grid=False):
        self.preview_src = im
        self.preview_scale = scale
        self.grid_overlay = grid
        self.fit = True
        self.render()

    def clear_preview(self):
        self.preview_src, self.preview_scale, self.grid_overlay = None, None, False
        self.render()

    # ---------- 추가 기능 ----------
    def print_images(self):
        extras.print_images(self)

    def decorate_menu(self):
        b = self.tool_buttons["decorate"]
        m = tk.Menu(self.root, tearoff=0)
        self._fill_decorate(m)
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _fill_decorate(self, m):
        A = self._add
        A(m, "글자 넣기...", lambda: extras.text_dialog(self), "Ctrl+T", "text")
        A(m, "모자이크 (영역 가리기)", self.mosaic_mode, "M", "mosaic")
        A(m, "흐리게 (영역)", self.blur_mode, None, "effects")
        A(m, "테두리 · 액자...", lambda: extras.frame_dialog(self), None, "frame")
        A(m, "수평 맞추기 · 자유 회전...", lambda: extras.straighten_dialog(self), None, "level")

    def open_path(self, p):
        if not self.confirm_discard():
            return
        p = os.path.abspath(p)
        if os.path.isdir(p):
            folder, target = p, None
        else:
            folder, target = os.path.dirname(p), os.path.normcase(p)
        files = self._scan(folder)
        if target and not any(os.path.normcase(f) == target for f in files):
            files.append(p)
        self.files = files
        self.cfg["last_dir"] = folder
        idx = 0
        if target:
            idx = next(i for i, f in enumerate(files) if os.path.normcase(f) == target)
        self._rebuild_strip()
        self.grid_top = 0
        self._grid_dirs = (None, [])
        self.grid_dir_sel = None
        self._tree_reveal(folder)
        if files:
            self.load(idx, ask=False)
        else:
            self.img = None
            self.path = None
            self.render()
            self.update_status("이미지가 없는 폴더입니다")

    def load(self, idx, ask=True):
        if not self.files:
            return
        if ask and not self.confirm_discard():
            return
        idx = max(0, min(idx, len(self.files) - 1))
        self.index = idx
        self.path = self.files[idx]
        self.crop_mode, self.crop_rect = False, None
        self.preview_src = None
        try:
            with Image.open(self.path) as im:
                im.load()
                fmt = im.format
                icc = im.info.get("icc_profile")
                im2 = ImageOps.exif_transpose(im)
                exif = im2.getexif()
                self.meta = {"format": fmt, "icc": icc, "exif": exif,
                             "orig_size": im.size, "orig_mode": im.mode}
                self.img = normalize(im2)
        except Exception as ex:
            self.img = None
            self.meta = {}
            self.render()
            self.update_status(f"열 수 없음: {os.path.basename(self.path)} — {ex}")
            self._highlight_thumb()
            return
        self.undo.clear(); self.redo.clear()
        self.dirty = False
        self.fit = True
        self.render()
        self.update_status()
        self._highlight_thumb()

    def _page_start(self, idx=None):
        n = self.view_n
        idx = self.index if idx is None else idx
        return (max(0, idx) // n) * n

    def next(self):
        if not self.files:
            return
        if self.show_tree:
            return self._grid_move(1)
        if self.view_n > 1:  # 여러 장 보기: 다음 묶음으로
            t = self._page_start() + self.view_n
            if t < len(self.files):
                self.load(t)
            else:
                self.flash("마지막 묶음입니다")
            return
        if self.index < len(self.files) - 1:
            self.load(self.index + 1)
        else:
            self.flash("마지막 이미지입니다")

    def prev(self):
        if not self.files:
            return
        if self.show_tree:
            return self._grid_move(-1)
        if self.view_n > 1:
            t = self._page_start() - self.view_n
            if t >= 0:
                self.load(t)
            else:
                self.flash("첫 번째 묶음입니다")
            return
        if self.index > 0:
            self.load(self.index - 1)
        else:
            self.flash("첫 번째 이미지입니다")

    def open_files(self, paths):
        """여러 파일을 끌어다 놓으면 그 파일들만 목록으로 연다."""
        if not self.confirm_discard():
            return
        self.files = self._sorted([os.path.abspath(p) for p in paths])
        self.cfg["last_dir"] = os.path.dirname(self.files[0])
        self._rebuild_strip()
        self.load(0, ask=False)
        self.flash(f"{len(self.files)}개 파일을 열었습니다", 2500)

    def _on_drop_in(self, files):
        if not self._dragging_out:  # 포토뷰에서 끌어낸 사진을 자기 창에 놓은 것은 무시
            self._drops.append(files)

    # ---------- 다른 프로그램으로 끌어다 놓기 ----------
    def _drag_paths(self, idxs):
        """끌어낼 파일 경로. 편집 중이거나 파일이 없는(붙여넣은) 사진은 지금 모습을 PNG 로 만들어 넘긴다."""
        out = []
        for i in idxs:
            if i is None or not (0 <= i < len(self.files)):
                continue
            if i == self.index and self.dirty and self.img is not None:
                out.append(self._export_current())
            else:
                out.append(self.files[i])
        if not out and self.img is not None:
            out.append(self._export_current())
        return [p for p in out if p]

    def _export_current(self):
        try:
            d = os.path.join(extras._workdir("drag"), str(int(time.time() * 1000)))
            os.makedirs(d, exist_ok=True)
            name = os.path.splitext(os.path.basename(self.path))[0] if self.path else "붙여넣은 이미지"
            p = os.path.join(d, name + ".png")
            self.img.save(p)
            return p
        except Exception:
            return None

    def _drag_out(self, idxs):
        self._drag = None
        self.canvas.configure(cursor="arrow")
        if not dragout:
            return self.flash("끌어다 놓기를 쓸 수 없습니다 (pywin32 필요)")
        paths = self._drag_paths(idxs)
        if not paths:
            return
        self._dragging_out = True
        try:
            eff = dragout.drag_files(paths)
        except Exception as ex:
            eff = 0
            self.flash(f"끌어다 놓기 실패: {ex}")
        finally:
            self.root.after(300, lambda: setattr(self, "_dragging_out", False))
        if eff:
            self.flash(f"{len(paths)}개 파일을 넘겼습니다" if len(paths) > 1 else "파일을 넘겼습니다")

    def _handle_drops(self):
        if not self._drops:
            return
        paths = self._drops.pop(0)
        self._drops.clear()
        try:
            self.root.deiconify(); self.root.lift(); self.root.focus_force()
        except tk.TclError:
            pass
        dirs = [p for p in paths if os.path.isdir(p)]
        imgs = [p for p in paths if os.path.isfile(p) and os.path.splitext(p)[1].lower() in EXTS]
        if len(imgs) > 1:
            self.open_files(imgs)
        elif imgs:
            self.open_path(imgs[0])
        elif dirs:
            self.open_path(dirs[0])
        else:
            self.flash("열 수 있는 이미지가 아닙니다")

    # ---------- 보기 방식 (1 / 2 / 4장) ----------
    def set_view(self, n):
        if n == self.view_n:
            return
        if self.crop_mode:
            self.crop_mode, self.crop_rect = False, None
            self.canvas.configure(cursor="arrow")
        self.view_n = n
        self.cfg["view_n"] = n
        self.fit = True
        self.render()
        self.flash({1: "한 장 보기", 2: "두 장 보기 — 클릭으로 선택, 더블클릭으로 크게",
                    4: "네 장 보기 — 클릭으로 선택, 더블클릭으로 크게"}[n], 2200)

    def _ensure_single(self):
        if self.view_n > 1:
            self.set_view(1)

    def goto(self, i):
        if self.files:
            self.load(i)

    def confirm_discard(self):
        if not (self.dirty and self.img is not None):
            return True
        self.stop_slideshow()
        ans = messagebox.askyesnocancel(APP_NAME, f"'{os.path.basename(self.path)}' 의 변경 내용을 저장할까요?")
        if ans is None:
            return False
        if ans:
            return self.save()
        return True

    # ---------- 렌더링 ----------
    def render(self, later=False):
        if later:
            if self._render_job:
                self.root.after_cancel(self._render_job)
            self._render_job = self.root.after(15, self.render)
            return
        self._render_job = None
        c = self.canvas
        c.delete("all")
        cw, ch = max(1, c.winfo_width()), max(1, c.winfo_height())
        if self.show_tree:
            return self._render_grid(cw, ch)
        if self.view_n > 1 and self.files:
            return self._render_multi(cw, ch)
        self._sync_selbar()
        if self.img is None:
            c.create_text(cw // 2, ch // 2 - 14, text=APP_NAME, fill=FG, font=("Malgun Gothic", 22, "bold"))
            c.create_text(cw // 2, ch // 2 + 22, fill=FG_DIM, font=("Malgun Gothic", 11),
                          text="사진을 이 창으로 끌어다 놓거나, Ctrl+O 로 여세요  ·  Ctrl+V 로 붙여넣기")
            return
        iw, ih = self.img.size
        if self.preview_src is not None and self.preview_scale and not self.compare:
            iw = max(1, round(self.preview_src.width / self.preview_scale))
            ih = max(1, round(self.preview_src.height / self.preview_scale))
        if self.fit:
            self.zoom = min(cw / iw, ch / ih, 1.0)
            self.ox, self.oy = (cw - iw * self.zoom) / 2, (ch - ih * self.zoom) / 2
        z = self.zoom
        dw, dh = iw * z, ih * z
        if dw <= cw:
            self.ox = (cw - dw) / 2
        else:
            self.ox = min(0, max(cw - dw, self.ox))
        if dh <= ch:
            self.oy = (ch - dh) / 2
        else:
            self.oy = min(0, max(ch - dh, self.oy))

        x0, y0 = max(0.0, -self.ox / z), max(0.0, -self.oy / z)
        x1, y1 = min(iw, (cw - self.ox) / z), min(ih, (ch - self.oy) / z)
        if x1 <= x0 or y1 <= y0:
            return
        src = self.img
        if self.compare and self.undo:
            src = self.undo[-1][0]
        elif self.preview_src is not None:
            src = self.preview_src
        fx, fy = src.width / iw, src.height / ih
        box = (x0 * fx, y0 * fy, x1 * fx, y1 * fy)
        tw, th = max(1, round((x1 - x0) * z)), max(1, round((y1 - y0) * z))
        scale = tw / max(1e-6, box[2] - box[0])
        if scale >= 2.5:
            rs = Image.NEAREST
        elif scale >= 1:
            rs = Image.BILINEAR
        else:
            rs = Image.BILINEAR if self._dragging() else Image.LANCZOS
        try:
            region = src.resize((tw, th), rs, box=box, reducing_gap=None if scale >= 1 else 2.0)
        except Exception:
            region = src.crop(tuple(int(v) for v in box)).resize((tw, th))
        if region.mode == "RGBA":
            bg = checker(tw, th)
            bg.alpha_composite(region)
            region = bg.convert("RGB")
        self._tk_img = ImageTk.PhotoImage(region)
        px, py = self.ox + x0 * z, self.oy + y0 * z
        c.create_image(round(px), round(py), image=self._tk_img, anchor="nw")

        if self.grid_overlay:
            gx0, gy0, gx1, gy1 = self.ox, self.oy, self.ox + dw, self.oy + dh
            for k in range(1, 8):
                x, y = gx0 + (gx1 - gx0) * k / 8, gy0 + (gy1 - gy0) * k / 8
                c.create_line(x, gy0, x, gy1, fill="white", width=1, dash=(4, 4))
                c.create_line(gx0, y, gx1, y, fill="white", width=1, dash=(4, 4))
        if self.compare and self.undo:
            c.create_text(14, 14, anchor="nw", text="◀ 편집 전", fill=ACCENT,
                          font=("Malgun Gothic", 12, "bold"))
        if self.crop_mode:
            self._draw_crop()
        self._update_zoom_label()

    def _pane_image(self, path, w, h):
        """여러 장 보기용: 칸 크기에 맞게 빠르게 줄여 읽은 이미지 (캐시)"""
        try:
            key = (path, os.path.getmtime(path))
        except OSError:
            return None
        hit = self._pane_cache.get(key)
        if hit is not None:
            fw, fh = hit.info["_full"]
            if hit.width >= min(w, fw) * 0.85 or hit.height >= min(h, fh) * 0.85:
                self._pane_cache.move_to_end(key)
                return hit
        try:
            with Image.open(path) as im:
                full = im.size  # 원본 크기 (draft 전에 읽음)
                im.draft("RGB", (int(w), int(h)))
                im = ImageOps.exif_transpose(im)
                if (im.width > im.height) != (full[0] > full[1]):
                    full = full[::-1]
                im = normalize(im)
                im.thumbnail((max(64, int(w)), max(64, int(h))), Image.LANCZOS)
                im.info["_full"] = full
        except Exception:
            return None
        self._pane_cache[key] = im
        while len(self._pane_cache) > 24:
            self._pane_cache.popitem(last=False)
        return im

    def _fit_into(self, im, w, h):
        z = min(w / im.width, h / im.height, 1.0)
        tw, th = max(1, round(im.width * z)), max(1, round(im.height * z))
        key = (id(im), tw, th)
        hit = self._proxy_cache.get(key)
        if hit is not None and hit[0] is im:
            return hit[1]
        out = im if (tw, th) == im.size else im.resize((tw, th), Image.LANCZOS, reducing_gap=2.0)
        self._proxy_cache[key] = (im, out)
        while len(self._proxy_cache) > 12:
            self._proxy_cache.popitem(last=False)
        return out

    def _render_multi(self, cw, ch):
        c = self.canvas
        n = self.view_n
        cols, rows = (2, 1) if n == 2 else (2, 2)
        gap = 6
        cellw = (cw - gap * (cols + 1)) / cols
        cellh = (ch - gap * (rows + 1)) / rows
        start = self._page_start()
        self._cells, self._tk_multi = [], []
        for k in range(n):
            i = start + k
            x0 = gap + (k % cols) * (cellw + gap)
            y0 = gap + (k // cols) * (cellh + gap)
            x1, y1 = x0 + cellw, y0 + cellh
            self._cells.append((i, x0, y0, x1, y1))
            if i >= len(self.files):
                c.create_rectangle(x0, y0, x1, y1, fill="#ebe7f3", outline="")
                continue
            c.create_rectangle(x0, y0, x1, y1, fill="#e4dfee", outline="")
            if i == self.index and self.img is not None:
                im = self.img
                if self.compare and self.undo:
                    im = self.undo[-1][0]
                elif self.preview_src is not None:
                    im = self.preview_src
            else:
                im = self._pane_image(self.files[i], cellw, cellh)
            if im is None:
                c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="열 수 없음", fill=FG_DIM)
            else:
                disp = self._fit_into(im, cellw - 4, cellh - 26)
                if disp.mode == "RGBA":
                    bg = checker(disp.width, disp.height)
                    bg.alpha_composite(disp)
                    disp = bg.convert("RGB")
                ph = ImageTk.PhotoImage(disp)
                self._tk_multi.append(ph)
                c.create_image((x0 + x1) / 2, (y0 + y1 - 22) / 2 + 1, image=ph)
            # 파일 이름 띠
            name = os.path.basename(self.files[i])
            sel = i == self.index
            c.create_rectangle(x0, y1 - 22, x1, y1, fill=ACCENT if sel else "#f7f5fb", outline="")
            star = " ✱" if sel and self.dirty else ""
            c.create_text(x0 + 8, y1 - 11, anchor="w", text=f"{i + 1}. {name}{star}",
                          fill="white" if sel else FG_DIM, font=("Malgun Gothic", 9))
            if sel:
                c.create_rectangle(x0 + 1, y0 + 1, x1 - 1, y1 - 1, outline=ACCENT, width=3)
        if self.compare and self.undo:
            c.create_text(14, 14, anchor="nw", text="◀ 편집 전", fill=ACCENT,
                          font=("Malgun Gothic", 12, "bold"))
        self.update_status()

    def _cell_at(self, x, y):
        for i, x0, y0, x1, y1 in self._cells:
            if x0 <= x <= x1 and y0 <= y <= y1 and i < len(self.files):
                return i
        return None

    def _fits(self):
        if self.img is None:
            return False
        c = self.canvas
        return (self.img.width * self.zoom <= c.winfo_width() + 1
                and self.img.height * self.zoom <= c.winfo_height() + 1)

    def _dragging(self):
        return self._drag is not None and self._drag[0] == "pan"

    def _img_to_canvas(self, x, y):
        return self.ox + x * self.zoom, self.oy + y * self.zoom

    def _canvas_to_img(self, x, y, clamp=True):
        ix, iy = (x - self.ox) / self.zoom, (y - self.oy) / self.zoom
        if clamp and self.img is not None:
            ix = max(0, min(self.img.width, ix))
            iy = max(0, min(self.img.height, iy))
        return ix, iy

    def _draw_crop(self):
        c = self.canvas
        cw, ch = c.winfo_width(), c.winfo_height()
        if not self.crop_rect:
            what = {"crop": "자를 영역", "mosaic": "모자이크할 영역", "blur": "흐리게 할 영역",
                    "select": "복사 · 저장할 영역"}[self.sel_purpose]
            c.create_text(cw // 2, 64, text=f"드래그해서 {what}을 선택하세요 · Enter 적용 · Esc 끝내기",
                          fill=HILITE, font=("Malgun Gothic", 11, "bold"))
            return
        x0, y0, x1, y1 = self.crop_rect
        a, b = self._img_to_canvas(min(x0, x1), min(y0, y1))
        d, e = self._img_to_canvas(max(x0, x1), max(y0, y1))
        if self.sel_purpose in ("crop", "select"):
            sh = dict(fill="black", stipple="gray50", outline="")
            c.create_rectangle(0, 0, cw, b, **sh)
            c.create_rectangle(0, e, cw, ch, **sh)
            c.create_rectangle(0, b, a, e, **sh)
            c.create_rectangle(d, b, cw, e, **sh)
        else:
            c.create_rectangle(a, b, d, e, fill=HILITE, stipple="gray25", outline="")
        c.create_rectangle(a, b, d, e, outline="#ffd36b", width=2)
        for t in ((1 / 3, 2 / 3) if self.sel_purpose == "crop" else ()):
            c.create_line(a + (d - a) * t, b, a + (d - a) * t, e, fill="#ffd36b", dash=(3, 4))
            c.create_line(a, b + (e - b) * t, d, b + (e - b) * t, fill="#ffd36b", dash=(3, 4))
        w, h = round(abs(x1 - x0)), round(abs(y1 - y0))
        c.create_text(a + 6, b - 4 if b > 20 else b + 16, anchor="sw" if b > 20 else "nw",
                      text=(f"원본 {w} × {h}  ·  화면 {round(w * self.zoom)} × {round(h * self.zoom)}"
                            if self.sel_purpose == "select" else f"{w} × {h}  (Enter 적용)"), fill=HILITE, font=("Malgun Gothic", 10, "bold"))

    # ---------- 마우스 ----------
    def _wheel(self, e):
        if self.show_tree:
            return self._grid_scroll(-e.delta)
        if self.view_n > 1:
            self.prev() if e.delta > 0 else self.next()
            return
        if self.img is None:
            return
        if e.state & 0x4:  # Ctrl + 휠 = 확대/축소 (커서 기준)
            self.zoom_by(1.2 if e.delta > 0 else 1 / 1.2, e.x, e.y)
        else:              # 휠 = 이전/다음 이미지 (알씨 방식)
            self.prev() if e.delta > 0 else self.next()

    def _double(self, e):
        if self.show_tree:  # 모아보기에서 더블클릭 = 폴더 열기 / 그 사진 크게 보기
            hit = self._grid_hit(e.x, e.y)
            if hit and hit[0] == "dir":
                return self._grid_open_dir(hit[1])
            i = hit[1] if hit else None
            if i is not None and i != self.index:
                self.load(i)
            if self.img is not None or i is not None:
                self.toggle_tree()
            return
        if self.view_n > 1:  # 여러 장 보기에서 더블클릭 = 그 사진 크게
            i = self._cell_at(e.x, e.y)
            if i is not None:
                if i != self.index:
                    self.load(i)
                self.set_view(1)
            return
        if self.crop_mode:
            return
        self.toggle_tree()  # 더블클릭 = 폴더 트리 보이기/숨기기

    def _press(self, e):
        self.canvas.focus_set()
        if self.show_tree:
            hit = self._grid_hit(e.x, e.y)
            if hit and hit[0] == "dir":
                self.grid_dir_sel = hit[1]
                self._drag = None
                self.render()
                return
            i = hit[1] if hit else None
            if i is not None and self.grid_dir_sel is not None:
                self.grid_dir_sel = None
                if i == self.index:
                    self.render()
            if i is not None and i != self.index:
                self.load(i)
            self._drag = ("out", e.x, e.y, i) if i is not None else None
            return
        if self.view_n > 1:
            i = self._cell_at(e.x, e.y)
            if i is not None and i != self.index:
                self.load(i)
            self._drag = ("out", e.x, e.y, i) if i is not None else None
            return
        if self.img is None:
            return
        if not self.crop_mode and e.state & 0x5:  # Ctrl/Shift + 드래그 = 영역 선택 (복사 · 저장)
            self._start_select()
        if self.crop_mode:
            ix, iy = self._canvas_to_img(e.x, e.y)
            self.crop_rect = [ix, iy, ix, iy]
            self._drag = ("crop",)
        elif self._fits():  # 사진이 창 안에 다 보이면: 끌어서 다른 프로그램에 놓기
            self._drag = ("out", e.x, e.y, self.index if self.files else None)
        else:
            self._drag = ("pan", e.x, e.y, self.ox, self.oy)
            self.canvas.configure(cursor="fleur")

    def _motion(self, e):
        if not self._drag:
            return
        if self._drag[0] == "out":
            _, sx, sy, i = self._drag
            if abs(e.x - sx) + abs(e.y - sy) > 10:
                self._drag_out([i])
            return
        if self._drag[0] == "pan" and not (0 <= e.x < self.canvas.winfo_width()
                                           and 0 <= e.y < self.canvas.winfo_height()):
            # 확대해서 움직이다가 창 밖으로 나가면 다른 프로그램으로 끌어 놓기
            return self._drag_out([self.index if self.files else None])
        if self._drag[0] == "crop":
            ix, iy = self._canvas_to_img(e.x, e.y)
            self.crop_rect[2], self.crop_rect[3] = ix, iy
            self._constrain_ratio()
            self.render()
        else:
            _, sx, sy, ox, oy = self._drag
            if self.fit:
                self.fit = False
            self.ox, self.oy = ox + e.x - sx, oy + e.y - sy
            self.render()

    def _release(self, e):
        was_pan = self._dragging()
        self._drag = None
        self.canvas.configure(cursor="crosshair" if self.crop_mode else "arrow")
        if self.crop_mode and self.crop_rect:
            x0, y0, x1, y1 = self.crop_rect
            if abs(x1 - x0) < 2 or abs(y1 - y0) < 2:
                self.crop_rect = None
            self.render()
        elif was_pan:
            self.render()  # 고품질로 다시 그리기

    def _context_menu(self, e):
        if self.img is None:
            return
        m = tk.Menu(self.root, tearoff=0)
        A = self._add
        A(m, "업스케일 (해상도 높이기)...", self.upscale_dialog, "U", "upscale")
        m.add_separator()
        A(m, "보정...", self.adjust_dialog, "Ctrl+E", "adjust")
        fm = tk.Menu(m, tearoff=0)
        self._fill_filters(fm)
        m.add_cascade(label="효과", menu=fm, image=self.ic_menu["effects"], compound="left")
        dm = tk.Menu(m, tearoff=0)
        self._fill_decorate(dm)
        m.add_cascade(label="꾸미기", menu=dm, image=self.ic_menu["decorate"], compound="left")
        A(m, "자르기", self.toggle_crop, "C", "crop")
        A(m, "영역 선택 → 복사 · 저장", lambda: (self._start_select(), self.render()), "Ctrl+드래그", "crop")
        A(m, "전체 선택", self.select_all, "Ctrl+A", "crop")
        A(m, "크기 변경...", self.resize_dialog, "Ctrl+R", "resize")
        A(m, "왼쪽으로 회전", self.rotate_left, "L", "rot_l")
        A(m, "오른쪽으로 회전", self.rotate_right, "R", "rot_r")
        m.add_separator()
        A(m, "이미지 복사", self.copy_image, "Ctrl+C", "copy")
        A(m, "다른 이름으로 저장...", self.save_as, "Ctrl+Shift+S", "save_as")
        A(m, "인쇄...", self.print_images, "Ctrl+P", "print")
        A(m, "바탕화면 배경으로 설정", lambda: extras.set_wallpaper(self), None, "wallpaper")
        A(m, "다른 앱으로 열기...", lambda: extras.open_with(self), None, "openwith")
        A(m, "탐색기에서 보기", self.reveal, None, "reveal")
        A(m, "파일 정보", self.info_dialog, "I", "info")
        m.add_separator()
        A(m, "휴지통으로 삭제", self.delete_file, "Delete", "delete")
        m.tk_popup(e.x_root, e.y_root)

    def _compare_on(self, e):
        if self.undo and not self.compare:
            self.compare = True
            self.render()

    def _compare_off(self, e):
        if self.compare:
            self.compare = False
            self.render()

    # ---------- 확대/축소 ----------
    def zoom_by(self, f, cx=None, cy=None):
        if self.img is None:
            return
        if self.view_n > 1:  # 확대/축소는 한 장 보기에서
            self._ensure_single()
            self.root.update_idletasks()
            cx = cy = None
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cx is None:
            cx, cy = cw / 2, ch / 2
        nz = max(0.01, min(40.0, self.zoom * f))
        self.ox = cx - (cx - self.ox) * nz / self.zoom
        self.oy = cy - (cy - self.oy) * nz / self.zoom
        self.zoom, self.fit = nz, False
        self.render()

    def zoom_fit(self):
        self._ensure_single()
        self.fit = True
        self.render()

    def zoom_100(self):
        if self.img is None:
            return
        self._ensure_single()
        self.render()
        self.zoom_by(1.0 / self.zoom)

    def _update_zoom_label(self):
        self.update_status()

    # ---------- 상태 ----------
    def update_status(self, msg=None):
        if msg:
            self.st_left.configure(text=msg)
        elif self.img is not None and self.path:
            name = os.path.basename(self.path)
            try:
                fs = human_size(os.path.getsize(self.path))
            except OSError:
                fs = "-"
            star = " ✱수정됨" if self.dirty else ""
            self.st_left.configure(
                text=f"{name}{star}    {self.img.width} × {self.img.height}    {fs}    {self.meta.get('format') or ''}")
            if self.view_n > 1:
                s = self._page_start()
                e = min(len(self.files), s + self.view_n)
                t = f"{'두' if self.view_n == 2 else '네'} 장 보기    {s + 1}–{e} / {len(self.files)}"
            else:
                t = f"{self.index + 1} / {len(self.files)}    {self.zoom * 100:.0f}%"
                if self.fit:
                    t += " (맞춤)"
            self.st_right.configure(text=t)
        elif self.img is not None:
            self.st_left.configure(text=f"붙여넣은 이미지 ✱저장 안 됨    {self.img.width} × {self.img.height}")
            self.st_right.configure(text=f"{self.zoom * 100:.0f}%" + (" (맞춤)" if self.fit else ""))
        else:
            self.st_left.configure(text="")
            self.st_right.configure(text="")
        self._update_tool_states()
        title = APP_NAME
        if self.path:
            title = f"{'*' if self.dirty else ''}{os.path.basename(self.path)} - {APP_NAME}"
        elif self.img is not None:
            title = f"*붙여넣은 이미지 - {APP_NAME}"
        self.root.title(title)

    def flash(self, msg, ms=1600):
        self.st_left.configure(text=msg)
        self.root.after(ms, lambda: self.update_status())

    # ---------- 편집 공통 ----------
    def apply_edit(self, fn, label="편집", new_img=None):
        if self.img is None:
            return False
        self.stop_slideshow()
        try:
            self.root.configure(cursor="watch"); self.root.update_idletasks()
            out = new_img if new_img is not None else fn(self.img)
        except Exception as ex:
            messagebox.showerror(APP_NAME, f"{label} 실패:\n{ex}")
            return False
        finally:
            self.root.configure(cursor="")
        self.undo.append((self.img, label))
        if len(self.undo) > UNDO_LIMIT:
            self.undo.pop(0)
        self.redo.clear()
        self.img = normalize(out)
        self.dirty = True
        self.preview_src = None
        self.fit = True
        self.render()
        self.flash(f"{label} 완료  (Ctrl+Z 취소 · B 키 누르고 있으면 편집 전 비교)", 2500)
        return True

    def do_undo(self):
        if not self.undo:
            return self.flash("실행 취소할 내용이 없습니다")
        im, label = self.undo.pop()
        self.redo.append((self.img, label))
        self.img = im
        self.dirty = bool(self.undo)
        self.fit = True
        self.render()
        self.flash(f"실행 취소: {label}")

    def do_redo(self):
        if not self.redo:
            return self.flash("다시 실행할 내용이 없습니다")
        im, label = self.redo.pop()
        self.undo.append((self.img, label))
        self.img = im
        self.dirty = True
        self.fit = True
        self.render()
        self.flash(f"다시 실행: {label}")

    def rotate_left(self):
        self.apply_edit(lambda im: im.transpose(Image.ROTATE_90), "왼쪽 회전")

    def rotate_right(self):
        self.apply_edit(lambda im: im.transpose(Image.ROTATE_270), "오른쪽 회전")

    def flip_h(self):
        self.apply_edit(lambda im: im.transpose(Image.FLIP_LEFT_RIGHT), "좌우 반전")

    def flip_v(self):
        self.apply_edit(lambda im: im.transpose(Image.FLIP_TOP_BOTTOM), "상하 반전")

    def copy_image(self):
        if self.img is None:
            return
        if self.crop_mode and self.sel_purpose == "select" and self.crop_rect:
            return self.sel_copy(visible=False)
        try:
            copy_to_clipboard(self.img)
            self.flash("클립보드에 복사했습니다")
        except Exception as ex:
            messagebox.showerror(APP_NAME, f"복사 실패: {ex}")

    # ---------- 자르기 ----------
    def toggle_crop(self, purpose="crop"):
        if self.img is None:
            return
        self._ensure_single()
        if self.crop_mode and self.sel_purpose != purpose:
            self.crop_mode = False  # 다른 선택 모드에서 바로 전환
        self.sel_purpose = purpose
        self.crop_mode = not self.crop_mode
        self.crop_rect = None
        self.canvas.configure(cursor="crosshair" if self.crop_mode else "arrow")
        self._selbar_built_for = None
        self.render()

    def mosaic_mode(self):
        self.toggle_crop("mosaic")

    def blur_mode(self):
        self.toggle_crop("blur")

    def _apply_selection(self):
        if not (self.crop_mode and self.crop_rect):
            return self.flash("먼저 마우스로 영역을 드래그하세요")
        x0, y0, x1, y1 = self.crop_rect
        box = (round(min(x0, x1)), round(min(y0, y1)), round(max(x0, x1)), round(max(y0, y1)))
        purpose = self.sel_purpose
        if purpose == "select":  # Enter = 원본 크기로 복사 (선택은 그대로 둔다)
            return self.sel_copy(visible=False)
        self.crop_rect = None
        if purpose == "crop":
            self.crop_mode = False
            self.canvas.configure(cursor="arrow")
            self.apply_edit(lambda im: im.crop(box), "자르기")
        elif purpose == "mosaic":  # 여러 곳을 이어서 가릴 수 있게 모드 유지
            self.apply_edit(lambda im: extras.mosaic(im, box), "모자이크")
        else:
            self.apply_edit(lambda im: extras.blur_area(im, box), "흐리게")

    # ---------- 영역 선택 → 복사 · 저장 ----------
    def _start_select(self):
        if self.img is None or self.show_tree:
            return False
        self._ensure_single()
        self.sel_purpose = "select"
        self.crop_mode = True
        self.crop_rect = None
        self.canvas.configure(cursor="crosshair")
        self._selbar_built_for = None
        return True

    def select_all(self):
        """Ctrl+A: 사진 전체 선택"""
        if self.img is None or self.show_tree:
            return
        if not (self.crop_mode and self.sel_purpose == "select"):
            if self.crop_mode:
                self.crop_mode = False
            self._start_select()
        self.crop_rect = [0, 0, self.img.width, self.img.height]
        self.render()
        return "break"

    def _sel_image(self, visible):
        """선택 영역 이미지. visible=True 면 지금 화면에 보이는 크기(배율)로"""
        if self.img is None:
            return None
        if self.crop_mode and self.sel_purpose == "select" and self.crop_rect:
            x0, y0, x1, y1 = self.crop_rect
            box = (round(min(x0, x1)), round(min(y0, y1)), round(max(x0, x1)), round(max(y0, y1)))
        else:
            box = (0, 0, self.img.width, self.img.height)
        if box[2] - box[0] < 1 or box[3] - box[1] < 1:
            return None
        im = self.img.crop(box)
        if visible:
            w = max(1, round(im.width * self.zoom))
            h = max(1, round(im.height * self.zoom))
            if (w, h) != im.size:
                im = im.resize((w, h), Image.LANCZOS)
        return im

    def sel_copy(self, visible=False):
        im = self._sel_image(visible)
        if im is None:
            return self.flash("먼저 영역을 드래그하거나 Ctrl+A 로 전체를 선택하세요")
        try:
            copy_to_clipboard(im)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"복사 실패: {ex}")
        kind = "보이는 크기" if visible else "원본 크기"
        self.flash(f"{kind}로 복사했습니다  ({im.width} × {im.height})", 2500)

    def sel_save(self, visible=False):
        im = self._sel_image(visible)
        if im is None:
            return self.flash("먼저 영역을 드래그하거나 Ctrl+A 로 전체를 선택하세요")
        base = os.path.splitext(os.path.basename(self.path or "image.png"))[0]
        suggest = f"{base}_{'화면' if visible else '원본'}_{im.width}x{im.height}.png"
        types = [("PNG", "*.png"), ("JPEG", "*.jpg"), ("WebP", "*.webp"), ("BMP", "*.bmp"),
                 ("TIFF", "*.tif"), ("모든 파일", "*.*")]
        p = filedialog.asksaveasfilename(title=f"선택 영역 저장 ({'보이는' if visible else '원본'} 크기)",
                                         initialfile=suggest, defaultextension=".png", filetypes=types,
                                         initialdir=os.path.dirname(self.path) if self.path else None)
        if not p:
            return
        try:
            self._write(p, img=im)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"저장 실패: {ex}")
        self.flash(f"저장했습니다: {os.path.basename(p)}  ({im.width} × {im.height})", 3000)

    def _end_selection(self):
        self.crop_mode, self.crop_rect = False, None
        self.canvas.configure(cursor="arrow")
        self.render()

    def _constrain_ratio(self):
        r = self.crop_ratio
        if not r or self.sel_purpose != "crop" or not self.crop_rect or self.img is None:
            return
        x0, y0, x1, y1 = self.crop_rect
        dx, dy = x1 - x0, y1 - y0
        w, h = abs(dx), abs(dy)
        if h == 0 or w / max(h, 1e-6) > r:
            w = h * r
        else:
            h = w / r
        sx, sy = (1 if dx >= 0 else -1), (1 if dy >= 0 else -1)
        lim_w = (self.img.width - x0) if sx > 0 else x0
        lim_h = (self.img.height - y0) if sy > 0 else y0
        z = min(1.0, lim_w / w if w else 1.0, lim_h / h if h else 1.0)
        w, h = w * z, h * z
        self.crop_rect[2], self.crop_rect[3] = x0 + sx * w, y0 + sy * h

    def _set_ratio(self, r):
        self.crop_ratio = r
        if r and self.img is not None and self.crop_mode and not self.crop_rect:
            # 아직 선택이 없으면 가운데에 그 비율로 크게 잡아 준다
            W, H = self.img.size
            w = min(W, H * r) * 0.9
            h = w / r
            self.crop_rect = [(W - w) / 2, (H - h) / 2, (W + w) / 2, (H + h) / 2]
        self._constrain_ratio()
        self._selbar_built_for = None
        self.render()

    def _sync_selbar(self):
        """선택 모드일 때 사진 위쪽에 떠 있는 작은 도구 막대"""
        want = self.crop_mode and self.img is not None and not self.fullscreen
        key = (self.sel_purpose, self.crop_ratio) if want else None
        if key == getattr(self, "_selbar_built_for", None) and (self._selbar is not None) == want:
            return
        if self._selbar is not None:
            self._selbar.destroy()
            self._selbar = None
        self._selbar_built_for = key
        if not want:
            return
        bar = tk.Frame(self.canvas, bg=PANEL, padx=8, pady=6, highlightthickness=1,
                       highlightbackground=PANEL2)
        title = {"crop": "✂ 자르기", "mosaic": "▦ 모자이크", "blur": "◌ 흐리게",
                 "select": "⬚ 영역 선택"}[self.sel_purpose]
        tk.Label(bar, text=title, bg=PANEL, fg=FG, font=("Malgun Gothic", 10, "bold")).pack(side="left", padx=(2, 10))

        def chip(text, cmd, on=False, accent=False):
            bg = ACCENT if (on or accent) else PANEL2
            l = tk.Label(bar, text=text, bg=bg, fg="white" if (on or accent) else FG, padx=10, pady=3,
                         font=("Malgun Gothic", 9, "bold"), cursor="hand2")
            l.pack(side="left", padx=2)
            l.bind("<Button-1>", lambda e: cmd())
        if self.sel_purpose == "crop":
            for t, r in (("자유", None), ("1:1", 1.0), ("4:3", 4 / 3), ("3:4", 3 / 4), ("3:2", 1.5),
                         ("16:9", 16 / 9), ("9:16", 9 / 16)):
                chip(t, lambda r=r: self._set_ratio(r), on=(self.crop_ratio == r))
            tk.Frame(bar, bg=PANEL2, width=2).pack(side="left", fill="y", padx=8)
        if self.sel_purpose == "select":
            chip("전체  Ctrl+A", self.select_all)
            tk.Frame(bar, bg=PANEL2, width=2).pack(side="left", fill="y", padx=6)
            tk.Label(bar, text="원본 크기", bg=PANEL, fg=FG_DIM, font=("Malgun Gothic", 9)).pack(side="left", padx=(2, 2))
            chip("복사  Ctrl+C", lambda: self.sel_copy(False), accent=True)
            chip("저장", lambda: self.sel_save(False), accent=True)
            tk.Frame(bar, bg=PANEL2, width=2).pack(side="left", fill="y", padx=6)
            tk.Label(bar, text="보이는 크기", bg=PANEL, fg=FG_DIM, font=("Malgun Gothic", 9)).pack(side="left", padx=(2, 2))
            chip("복사", lambda: self.sel_copy(True))
            chip("저장", lambda: self.sel_save(True))
            tk.Frame(bar, bg=PANEL2, width=2).pack(side="left", fill="y", padx=6)
        else:
            chip("적용  Enter", self._apply_selection, accent=True)
        chip("끝내기  Esc", self._end_selection)
        bar.place(relx=0.5, y=10, anchor="n")
        self._selbar = bar

    def _on_return(self, e):
        if self.show_tree:  # 모아보기: 고른 폴더 열기 / 고른 사진 크게
            if self.grid_dir_sel is not None:
                self._grid_open_dir(self.grid_dir_sel)
            elif self.img is not None:
                self.toggle_tree()
        elif self.crop_mode:
            self._apply_selection()
        elif not self.crop_mode:
            self.toggle_fullscreen()

    def _on_escape(self, e):
        if self.crop_mode:
            self.crop_mode, self.crop_rect = False, None
            self.canvas.configure(cursor="arrow")
            self.render()
        elif self.slideshow_job:
            self.stop_slideshow()
        elif self.fullscreen:
            self.toggle_fullscreen()
        elif self.show_tree:
            self.toggle_tree()

    # ---------- 대화상자 공통 ----------
    def _dialog(self, title):
        d = tk.Toplevel(self.root)
        d.title(title)
        d.configure(bg=PANEL)
        d.transient(self.root)
        d.resizable(False, False)
        f = ttk.Frame(d, padding=16)
        f.pack(fill="both", expand=True)
        return d, f

    def _center(self, d):
        d.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - d.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - d.winfo_height()) // 3
        d.geometry(f"+{max(0, x)}+{max(0, y)}")
        d.grab_set()
        d.focus_set()

    # ---------- 크기 변경 ----------
    def resize_dialog(self):
        if self.img is None:
            return
        d, f = self._dialog("크기 변경")
        W, H = self.img.size
        wv, hv = tk.StringVar(value=str(W)), tk.StringVar(value=str(H))
        keep = tk.BooleanVar(value=True)
        lock = [False]
        ttk.Label(f, text=f"현재: {W} × {H}", style="Dim.TLabel").grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(f, text="가로").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Entry(f, textvariable=wv, width=10).grid(row=1, column=1, padx=6)
        ttk.Label(f, text="세로").grid(row=1, column=2, sticky="w")
        ttk.Entry(f, textvariable=hv, width=10).grid(row=1, column=3, padx=6)
        ttk.Checkbutton(f, text="비율 유지", variable=keep).grid(row=2, column=0, columnspan=2, sticky="w")

        def sync(src):
            if lock[0] or not keep.get():
                return
            lock[0] = True
            try:
                if src == "w":
                    hv.set(str(max(1, round(int(wv.get()) * H / W))))
                else:
                    wv.set(str(max(1, round(int(hv.get()) * W / H))))
            except ValueError:
                pass
            lock[0] = False
        wv.trace_add("write", lambda *a: sync("w"))
        hv.trace_add("write", lambda *a: sync("h"))

        pf = ttk.Frame(f)
        pf.grid(row=3, column=0, columnspan=4, pady=8, sticky="w")
        for pct in (25, 50, 75, 150, 200):
            ttk.Button(pf, text=f"{pct}%", width=6,
                       command=lambda p=pct: wv.set(str(max(1, round(W * p / 100))))).pack(side="left", padx=2)

        def ok():
            try:
                nw, nh = int(wv.get()), int(hv.get())
                assert nw > 0 and nh > 0
            except Exception:
                return messagebox.showwarning(APP_NAME, "올바른 숫자를 입력하세요", parent=d)
            d.destroy()
            if nw > W * 1.05 or nh > H * 1.05:
                if messagebox.askyesno(APP_NAME, "확대하려면 '업스케일' 기능이 화질이 훨씬 좋습니다.\n업스케일 창을 열까요?"):
                    return self.upscale_dialog(target=(nw, nh))
            self.apply_edit(lambda im: im.resize((nw, nh), Image.LANCZOS, reducing_gap=3.0), f"크기 변경 {nw}×{nh}")
        bf = ttk.Frame(f)
        bf.grid(row=4, column=0, columnspan=4, sticky="e", pady=(8, 0))
        ttk.Button(bf, text="취소", command=d.destroy).pack(side="right", padx=4)
        ttk.Button(bf, text="적용", style="Accent.TButton", command=ok).pack(side="right")
        d.bind("<Return>", lambda e: ok())
        d.bind("<Escape>", lambda e: d.destroy())
        self._center(d)

    # ---------- 보정 ----------
    def adjust_dialog(self):
        if self.img is None:
            return
        d, f = self._dialog("밝기 · 대비 · 색상 보정")
        proxy = self.img
        if max(proxy.size) > 1800:
            proxy = self.img.copy()
            proxy.thumbnail((1800, 1800), Image.BILINEAR)
        specs = [("bright", "밝기", 0.2, 2.0, 1.0), ("contrast", "대비", 0.2, 2.0, 1.0),
                 ("sat", "채도", 0.0, 2.5, 1.0), ("gamma", "감마(중간톤)", 0.3, 2.5, 1.0),
                 ("temp", "색온도 (차갑게 ↔ 따뜻하게)", -100, 100, 0), ("sharp", "선명도", 0.0, 3.0, 1.0)]
        vars_ = {}
        job = [None]

        def params():
            return {k: v.get() for k, v in vars_.items()}

        def update(*_):
            if job[0]:
                d.after_cancel(job[0])
            job[0] = d.after(60, do_preview)

        def do_preview():
            job[0] = None
            self.preview_src = adjust_image(proxy, params())
            self.render()

        for i, (k, label, lo, hi, dv) in enumerate(specs):
            v = tk.DoubleVar(value=dv)
            vars_[k] = v
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Scale(f, from_=lo, to=hi, variable=v, length=280, command=update).grid(row=i, column=1, padx=8)
            lbl = ttk.Label(f, width=6, style="Dim.TLabel")
            lbl.grid(row=i, column=2)
            v.trace_add("write", lambda *a, v=v, lbl=lbl, k=k: lbl.configure(
                text=f"{v.get():+.0f}" if k == "temp" else f"{v.get() * 100:.0f}%"))
            v.set(dv)

        def reset():
            for k, label, lo, hi, dv in specs:
                vars_[k].set(dv)
            update()

        def close(apply):
            p = params()
            self.preview_src = None
            d.destroy()
            if apply:
                self.apply_edit(lambda im: adjust_image(im, p), "색상 보정")
            else:
                self.render()
        bf = ttk.Frame(f)
        bf.grid(row=len(specs), column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Button(bf, text="초기화", command=reset).pack(side="left")
        ttk.Button(bf, text="취소", command=lambda: close(False)).pack(side="right", padx=4)
        ttk.Button(bf, text="적용", style="Accent.TButton", command=lambda: close(True)).pack(side="right")
        d.protocol("WM_DELETE_WINDOW", lambda: close(False))
        d.bind("<Return>", lambda e: close(True))
        d.bind("<Escape>", lambda e: close(False))
        self._center(d)

    # ---------- 업스케일 ----------
    def open_model_dir(self):
        os.makedirs(upscale.MODEL_DIR, exist_ok=True)
        os.startfile(upscale.MODEL_DIR)

    def upscale_dialog(self, target=None):
        if self.img is None:
            return
        self.stop_slideshow()
        d, f = self._dialog("✨ 업스케일 — 해상도 높이기")
        W, H = self.img.size
        ttk.Label(f, text=f"현재 해상도: {W} × {H}  ({W * H / 1e6:.1f} MP)").grid(row=0, column=0, columnspan=3, sticky="w")

        # 배율
        ttk.Label(f, text="배율").grid(row=1, column=0, sticky="w", pady=(12, 4))
        sc = tk.StringVar(value="2")
        if target:
            sc.set(f"{max(target[0] / W, target[1] / H):.2f}".rstrip("0").rstrip("."))
        rf = ttk.Frame(f)
        rf.grid(row=1, column=1, columnspan=2, sticky="w", pady=(12, 4))
        for s in ("1.5", "2", "3", "4"):
            ttk.Radiobutton(rf, text=f"{s}배", value=s, variable=sc).pack(side="left", padx=(0, 8))
        ttk.Label(rf, text="직접:").pack(side="left")
        ttk.Spinbox(rf, from_=1.1, to=8, increment=0.1, textvariable=sc, width=5).pack(side="left", padx=4)
        out_lbl = ttk.Label(f, style="Dim.TLabel")
        out_lbl.grid(row=2, column=1, columnspan=2, sticky="w")

        # 방식
        models = upscale.list_models()
        methods = ["고품질 클래식 (빠름 · 모든 사진)"] + [f"AI: {m}" for m in models]
        ttk.Label(f, text="방식").grid(row=3, column=0, sticky="w", pady=(12, 4))
        mv = tk.StringVar(value=methods[1] if (models and self.cfg.get("last_method", "").startswith("AI")) else methods[0])
        last = self.cfg.get("last_method")
        if last in methods:
            mv.set(last)
        cb = ttk.Combobox(f, values=methods, textvariable=mv, state="readonly", width=42)
        cb.grid(row=3, column=1, columnspan=2, sticky="w", pady=(12, 4))
        hint = ttk.Label(f, style="Dim.TLabel", wraplength=420, justify="left")
        hint.grid(row=4, column=1, columnspan=2, sticky="w")

        # 클래식 옵션
        opt = ttk.Frame(f)
        opt.grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 0))
        sharp = tk.DoubleVar(value=self.cfg.get("up_sharp", 0.6))
        dn = tk.BooleanVar(value=False)
        ttk.Label(opt, text="선명도 보정").pack(side="left")
        ttk.Scale(opt, from_=0, to=1.5, variable=sharp, length=160).pack(side="left", padx=8)
        ttk.Checkbutton(opt, text="노이즈 제거 먼저", variable=dn).pack(side="left", padx=8)

        mf = ttk.Frame(f)
        mf.grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Button(mf, text="AI 모델 폴더 열기", command=self.open_model_dir).pack(side="left")

        pb = ttk.Progressbar(f, length=440, mode="determinate", maximum=1000)
        pb.grid(row=7, column=0, columnspan=3, pady=(16, 4), sticky="ew")
        plbl = ttk.Label(f, text="", style="Dim.TLabel")
        plbl.grid(row=8, column=0, columnspan=3, sticky="w")

        bf = ttk.Frame(f)
        bf.grid(row=9, column=0, columnspan=3, sticky="e", pady=(10, 0))
        state = {"running": False, "cancel": False, "progress": 0.0, "result": None,
                 "error": None, "done": False, "t0": 0}

        def get_scale():
            try:
                s = float(sc.get())
                return s if 1.0 < s <= 16 else None
            except ValueError:
                return None

        def refresh(*_):
            s = get_scale()
            if s:
                ow, oh = round(W * s), round(H * s)
                out_lbl.configure(text=f"→ 결과: {ow} × {oh}  ({ow * oh / 1e6:.1f} MP)")
            else:
                out_lbl.configure(text="→ 배율은 1보다 크고 16 이하로 입력하세요")
            is_ai = mv.get().startswith("AI")
            if is_ai:
                prov = "CPU"
                if upscale.ort is not None:
                    av = upscale.ort.get_available_providers()
                    if "CUDAExecutionProvider" in av or "DmlExecutionProvider" in av:
                        prov = "GPU"
                hint.configure(text=f"딥러닝 모델로 디테일을 복원합니다 ({prov} 사용). "
                                    "사진·그림 모두 가장 선명하지만 클래식보다 느립니다.")
            else:
                txt = ("단계적 Lanczos 확대 + 헤일로를 억제한 엣지 샤프닝. 빠르고 자연스럽습니다.")
                if not models:
                    txt += "\n※ AI 업스케일을 쓰려면 Real-ESRGAN 등 .onnx 모델을 'models' 폴더에 넣으세요."
                hint.configure(text=txt)
            for w in opt.winfo_children():
                try:
                    w.configure(state="disabled" if is_ai else "normal")
                except tk.TclError:
                    pass
        sc.trace_add("write", refresh)
        mv.trace_add("write", refresh)
        refresh()

        def worker(img, s, method, shp, dnz):
            try:
                cancel = lambda: state["cancel"]
                prog = lambda v: state.__setitem__("progress", v)
                if method.startswith("AI: "):
                    path = os.path.join(upscale.MODEL_DIR, method[4:])
                    res, prov = upscale.ai_upscale(img, path, s, prog, cancel)
                    state["info"] = f"AI({method[4:]}, {prov.replace('ExecutionProvider', '')})"
                else:
                    res = upscale.classic_upscale(img, s, shp, dnz, prog, cancel)
                    state["info"] = "클래식"
                state["result"] = res
            except upscale.Cancelled:
                state["error"] = "취소됨"
            except MemoryError:
                state["error"] = "메모리가 부족합니다. 배율을 낮춰 보세요."
            except Exception as ex:
                state["error"] = f"{type(ex).__name__}: {ex}"
            state["done"] = True

        def poll():
            if not d.winfo_exists():
                return
            pb["value"] = state["progress"] * 1000
            el = time.time() - state["t0"]
            p = state["progress"]
            eta = f" · 남은 시간 약 {el / p - el:.0f}초" if p > 0.03 else ""
            plbl.configure(text=f"처리 중... {p * 100:.0f}%  ({el:.0f}초{eta})")
            if not state["done"]:
                d.after(100, poll)
                return
            state["running"] = False
            if state["result"] is not None:
                res = state["result"]
                info = state.get("info", "")
                d.destroy()
                self.apply_edit(None, f"업스케일 {s_used[0]:g}배 [{info}] {res.width}×{res.height} · {el:.1f}초", new_img=res)
            else:
                plbl.configure(text=state["error"] or "실패")
                go_btn.configure(state="normal")
                cb.configure(state="readonly")
                if state["error"] and state["error"] != "취소됨":
                    messagebox.showerror(APP_NAME, f"업스케일 실패:\n{state['error']}", parent=d)

        s_used = [2.0]

        def start():
            s = get_scale()
            if not s:
                return messagebox.showwarning(APP_NAME, "배율을 확인하세요", parent=d)
            ow, oh = round(W * s), round(H * s)
            if ow * oh > 120e6 and not messagebox.askyesno(
                    APP_NAME, f"결과가 {ow * oh / 1e6:.0f} MP 로 매우 큽니다.\n메모리를 많이 사용하고 오래 걸릴 수 있어요. 계속할까요?",
                    parent=d):
                return
            self.cfg["last_method"] = mv.get()
            self.cfg["up_sharp"] = round(sharp.get(), 2)
            s_used[0] = s
            state.update(running=True, cancel=False, progress=0.0, result=None, error=None,
                         done=False, t0=time.time())
            go_btn.configure(state="disabled")
            cb.configure(state="disabled")
            threading.Thread(target=worker, args=(self.img, s, mv.get(), sharp.get(), dn.get()),
                             daemon=True).start()
            poll()

        def cancel():
            if state["running"]:
                state["cancel"] = True
                plbl.configure(text="취소하는 중...")
            else:
                d.destroy()
        ttk.Button(bf, text="닫기 / 취소", command=cancel).pack(side="right", padx=4)
        go_btn = ttk.Button(bf, text="업스케일 시작", style="Accent.TButton", command=start)
        go_btn.pack(side="right")
        d.protocol("WM_DELETE_WINDOW", cancel)
        d.bind("<Escape>", lambda e: cancel())
        d.bind("<Return>", lambda e: start() if not state["running"] else None)
        self._center(d)

    # ---------- 저장 ----------
    def _write(self, path, fmt=None, img=None):
        ext = os.path.splitext(path)[1].lower()
        img = self.img if img is None else img
        kw = {}
        fmt = {".jpg": "JPEG", ".jpeg": "JPEG", ".jpe": "JPEG", ".jfif": "JPEG", ".png": "PNG",
               ".bmp": "BMP", ".gif": "GIF", ".tif": "TIFF", ".tiff": "TIFF", ".webp": "WEBP",
               ".ico": "ICO", ".tga": "TGA", ".ppm": "PPM", ".pcx": "PCX"}.get(ext, "PNG")
        if fmt in ("JPEG", "BMP", "PPM", "PCX") and img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[3])
            img = bg
        if fmt in ("JPEG", "WEBP"):
            q = self.cfg.get("jpeg_quality", 95)
            kw["quality"] = q
            if fmt == "JPEG":
                kw["subsampling"] = 0 if q >= 90 else 2
        if fmt in ("JPEG", "PNG", "WEBP", "TIFF"):
            exif = self.meta.get("exif")
            if exif is not None and len(exif):
                try:
                    exif[0x0112] = 1  # 회전 정보 초기화 (이미 적용됨)
                    kw["exif"] = exif.tobytes()
                except Exception:
                    pass
            if self.meta.get("icc"):
                kw["icc_profile"] = self.meta["icc"]
        tmp = path + ".tmp_save"
        img.save(tmp, fmt, **kw)
        os.replace(tmp, path)

    def save(self):
        if self.img is not None and not self.path:  # 붙여넣은 이미지
            return self.save_as()
        if self.img is None or not self.path:
            return False
        if not self.dirty:
            self.flash("변경된 내용이 없습니다")
            return True
        if not messagebox.askyesno(APP_NAME, f"원본 파일을 덮어쓸까요?\n{os.path.basename(self.path)}\n\n(아니요 → 다른 이름으로 저장)"):
            return self.save_as()
        try:
            self._write(self.path)
        except Exception as ex:
            messagebox.showerror(APP_NAME, f"저장 실패: {ex}")
            return False
        self.dirty = False
        self.undo.clear(); self.redo.clear()
        self.thumb_refresh(self.index)
        self.update_status()
        self.flash("저장했습니다")
        return True

    def save_as(self):
        if self.img is None:
            return False
        base, ext = os.path.splitext(os.path.basename(self.path or "image.png"))
        suggest = base + ("_upscaled" if any("업스케일" in l for _, l in self.undo) else "_edit") + (ext or ".png")
        types = [("JPEG", "*.jpg"), ("PNG", "*.png"), ("WebP", "*.webp"), ("BMP", "*.bmp"),
                 ("TIFF", "*.tif"), ("모든 파일", "*.*")]
        p = filedialog.asksaveasfilename(title="다른 이름으로 저장", initialfile=suggest,
                                         initialdir=os.path.dirname(self.path) if self.path else None,
                                         defaultextension=ext or ".png", filetypes=types)
        if not p:
            return False
        if os.path.splitext(p)[1].lower() in (".jpg", ".jpeg", ".webp", ".jfif", ".jpe"):
            q = simpledialog.askinteger(APP_NAME, "화질 (1~100)", initialvalue=self.cfg.get("jpeg_quality", 95),
                                        minvalue=1, maxvalue=100, parent=self.root)
            if q is None:
                return False
            self.cfg["jpeg_quality"] = q
        try:
            self._write(p)
        except Exception as ex:
            messagebox.showerror(APP_NAME, f"저장 실패: {ex}")
            return False
        self.dirty = False
        self.undo.clear(); self.redo.clear()
        # 새 파일로 이동
        folder = os.path.dirname(p)
        self.files = self._scan(folder)
        target = os.path.normcase(os.path.abspath(p))
        idx = next((i for i, f in enumerate(self.files) if os.path.normcase(f) == target), 0)
        self._rebuild_strip()
        self.load(idx, ask=False)
        self.flash(f"저장했습니다: {os.path.basename(p)}", 2500)
        return True

    # ---------- 파일 관리 ----------
    def rename_file(self):
        if not self.path:
            return
        old = os.path.basename(self.path)
        new = simpledialog.askstring(APP_NAME, "새 파일 이름", initialvalue=old, parent=self.root)
        if not new or new == old:
            return
        dst = os.path.join(os.path.dirname(self.path), new)
        if os.path.exists(dst):
            return messagebox.showwarning(APP_NAME, "같은 이름의 파일이 있습니다")
        try:
            os.rename(self.path, dst)
        except OSError as ex:
            return messagebox.showerror(APP_NAME, f"이름 바꾸기 실패: {ex}")
        self.files[self.index] = dst
        self.path = dst
        self.update_status()

    def delete_file(self):
        if not self.path or not os.path.exists(self.path):
            return
        self.stop_slideshow()
        if not messagebox.askyesno(APP_NAME, f"휴지통으로 보낼까요?\n{os.path.basename(self.path)}"):
            return
        try:
            send_to_recycle_bin(self.path)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, str(ex))
        del self.files[self.index]
        self.dirty = False
        self._rebuild_strip()
        if self.files:
            self.load(min(self.index, len(self.files) - 1), ask=False)
        else:
            self.img, self.path = None, None
            self.render()
            self.update_status("폴더에 이미지가 더 없습니다")

    def reveal(self):
        if self.path and os.path.exists(self.path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self.path)])

    def info_dialog(self):
        if self.img is None or not self.path:
            return
        d, f = self._dialog("파일 정보")
        rows = [("파일", os.path.basename(self.path)), ("폴더", os.path.dirname(self.path))]
        try:
            st = os.stat(self.path)
            rows += [("크기", f"{human_size(st.st_size)} ({st.st_size:,} 바이트)"),
                     ("수정한 날짜", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)))]
        except OSError:
            pass
        ow, oh = self.meta.get("orig_size", self.img.size)
        rows += [("형식", f"{self.meta.get('format')}  ({self.meta.get('orig_mode')})"),
                 ("원본 해상도", f"{ow} × {oh}  ({ow * oh / 1e6:.1f} MP)")]
        if self.img.size != (ow, oh):
            rows.append(("현재 해상도", f"{self.img.width} × {self.img.height}"))
        ex = self.meta.get("exif")
        if ex:
            tags = {0x010F: "제조사", 0x0110: "카메라", 0x0132: "촬영 일시"}
            for t, n in tags.items():
                if ex.get(t):
                    rows.append((n, str(ex.get(t)).strip("\x00 ")))
            try:
                sub = ex.get_ifd(0x8769)
                for t, n, fmt in ((0x829A, "노출", lambda v: f"1/{round(1 / float(v))}s" if 0 < float(v) < 1 else f"{float(v)}s"),
                                  (0x829D, "조리개", lambda v: f"f/{float(v):.1f}"),
                                  (0x8827, "ISO", str),
                                  (0x920A, "초점거리", lambda v: f"{float(v):.0f}mm")):
                    if t in sub:
                        rows.append((n, fmt(sub[t])))
            except Exception:
                pass
        for i, (k, v) in enumerate(rows):
            ttk.Label(f, text=k, style="Dim.TLabel").grid(row=i, column=0, sticky="nw", padx=(0, 12), pady=2)
            ttk.Label(f, text=v, wraplength=420).grid(row=i, column=1, sticky="w", pady=2)
        ttk.Button(f, text="닫기", command=d.destroy).grid(row=len(rows), column=1, sticky="e", pady=(10, 0))
        d.bind("<Escape>", lambda e: d.destroy())
        d.bind("<Return>", lambda e: d.destroy())
        self._center(d)

    # ---------- 자동 업데이트 ----------
    def check_update(self, silent=True):
        if updater is None:
            if not silent:
                messagebox.showinfo(APP_NAME, "업데이트 기능을 쓸 수 없습니다 (updater.py 없음).")
            return
        if getattr(self, "_updating", False):
            return
        self._updating = True
        if not silent:
            self.flash("업데이트 확인 중...", 3000)

        def work():
            res, err = None, None
            try:
                m = updater.check()
                if m:
                    res = updater.install(m)
            except Exception as ex:
                err = ex
            self.root.after(0, lambda: self._update_done(res, err, silent))
        threading.Thread(target=work, daemon=True).start()

    def _update_done(self, manifest, err, silent):
        self._updating = False
        if err is not None:
            if not silent:
                messagebox.showerror(APP_NAME, f"업데이트하지 못했습니다.\n{err}")
            return
        if not manifest:
            if not silent:
                if updater.remote_manifest() is None:
                    messagebox.showinfo(APP_NAME, "업데이트 서버에 연결하지 못했습니다.\n인터넷 연결을 확인하세요.")
                else:
                    messagebox.showinfo(APP_NAME, f"최신 버전입니다. (버전 {updater.local_version()})")
            return
        notes = manifest.get("notes", "")
        msg = f"포토뷰가 새 버전({manifest.get('version')})으로 업데이트되었습니다."
        if notes:
            msg += f"\n\n바뀐 점:\n{notes}"
        msg += "\n\n지금 다시 시작해서 적용할까요?\n(아니요 → 다음에 켤 때 적용)"
        if messagebox.askyesno(APP_NAME, msg):
            self.restart()

    def restart(self):
        if not self.confirm_discard():
            return
        args = [sys.executable, os.path.join(APP_DIR, "image_viewer.py")]
        if self.path and os.path.exists(self.path):
            args.append(self.path)
        self.dirty = False
        self.quit()  # 설정을 먼저 저장하고 닫은 다음 새로 띄운다
        try:
            subprocess.Popen(args, cwd=APP_DIR)
        except Exception:
            pass

    def help_dialog(self):
        d, f = self._dialog("단축키 안내")
        keys = [("끌어다 놓기", "탐색기에서 사진·폴더를 창에 놓으면 열기"),
                ("Ctrl+1 / 2 / 4", "한 장 · 두 장 · 네 장 보기"),
                ("(여러 장) 클릭 / 더블클릭", "사진 선택 · 크게 보기"),
                ("← → / PgUp PgDn / 휠", "이전 · 다음 이미지"), ("Space / Backspace", "다음 · 이전"),
                ("Home / End", "처음 · 마지막"), ("Ctrl + 휠, + / -", "확대 · 축소"),
                ("0 / 1", "창에 맞춤 · 실제 크기"), ("드래그", "확대 상태에서 이동"),
                ("Enter / F11", "전체 화면"), ("더블클릭 / F", "폴더 트리 + 썸네일 모아보기"), ("F5", "슬라이드쇼"), ("T", "썸네일 띠"),
                ("U", "✨ 업스케일"), ("B (누르고 있기)", "편집 전과 비교"),
                ("C → 드래그 → Enter", "자르기"), ("L / R", "왼쪽 · 오른쪽 회전"), ("H / V", "좌우 · 상하 반전"),
                ("Ctrl+E", "밝기·대비·색상"), ("Ctrl+R", "크기 변경"), ("Ctrl+Z / Ctrl+Y", "실행 취소 · 다시"),
                ("Ctrl+C / Ctrl+V", "이미지 복사 · 붙여넣기"), ("Ctrl+S / Ctrl+Shift+S", "저장 · 다른 이름 저장"),
                ("Ctrl+P", "인쇄"), ("Ctrl+T", "글자 넣기"), ("M → 드래그 → Enter", "모자이크 (여러 곳 연속 가능)"),
                ("꾸미기 메뉴", "테두리·액자 · 수평 맞추기 · 흐리게"),
                ("파일 메뉴", "일괄 변환 · 바탕화면 배경 · 다른 앱으로 열기"),
                ("F2 / Delete / I", "이름 바꾸기 · 휴지통 · 정보")]
        for i, (k, v) in enumerate(keys):
            ttk.Label(f, text=k).grid(row=i, column=0, sticky="w", padx=(0, 18), pady=1)
            ttk.Label(f, text=v, style="Dim.TLabel").grid(row=i, column=1, sticky="w", pady=1)
        ttk.Button(f, text="닫기", command=d.destroy).grid(row=len(keys), column=1, sticky="e", pady=(10, 0))
        d.bind("<Escape>", lambda e: d.destroy())
        self._center(d)

    # ---------- 보기 모드 ----------
    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)
        if self.fullscreen:
            self.root.config(menu="")
            for w in (self.toolbar, self.status, self.strip_frame, self.tree_frame, self.addr_frame):
                w.pack_forget()
            self.canvas.configure(bg="black")
        else:
            self.root.config(menu=self.menubar)
            self._relayout()
            self.canvas.configure(bg=BG)
        self.fit = True
        self.render(later=True)

    def _relayout(self):
        """툴바 · 상태바 · 썸네일 띠 · 폴더 트리 · 캔버스를 순서대로 다시 배치"""
        for w in (self.toolbar, self.status, self.strip_frame, self.tree_frame, self.addr_frame,
                  self.canvas):
            w.pack_forget()
        self.toolbar.pack(side="top", fill="x")
        self.status.pack(side="bottom", fill="x")
        if self.show_strip and not self.show_tree:  # 모아보기 중에는 썸네일 띠가 필요 없음
            self.strip_frame.pack(side="bottom", fill="x")
        if self.show_tree:
            self.tree_frame.pack(side="left", fill="y")
            self.addr_frame.pack(side="top", fill="x")
        self.canvas.pack(side="top", fill="both", expand=True)

    def toggle_strip(self):
        if self.fullscreen:
            return
        self.show_strip = not self.show_strip
        self._relayout()
        if self.show_strip:
            self._highlight_thumb()

    # ---------- 주소창 (모아보기 위) ----------
    def _build_addr(self):
        sc = self.ui_scale
        f = self.addr_frame = tk.Frame(self.root, bg=PANEL)
        inner = tk.Frame(f, bg=PANEL)
        inner.pack(fill="x", padx=(8, 10), pady=(6, 6))

        def btn(text, cmd):
            l = tk.Label(inner, text=text, bg=PANEL, fg=FG, font=("Malgun Gothic", 11),
                         cursor="hand2", padx=8, pady=1)
            l.bind("<Button-1>", lambda e: cmd())
            l.bind("<Enter>", lambda e: l.configure(bg=HOVER_BG))
            l.bind("<Leave>", lambda e: l.configure(bg=PANEL))
            return l
        btn("⬆", self.go_up).pack(side="left")
        self.addr_var = tk.StringVar()
        box = self.addr_box = tk.Frame(inner, bg=PANEL2, highlightthickness=1, highlightbackground=PANEL2,
                                       highlightcolor=ACCENT, cursor="xterm")
        box.pack(side="left", fill="x", expand=True, padx=(4, 4))
        ic = tk.Label(box, text="📁", bg=PANEL2, fg=FG_DIM, font=("Malgun Gothic", 10))
        ic.pack(side="left", padx=(6, 0))
        ic.bind("<Button-1>", lambda e: self._addr_edit())
        # 평소: 폴더 단계별 글자(누르면 그 위치로) / 빈 곳 클릭: 경로 직접 입력
        self._crumb_font = ("Malgun Gothic", 10)
        cf = self.crumb_frame = tk.Frame(box, bg=PANEL2, height=round(28 * sc), cursor="xterm")
        cf.pack_propagate(False)
        cf.bind("<Button-1>", lambda e: self._addr_edit())
        cf.bind("<Configure>", lambda e: self._crumbs_later())
        self._crumb_key = None
        self._crumb_job = None
        e = self.addr_entry = tk.Entry(box, textvariable=self.addr_var, bg=PANEL2, fg=FG, bd=0,
                                       insertbackground=FG, relief="flat", font=self._crumb_font,
                                       selectbackground=ACTIVE_BG, selectforeground=FG)
        # 글자 입력 중에는 창 전체 단축키(Backspace = 위 폴더, 화살표 = 사진 넘기기 등)가 동작하지 않게
        e.bindtags((str(e), "Entry", "all"))
        e.bind("<Return>", lambda ev: self._addr_go())
        e.bind("<KP_Enter>", lambda ev: self._addr_go())
        e.bind("<Escape>", lambda ev: self.canvas.focus_set())
        e.bind("<FocusIn>", lambda ev: self.root.after_idle(lambda: (e.select_range(0, "end"), e.icursor("end"))))
        e.bind("<FocusOut>", lambda ev: self._addr_show_crumbs())
        self._addr_show_crumbs()
        btn("이동", self._addr_go).pack(side="left")

    # 주소창 모드 전환
    def _addr_edit(self):
        self.crumb_frame.pack_forget()
        self.addr_var.set(self._grid_folder())
        self.addr_entry.pack(side="left", fill="x", expand=True, ipady=round(4 * self.ui_scale), padx=(4, 6))
        self.addr_entry.focus_set()

    def _addr_show_crumbs(self):
        self.addr_entry.pack_forget()
        self.crumb_frame.pack(side="left", fill="x", expand=True, padx=(2, 4))
        self._crumb_key = None
        self._crumbs_later()

    def _addr_editing(self):
        try:
            return self.root.focus_get() is self.addr_entry
        except Exception:
            return False

    def _crumbs_later(self):
        if self._crumb_job:
            self.root.after_cancel(self._crumb_job)
        self._crumb_job = self.root.after(30, self._crumbs_build)

    @staticmethod
    def _path_steps(folder):
        """'Z:\\가\\나' → [('Z:', 'Z:\\'), ('가', 'Z:\\가'), ('나', 'Z:\\가\\나')]"""
        folder = os.path.abspath(folder)
        drive, rest = os.path.splitdrive(folder)
        steps = []
        cur = drive + "\\" if drive else os.sep
        steps.append((drive.rstrip("\\") or os.sep, cur))
        for part in [x for x in re.split(r"[\\/]+", rest) if x]:
            cur = os.path.join(cur, part)
            steps.append((part, cur))
        return steps

    def _crumbs_build(self):
        self._crumb_job = None
        cf = self.crumb_frame
        if not cf.winfo_ismapped():
            return
        folder = self._grid_folder()
        avail = cf.winfo_width()
        key = (folder, avail)
        if key == self._crumb_key:
            return
        self._crumb_key = key
        for w in cf.winfo_children():
            w.destroy()
        if not folder:
            return
        import tkinter.font as tkfont
        fn = tkfont.Font(root=self.root, font=self._crumb_font)
        fb = tkfont.Font(root=self.root, family="Malgun Gothic", size=10, weight="bold")
        steps = self._path_steps(folder)
        pad = 14
        widths = [(fb if i == len(steps) - 1 else fn).measure(n) + pad + fn.measure(" › ") + 6
                  for i, (n, _) in enumerate(steps)]
        start = 0
        more_w = fn.measure("«") + pad
        while start < len(steps) - 1 and sum(widths[start:]) + (more_w if start else 0) > avail - 20:
            start += 1

        def crumb(text, cmd, bold=False):
            l = tk.Label(cf, text=text, bg=PANEL2, fg=FG, cursor="hand2", padx=5,
                         font=fb if bold else fn)
            l.pack(side="left", fill="y")
            l.bind("<Button-1>", lambda e: cmd())
            l.bind("<Enter>", lambda e: l.configure(bg=ACTIVE_BG))
            l.bind("<Leave>", lambda e: l.configure(bg=PANEL2))
            return l

        def arrow(path):
            l = tk.Label(cf, text="›", bg=PANEL2, fg=FG_DIM, cursor="hand2", padx=3, font=fn)
            l.pack(side="left", fill="y")
            l.bind("<Button-1>", lambda e: self._crumb_menu(path, l))
            l.bind("<Enter>", lambda e: l.configure(bg=ACTIVE_BG, fg=FG))
            l.bind("<Leave>", lambda e: l.configure(bg=PANEL2, fg=FG_DIM))

        if start:  # 앞쪽이 길어 안 보이는 단계들
            crumb("«", lambda: self._crumb_hidden_menu(steps[:start]))
        for i in range(start, len(steps)):
            name, path = steps[i]
            last = i == len(steps) - 1
            crumb(name, lambda p=path: self._crumb_go(p), bold=last)
            arrow(path)

    def _crumb_go(self, path):
        self.canvas.focus_set()
        if os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(self._grid_folder() or ".")):
            self.open_path(path)

    def _crumb_menu(self, path, widget):
        """'›' 를 누르면 그 폴더 안의 하위 폴더 목록"""
        m = tk.Menu(self.root, tearoff=0)
        subs = self._subdirs(path)
        for p in subs[:60]:
            m.add_command(label=os.path.basename(p), command=lambda p=p: self._crumb_go(p))
        if len(subs) > 60:
            m.add_command(label=f"… 외 {len(subs) - 60}개", state="disabled")
        if not subs:
            m.add_command(label="(하위 폴더 없음)", state="disabled")
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

    def _crumb_hidden_menu(self, steps):
        m = tk.Menu(self.root, tearoff=0)
        for name, p in reversed(steps):
            m.add_command(label=p, command=lambda p=p: self._crumb_go(p))
        w = self.crumb_frame
        m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())

    def _addr_focus(self):
        if not self.show_tree:
            self.toggle_tree()
        self.root.after_idle(self._addr_edit)
        return "break"

    def _addr_sync(self, force=False):
        """주소창에 지금 폴더 표시 (입력 중이면 건드리지 않음)"""
        if not hasattr(self, "crumb_frame"):
            return
        if self._addr_editing() and not force:
            return
        if not self._addr_editing():
            self._crumbs_later()

    def _addr_go(self):
        raw = self.addr_var.get().strip().strip('"').strip("'").strip()
        if not raw:
            return
        p = os.path.expandvars(os.path.expanduser(raw))
        if len(p) == 2 and p[1] == ":":  # "D:" → "D:\"
            p += "\\"
        if os.path.isdir(p) or (os.path.isfile(p) and os.path.splitext(p)[1].lower() in EXTS):
            self.canvas.focus_set()
            self.open_path(p)
            self._addr_sync(force=True)
        elif os.path.isfile(p):  # 사진이 아닌 파일 → 그 파일이 있는 폴더로
            self.canvas.focus_set()
            self.open_path(os.path.dirname(p))
            self._addr_sync(force=True)
        else:
            self.flash(f"경로를 찾을 수 없습니다: {raw}", 2500)
            self.addr_entry.focus_set()

    # ---------- 폴더 트리 ----------
    def _build_tree(self):
        sc = self.ui_scale
        st = ttk.Style(self.root)
        st.configure("Folder.Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG,
                     borderwidth=0, rowheight=round(26 * sc), font=("Malgun Gothic", 10),
                     indent=round(12 * sc))
        st.map("Folder.Treeview", background=[("selected", ACTIVE_BG)],
               foreground=[("selected", FG)])
        st.layout("Folder.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        tw = self.cfg.get("tree_w") or round(280 * sc)
        f = self.tree_frame = tk.Frame(self.root, bg=PANEL, width=tw)
        f.pack_propagate(False)
        head = tk.Frame(f, bg=PANEL)
        head.pack(side="top", fill="x", padx=(10, 4), pady=(8, 4))
        tk.Label(head, text="📁 폴더", bg=PANEL, fg=FG, font=("Malgun Gothic", 11, "bold")).pack(side="left")
        x = tk.Label(head, text="✕", bg=PANEL, fg=FG_DIM, font=("Malgun Gothic", 11), cursor="hand2", padx=6)
        x.pack(side="right")
        x.bind("<Button-1>", lambda e: self.toggle_tree())
        x.bind("<Enter>", lambda e: x.configure(fg=FG, bg=HOVER_BG))
        x.bind("<Leave>", lambda e: x.configure(fg=FG_DIM, bg=PANEL))
        tk.Label(f, text="폴더를 누르면 오른쪽에 사진이 모여 보입니다 · 사진 더블클릭 = 크게 보기",
                 bg=PANEL, fg=FG_DIM, font=("Malgun Gothic", 8), anchor="w", justify="left",
                 wraplength=tw - 20).pack(side="top", fill="x", padx=10, pady=(0, 6))
        # 캔버스와 경계선 — 드래그해서 트리 폭 조절
        grip = tk.Frame(f, bg=PANEL2, width=5, cursor="sb_h_double_arrow")
        grip.pack(side="right", fill="y")

        def drag(e):
            w = max(round(180 * sc), min(round(700 * sc), e.x_root - f.winfo_rootx()))
            f.configure(width=w)
            self.cfg["tree_w"] = w
        grip.bind("<B1-Motion>", drag)
        grip.bind("<ButtonRelease-1>", lambda e: self.render(later=True))
        grip.bind("<Enter>", lambda e: grip.configure(bg=ACTIVE_BG))
        grip.bind("<Leave>", lambda e: grip.configure(bg=PANEL2))
        body = tk.Frame(f, bg=PANEL)
        body.pack(side="top", fill="both", expand=True)
        sb = ttk.Scrollbar(body, orient="vertical")
        sb.pack(side="right", fill="y")
        t = self.tree = ttk.Treeview(body, style="Folder.Treeview", show="tree", selectmode="browse",
                                     yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True, padx=(4, 0))
        sb.configure(command=t.yview)
        t.column("#0", width=round(260 * sc), stretch=True)
        # 사진 넘기기 같은 창 전체 단축키가 트리 안에서는 동작하지 않도록 (화살표 = 폴더 이동)
        t.bindtags((str(t), "Treeview", "all"))
        t.bind("<<TreeviewOpen>>", lambda e: self._tree_fill(t.focus()))
        t.bind("<<TreeviewSelect>>", self._tree_selected)
        t.bind("<Escape>", lambda e: self.canvas.focus_set())
        t.bind("<BackSpace>", lambda e: (self.go_up(), self.tree.focus_set()))
        t.bind("<F11>", lambda e: self.toggle_fullscreen())
        self._tree_paths = {}
        self._tree_job = None
        self._tree_syncing = False
        for label, path in self._tree_roots():
            self._tree_add("", label, path)

    def _tree_roots(self):
        roots = []
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                               r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
            for label, name in (("바탕화면", "Desktop"), ("사진", "My Pictures"),
                                ("다운로드", "{374DE290-123F-4565-9164-39C4925E467B}"),
                                ("문서", "Personal")):
                try:
                    p = os.path.expandvars(winreg.QueryValueEx(k, name)[0])
                    if os.path.isdir(p):
                        roots.append((label, p))
                except OSError:
                    pass
        except Exception:
            pass
        for c in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            d = c + ":\\"
            if os.path.exists(d):
                roots.append((f"{c}: 드라이브", d))
        return roots

    def _subdirs(self, path):
        out = []
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        if not e.is_dir(follow_symlinks=False) or e.name.startswith((".", "$")):
                            continue
                        if e.stat(follow_symlinks=False).st_file_attributes & 0x6:  # 숨김 · 시스템
                            continue
                    except OSError:
                        continue
                    out.append(e.path)
        except OSError:
            pass
        return sorted(out, key=lambda p: natural_key(os.path.basename(p)))

    def _tree_add(self, parent, label, path):
        iid = self.tree.insert(parent, "end", text="  " + label, image=self.ic_menu["folder"])
        self._tree_paths[iid] = path
        self.tree.insert(iid, "end", text="…")  # 펼치기 화살표용 자리표시
        return iid

    def _tree_fill(self, iid):
        t = self.tree
        kids = t.get_children(iid)
        if len(kids) == 1 and kids[0] not in self._tree_paths:  # 아직 안 읽은 폴더
            t.delete(kids[0])
            for p in self._subdirs(self._tree_paths[iid]):
                self._tree_add(iid, os.path.basename(p), p)

    def _tree_selected(self, e=None):
        if self._tree_syncing:
            return
        if self._tree_job:
            self.root.after_cancel(self._tree_job)
        # 화살표로 빠르게 지나갈 때는 멈춘 폴더만 연다
        self._tree_job = self.root.after(250, self._tree_open_selected)

    def _tree_open_selected(self):
        self._tree_job = None
        sel = self.tree.selection()
        p = self._tree_paths.get(sel[0]) if sel else None
        if not p:
            return
        cur = os.path.dirname(self.path) if self.path else None
        if cur and os.path.normcase(cur) == os.path.normcase(p):
            return
        self.open_path(p)
        self.tree.focus_set()

    def _tree_reveal(self, folder):
        """트리에서 지금 폴더를 펼쳐 보이고 선택"""
        if not folder or not self.show_tree:
            return
        t = self.tree
        nf = os.path.normcase(os.path.abspath(folder)).rstrip("\\")
        best, blen = None, -1
        for iid in t.get_children(""):
            rp = os.path.normcase(self._tree_paths[iid]).rstrip("\\")
            if (nf == rp or nf.startswith(rp + "\\")) and len(rp) > blen:
                best, blen = iid, len(rp)
        if best is None:
            return
        node = best
        while True:
            np_ = os.path.normcase(self._tree_paths[node]).rstrip("\\")
            if np_ == nf:
                break
            self._tree_fill(node)
            t.item(node, open=True)
            nxt = None
            for c in t.get_children(node):
                cp = os.path.normcase(self._tree_paths.get(c, "")).rstrip("\\")
                if cp and (nf == cp or nf.startswith(cp + "\\")):
                    nxt = c
                    break
            if nxt is None:
                break
            node = nxt
        self._tree_syncing = True
        try:
            t.selection_set(node)
            t.focus(node)
            t.see(node)
        finally:
            self.root.after_idle(lambda: setattr(self, "_tree_syncing", False))

    def toggle_tree(self):
        if self.fullscreen:
            self.toggle_fullscreen()
            if self.show_tree:
                return
        self.show_tree = not self.show_tree
        self.cfg["show_tree"] = self.show_tree
        if self.show_tree and self.crop_mode:
            self._end_selection()
        self._relayout()
        if self.show_tree:
            self._grid_dirs = (None, [])
            self._grid_see(self.index)
            folder = os.path.dirname(self.path) if self.path else self.cfg.get("last_dir")
            self.root.after_idle(lambda: self._tree_reveal(folder))
        self.fit = True
        self.render(later=True)

    def toggle_slideshow(self):
        if self.slideshow_job:
            return self.stop_slideshow()
        if len(self.files) < 2:
            return
        if self.dirty and not self.confirm_discard():
            return
        self.dirty = False
        if not self.fullscreen:
            self.toggle_fullscreen()
        self.flash("슬라이드쇼 (Esc 로 종료)")
        self.slideshow_job = self.root.after(3000, self._slide_step)

    def _slide_step(self):
        if self.view_n > 1:
            t = self._page_start() + self.view_n
            self.load(t if t < len(self.files) else 0, ask=False)
        else:
            self.load((self.index + 1) % len(self.files), ask=False)
        self.slideshow_job = self.root.after(3000, self._slide_step)

    def stop_slideshow(self):
        if self.slideshow_job:
            self.root.after_cancel(self.slideshow_job)
            self.slideshow_job = None
            self.flash("슬라이드쇼 종료")


    # ---------- 썸네일 모아보기 (폴더 트리와 함께) ----------
    _grid_cols = 1

    def _grid_metrics(self, cw):
        sc = self.ui_scale
        t = round(150 * sc)
        cell_w, cell_h = t + round(18 * sc), t + round(40 * sc)
        head = round(46 * sc)
        cols = max(1, (cw - 16) // cell_w)
        x0 = max(8, (cw - cols * cell_w) // 2)
        return t, cell_w, cell_h, head, cols, x0

    def _grid_folder(self):
        """모아보기가 보여 주는 지금 폴더"""
        if self.path:
            return os.path.dirname(self.path)
        return self.cfg.get("last_dir") or ""

    def _parent_of(self, folder):
        """위(상위) 폴더 경로. 드라이브 맨 위면 None"""
        if not folder:
            return None
        parent = os.path.dirname(folder.rstrip("\\"))
        if not parent or os.path.normcase(parent.rstrip("\\")) == os.path.normcase(folder.rstrip("\\")):
            return None
        if len(parent) == 2 and parent[1] == ":":
            parent += "\\"
        return parent

    def _grid_subdirs(self):
        """모아보기 폴더 칸 목록: [위 폴더(있으면)] + 하위 폴더들"""
        folder = self._grid_folder()
        if not folder:
            self._grid_has_up = False
            return []
        if self._grid_dirs[0] != folder:
            up = self._parent_of(folder)
            self._grid_has_up = up is not None
            self._grid_dirs = (folder, ([up] if up else []) + self._subdirs(folder))
        return self._grid_dirs[1]

    _grid_has_up = False

    def _draw_up_icon(self, c, cx, cy, t, sel):
        self._draw_folder_icon(c, cx, cy, t, sel)
        a = round(t * 0.16)
        y = cy + round(t * 0.08)
        c.create_polygon(cx, y - a, cx - a, y, cx - a // 2, y, cx - a // 2, y + a,
                         cx + a // 2, y + a, cx + a // 2, y, cx + a, y,
                         fill="#ffffff", outline="#c98f1c", width=1)

    def _draw_folder_icon(self, c, cx, cy, t, sel):
        w, h = round(t * 0.78), round(t * 0.56)
        x0, y0 = cx - w // 2, cy - h // 2 + round(t * 0.04)
        tab_w, tab_h = round(w * 0.38), round(t * 0.08)
        back, front = ("#e8b340", "#ffd36b") if not sel else ("#e0a52a", "#ffcc4d")
        c.create_polygon(x0, y0, x0 + tab_w, y0, x0 + tab_w + tab_h, y0 - tab_h + tab_h,
                         x0 + w, y0, x0 + w, y0 + h, x0, y0 + h, fill=back, outline="")
        c.create_polygon(x0, y0 - tab_h, x0 + tab_w, y0 - tab_h, x0 + tab_w + tab_h, y0,
                         x0, y0, fill=back, outline="")
        c.create_rectangle(x0, y0 + round(h * 0.18), x0 + w, y0 + h, fill=front, outline="")

    def _render_grid(self, cw, ch):
        c = self.canvas
        self._sync_selbar()
        t, cell_w, cell_h, head, cols, x0 = self._grid_metrics(cw)
        self._grid_cols = cols
        dirs = self._grid_subdirs()
        nd = len(dirs)
        nsub = nd - (1 if self._grid_has_up else 0)
        if self.grid_dir_sel is not None and self.grid_dir_sel >= nd:
            self.grid_dir_sel = None
        n = len(self.files)
        slots = nd + n
        rows = (slots + cols - 1) // cols
        total = head + rows * cell_h + 12
        self.grid_top = max(0, min(self.grid_top, total - ch))
        top = self.grid_top
        folder = self._grid_folder()
        self._addr_sync()
        name = os.path.basename(folder.rstrip("\\")) or folder
        c.create_text(x0 + 4, head // 2 - top, anchor="w", fill=FG, font=("Malgun Gothic", 13, "bold"),
                      text=f"📁 {name}")
        counts = (f"폴더 {nsub}개  ·  " if nsub else "") + f"사진 {n}장"
        c.create_text(cw - x0 - 4, head // 2 - top, anchor="e", fill=FG_DIM, font=("Malgun Gothic", 9),
                      text=f"{counts}  ·  더블클릭 / Enter = 열기  ·  Backspace = 위 폴더")
        if not slots:
            c.create_text(cw // 2, ch // 2, fill=FG_DIM, font=("Malgun Gothic", 12),
                          text="이 폴더에는 사진이 없습니다 — 왼쪽에서 다른 폴더를 고르세요")
            self._grid_cells = []
            return
        first = max(0, (top - head) // cell_h) * cols
        last = min(slots, ((top + ch - head) // cell_h + 1) * cols)
        self._grid_cells = []
        self._grid_tk = {}
        want = []
        fnt = ("Malgun Gothic", 9)
        for j in range(first, last):
            r, k = divmod(j, cols)
            x = x0 + k * cell_w
            y = head + r * cell_h - top
            self._grid_cells.append((j, x, y, x + cell_w, y + cell_h))
            cx, cy = x + cell_w // 2, y + 8 + t // 2
            if j < nd:  # 하위 폴더 칸
                sel = j == self.grid_dir_sel
                if sel:
                    c.create_rectangle(x + 2, y + 2, x + cell_w - 2, y + cell_h - 2,
                                       fill=ACTIVE_BG, outline=ACCENT, width=2)
                if j == 0 and self._grid_has_up:
                    self._draw_up_icon(c, cx, cy, t, sel)
                    label = "⬆ 위 폴더"
                else:
                    self._draw_folder_icon(c, cx, cy, t, sel)
                    label = os.path.basename(dirs[j])
            else:
                i = j - nd
                sel = i == self.index and self.grid_dir_sel is None
                if sel:
                    c.create_rectangle(x + 2, y + 2, x + cell_w - 2, y + cell_h - 2,
                                       fill=ACTIVE_BG, outline=ACCENT, width=2)
                p = self.files[i]
                im = self._gthumb.get(p)
                if im is None:
                    c.create_rectangle(cx - t // 2, cy - t // 2, cx + t // 2, cy + t // 2, fill=PANEL2, outline="")
                    want.append(p)
                elif im is False:
                    c.create_text(cx, cy, text="✕", fill=FG_DIM, font=("Malgun Gothic", 14))
                else:
                    ph = ImageTk.PhotoImage(im)
                    self._grid_tk[j] = ph
                    c.create_image(cx, cy, image=ph)
                label = os.path.basename(p)
            if len(label) > 22:
                label = label[:10] + "…" + label[-10:]
            c.create_text(cx, y + t + 22, text=label, fill=FG if sel else FG_DIM, font=fnt, width=cell_w - 8)
        # 스크롤 막대 (얇게)
        if total > ch:
            bh = max(30, ch * ch // total)
            by = (ch - bh) * top // max(1, total - ch)
            c.create_rectangle(cw - 7, by + 2, cw - 3, by + bh - 2, fill="#cfc6ea", outline="")
        # 보이는 것 먼저, 그다음 아래쪽 몇 줄 미리
        lo = max(0, last - nd)
        ahead = [self.files[i] for i in range(lo, min(n, lo + cols * 3)) if self.files[i] not in self._gthumb]
        self._grid_want = want + ahead
        if self._grid_want:
            self._grid_event.set()

    def _grid_worker(self):
        while True:
            self._grid_event.wait()
            self._grid_event.clear()
            while True:
                todo = [p for p in self._grid_want if p not in self._gthumb]
                if not todo:
                    break
                p = todo[0]
                t = round(150 * getattr(self, "ui_scale", 1.0))
                try:
                    with Image.open(p) as im:
                        im.draft("RGB", (t * 2, t * 2))
                        im = ImageOps.exif_transpose(im)
                        im.thumbnail((t, t), Image.BILINEAR)
                        im = normalize(im)
                        if im.mode == "RGBA":
                            bg = Image.new("RGBA", im.size, PANEL2)
                            bg.alpha_composite(im)
                            im = bg
                        im = im.convert("RGB")
                except Exception:
                    im = False
                self._gthumb[p] = im
                while len(self._gthumb) > 800:
                    self._gthumb.popitem(last=False)
                self._grid_ready = True

    def _grid_hit(self, x, y):
        """모아보기에서 (x, y) 칸: ("dir", 폴더 번호) / ("img", 사진 번호) / None"""
        nd = len(self._grid_dirs[1])
        for j, x0, y0, x1, y1 in self._grid_cells:
            if x0 <= x <= x1 and y0 <= y <= y1:
                if j < nd:
                    return ("dir", j)
                if j - nd < len(self.files):
                    return ("img", j - nd)
        return None

    def _grid_at(self, x, y):
        hit = self._grid_hit(x, y)
        return hit[1] if hit and hit[0] == "img" else None

    def _grid_open_dir(self, k):
        dirs = self._grid_dirs[1]
        if 0 <= k < len(dirs):
            self.open_path(dirs[k])

    def go_up(self):
        """Backspace: 위(상위) 폴더로"""
        folder = self._grid_folder()
        if not folder:
            return
        parent = self._parent_of(folder)
        if not parent:
            return self.flash("가장 위 폴더입니다")
        came = os.path.normcase(os.path.abspath(folder))
        self.open_path(parent)
        if self._grid_folder() and os.path.normcase(self._grid_folder().rstrip("\\")) == os.path.normcase(parent.rstrip("\\")):
            dirs = self._grid_subdirs()
            k = next((i for i, d in enumerate(dirs) if os.path.normcase(os.path.abspath(d)) == came), None)
            if k is not None:  # 방금 나온 폴더를 골라 둔다
                self.grid_dir_sel = k
                cw = max(1, self.canvas.winfo_width())
                t, cell_w, cell_h, head, cols, x0 = self._grid_metrics(cw)
                self.grid_top = max(0, head + (k // cols) * cell_h - 8)
                self.render()

    def _grid_scroll(self, dy):
        self.grid_top = max(0, self.grid_top + dy)
        self.render()

    def _grid_see(self, i):
        """i 번째 사진이 화면에 보이도록 스크롤"""
        if i is None or i < 0:
            return
        cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        t, cell_w, cell_h, head, cols, x0 = self._grid_metrics(cw)
        y = head + ((i + len(self._grid_dirs[1])) // cols) * cell_h
        if y < self.grid_top:
            self.grid_top = max(0, y - 8)
        elif y + cell_h > self.grid_top + ch:
            self.grid_top = y + cell_h - ch + 8

    def _grid_move(self, d):
        if not self.files:
            return
        if self.grid_dir_sel is not None:  # 폴더를 고른 상태에서 화살표 = 사진으로
            self.grid_dir_sel = None
            self._grid_see(self.index)
            return self.render()
        i = max(0, min(len(self.files) - 1, self.index + d))
        if i != self.index:
            self._grid_see(i)
            self.load(i)

    # ---------- 썸네일 띠 ----------
    def _rebuild_strip(self):
        self.thumb_gen += 1
        self.thumb_imgs.clear()
        s = self.strip
        s.delete("all")
        n = len(self.files)
        for i in range(n):
            x = i * TILE_W + 7
            s.create_rectangle(x, 6, x + THUMB, 6 + THUMB, fill=PANEL2, outline="", tags=(f"ph{i}",))
        s.create_rectangle(0, 0, 0, 0, outline=ACCENT, width=3, tags=("hl",))
        s.configure(scrollregion=(0, 0, max(1, n * TILE_W), THUMB + 12))
        order = sorted(range(n), key=lambda i: abs(i - max(0, self.index)))
        files = list(self.files)
        gen = self.thumb_gen
        threading.Thread(target=self._thumb_worker, args=(gen, files, order), daemon=True).start()

    def thumb_refresh(self, i):
        if 0 <= i < len(self.files):
            self._gthumb.pop(self.files[i], None)
        gen = self.thumb_gen
        threading.Thread(target=self._thumb_worker, args=(gen, list(self.files), [i]), daemon=True).start()

    def _thumb_worker(self, gen, files, order):
        for i in order:
            if gen != self.thumb_gen:
                return
            try:
                with Image.open(files[i]) as im:
                    im.draft("RGB", (THUMB * 2, THUMB * 2))
                    im = ImageOps.exif_transpose(im)
                    im.thumbnail((THUMB, THUMB), Image.BILINEAR)
                    im = normalize(im)
                    if im.mode == "RGBA":
                        bg = Image.new("RGBA", im.size, PANEL2)
                        bg.alpha_composite(im)
                        im = bg
                    im = im.convert("RGB")
            except Exception:
                im = None
            self.thumb_q.put((gen, i, im))

    def _poll_thumbs(self):
        if self._drops:
            self._handle_drops()
        if self._grid_ready and self.show_tree:
            self._grid_ready = False
            self.render(later=True)
        try:
            for _ in range(40):
                gen, i, im = self.thumb_q.get_nowait()
                if gen != self.thumb_gen:
                    continue
                s = self.strip
                s.delete(f"th{i}")
                cx, cy = i * TILE_W + 7 + THUMB // 2, 6 + THUMB // 2
                if im is None:
                    s.create_text(cx, cy, text="✕", fill=FG_DIM, tags=(f"th{i}",))
                else:
                    ph = ImageTk.PhotoImage(im)
                    self.thumb_imgs[i] = ph
                    s.create_image(cx, cy, image=ph, tags=(f"th{i}",))
                s.tag_raise("hl")
        except queue.Empty:
            pass
        self.root.after(40, self._poll_thumbs)

    def _highlight_thumb(self):
        if not self.files or self.index < 0:
            return
        s = self.strip
        x = self.index * TILE_W + 7
        s.coords("hl", x - 3, 3, x + THUMB + 3, 9 + THUMB)
        s.tag_raise("hl")
        # 현재 항목이 보이도록 스크롤
        total = len(self.files) * TILE_W
        vw = max(1, s.winfo_width())
        left = s.canvasx(0)
        if x < left or x + TILE_W > left + vw:
            s.xview_moveto(max(0, (x + TILE_W / 2 - vw / 2)) / total)

    def _strip_click(self, e):
        i = int(self.strip.canvasx(e.x) // TILE_W)
        self._strip_press = (e.x, e.y, i) if 0 <= i < len(self.files) else None
        if 0 <= i < len(self.files) and i != self.index:
            self.load(i)

    def _strip_motion(self, e):
        sp = getattr(self, "_strip_press", None)
        if sp and abs(e.x - sp[0]) + abs(e.y - sp[1]) > 10:
            self._strip_press = None
            self._drag_out([sp[2]])

    # ---------- 창 아이콘 · 기본 뷰어 ----------
    def _set_window_icon(self):
        try:
            if not os.path.exists(winassoc.ICON):
                icons.save_app_ico(winassoc.ICON)
            self.root.iconbitmap(default=winassoc.ICON)
        except Exception:
            pass

    def set_default_viewer(self):
        try:
            winassoc.register(sorted(EXTS))
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"등록 실패: {ex}")
        messagebox.showinfo(
            APP_NAME,
            "포토뷰를 Windows 에 이미지 뷰어로 등록했습니다.\n\n"
            "Windows 보안 정책상 마지막 선택은 직접 하셔야 합니다.\n"
            "곧 열리는 '설정 > 기본 앱' 화면에서 .jpg, .png 등 원하는 형식마다\n"
            "'포토뷰'를 고르면 됩니다. (화면 위쪽의 '기본값 설정' 버튼이 있으면 한 번에 지정)\n\n"
            "또는 사진 파일 우클릭 → 연결 프로그램 → 다른 앱 선택 → 포토뷰 → '항상' 을 눌러도 됩니다.")
        winassoc.open_default_apps()

    def unset_default_viewer(self):
        if not messagebox.askyesno(APP_NAME, "Windows 에서 포토뷰 연결 프로그램 등록을 지울까요?"):
            return
        try:
            winassoc.unregister(sorted(EXTS))
            self.flash("등록을 해제했습니다")
        except Exception as ex:
            messagebox.showerror(APP_NAME, f"해제 실패: {ex}")

    # ---------- 종료 ----------
    def quit(self):
        if not self.confirm_discard():
            return
        try:
            self.cfg["zoomed"] = self.root.state() == "zoomed"
            if not self.cfg["zoomed"] and not self.fullscreen:
                self.cfg["geometry"] = self.root.geometry()
        except Exception:
            pass
        self._save_cfg()
        self.root.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    start = sys.argv[1] if len(sys.argv) > 1 else None
    App(root, start)
    root.mainloop()


if __name__ == "__main__":
    main()
