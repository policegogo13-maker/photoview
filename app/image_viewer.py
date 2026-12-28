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

import correct
import cute_dialogs
cute_dialogs.install()   # 메시지 상자 · 입력 창을 파스텔 테마로
import extras
import alsee             # 알씨 같은 사진 도구 모음
try:
    import dragout          # 사진을 다른 프로그램으로 끌어다 놓기
except Exception:
    dragout = None
import icons
import upscale
import winassoc
try:
    import fileclip          # 탐색기와 파일 복사 · 잘라내기 · 붙여넣기
except Exception:
    fileclip = None
try:
    import sidebuttons       # 마우스 측면 버튼 (뒤로 · 앞으로)
except Exception:
    sidebuttons = None
try:
    import updater          # GitHub 에서 새 버전 받기
except Exception:
    updater = None
from collections import OrderedDict

Image.MAX_IMAGE_PIXELS = None

APP_NAME = "포토뷰"
APP_ID = "PhotoView.Viewer"   # 작업 표시줄이 파이썬이 아닌 포토뷰로 알아보게 하는 이름
APP_DIR = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__)))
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
    paths = [path] if isinstance(path, str) else list(path)
    op = _SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = "\0".join(os.path.abspath(p) for p in paths) + "\0"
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
        self.show_strip = bool(self.cfg.get("show_strip", True))   # 사진 아래 목록
        # 사진 파일을 더블클릭해서 열었으면 바로 크게 보기, 그 밖에는 지난번 모드 그대로
        self.show_tree = bool(self.cfg.get("show_tree", False)) and not (start and os.path.isfile(start))
        self.grid_top = 0                  # 썸네일 모아보기 세로 스크롤 위치
        self._grid_cells = []
        self.list_mode = self.cfg.get("list_mode") if self.cfg.get("list_mode") in dict(self.LIST_MODES) else "large"
        self._grid_ph = {}                 # 화면에 보이는 썸네일 (경로 → (원본, 크기, PhotoImage))
        self._gthumb = OrderedDict()       # 경로 → 모아보기용 썸네일 (PIL)
        self._gthumb_px = 0                # 위 썸네일을 만든 크기
        self._gmeta = {}                   # 경로 → 자세히 보기용 정보 (수정 시각 · 크기 · 사진 크기 · 찍은 날)
        self._grid_want_dirs = []
        self._grid_cols_xy = []            # 자세히 보기 제목 줄: (열, x0, x1)
        self._grid_dirs = (None, [])       # (폴더, 그 안의 하위 폴더 목록) — 모아보기 폴더 칸
        self.grid_dir_sel = None           # 모아보기에서 고른 하위 폴더 번호
        self._grid_want = []
        self._grid_event = threading.Event()
        self._grid_ready = False
        threading.Thread(target=self._grid_worker, daemon=True).start()
        self.view_n = self.cfg.get("view_n", 1) if self.cfg.get("view_n") in (1, 2, 4) else 1
        self._drops = []
        self._dragging_out = False
        self._pick_cb = None               # 보정 창 스포이드가 기다리는 중이면 콜백
        self.sel = set()                   # 여러 장 선택 (경로). 비어 있으면 '지금 사진 한 장'
        self._anchor = None                # Shift 범위 선택 기준
        self._pending_single = None        # 선택 무리를 눌렀다 그냥 떼면 그 한 장만
        self._cur_folder = None            # 지금 보고 있는 폴더
        self._hist_back, self._hist_fwd = [], []
        self._hist_nav = False
        self._filter = ""                  # 이름으로 찾기
        self._scan_mtime = {}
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
        try:
            self.sidebtn = sidebuttons.SideButtons(self.root, self.side_back, self.side_forward) if sidebuttons else None
        except Exception:
            self.sidebtn = None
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
        st.configure("Horizontal.TScale", background="#b9a6f7", troughcolor=PANEL2,
                     bordercolor=PANEL2, lightcolor="#cdbdfa", darkcolor="#a48cf5")
        st.map("Horizontal.TScale", background=[("active", ACCENT)])
        for w in ("TCheckbutton", "TRadiobutton"):
            st.configure(w, indicatorbackground=PANEL, indicatorforeground=ACCENT,
                         indicatormargin=(0, 0, 6, 0), upperbordercolor="#cdbdfa", lowerbordercolor="#cdbdfa")
            st.map(w, indicatorbackground=[("selected", "#f0eaff"), ("active", HOVER_BG)])
        st.configure("Vertical.TScrollbar", background=PANEL2, troughcolor=PANEL, bordercolor=PANEL,
                     arrowcolor=FG_DIM, lightcolor=PANEL2, darkcolor=PANEL2)
        st.configure("Horizontal.TScrollbar", background=PANEL2, troughcolor=PANEL, bordercolor=PANEL,
                     arrowcolor=FG_DIM, lightcolor=PANEL2, darkcolor=PANEL2)
        st.map("Vertical.TScrollbar", background=[("active", "#d8caff")])
        st.map("Horizontal.TScrollbar", background=[("active", "#d8caff")])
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

        self._build_addrbar()

        # 상태바
        self.status = tk.Frame(r, bg=PANEL, height=26)
        self.status.pack(side="bottom", fill="x")
        self.st_left = tk.Label(self.status, bg=PANEL, fg=FG, anchor="w", font=("Malgun Gothic", 9))
        self.st_left.pack(side="left", padx=8)
        self.st_right = tk.Label(self.status, bg=PANEL, fg=FG_DIM, anchor="e", font=("Malgun Gothic", 9))
        self.st_right.pack(side="right", padx=8)

        # 사진 아래 목록을 접고 펴는 손잡이 (목록을 숨겨도 남아 있다)
        hb = self.strip_handle = tk.Label(r, bg=PANEL2, fg=FG, cursor="hand2", font=("Malgun Gothic", 9), pady=1)
        hb.bind("<Button-1>", lambda e: self.toggle_strip())
        hb.bind("<Enter>", lambda e: hb.configure(bg=ACTIVE_BG))
        hb.bind("<Leave>", lambda e: hb.configure(bg=PANEL2))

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
        r.bind("<FocusIn>", lambda e: self._maybe_refresh(), add="+")
        self._watch_res = None
        r.after(2000, self._watch_folder)

        # 왼쪽 폴더 트리 (사진 더블클릭으로 열고 닫기)
        self._build_tree()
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
        # 꾸미기 메뉴: 항목마다 다른 파스텔 타일
        self.ic_deco = {n: ImageTk.PhotoImage(ImageOps.expand(icons.tile(n, round(24 * sc), color=c), round(4 * sc), (0, 0, 0, 0)))
                        for n, c in (
            ("text", "#8fb8ff"), ("mosaic", "#b7a0ff"), ("effects", "#7fd6e0"), ("bw", "#ff9fc4"),
            ("frame", "#ffbe8a"), ("level", "#83dcb6"), ("decorate", "#ffa9b8"), ("rename", "#f7cf6b"))}
        self.ic_menu["_blank"] = ImageTk.PhotoImage(Image.new("RGBA", (mn, mn), (0, 0, 0, 0)))

    def _filters(self):
        E = self.apply_edit
        return [
            ("✨ 자동 보정", "adjust", self.auto_correct),
            ("자동 레벨", None, lambda: E(lambda im: on_rgb(im, lambda x: ImageOps.autocontrast(x, cutoff=0.5)), "자동 레벨")),
            ("히스토그램 평활화", None, lambda: E(lambda im: on_rgb(im, ImageOps.equalize), "평활화")),
            None,
            ("흑백", "bw", lambda: E(lambda im: on_rgb(im, lambda x: ImageOps.grayscale(x).convert("RGB")), "흑백")),
            ("세피아", None, lambda: E(lambda im: on_rgb(im, sepia), "세피아")),
            ("색 반전", "bw", self.invert_colors),
            None,
            ("선명하게", "effects", lambda: E(lambda im: on_rgb(im, lambda x: x.filter(ImageFilter.UnsharpMask(2, 80, 2))), "선명하게")),
            ("흐리게", None, lambda: E(lambda im: on_rgb(im, lambda x: x.filter(ImageFilter.GaussianBlur(2))), "흐리게")),
            ("노이즈 제거", None, lambda: E(lambda im: on_rgb(im, denoise), "노이즈 제거")),
            None,
        ] + [None if it is None else (it[0], None, (lambda lab=it[0], fn=it[1]: E(lambda im: on_rgb(im, fn), lab)))
             for it in alsee.FILTERS]

    def invert_colors(self):
        self.apply_edit(lambda im: on_rgb(im, ImageOps.invert), "색 반전")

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
        self._capture_cascade(m)
        A(m, "인쇄...", self.print_images, "Ctrl+P", "print")
        A(m, "일괄 변환 · 크기 줄이기...", lambda: extras.batch_dialog(self), None, "batch")
        m.add_separator()
        A(m, "이름 바꾸기...", self.rename_file, "F2", "rename")
        A(m, "휴지통으로 삭제", self.delete_file, "Delete", "delete")
        A(m, "영구 삭제", lambda: self.delete_file(permanent=True), "Shift+Delete", "delete")
        A(m, "탐색기에서 보기", self.reveal, None, "reveal")
        A(m, "다른 앱으로 열기...", lambda: extras.open_with(self), None, "openwith")
        A(m, "파일 경로 복사", self.copy_paths, "Ctrl+Shift+C", "copy")
        A(m, "속성 (Windows)", self.properties, "Alt+Enter", "info")
        A(m, "새 폴더...", self.new_folder, "Ctrl+Shift+N", "folder")
        A(m, "새 창", self.new_window, "Ctrl+N", "open")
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
        A(m, "복사 (파일 · 이미지)", self.copy_files, "Ctrl+C", "copy")
        A(m, "잘라내기", lambda: self.copy_files(cut=True), "Ctrl+X", "_blank")
        A(m, "붙여넣기", self.paste_image, "Ctrl+V", "paste")
        A(m, "모두 선택", self.select_all, "Ctrl+A", "_blank")
        self._add_transfer_menus(m)
        self._capture_cascade(m)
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
        A(m, "✨ 자동 보정", self.auto_correct, "A", "upscale")
        A(m, "이미지 보정 (빛 · 색 · 디테일)...", self.adjust_dialog, "Ctrl+E", "adjust")
        pm = tk.Menu(m, tearoff=0)
        for name, _ in correct.PRESETS[2:]:
            pm.add_command(label=name, command=lambda n=name: self.adjust_dialog(preset=n))
        m.add_cascade(label="추천 보정 미리보기", menu=pm, image=self.ic_menu["effects"], compound="left")
        A(m, "적목 제거 (빨간 눈 영역 선택)", self.red_eye_mode, None, "_blank")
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
        A(m, "사진 아래 목록 보이기/숨기기", self.toggle_strip, "T", "strip")
        A(m, "폴더 트리 · 썸네일 모아보기", self.toggle_tree, "더블클릭 / F", "folder")
        m.add_separator()
        self.list_mode_var = tk.StringVar(value=self.list_mode)
        lm = tk.Menu(m, tearoff=0)
        self._fill_list_modes(lm)
        m.add_cascade(label="파일 목록 보기 방식", menu=lm, image=self.ic_menu["view4"], compound="left")
        sm = tk.Menu(m, tearoff=0)
        self.sort_var = tk.StringVar(value=self.cfg.get("sort", "name"))
        for key, label in self.SORTS:
            sm.add_radiobutton(label=label, value=key, variable=self.sort_var,
                               command=lambda k=key: self.set_sort(k))
        m.add_cascade(label="정렬", menu=sm, image=self.ic_menu["sort"], compound="left")
        mb.add_cascade(label="보기", menu=m)

        m = mk()
        self._fill_tools(m)
        mb.add_cascade(label="도구", menu=m)

        self.fav_menu = mk()
        self.fav_menu.configure(postcommand=self._fill_favorites)
        mb.add_cascade(label="즐겨찾기", menu=self.fav_menu)

        m = mk()
        A(m, "단축키 안내", self.help_dialog, "F1", "help")
        if updater:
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

    # ---------- 파일 목록 보기 방식 (탐색기의 '보기') ----------
    LIST_MODES = [("xlarge", "아주 큰 아이콘"), ("large", "큰 아이콘"), ("medium", "보통 아이콘"),
                  ("small", "작은 아이콘"), ("list", "목록"), ("details", "자세히")]

    def _fill_list_modes(self, m):
        for i, (key, label) in enumerate(self.LIST_MODES):
            m.add_radiobutton(label=label, value=key, variable=self.list_mode_var, accelerator=f"Ctrl+Shift+{i + 1}",
                              command=lambda k=key: self.set_list_mode(k))

    def set_list_mode(self, mode):
        if self.fullscreen:
            self.toggle_fullscreen()
        changed = mode != self.list_mode
        self.list_mode = self.cfg["list_mode"] = mode
        self.list_mode_var.set(mode)
        if changed:
            self._grid_ph = {}
        if not self.show_tree:  # 사진을 크게 보던 중이면 목록으로
            self.toggle_tree()
        self._grid_subdirs()
        self._grid_see(self.index)
        self.render()
        self.flash(f"보기: {dict(self.LIST_MODES)[mode]}")

    def _step_list_mode(self, d):
        """Ctrl+휠: 한 단계 크게(-1) · 작게(+1)"""
        keys = [k for k, _ in self.LIST_MODES]
        i = max(0, min(len(keys) - 1, keys.index(self.list_mode) + d))
        if keys[i] != self.list_mode:
            self.set_list_mode(keys[i])

    def _list_mode_menu(self, w):
        m = tk.Menu(self.root, tearoff=0)
        self._fill_list_modes(m)
        m.add_separator()
        sm = tk.Menu(m, tearoff=0)
        for key, label in self.SORTS:
            sm.add_radiobutton(label=label, value=key, variable=self.sort_var, command=lambda k=key: self.set_sort(k))
        m.add_cascade(label="정렬", menu=sm)
        m.add_command(label="사진 아래 목록 숨기기" if self.show_strip else "사진 아래 목록 보이기",
                      accelerator="T", command=self.toggle_strip)
        m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())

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
             ("print", "인쇄", "인쇄  Ctrl+P\n미리보기 · 한 장에 여러 장 · 증명사진 등 크기 지정 · 배율", self.print_images, "img")],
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
            [("area", "영역 복사", "드래그로 영역을 지정해 복사 · 저장  S\n(사진에서 Ctrl+드래그 해도 됩니다)", self.toggle_area, "img"),
             ("crop", "자르기", "드래그로 영역 선택 → Enter  C", self.toggle_crop, "img"),
             ("resize", "크기", "크기 변경  Ctrl+R", self.resize_dialog, "img"),
             ("adjust", "보정", "이미지 보정  Ctrl+E\n빛 · 색 · 디테일 · 추천 보정 · 흰색 맞추기   (A = 자동 보정)", self.adjust_dialog, "img"),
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
                   "view2", "rot_l", "effects", "delete", "view4", "view1", "crop", "rot_r", "area"]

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
        self.tool_buttons["area"].set_active(self.crop_mode and self.sel_purpose == "select")
        self.tool_buttons["decorate"].set_active(self.crop_mode and self.sel_purpose in ("mosaic", "blur"))
        self.tool_buttons["slides"].set_active(bool(self.slideshow_job))
        for n in (1, 2, 4):
            self.tool_buttons[f"view{n}"].set_active(self.view_n == n)

    def effects_menu(self):
        b = self.tool_buttons["effects"]
        m = tk.Menu(self.root, tearoff=0)
        self._fill_filters(m)
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _typing(self):
        try:
            w = self.root.focus_get()
            return w is not None and w.winfo_class() in ("Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text")
        except (KeyError, tk.TclError):
            return False

    def _bind_keys(self):
        r = self.root
        combos = {}

        def b(seq, fn):  # 주소창 · 찾기 칸에 글자를 칠 때는 창 전체 단축키가 끼어들지 않게
            def h(e, fn=fn):
                if self._typing():
                    return None
                fn(e)
                return "break" if seq.startswith("<Alt-") else None
            m = re.fullmatch(r"<(Control|Control-Alt)-([A-Za-z])>", seq)
            if not m:
                r.bind(seq, h)
                return
            # Ctrl+글자: Caps Lock 이 켜지면 Tk 가 c 를 C 로 알려 주므로, 글자 모양이 아니라 Shift 를 눌렀는지로 가른다
            mod, ch = m.groups()
            combos[mod, ch] = h

            def by_shift(e, mod=mod, ch=ch):
                f = combos.get((mod, ch.upper() if e.state & 0x1 else ch.lower()))
                return f(e) if f else None
            r.bind(f"<{mod}-{ch.lower()}>", by_shift)
            r.bind(f"<{mod}-{ch.upper()}>", by_shift)
        b("<Right>", lambda e: self.next()); b("<Next>", lambda e: self.next())
        b("<space>", lambda e: self.next())
        b("<Left>", lambda e: self.prev()); b("<Prior>", lambda e: self.prev())
        b("<BackSpace>", lambda e: self.go_up() if self.show_tree else self.prev())
        b("<Up>", lambda e: self.show_tree and self._grid_move(-self._grid_cols))
        b("<Down>", lambda e: self.show_tree and self._grid_move(self._grid_cols))
        b("<Home>", lambda e: self.goto(0)); b("<End>", lambda e: self.goto(len(self.files) - 1))
        b("<Control-o>", lambda e: self.open_dialog())
        b("<Control-O>", lambda e: self.open_folder_dialog())
        b("<Control-s>", lambda e: self.save())
        b("<Control-S>", lambda e: self.save_as())
        b("<Control-z>", lambda e: self.do_undo())
        b("<Control-y>", lambda e: self.do_redo())
        b("<Control-c>", lambda e: self.copy_files())
        b("<Control-Alt-c>", lambda e: self.copy_visible())
        b("<Control-Alt-C>", lambda e: self.copy_original())
        b("<Control-Alt-s>", lambda e: self.save_visible())
        b("<Control-Alt-p>", lambda e: self.copy_screen())
        b("<Control-x>", lambda e: self.copy_files(cut=True))
        b("<Control-a>", lambda e: self.select_all())
        b("<Control-C>", lambda e: self.copy_paths())          # Ctrl+Shift+C = 경로 복사 (Windows 11 과 같게)
        b("<Control-N>", lambda e: self.new_folder())          # Ctrl+Shift+N = 새 폴더
        b("<Control-n>", lambda e: self.new_window())
        b("<Control-w>", lambda e: self.quit())
        for k in ("<Control-l>", "<Alt-d>", "<Alt-D>", "<F4>"):
            b(k, lambda e: self.focus_address())
        for k in ("<Control-f>", "<F3>"):
            b(k, lambda e: self.focus_find())
        b("<Alt-Left>", lambda e: self.nav_back())
        b("<Alt-Right>", lambda e: self.nav_forward())
        b("<Alt-Up>", lambda e: self.go_up_any())
        b("<Alt-Return>", lambda e: self.properties())
        b("<Shift-Delete>", lambda e: self.delete_file(permanent=True))
        b("<Shift-Right>", lambda e: self.show_tree and self._grid_move(1, True))
        b("<Shift-Left>", lambda e: self.show_tree and self._grid_move(-1, True))
        b("<Shift-Down>", lambda e: self.show_tree and self._grid_move(self._grid_cols, True))
        b("<Shift-Up>", lambda e: self.show_tree and self._grid_move(-self._grid_cols, True))
        b("<Control-r>", lambda e: self.resize_dialog())
        b("<Control-e>", lambda e: self.adjust_dialog())
        b("<Control-p>", lambda e: self.print_images())
        b("<Control-v>", lambda e: self.paste_image())
        b("<Control-t>", lambda e: extras.text_dialog(self))
        b("m", lambda e: self.mosaic_mode()); b("M", lambda e: self.mosaic_mode())
        b("a", lambda e: self.auto_correct()); b("A", lambda e: self.auto_correct())
        for k in ("plus", "equal", "KP_Add"):
            b(f"<{k}>", lambda e: self.zoom_by(1.25))
        for k in ("minus", "KP_Subtract"):
            b(f"<{k}>", lambda e: self.zoom_by(0.8))
        b("0", lambda e: self.zoom_fit()); b("<KP_Multiply>", lambda e: self.zoom_fit())
        b("1", lambda e: self.zoom_100())
        b("<F11>", lambda e: self.toggle_fullscreen())
        b("<Return>", self._on_return)
        b("<Escape>", self._on_escape)
        b("<F5>", lambda e: self.refresh() if self.show_tree else self.toggle_slideshow())  # 목록에선 새로 고침, 사진 보기에선 슬라이드쇼
        b("<F2>", lambda e: self.rename_file())
        b("<Control-d>", lambda e: self.toggle_favorite())
        b("<Control-A>", lambda e: alsee.screen_capture(self, "region"))       # Ctrl+Shift+A = 영역 캡처
        b("<Control-P>", lambda e: alsee.screen_capture(self, "full"))         # Ctrl+Shift+P = 전체 화면 캡처
        b("d", lambda e: alsee.draw_dialog(self)); b("D", lambda e: alsee.draw_dialog(self))
        b("<F1>", lambda e: self.help_dialog())
        b("<Delete>", lambda e: self.delete_file())
        for k, fn in (("r", self.rotate_right), ("l", self.rotate_left), ("h", self.flip_h),
                      ("v", self.flip_v), ("c", self.toggle_crop), ("s", self.toggle_area), ("u", self.upscale_dialog),
                      ("t", self.toggle_strip), ("i", self.info_dialog), ("f", self.toggle_tree)):
            b(k, lambda e, fn=fn: fn())
            b(k.upper(), lambda e, fn=fn: fn())
        b("<Control-Key-1>", lambda e: self.set_view(1))
        b("<Control-Key-2>", lambda e: self.set_view(2))
        b("<Control-Key-4>", lambda e: self.set_view(4))
        for i, (k, _) in enumerate(self.LIST_MODES):  # Ctrl+Shift+1~6 = 목록 보기 방식 (탐색기와 같은 자리)
            for ks in ("exclam", "at", "numbersign", "dollar", "percent", "asciicircum")[i], f"Shift-Key-{i + 1}":
                b(f"<Control-{ks}>", lambda e, k=k: self.set_list_mode(k))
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
        q = self._filter.lower()
        try:
            names = [n for n in os.listdir(folder) if os.path.splitext(n)[1].lower() in EXTS
                     and (not q or q in n.lower())]
            self._scan_mtime[os.path.normcase(folder)] = os.path.getmtime(folder)
        except OSError:
            names = []
        return self._sorted([os.path.join(folder, n) for n in names])

    SORTS = [("name", "이름순"), ("name_desc", "이름 거꾸로"), ("taken_old", "촬영 날짜순 (오래된 것부터)"),
             ("taken_new", "촬영 날짜순 (최근 것부터)"), ("date_new", "수정 날짜순 (최근)"), ("date_old", "수정 날짜순 (오래된)"),
             ("size", "큰 파일순"), ("size_small", "작은 파일순"), ("type", "형식순")]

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
        if mode in ("size", "size_small"):
            return sorted(paths, key=lambda p: os.path.getsize(p) if os.path.exists(p) else 0, reverse=mode == "size")
        if mode == "type":
            return sorted(paths, key=lambda p: (os.path.splitext(p)[1].lower(), natural_key(os.path.basename(p))))
        if mode == "name_desc":
            return sorted(paths, key=lambda p: natural_key(os.path.basename(p)), reverse=True)
        if mode in ("taken_old", "taken_new"):
            return sorted(paths, key=alsee.taken_date, reverse=mode == "taken_new")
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
        paths, cut = fileclip.get_files() if fileclip else ([], False)
        if paths:  # 탐색기나 포토뷰에서 복사 · 잘라낸 파일 → 지금 폴더로
            folder = self.current_folder() if (self.files or self.show_tree or self._cur_folder) else ""
            if folder and os.path.isdir(folder):
                return self.paste_files_into(folder, paths, cut)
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
        m.configure(bg="#fbf8ff", fg=FG, activebackground=ACTIVE_BG, activeforeground="#6a4fd0",
                    disabledforeground=FG_DIM, bd=0, activeborderwidth=0, relief="flat", font=("Malgun Gothic", 10))

        def A(m, label, cmd, accel, icon):
            m.add_command(label="  " + label, command=cmd, accelerator=accel or "", image=self.ic_deco[icon],
                          compound="left")
        A(m, "글자 넣기...", lambda: extras.text_dialog(self), "Ctrl+T", "text")
        A(m, "모자이크 (영역 가리기)", self.mosaic_mode, "M", "mosaic")
        A(m, "흐리게 (영역)", self.blur_mode, None, "effects")
        A(m, "색 반전", self.invert_colors, None, "bw")
        A(m, "테두리 · 액자...", lambda: extras.frame_dialog(self), None, "frame")
        A(m, "수평 맞추기 · 자유 회전...", lambda: extras.straighten_dialog(self), None, "level")
        A(m, "그리기 · 도형 · 스티커 · 말풍선...", lambda: alsee.draw_dialog(self), "D", "decorate")
        A(m, "워터마크 · 서명...", lambda: alsee.watermark_dialog(self), None, "rename")

    def open_path(self, p):
        if not self.confirm_discard():
            return
        p = os.path.abspath(p)
        if os.path.isdir(p):
            folder, target = p, None
        else:
            folder, target = os.path.dirname(p), os.path.normcase(p)
        prev = self._cur_folder
        if not prev or os.path.normcase(prev.rstrip("\\")) != os.path.normcase(folder.rstrip("\\")):
            if prev and not self._hist_nav:
                self._hist_back.append(prev)
                del self._hist_back[:-50]
                self._hist_fwd.clear()
            self.sel.clear()
            if self._filter:  # 다른 폴더로 가면 찾기는 지운다 (탐색기와 같게)
                self._filter = ""
                self.find_var.set("")
        self._cur_folder = folder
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
        self._cur_folder = os.path.dirname(self.files[0])
        self.sel.clear()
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
                    "redeye": "빨간 눈 주변", "select": "복사 · 저장할 영역"}[self.sel_purpose]
            c.create_text(cw // 2, 64, text=f"드래그해서 {what}을 선택하세요 · "
                          f"Enter {'복사' if self.sel_purpose == 'select' else '적용'} · Esc 끝내기",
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
        tid = c.create_text(a + 6, b - 6 if b > 26 else b + 16, anchor="sw" if b > 26 else "nw",
                      text=(f"원본 {w} × {h}  ·  화면 {round(w * self.zoom)} × {round(h * self.zoom)}"
                            if self.sel_purpose == "select" else f"{w} × {h}  (Enter 적용)"), fill="white", font=("Malgun Gothic", 10, "bold"))
        bx = c.bbox(tid)  # 어두운 무늬 위에서도 글자가 읽히게 뒤에 바탕을 깐다
        if bx:
            c.create_rectangle(bx[0] - 6, bx[1] - 2, bx[2] + 6, bx[3] + 2, fill="#3b3454", outline="")
            c.tag_raise(tid)

    # ---------- 마우스 ----------
    def _wheel(self, e):
        if self.show_tree:
            if e.state & 0x4:  # Ctrl + 휠 = 아이콘 크게 · 작게
                return self._step_list_mode(-1 if e.delta > 0 else 1)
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
            col = self._details_head_at(e.x, e.y)
            if col:
                return self._sort_by_col(col)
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
        if getattr(self, "_pick_cb", None) and self.img is not None:  # 보정 창의 흰색 맞추기 스포이드
            ix, iy = self._canvas_to_img(e.x, e.y, clamp=False)
            if not (0 <= ix < self.img.width and 0 <= iy < self.img.height):
                return self.flash("사진 안에서 흰색이나 회색이어야 할 곳을 클릭하세요")
            cb, self._pick_cb = self._pick_cb, None
            self.canvas.configure(cursor="arrow")
            ix, iy = int(min(self.img.width - 1, ix)), int(min(self.img.height - 1, iy))
            r = max(2, min(self.img.size) // 200)
            box = (max(0, ix - r), max(0, iy - r), min(self.img.width, ix + r + 1), min(self.img.height, iy + r + 1))
            a = np.asarray(self.img.convert("RGB").crop(box), dtype=np.float32).reshape(-1, 3).mean(axis=0) / 255
            cb(a)
            return
        if self.show_tree:
            col = self._details_head_at(e.x, e.y)
            if col:
                self._drag = None
                return self._sort_by_col(col)
            hit = self._grid_hit(e.x, e.y)
            if hit and hit[0] == "dir":
                self.grid_dir_sel = hit[1]
                self._drag = None
                self.render()
                return
            i = hit[1] if hit else None
            if i is None:  # 빈 곳 클릭 = 선택 풀기
                self._drag = None
                if self.sel:
                    self.sel.clear()
                    self._sel_changed()
                return
            if self.grid_dir_sel is not None:
                self.grid_dir_sel = None
                if i == self.index:
                    self.render()
            self._drag = ("out", e.x, e.y, i)
            if self._select_click(i, e):
                return
            if self.files[i] in self.sel and len(self.sel) > 1:
                self._pending_single = i  # 끌면 고른 사진 전부, 그냥 떼면 이 한 장
                return
            if self.sel:
                self.sel.clear()
                self._draw_strip_sel()
            self._anchor = i
            if i != self.index:
                self.load(i)
            else:
                self.render()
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
                self._pending_single = None
                self._drag_out(self._drag_idxs(i))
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
        ps, self._pending_single = self._pending_single, None
        if ps is not None and self._drag and self._drag[0] == "out" and ps < len(self.files):
            self.sel.clear()
            self._anchor = ps
            self._draw_strip_sel()
            if ps != self.index:
                self.load(ps)
            else:
                self.render()
                self.update_status()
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
        A = self._add
        hit = self._grid_hit(e.x, e.y) if self.show_tree else None
        if self.show_tree and hit and hit[0] == "dir":  # 폴더 칸
            d = self._grid_dirs[1][hit[1]]
            self.grid_dir_sel = hit[1]
            self.render()
            m = tk.Menu(self.root, tearoff=0)
            A(m, "열기", lambda: self._grid_open_dir(hit[1]), "Enter", "folder")
            A(m, "이 폴더에 붙여넣기", lambda: self._paste_into(d), None, "paste")
            A(m, "경로 복사", lambda: self._copy_text(os.path.normpath(d)), None, "copy")
            A(m, "탐색기에서 열기", lambda: os.startfile(d), None, "reveal")
            A(m, "속성 (Windows)", lambda: self.properties(d), None, "info")
            return m.tk_popup(e.x_root, e.y_root)
        if self.show_tree and hit and hit[0] == "img":  # 사진 칸: 고른 무리 밖이면 그 한 장만 고르기
            i = hit[1]
            self.grid_dir_sel = None
            if self.files[i] not in self.sel:
                if self.sel:
                    self.sel.clear()
                    self._draw_strip_sel()
                if i != self.index:
                    self.load(i)
                else:
                    self.render()
        elif self.show_tree or self.img is None:  # 빈 곳
            m = tk.Menu(self.root, tearoff=0)
            A(m, "붙여넣기", self.paste_image, "Ctrl+V", "paste")
            A(m, "새 폴더...", self.new_folder, "Ctrl+Shift+N", "folder")
            if self.files:
                A(m, "모두 선택", self.select_all, "Ctrl+A", "_blank")
            A(m, "새로 고침", self.refresh, "F5", "_blank")
            if self.show_tree:
                lm = tk.Menu(m, tearoff=0)
                self._fill_list_modes(lm)
                m.add_cascade(label="보기 방식", menu=lm, image=self.ic_menu["view4"], compound="left")
            if self.current_folder():
                m.add_separator()
                A(m, "탐색기에서 이 폴더 열기", lambda: os.startfile(self.current_folder()), None, "reveal")
                A(m, "폴더 경로 복사", lambda: self._copy_text(os.path.normpath(self.current_folder())), None, "copy")
            return m.tk_popup(e.x_root, e.y_root)
        m = tk.Menu(self.root, tearoff=0)
        if len(self.sel) > 1:  # 여러 장: 파일 다루기만
            m.add_command(label=f"  ✔ {len(self.sel)}장 선택됨", state="disabled")
            m.add_separator()
            A(m, "복사", self.copy_files, "Ctrl+C", "copy")
            A(m, "잘라내기", lambda: self.copy_files(cut=True), "Ctrl+X", "_blank")
            self._add_transfer_menus(m)
            A(m, "경로 복사", self.copy_paths, "Ctrl+Shift+C", "copy")
            A(m, "인쇄...", self.print_images, "Ctrl+P", "print")
            m.add_separator()
            A(m, "이름 한꺼번에 바꾸기...", lambda: alsee.rename_dialog(self), "F2", "rename")
            A(m, "사진 합치기 · 콜라주...", lambda: alsee.combine_dialog(self), None, "frame")
            A(m, "GIF 움짤 만들기...", lambda: alsee.gif_dialog(self), None, "slides")
            A(m, "워터마크 넣어 저장...", lambda: alsee.watermark_dialog(self), None, "text")
            A(m, "촬영 날짜별 폴더로 정리...", lambda: alsee.organize_dialog(self), None, "folder")
            A(m, "일괄 변환 · 크기 줄이기...", lambda: extras.batch_dialog(self), None, "batch")
            m.add_separator()
            A(m, "휴지통으로 삭제", self.delete_file, "Delete", "delete")
            return m.tk_popup(e.x_root, e.y_root)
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
        A(m, "드래그로 영역 지정 → 복사 · 저장", self.toggle_area, "S", "area")
        A(m, "전체 선택", self.select_area_all, "Ctrl+A", "crop")
        A(m, "크기 변경...", self.resize_dialog, "Ctrl+R", "resize")
        A(m, "왼쪽으로 회전", self.rotate_left, "L", "rot_l")
        A(m, "오른쪽으로 회전", self.rotate_right, "R", "rot_r")
        m.add_separator()
        A(m, "복사 (파일 · 이미지)", self.copy_files, "Ctrl+C", "copy")
        A(m, "잘라내기", lambda: self.copy_files(cut=True), "Ctrl+X", "_blank")
        A(m, "붙여넣기", self.paste_image, "Ctrl+V", "paste")
        self._add_transfer_menus(m)
        A(m, "경로 복사", self.copy_paths, "Ctrl+Shift+C", "copy")
        m.add_separator()
        A(m, "다른 이름으로 저장...", self.save_as, "Ctrl+Shift+S", "save_as")
        self._capture_cascade(m)
        A(m, "인쇄...", self.print_images, "Ctrl+P", "print")
        A(m, "바탕화면 배경으로 설정", lambda: extras.set_wallpaper(self), None, "wallpaper")
        A(m, "다른 앱으로 열기...", lambda: extras.open_with(self), None, "openwith")
        A(m, "탐색기에서 보기", self.reveal, None, "reveal")
        A(m, "파일 정보", self.info_dialog, "I", "info")
        A(m, "속성 (Windows)", self.properties, "Alt+Enter", "info")
        A(m, "이름 바꾸기...", self.rename_file, "F2", "rename")
        m.add_separator()
        A(m, "휴지통으로 삭제", self.delete_file, "Delete", "delete")
        m.tk_popup(e.x_root, e.y_root)

    def _copy_text(self, t):
        self.root.clipboard_clear()
        self.root.clipboard_append(t)
        self.flash("경로를 복사했습니다")

    def _paste_into(self, folder):
        paths, cut = fileclip.get_files() if fileclip else ([], False)
        if not paths:
            return self.flash("클립보드에 복사한 파일이 없습니다")
        self._transfer([p for p in paths if os.path.exists(p)], folder, cut, clip=True)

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
        if len(self.sel) > 1 and not msg:
            self.st_left.configure(text=f"✔ {len(self.sel)}장 선택    Ctrl+C 복사 · Ctrl+X 잘라내기 · Delete 삭제 · "
                                        f"끌어서 다른 곳에 놓기 · Esc 선택 풀기")
        self._addr_update()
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
        self.copy_files()

    # ---------- 파일 복사 · 잘라내기 · 붙여넣기 · 옮기기 ----------
    def _hwnd(self):
        try:
            return ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        except Exception:
            return 0

    def _sel_indices(self):
        if self.sel:
            return [i for i, f in enumerate(self.files) if f in self.sel]
        return [self.index] if 0 <= self.index < len(self.files) else []

    def selected_paths(self):
        return [self.files[i] for i in self._sel_indices()]

    def copy_files(self, cut=False):
        """Ctrl+C: 파일을 클립보드에 (탐색기 · 다른 폴더에 붙여넣기 → 파일, 카톡 · 그림판 → 그림)"""
        if not cut and not self.show_tree and self.crop_mode and self.sel_purpose == "select" and self.crop_rect:
            return self.sel_copy(visible=False)  # 사진에서 드래그로 고른 영역
        idxs = self._sel_indices()
        if cut:
            paths = [self.files[i] for i in idxs]
            if not paths:
                return self.flash("잘라낼 파일이 없습니다")
            if self.dirty and self.path in paths:
                return messagebox.showinfo(
                    APP_NAME, "편집 중인 사진입니다.\n먼저 저장(Ctrl+S)하거나 편집을 취소(Ctrl+Z)한 뒤 잘라내세요.")
        else:
            paths = self._drag_paths(idxs or [None])
        if not paths:
            return self.flash("복사할 사진이 없습니다")
        img = self.img if (len(paths) == 1 and not cut and self.img is not None) else None
        try:
            if fileclip:
                fileclip.put_files(paths, cut=cut, image=img)
            elif self.img is not None:
                copy_to_clipboard(self.img)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"복사 실패: {ex}")
        n = len(paths)
        what = f"{n}개 파일을" if n > 1 else f"'{os.path.basename(paths[0])}' 을(를)"
        self.flash(f"{what} {'잘라냈습니다' if cut else '복사했습니다'} — 다른 폴더나 탐색기에서 Ctrl+V", 3500)

    # ---------- 도구 (알씨 같은 기능) ----------
    def _fill_tools(self, m):
        A = self._add
        A(m, "이름 한꺼번에 바꾸기...", lambda: alsee.rename_dialog(self), "F2 (여러 장)", "rename")
        A(m, "이름 바꾸기 되돌리기", lambda: alsee.rename_undo(self), None, "undo")
        m.add_separator()
        A(m, "사진 합치기 · 콜라주...", lambda: alsee.combine_dialog(self), None, "frame")
        A(m, "GIF 움짤 만들기...", lambda: alsee.gif_dialog(self), None, "slides")
        A(m, "그리기 · 도형 · 스티커 · 말풍선...", lambda: alsee.draw_dialog(self), "D", "decorate")
        A(m, "워터마크 · 서명...", lambda: alsee.watermark_dialog(self), None, "text")
        A(m, "일괄 변환 · 크기 줄이기...", lambda: extras.batch_dialog(self), None, "batch")
        m.add_separator()
        A(m, "촬영 날짜별 폴더로 정리...", lambda: alsee.organize_dialog(self), None, "folder")
        A(m, "중복 · 비슷한 사진 찾기...", lambda: alsee.duplicates_dialog(self, EXTS), None, "compare")
        A(m, "자세한 촬영 정보 (EXIF · 지도)...", lambda: alsee.exif_dialog(self), None, "info")
        m.add_separator()
        A(m, "화면 캡처 — 영역 지정", lambda: alsee.screen_capture(self, "region"), "Ctrl+Shift+A", "crop")
        A(m, "화면 캡처 — 전체 화면", lambda: alsee.screen_capture(self, "full"), "Ctrl+Shift+P", "fullscreen")
        A(m, "화면 캡처 — 3초 뒤 전체 화면", lambda: alsee.screen_capture(self, "full", 3), None, "fullscreen")

    def show_generated(self, im, label="새 그림"):
        """캡처 등으로 만든 그림을 저장 전 상태로 보여 준다 (Ctrl+S 로 저장)"""
        if not self.confirm_discard():
            return
        try:
            copy_to_clipboard(im)
        except Exception:
            pass
        if self.show_tree:
            self.toggle_tree()
        self._ensure_single()
        self.files, self.index, self.path = [], -1, None
        self.sel = set()
        self.meta = {"format": label, "orig_size": im.size, "orig_mode": im.mode}
        self.img = normalize(im)
        self.undo.clear(); self.redo.clear()
        self.dirty = True
        self.fit = True
        self.crop_mode, self.crop_rect = False, None
        self._rebuild_strip()
        self.render()
        self.update_status()
        self.flash(f"{label}: {im.width}×{im.height} — 클립보드에도 복사했어요. Ctrl+S 로 저장", 4000)

    def recycle_paths(self, paths):
        paths = [p for p in paths if os.path.exists(p)]
        if not paths:
            return
        if self.dirty and self.path in paths:
            self.dirty = False
        send_to_recycle_bin(paths)
        self.sel -= set(paths)
        self.refresh(quiet=True)

    # 즐겨찾기 폴더
    def toggle_favorite(self, folder=None):
        folder = folder or self.current_folder()
        if not folder:
            return
        favs = self.cfg.setdefault("favorites", [])
        nf = os.path.normcase(os.path.abspath(folder))
        hit = [p for p in favs if os.path.normcase(os.path.abspath(p)) == nf]
        if hit:
            for p in hit:
                favs.remove(p)
            self.flash(f"즐겨찾기에서 뺐습니다: {os.path.basename(folder.rstrip(chr(92))) or folder}")
        else:
            favs.append(os.path.normpath(folder))
            self.flash(f"★ 즐겨찾기에 넣었습니다: {os.path.basename(folder.rstrip(chr(92))) or folder}  (Ctrl+D)")
        self._tree_reload_roots()

    def _tree_reload_roots(self):
        t = getattr(self, "tree", None)
        if t is None:
            return
        for iid in t.get_children(""):
            t.delete(iid)
        self._tree_paths = {}
        for label, path in self._tree_roots():
            self._tree_add("", label, path)
        if self.current_folder():
            try:
                self._tree_reveal(self.current_folder())
            except Exception:
                pass

    def _fill_favorites(self):
        m = self.fav_menu
        m.delete(0, "end")
        cur = self.current_folder()
        favs = self.cfg.get("favorites", [])
        on = cur and any(os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(cur)) for p in favs)
        self._add(m, "이 폴더 즐겨찾기에서 빼기" if on else "★ 이 폴더를 즐겨찾기에 넣기", self.toggle_favorite, "Ctrl+D", "folder")
        if favs:
            m.add_separator()
        for p in favs:
            name = os.path.basename(p.rstrip("\\")) or p
            m.add_command(label=f"  ★ {name}", command=lambda p=p: self.open_path(p) if os.path.isdir(p) else self.flash("폴더가 없습니다"),
                          accelerator=p if len(p) < 50 else "…" + p[-48:])
        if favs:
            m.add_separator()
            dm = tk.Menu(m, tearoff=0)
            for p in favs:
                dm.add_command(label=p, command=lambda p=p: self.toggle_favorite(p))
            m.add_cascade(label="즐겨찾기 빼기", menu=dm)

    # ---------- 보이는 대로 복사 · 저장 · 캡처 ----------
    def _visible_box(self):
        """사진 보기에서 지금 화면에 보이는 부분을 원본(편집 반영) 픽셀 좌표로"""
        if self.img is None or self.show_tree:
            return None
        W, H = self.img.size
        if self.view_n > 1:
            return (0, 0, W, H)
        c = self.canvas
        cw, ch = max(1, c.winfo_width()), max(1, c.winfo_height())
        iw, ih = W, H
        if self.preview_src is not None and self.preview_scale and not self.compare:
            iw = max(1, round(self.preview_src.width / self.preview_scale))
            ih = max(1, round(self.preview_src.height / self.preview_scale))
        z = max(1e-9, self.zoom)
        x0, y0 = max(0.0, -self.ox / z), max(0.0, -self.oy / z)
        x1, y1 = min(iw, (cw - self.ox) / z), min(ih, (ch - self.oy) / z)
        fx, fy = W / iw, H / ih
        box = (max(0, int(x0 * fx)), max(0, int(y0 * fy)),
               min(W, int(round(x1 * fx))), min(H, int(round(y1 * fy))))
        if box[2] - box[0] < 1 or box[3] - box[1] < 1:
            return None
        return box

    def _visible_image(self):
        box = self._visible_box()
        if box is None:
            self.flash("사진을 크게 보는 중에만 쓸 수 있습니다" if self.show_tree else "보이는 사진이 없습니다")
            return None, None
        return self.img.crop(box), box

    def _screen_image(self):
        """사진 창에 보이는 그대로 (확대 배율 · 격자 · 여러 장 보기 포함) 화면 픽셀로"""
        from PIL import ImageGrab
        c = self.canvas
        self.root.update()
        x, y = c.winfo_rootx(), c.winfo_rooty()
        return ImageGrab.grab(bbox=(x, y, x + c.winfo_width(), y + c.winfo_height()), all_screens=True)

    def copy_visible(self):
        im, box = self._visible_image()
        if im is None:
            return
        try:
            copy_to_clipboard(im)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"복사 실패: {ex}")
        full = box == (0, 0) + self.img.size
        self.flash(f"{'사진 전체' if full else '보이는 부분'}을 원본 화질로 복사했습니다 ({im.width}×{im.height}) — 카톡 · 그림판 등에 Ctrl+V", 3500)

    def copy_original(self):
        if self.img is None:
            return self.flash("복사할 사진이 없습니다")
        try:
            copy_to_clipboard(self.img)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"복사 실패: {ex}")
        self.flash(f"사진 전체를 원본 크기로 복사했습니다 ({self.img.width}×{self.img.height})", 3000)

    def copy_screen(self):
        def go():
            try:
                im = self._screen_image()
                copy_to_clipboard(im)
            except Exception as ex:
                return messagebox.showerror(APP_NAME, f"캡처 실패: {ex}")
            self.flash(f"화면에 보이는 그대로 복사했습니다 ({im.width}×{im.height})", 3000)
        self.root.after(150, go)  # 메뉴가 닫힌 뒤 찍기

    def _ask_image_path(self, title, suffix, default_ext=None):
        base, ext = os.path.splitext(os.path.basename(self.path or "image.png"))
        ext = default_ext or ext or ".png"
        types = [("JPEG", "*.jpg"), ("PNG", "*.png"), ("WebP", "*.webp"), ("BMP", "*.bmp"),
                 ("TIFF", "*.tif"), ("모든 파일", "*.*")]
        if ext.lower() == ".png":
            types.insert(0, types.pop(1))
        p = filedialog.asksaveasfilename(title=title, initialfile=base + suffix + ext,
                                         initialdir=os.path.dirname(self.path) if self.path else self.current_folder(),
                                         defaultextension=ext, filetypes=types)
        if not p:
            return None
        if os.path.splitext(p)[1].lower() in (".jpg", ".jpeg", ".webp", ".jfif", ".jpe"):
            q = simpledialog.askinteger(APP_NAME, "화질 (1~100)", initialvalue=self.cfg.get("jpeg_quality", 95),
                                        minvalue=1, maxvalue=100, parent=self.root)
            if q is None:
                return None
            self.cfg["jpeg_quality"] = q
        return p

    def _save_extra(self, im, p, meta=True):
        """현재 사진은 그대로 두고 새 파일로만 저장"""
        try:
            self._write(p, img=im, meta=meta)
        except Exception as ex:
            messagebox.showerror(APP_NAME, f"저장 실패: {ex}")
            return False
        if self.current_folder() and os.path.normcase(os.path.dirname(os.path.abspath(p))) == \
                os.path.normcase(os.path.abspath(self.current_folder())):
            self.refresh(quiet=True)
        self.flash(f"저장했습니다: {os.path.basename(p)} ({im.width}×{im.height})", 3000)
        return True

    def save_visible(self):
        im, box = self._visible_image()
        if im is None:
            return
        p = self._ask_image_path("보이는 부분 저장 (원본 화질)", "_보이는부분")
        if p:
            self._save_extra(im, p)

    def save_screen(self):
        if self.img is None and not self.show_tree:
            return self.flash("보이는 사진이 없습니다")
        try:
            im = self._screen_image()
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"캡처 실패: {ex}")
        p = self._ask_image_path("화면 그대로 저장", "_화면", ".png")
        if p:
            self._save_extra(im, p, meta=False)

    def save_screen_later(self):
        self.root.after(150, self.save_screen)

    def crop_to_visible(self):
        box = self._visible_box()
        if box is None:
            return self.flash("사진을 크게 보는 중에만 쓸 수 있습니다")
        if box == (0, 0) + self.img.size:
            return self.flash("사진 전체가 보이고 있습니다 — 확대한 뒤 쓰세요")
        self.apply_edit(lambda im: im.crop(box), "보이는 부분으로 자르기")

    def _fill_capture(self, m):
        A = self._add
        A(m, "드래그로 영역 지정 → 복사 · 저장", self.toggle_area, "S", "area")
        m.add_separator()
        A(m, "보이는 부분 복사 (원본 화질)", self.copy_visible, "Ctrl+Alt+C", "copy")
        A(m, "보이는 부분 저장 (원본 화질)...", self.save_visible, "Ctrl+Alt+S", "save_as")
        m.add_separator()
        A(m, "사진 전체 복사 (원본 크기)", self.copy_original, "Ctrl+Shift+Alt+C", "copy")
        A(m, "다른 이름으로 저장 (원본 크기)...", self.save_as, "Ctrl+Shift+S", "save_as")
        m.add_separator()
        A(m, "화면 그대로 캡처 → 복사", self.copy_screen, "Ctrl+Alt+P", "copy")
        A(m, "화면 그대로 캡처 → 저장...", self.save_screen_later, None, "save_as")
        m.add_separator()
        A(m, "보이는 부분으로 자르기", self.crop_to_visible, None, "crop")

    def _capture_cascade(self, parent):
        cm = tk.Menu(parent, tearoff=0)
        self._fill_capture(cm)
        parent.add_cascade(label="보이는 대로 복사 · 저장", menu=cm, image=self.ic_menu["copy"], compound="left")

    def copy_paths(self):
        paths = [os.path.normpath(p) for p in self.selected_paths()] or (
            [os.path.normpath(self.current_folder())] if self.current_folder() else [])
        if not paths:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append("\r\n".join(paths))
        self.flash("경로를 복사했습니다" if len(paths) == 1 else f"경로 {len(paths)}개를 복사했습니다")

    def paste_files_into(self, folder, paths, move=False):
        srcs = [p for p in paths if os.path.exists(p)]
        if not srcs:
            return self.flash("붙여넣을 파일을 찾을 수 없습니다 (옮겨졌거나 지워졌어요)")
        nf = os.path.normcase(os.path.abspath(folder))
        if move and all(os.path.normcase(os.path.dirname(os.path.abspath(p))) == nf for p in srcs):
            return self.flash("이미 이 폴더에 있는 파일입니다")
        self._transfer(srcs, folder, move, clip=True)

    def _transfer(self, srcs, folder, move, clip=False):
        if not fileclip:
            return messagebox.showerror(APP_NAME, "파일 복사 기능을 쓸 수 없습니다 (pywin32 필요)")
        try:
            new = fileclip.transfer(srcs, folder, move=move, hwnd=self._hwnd())
        except Exception as ex:
            return messagebox.showerror(APP_NAME, str(ex))
        if move and clip:
            fileclip.clear_if_ours(srcs)
        self._after_transfer(srcs, folder, move, new)

    def _after_transfer(self, srcs, folder, move, new):
        nc = os.path.normcase
        here_dir = self.current_folder()
        here = bool(here_dir) and nc(os.path.abspath(folder)) == nc(os.path.abspath(here_dir))
        self._grid_dirs = (None, [])
        for p in list(srcs) + list(new):
            self._gthumb.pop(p, None)
        gone = {nc(os.path.abspath(p)) for p in srcs if not os.path.exists(p)}
        cur = self.path
        if here:
            files = self._scan(folder)
        else:
            files = [f for f in self.files if nc(f) not in gone]
        if cur and self.dirty and cur not in files and os.path.exists(cur):
            files.append(cur)
        self.files = files
        self._rebuild_strip()
        newset = {nc(p) for p in new}
        new_imgs = [f for f in self.files if nc(f) in newset]
        target = -1
        if here and new_imgs:
            self.sel = set(new_imgs) if len(new_imgs) > 1 else set()
            target = self.files.index(new_imgs[0])
        elif cur in self.files:
            target = self.files.index(cur)
        elif self.files:
            target = max(0, min(self.index, len(self.files) - 1))
        if cur in self.files:
            self.index = self.files.index(cur)
        if not self.files:
            self.img, self.path, self.index = None, None, -1
            self.render()
            self.update_status("폴더에 이미지가 더 없습니다")
        elif target != self.index or cur not in self.files:
            self.load(target, ask=cur in self.files)
        else:
            self.render()
            self.update_status()
        if self.show_tree and target >= 0:
            self._grid_see(target)
            self.render()
        n = len(new) or len(srcs)
        dest = os.path.basename(os.path.abspath(folder).rstrip("\\")) or folder
        self.flash(f"{n}개를 '{dest}' {'(으)로 옮겼습니다' if move else '에 복사했습니다'}", 3500)

    def _add_transfer_menus(self, m):
        for move, label in ((False, "다른 폴더로 복사"), (True, "다른 폴더로 이동")):
            sm = tk.Menu(m, tearoff=0)
            sm.configure(postcommand=lambda sm=sm, mv=move: self._fill_transfer(sm, mv))
            m.add_cascade(label=label, menu=sm, image=self.ic_menu["copy" if not move else "folder"],
                          compound="left")

    def _fill_transfer(self, m, move):
        m.delete(0, "end")
        m.add_command(label="폴더 고르기...", command=lambda: self.transfer_to(move))
        recent = [d for d in self.cfg.get("recent_dest", []) if os.path.isdir(d)][:8]
        if recent:
            m.add_separator()
            for d in recent:
                m.add_command(label=d, command=lambda d=d: self.transfer_to(move, d))

    def transfer_to(self, move, dest=None):
        paths = self.selected_paths()
        if not paths:
            return self.flash("먼저 사진을 고르세요")
        if self.dirty and self.path in paths and not self.confirm_discard():
            return
        if dest is None:
            recent = self.cfg.get("recent_dest") or []
            dest = filedialog.askdirectory(
                title=f"{len(paths)}개 파일을 {'옮길' if move else '복사할'} 폴더",
                initialdir=(recent[0] if recent and os.path.isdir(recent[0]) else self.current_folder()) or None)
            if not dest:
                return
        dest = os.path.abspath(dest)
        rest = [d for d in self.cfg.get("recent_dest", []) if os.path.normcase(d) != os.path.normcase(dest)]
        self.cfg["recent_dest"] = [dest] + rest[:7]
        if move and all(os.path.normcase(os.path.dirname(p)) == os.path.normcase(dest) for p in paths):
            return self.flash("이미 그 폴더에 있습니다")
        self._transfer(paths, dest, move)

    def new_folder(self):
        folder = self.current_folder()
        if not folder or not os.path.isdir(folder):
            return self.flash("먼저 폴더를 여세요")
        name = simpledialog.askstring(APP_NAME, "새 폴더 이름", initialvalue="새 폴더", parent=self.root)
        if not name or not name.strip():
            return
        name = name.strip()
        if re.search(r'[\\/:*?"<>|]', name):
            return messagebox.showwarning(APP_NAME, '폴더 이름에는 \\ / : * ? " < > | 를 쓸 수 없습니다')
        p, k = os.path.join(folder, name), 2
        while os.path.exists(p):
            p, k = os.path.join(folder, f"{name} ({k})"), k + 1
        try:
            os.mkdir(p)
        except OSError as ex:
            return messagebox.showerror(APP_NAME, f"폴더를 만들지 못했습니다: {ex}")
        self._grid_dirs = (None, [])
        if not self.show_tree:
            self.toggle_tree()
        dirs = self._grid_subdirs()
        self.grid_dir_sel = next((i for i, d in enumerate(dirs) if os.path.normcase(d) == os.path.normcase(p)), None)
        self.render()
        self.flash(f"'{os.path.basename(p)}' 폴더를 만들었습니다 — 더블클릭으로 열기", 3000)

    def new_window(self):
        target = self.path or self.current_folder() or ""
        if getattr(sys, "frozen", False):
            cmd = [sys.executable]
        else:
            exe = sys.executable
            w = os.path.join(os.path.dirname(exe), "pythonw.exe")
            cmd = [w if os.path.exists(w) else exe, os.path.abspath(__file__)]
        if target:
            cmd.append(target)
        try:
            subprocess.Popen(cmd, close_fds=True)
        except OSError as ex:
            messagebox.showerror(APP_NAME, f"새 창을 열지 못했습니다: {ex}")

    def properties(self, path=None):
        p = path or self.path or self.current_folder()
        if not p or not os.path.exists(p):
            return
        try:
            from win32com.shell import shell, shellcon
            shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_INVOKEIDLIST, lpVerb="properties",
                                 lpFile=os.path.normpath(p), nShow=1, hwnd=self._hwnd())
        except Exception as ex:
            messagebox.showerror(APP_NAME, f"속성을 열지 못했습니다: {ex}")

    def refresh(self, quiet=False):
        folder = self.current_folder()
        if not folder or not os.path.isdir(folder):
            return
        cur = self.path
        self._grid_dirs = (None, [])
        if not quiet:
            self._gthumb.clear()
            self._gmeta.clear()
        files = self._scan(folder)
        if cur and self.dirty and cur not in files and os.path.exists(cur):
            files.append(cur)
        self.files = files
        self.sel &= set(files)  # 없어진 파일은 선택에서도 뺀다
        self._rebuild_strip()
        if cur in files:
            self.index = files.index(cur)
            self.render()
            self.update_status()
        elif files:
            self.load(min(max(0, self.index), len(files) - 1), ask=False)
        else:
            self.img, self.path, self.index = None, None, -1
            self.render()
            self.update_status("이미지가 없는 폴더입니다")
        if not quiet:
            self.flash("새로 고침")

    def _watch_folder(self):
        """목록을 보는 동안 탐색기 등에서 파일이 들어오거나 빠지면 창을 누르지 않아도 반영한다.
        느린 네트워크 폴더에서 화면이 멈추지 않게 확인은 따로 도는 스레드에서 한다."""
        try:
            folder = self.current_folder()
            busy = (not self.show_tree or self.dirty or not folder or self.root.grab_current() is not None
                    or ctypes.windll.user32.GetAsyncKeyState(1) & 0x8000)  # 끌기 · 선택 중
            res, self._watch_res = self._watch_res, None
            if res and not busy and res[0] == folder and res[1] == res[2]:  # 0.4초 동안 더 안 바뀌었을 때만
                old = self._scan_mtime.get(os.path.normcase(folder))
                if old is not None and res[2] != old:
                    self.refresh(quiet=True)
            t = getattr(self, "_watch_thread", None)
            if not busy and not (t and t.is_alive()):
                def look(folder=folder):
                    try:
                        a = os.path.getmtime(folder)
                        time.sleep(0.4)
                        self._watch_res = (folder, a, os.path.getmtime(folder))
                    except OSError:
                        pass
                self._watch_thread = threading.Thread(target=look, daemon=True)
                self._watch_thread.start()
        except (KeyError, tk.TclError):
            pass
        self.root.after(1000, self._watch_folder)

    def _maybe_refresh(self):
        """창으로 돌아왔을 때 탐색기 등에서 폴더 내용이 바뀌었으면 조용히 새로 고침"""
        folder = self.current_folder()
        if not folder or self.dirty or not (self.files or self.show_tree):
            return
        try:
            mt = os.path.getmtime(folder)
        except OSError:
            return
        old = self._scan_mtime.get(os.path.normcase(folder))
        if old is not None and mt != old:
            self.refresh(quiet=True)

    # ---------- 여러 장 선택 (Shift · Ctrl 클릭) ----------
    def _select_click(self, i, e):
        """Shift / Ctrl 클릭 처리. 처리했으면 True"""
        shift, ctrl = bool(e.state & 0x1), bool(e.state & 0x4)
        if not (shift or ctrl) or not (0 <= i < len(self.files)):
            return False
        if shift:
            a = self._anchor if self._anchor is not None and self._anchor < len(self.files) else max(0, self.index)
            lo, hi = sorted((a, i))
            rng = set(self.files[lo:hi + 1])
            self.sel = (self.sel | rng) if ctrl else rng
        else:
            if not self.sel and 0 <= self.index < len(self.files):
                self.sel.add(self.files[self.index])
            p = self.files[i]
            if p in self.sel:
                self.sel.discard(p)
            else:
                self.sel.add(p)
            self._anchor = i
        if i != self.index and (self.files[i] in self.sel or not self.sel):
            self.load(i)
        self._sel_changed()
        return True

    def _sel_changed(self):
        if len(self.sel) == 1:
            p = next(iter(self.sel))
            self.sel.clear()
            if p in self.files and p != self.path:
                self.load(self.files.index(p))
        self._draw_strip_sel()
        self.render()
        self.update_status()

    def select_all(self):
        if not self.show_tree and self.img is not None:
            return self.select_area_all()
        if not self.files:
            return
        self.sel = set(self.files) if len(self.files) > 1 else set()
        self._anchor = 0
        self._sel_changed()

    def _drag_idxs(self, i):
        if i is not None and 0 <= i < len(self.files) and self.files[i] in self.sel:
            return self._sel_indices()
        return [i]

    def _draw_strip_sel(self):
        s = self.strip
        s.delete("msel")
        for i in (self._sel_indices() if self.sel else ()):
            x = i * TILE_W + 7
            s.create_rectangle(x - 2, 4, x + THUMB + 2, 8 + THUMB, outline="#b9a6f7", width=2, tags=("msel",))
            s.create_oval(x + 3, 9, x + 17, 23, fill=ACCENT, outline="white", tags=("msel",))
            s.create_text(x + 10, 16, text="✓", fill="white", font=("Segoe UI Symbol", 7, "bold"), tags=("msel",))
        s.tag_raise("hl")

    # ---------- 뒤로 · 앞으로 (마우스 측면 버튼 · Alt+←/→) ----------
    def nav_back(self):
        if self.fullscreen:
            return self.toggle_fullscreen()
        if self.crop_mode:
            return self._end_selection()
        if not self.show_tree:  # 사진 크게 보기 → 썸네일 목록으로
            return self.toggle_tree()
        if self._hist_back:
            target = self._hist_back.pop()
            cur = self.current_folder()
            if cur:
                self._hist_fwd.append(cur)
            return self._go_hist(target)
        self.go_up()

    def nav_forward(self):
        if self.fullscreen or not self.show_tree:
            return
        if self._hist_fwd:
            target = self._hist_fwd.pop()
            cur = self.current_folder()
            if cur:
                self._hist_back.append(cur)
            return self._go_hist(target)
        if self.img is not None and self.grid_dir_sel is None:  # 목록 → 고른 사진 크게
            self.toggle_tree()

    # 마우스 측면 버튼: 사진 보기(전체 화면 포함)에서는 이전·다음 사진, 목록에서는 뒤로·앞으로
    def side_back(self):
        if self.crop_mode:
            return self._end_selection()
        if self.fullscreen or not self.show_tree:
            return self.prev()
        self.nav_back()

    def side_forward(self):
        if self.crop_mode:
            return self._end_selection()
        if self.fullscreen or not self.show_tree:
            return self.next()
        self.nav_forward()

    def _go_hist(self, folder):
        if not os.path.isdir(folder):
            return self.flash("그 폴더가 더 이상 없습니다")
        self._hist_nav = True
        try:
            self.open_path(folder)
        finally:
            self._hist_nav = False

    def go_up_any(self):
        if not self.show_tree:
            self.toggle_tree()
        self.go_up()

    # ---------- 주소창 · 찾기 ----------
    def _build_addrbar(self):
        bar = self.addr = tk.Frame(self.root, bg=PANEL)
        inner = tk.Frame(bar, bg=PANEL)
        inner.pack(fill="x", padx=8, pady=(0, 6))

        def navbtn(text, cmd, tip):
            lb = tk.Label(inner, text=text, bg=PANEL, fg=FG, font=("Segoe UI Symbol", 12), padx=8, cursor="hand2")
            lb.pack(side="left", padx=1)
            lb.bind("<Button-1>", lambda e: cmd())
            lb.bind("<Enter>", lambda e: (lb.configure(bg=HOVER_BG), self.tooltip.schedule(lb, tip)))
            lb.bind("<Leave>", lambda e: (lb.configure(bg=PANEL), self.tooltip.cancel()))
            return lb
        navbtn("←", self.nav_back, "뒤로  Alt+← · 마우스 뒤로 버튼")
        navbtn("→", self.nav_forward, "앞으로  Alt+→ · 마우스 앞으로 버튼")
        navbtn("↑", self.go_up_any, "위 폴더  Alt+↑")

        def entry_box(parent, var, **kw):
            box = tk.Frame(parent, bg=PANEL2, highlightthickness=1, highlightbackground=PANEL2)
            ent = tk.Entry(box, textvariable=var, relief="flat", bg=PANEL2, fg=FG, insertbackground=FG,
                           font=("Malgun Gothic", 10), selectbackground="#cdbdfa", selectforeground=FG, **kw)

            def fin(e):
                box.configure(highlightbackground=ACCENT, bg="white")
                ent.configure(bg="white")
                for w in box.winfo_children():
                    if isinstance(w, tk.Label):
                        w.configure(bg="white")
                ent.after_idle(lambda: ent.select_range(0, "end"))

            def fout(e):
                box.configure(highlightbackground=PANEL2, bg=PANEL2)
                ent.configure(bg=PANEL2)
                for w in box.winfo_children():
                    if isinstance(w, tk.Label):
                        w.configure(bg=PANEL2)
            ent.bind("<FocusIn>", fin, add="+")
            ent.bind("<FocusOut>", fout, add="+")
            ent.bind("<Control-a>", lambda e: (ent.select_range(0, "end"), ent.icursor("end"), "break")[-1])
            return box, ent

        # 보기 방식 (맨 오른쪽)
        vb = self.view_btn = tk.Label(inner, text="▦ 보기 ▾", bg=PANEL2, fg=FG, cursor="hand2", padx=10, pady=4,
                                      font=("Malgun Gothic", 9, "bold"))
        vb.pack(side="right", padx=(6, 0))
        vb.bind("<Button-1>", lambda e: (self.tooltip.cancel(), self._list_mode_menu(vb)))
        vb.bind("<Enter>", lambda e: (vb.configure(bg=ACTIVE_BG), self.tooltip.schedule(
            vb, "파일 목록 보기 방식\n아이콘 크기 · 목록 · 자세히   (목록에서 Ctrl+휠)")))
        vb.bind("<Leave>", lambda e: (vb.configure(bg=PANEL2), self.tooltip.cancel()))

        # 찾기 (오른쪽)
        self.find_var = tk.StringVar()
        fbox, fe = entry_box(inner, self.find_var, width=20)
        fbox.pack(side="right", padx=(6, 0))
        tk.Label(fbox, text="🔍", bg=PANEL2, font=("Segoe UI Emoji", 9)).pack(side="left", padx=(6, 0))
        fe.pack(side="left", ipady=3, padx=(2, 4))
        fx = tk.Label(fbox, text="✕", bg=PANEL2, fg=FG_DIM, cursor="hand2", font=("Malgun Gothic", 9))
        fx.bind("<Button-1>", lambda e: (self.find_var.set(""), self._apply_filter(), self.canvas.focus_set()))
        ph = tk.Label(fbox, text="이 폴더에서 찾기  Ctrl+F", bg=PANEL2, fg=FG_DIM, font=("Malgun Gothic", 9),
                      cursor="xterm")
        ph.bind("<Button-1>", lambda e: fe.focus_set())
        self.find_entry = fe

        def find_ui(*_):
            has = bool(self.find_var.get())
            try:
                focused = self.root.focus_get() is fe
            except (KeyError, tk.TclError):
                focused = False
            if has or focused:
                ph.place_forget()
            else:
                ph.place(in_=fe, x=2, rely=0.5, anchor="w")
            if has:
                fx.pack(side="left", padx=(0, 6))
            else:
                fx.pack_forget()
        self._find_job = None
        self.find_var.trace_add("write", lambda *a: (find_ui(), self._find_changed()))
        fe.bind("<FocusIn>", lambda e: find_ui(), add="+")
        fe.bind("<FocusOut>", lambda e: find_ui(), add="+")
        fe.bind("<Escape>", lambda e: (self.find_var.set(""), self._apply_filter(), self.canvas.focus_set()))
        fe.bind("<Return>", lambda e: (self._apply_filter(), self.canvas.focus_set()))
        fe.bind("<Down>", lambda e: (self._apply_filter(), self.canvas.focus_set()))
        self.root.after_idle(find_ui)

        # 주소 (가운데, 남는 폭 전부)
        self.addr_var = tk.StringVar()
        abox, ae = entry_box(inner, self.addr_var)
        abox.pack(side="left", fill="x", expand=True, padx=(6, 0))
        icon = tk.Label(abox, text="📁", bg=PANEL2, font=("Segoe UI Emoji", 9), cursor="xterm")
        icon.pack(side="left", padx=(6, 0))
        icon.bind("<Button-1>", lambda e: self._addr_edit())
        cp = tk.Label(abox, text="복사", bg=PANEL2, fg=ACCENT, cursor="hand2", font=("Malgun Gothic", 9, "bold"),
                      padx=8)
        cp.pack(side="right")
        cp.bind("<Button-1>", lambda e: self._addr_copy())
        cp.bind("<Enter>", lambda e: self.tooltip.schedule(cp, "이 경로를 클립보드에 복사"))
        cp.bind("<Leave>", lambda e: self.tooltip.cancel())
        self.addr_box, self.addr_entry = abox, ae
        # 평소에는 탐색기처럼 폴더 단계 글자(누르면 그 폴더로, › 누르면 하위 폴더 목록),
        # 빈 곳을 누르거나 Ctrl+L · Alt+D 를 누르면 경로를 직접 입력하는 칸으로 바뀐다
        self._crumb_font = ("Malgun Gothic", 10)
        cf = self.crumb_frame = tk.Frame(abox, bg=PANEL2, height=round(26 * self.ui_scale), cursor="xterm")
        cf.pack_propagate(False)
        cf.bind("<Button-1>", lambda e: self._addr_edit())
        cf.bind("<Configure>", lambda e: self._crumbs_later())
        cf.bind("<Map>", lambda e: self._crumbs_later())
        self._crumb_key, self._crumb_job = None, None
        ae.bind("<Return>", lambda e: self._addr_go())
        ae.bind("<Escape>", lambda e: (self._addr_update(force=True), self.canvas.focus_set()))
        ae.bind("<FocusOut>", lambda e: (self._addr_update(force=True), self._addr_show_crumbs()), add="+")
        self._addr_show_crumbs()

    # ---------- 주소창: 폴더 단계 (탐색기식) ----------
    def _addr_edit(self):
        if self.fullscreen:
            self.toggle_fullscreen()
        self.crumb_frame.pack_forget()
        self._addr_update(force=True)
        self.addr_entry.pack(side="left", fill="x", expand=True, ipady=3, padx=(2, 4))
        self.addr_entry.focus_set()
        self.addr_entry.after_idle(lambda: (self.addr_entry.select_range(0, "end"), self.addr_entry.icursor("end")))

    def _addr_show_crumbs(self):
        self.addr_entry.pack_forget()
        self.crumb_frame.pack(side="left", fill="x", expand=True, padx=(2, 4))
        self._crumb_key = None
        self._crumbs_later()

    def _addr_editing(self):
        try:
            return self.root.focus_get() is self.addr_entry
        except (KeyError, tk.TclError):
            return False

    def _crumbs_later(self):
        if not hasattr(self, "crumb_frame"):
            return
        if self._crumb_job:
            self.root.after_cancel(self._crumb_job)
        self._crumb_job = self.root.after(30, self._crumbs_build)

    @staticmethod
    def _path_steps(folder):
        """'Z:\\가\\나' → [('Z:', 'Z:\\'), ('가', 'Z:\\가'), ('나', 'Z:\\가\\나')]"""
        folder = os.path.abspath(folder)
        if folder.startswith("\\\\"):  # 네트워크 경로 \\서버\공유\…
            parts = [x for x in folder.split("\\") if x]
            root = "\\\\" + "\\".join(parts[:2]) + "\\"
            steps = [("\\\\" + "\\".join(parts[:2]), root)]
            cur = root
            for part in parts[2:]:
                cur = os.path.join(cur, part)
                steps.append((part, cur))
            return steps
        drive, rest = os.path.splitdrive(folder)
        cur = drive + "\\" if drive else os.sep
        steps = [(drive or os.sep, cur)]
        for part in [x for x in re.split(r"[\\/]+", rest) if x]:
            cur = os.path.join(cur, part)
            steps.append((part, cur))
        return steps

    def _crumbs_build(self):
        self._crumb_job = None
        cf = self.crumb_frame
        if not cf.winfo_manager():  # 입력 모드
            return
        folder = self.current_folder()
        fname = os.path.basename(self.path) if (self.path and self.files and not self.show_tree) else ""
        avail = cf.winfo_width()
        key = (folder, fname, avail)
        if key == self._crumb_key:
            return
        self._crumb_key = key
        for w in cf.winfo_children():
            w.destroy()
        if not folder:
            tk.Label(cf, text="폴더를 열거나 경로를 입력하세요 (여기를 누르기)", bg=PANEL2, fg=FG_DIM,
                     font=self._crumb_font).pack(side="left")
            return
        import tkinter.font as tkfont
        fn = tkfont.Font(root=self.root, font=self._crumb_font)
        fb = tkfont.Font(root=self.root, family="Malgun Gothic", size=10, weight="bold")
        steps = self._path_steps(folder)
        pad = 12
        arrow_w = fn.measure("›") + 8
        widths = [(fb if i == len(steps) - 1 else fn).measure(n) + pad + arrow_w for i, (n, _) in enumerate(steps)]
        tail_w = fn.measure(fname) + 16 if fname else 0
        start = 0
        more_w = fn.measure("«") + pad + arrow_w
        while start < len(steps) - 1 and sum(widths[start:]) + tail_w + (more_w if start else 0) > avail - 24:
            start += 1
        if fname and sum(widths[start:]) + tail_w + (more_w if start else 0) > avail - 24:
            fname = ""  # 자리가 없으면 파일 이름은 빼고 폴더 단계만

        def crumb(text, cmd, bold=False, tip=None):
            lb = tk.Label(cf, text=text, bg=PANEL2, fg=FG, cursor="hand2", padx=5, font=fb if bold else fn)
            lb.pack(side="left", fill="y")
            lb.bind("<Button-1>", lambda e: cmd())
            lb.bind("<Enter>", lambda e: (lb.configure(bg=ACTIVE_BG), tip and self.tooltip.schedule(lb, tip)))
            lb.bind("<Leave>", lambda e: (lb.configure(bg=PANEL2), self.tooltip.cancel()))
            return lb

        def arrow(path):
            lb = tk.Label(cf, text="›", bg=PANEL2, fg=FG_DIM, cursor="hand2", padx=3, font=fn)
            lb.pack(side="left", fill="y")
            lb.bind("<Button-1>", lambda e: self._crumb_menu(path, lb))
            lb.bind("<Enter>", lambda e: lb.configure(bg=ACTIVE_BG, fg=FG))
            lb.bind("<Leave>", lambda e: lb.configure(bg=PANEL2, fg=FG_DIM))

        if start:  # 앞쪽이 길어 안 보이는 단계들
            crumb("«", lambda: self._crumb_hidden_menu(steps[:start]), tip="앞쪽 폴더")
            arrow(steps[start - 1][1])
        for i in range(start, len(steps)):
            name, path = steps[i]
            last = i == len(steps) - 1
            crumb(name, lambda p=path: self._crumb_go(p), bold=last and not fname, tip=path)
            if not last or fname:
                arrow(path)
        if fname:
            tk.Label(cf, text=fname, bg=PANEL2, fg=FG_DIM, padx=5, font=fn).pack(side="left", fill="y")

    def _crumb_go(self, path):
        self.canvas.focus_set()
        cur = self.current_folder()
        if cur and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(cur)):
            if not self.show_tree:  # 사진을 보던 중이면 그 폴더 목록으로
                self.toggle_tree()
            return
        if not os.path.isdir(path):
            return self.flash("그 폴더가 없습니다")
        self.open_path(path)
        if not self.show_tree:
            self.toggle_tree()

    def _crumb_menu(self, path, widget):
        """'›' 를 누르면 그 폴더 안의 하위 폴더 목록"""
        m = tk.Menu(self.root, tearoff=0)
        subs = self._subdirs(path)
        cur = os.path.normcase(os.path.abspath(self.current_folder() or ""))
        for sp in subs[:80]:
            on = cur == os.path.normcase(sp) or cur.startswith(os.path.normcase(sp) + os.sep)
            m.add_command(label=("▸ " if on else "   ") + os.path.basename(sp), command=lambda sp=sp: self._crumb_go(sp))
        if len(subs) > 80:
            m.add_command(label=f"… 외 {len(subs) - 80}개", state="disabled")
        if not subs:
            m.add_command(label="(하위 폴더 없음)", state="disabled")
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

    def _crumb_hidden_menu(self, steps):
        m = tk.Menu(self.root, tearoff=0)
        for name, sp in reversed(steps):
            m.add_command(label=sp, command=lambda sp=sp: self._crumb_go(sp))
        w = self.crumb_frame
        m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())

    def _addr_update(self, force=False):
        if not hasattr(self, "addr_var"):
            return
        try:
            if not force and self.root.focus_get() is self.addr_entry:
                return  # 입력 중에는 건드리지 않는다
        except (KeyError, tk.TclError):
            pass
        folder = self.current_folder()
        if self.path and self.files and not self.show_tree:
            t = os.path.normpath(self.path)
        else:
            t = os.path.normpath(folder) if folder else ""
        if self.addr_var.get() != t:
            self.addr_var.set(t)
        if not self._addr_editing():
            self._crumbs_later()

    def _addr_copy(self):
        t = self.addr_var.get().strip()
        if t:
            self.root.clipboard_clear()
            self.root.clipboard_append(t)
            self.flash("경로를 복사했습니다")

    def focus_address(self):
        self._addr_edit()

    def focus_find(self):
        if self.fullscreen:
            self.toggle_fullscreen()
        self.find_entry.focus_set()

    def _addr_go(self):
        raw = self.addr_var.get().strip().strip('"').strip()
        if not raw:
            return
        p = os.path.expandvars(os.path.expanduser(raw))
        if len(p) == 2 and p[1] == ":":
            p += "\\"
        if os.path.isdir(p) or os.path.isfile(p):
            if os.path.isfile(p) and os.path.splitext(p)[1].lower() not in EXTS:
                return self.flash("사진 파일이 아닙니다")
            self.canvas.focus_set()
            self.open_path(p)
            self._addr_update(force=True)
            return
        if not any(ch in p for ch in "\\/:"):  # 경로가 아니면 이 폴더에서 이름 찾기
            self.canvas.focus_set()
            self._addr_update(force=True)
            self.find_var.set(raw)
            return self._apply_filter()
        self.flash(f"찾을 수 없는 경로입니다: {raw}", 3000)

    def _find_changed(self):
        if self._find_job:
            self.root.after_cancel(self._find_job)
        self._find_job = self.root.after(250, self._apply_filter)

    def _apply_filter(self):
        if self._find_job:
            self.root.after_cancel(self._find_job)
        self._find_job = None
        q = self.find_var.get().strip()
        if q == self._filter:
            return
        folder = self.current_folder()
        if not folder or not os.path.isdir(folder):
            return
        self._filter = q
        cur = self.path
        if q and not self.show_tree:
            self.toggle_tree()
        files = self._scan(folder)
        if cur and self.dirty and cur not in files:
            files.append(cur)
        self.files = files
        self.sel.clear()
        self.grid_top = 0
        self.grid_dir_sel = None
        self._rebuild_strip()
        if cur in files:
            self.index = files.index(cur)
            self.render()
            self.update_status()
        elif files:
            self.load(0, ask=False)
        else:
            self.img, self.path, self.index = None, None, -1
            self.render()
            self.update_status()
        if q:
            self.flash(f"'{q}' 이(가) 들어간 사진 {len(files)}장", 2500)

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
        elif purpose == "redeye":
            self.apply_edit(lambda im: correct.red_eye(im, box), "적목 제거")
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

    def toggle_area(self):
        """툴바 '영역 복사' · S 키: 드래그로 영역을 지정해 복사 · 저장 (다시 누르면 끝내기)"""
        if self.img is None:
            return
        if self.crop_mode and self.sel_purpose == "select":
            self._end_selection()
        else:
            if self.show_tree:  # 목록에서 눌렀으면 고른 사진을 크게 열고 시작
                self.toggle_tree()
            self._start_select()
            self.render()
        self._update_tool_states()

    def select_area_all(self):
        """사진 보기에서 Ctrl+A: 사진 전체를 영역으로 선택"""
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
        self._update_tool_states()  # 자르기 · 영역 복사 단추 불빛
        if not want:
            return
        bar = tk.Frame(self.canvas, bg=PANEL, padx=8, pady=6, highlightthickness=1,
                       highlightbackground=PANEL2)
        title = {"crop": "✂ 자르기", "mosaic": "▦ 모자이크", "blur": "◌ 흐리게", "redeye": "👁 적목 제거",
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
            chip("전체  Ctrl+A", self.select_area_all)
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
        elif self.sel:
            self.sel.clear()
            self._sel_changed()
        elif self._filter:
            self.find_var.set("")
            self._apply_filter()
        elif self.show_tree:
            self.toggle_tree()

    # ---------- 대화상자 공통 ----------
    def _dialog(self, title):
        d = tk.Toplevel(self.root)
        d.title(title)
        d.configure(bg=PANEL)
        d.transient(self.root)
        d.resizable(False, False)
        tk.Frame(d, bg="#b9a6f7", height=5).pack(fill="x")   # 상큼한 위쪽 띠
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
    def adjust_dialog(self, preset=None):
        """✨ 이미지 보정: 빛 · 색 · 디테일 슬라이더, 추천 보정, 히스토그램, 흰색 맞추기 스포이드"""
        if self.img is None:
            return
        self._ensure_single()
        d, f = self._dialog("✨ 이미지 보정")
        sc = self.ui_scale
        proxy = self.img
        if max(proxy.size) > 1400:
            proxy = self.img.copy()
            proxy.thumbnail((1400, 1400), Image.BILINEAR)
        vars_ = {}
        labels = {}
        job = [None]
        hist_img = [None]
        busy = [False]

        def params():
            out = {}
            for k, v in vars_.items():
                try:
                    out[k] = float(v.get())
                except (tk.TclError, ValueError):
                    out[k] = 0.0
            return out

        def update(*_):
            if job[0]:
                d.after_cancel(job[0])
            job[0] = d.after(90, do_preview)

        def do_preview():
            job[0] = None
            p = params()
            try:
                out = correct.apply(proxy, p)
            except Exception as ex:
                self.flash(f"보정 미리보기 실패: {ex}")
                return
            self.preview_src = None if correct.is_neutral(p) else out
            self.render()
            hist_img[0] = ImageTk.PhotoImage(correct.histogram(out, round(300 * sc), round(78 * sc)))
            hist.delete("all")
            hist.create_image(0, 0, image=hist_img[0], anchor="nw")

        # ── 위: 추천 보정 ──
        top = tk.Frame(f, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text="추천 보정", bg=PANEL, fg=ACCENT, font=("Malgun Gothic", 10, "bold")).pack(anchor="w")
        chips = tk.Frame(top, bg=PANEL)
        chips.pack(fill="x", pady=(4, 8))

        def set_values(vals):
            for k, v in vars_.items():
                v.set(correct.NEUTRAL[k])
            for k, v in (vals or {}).items():
                if k in vars_:
                    vars_[k].set(v)
            update()

        def use_preset(name, vals):
            if vals is None:  # ✨ 자동
                vals = correct.auto_params(self.img)
            set_values(vals)
            for n, c in chip_w.items():
                c.configure(bg=ACTIVE_BG if n == name else PANEL2, fg=ACCENT if n == name else FG)

        chip_w = {}
        for i, (name, vals) in enumerate(correct.PRESETS):
            c = tk.Label(chips, text=name, bg=PANEL2, fg=FG, padx=10, pady=4, cursor="hand2",
                         font=("Malgun Gothic", 9, "bold" if name.startswith("✨") else "normal"))
            c.grid(row=i // 7, column=i % 7, padx=2, pady=2, sticky="ew")
            c.bind("<Button-1>", lambda e, n=name, v=vals: use_preset(n, v))
            c.bind("<Enter>", lambda e, c=c: c.configure(bg=HOVER_BG) if c.cget("bg") == PANEL2 else None)
            c.bind("<Leave>", lambda e, c=c: c.configure(bg=PANEL2) if c.cget("bg") == HOVER_BG else None)
            chip_w[name] = c

        # ── 가운데: 탭(빛 · 색 · 디테일) + 히스토그램 ──
        mid = tk.Frame(f, bg=PANEL)
        mid.pack(fill="both", expand=True)
        st = ttk.Style(d)
        st.configure("Cor.TNotebook", background=PANEL, borderwidth=0, tabmargins=(0, 0, 0, 0))
        st.configure("Cor.TNotebook.Tab", background=PANEL2, foreground=FG, padding=(16, 6),
                     font=("Malgun Gothic", 10, "bold"), borderwidth=0)
        st.map("Cor.TNotebook.Tab", background=[("selected", ACCENT)], foreground=[("selected", "white")])
        nb = ttk.Notebook(mid, style="Cor.TNotebook")
        nb.pack(side="left", fill="both", expand=True)

        def fmt(k, v):
            if k == "exposure":
                return f"{v:+.2f} EV"
            return f"{v:+.0f}" if k not in ("sharpen", "denoise", "fade") else f"{v:.0f}"

        for title, items in correct.GROUPS:
            page = ttk.Frame(nb, padding=(10, 10))
            nb.add(page, text=title)
            for r, (k, label, lo, hi) in enumerate(items):
                v = tk.DoubleVar(value=correct.NEUTRAL[k])
                vars_[k] = v
                lb = ttk.Label(page, text=label, cursor="hand2")
                lb.grid(row=r, column=0, sticky="w", pady=4)
                lb.bind("<Double-Button-1>", lambda e, k=k: (vars_[k].set(correct.NEUTRAL[k]), update()))
                ttk.Scale(page, from_=lo, to=hi, variable=v, length=round(250 * sc),
                          command=update).grid(row=r, column=1, padx=8)
                val = ttk.Label(page, width=8, style="Dim.TLabel")
                val.grid(row=r, column=2, sticky="w")
                labels[k] = val
                v.trace_add("write", lambda *a, k=k, v=v, val=val: val.configure(text=fmt(k, v.get())))
                val.configure(text=fmt(k, v.get()))
            ttk.Label(page, text="이름을 더블클릭하면 그 항목만 0으로", style="Dim.TLabel",
                      font=("Malgun Gothic", 8)).grid(row=len(items), column=0, columnspan=3, sticky="w", pady=(6, 0))

        side = tk.Frame(mid, bg=PANEL)
        side.pack(side="right", fill="y", padx=(12, 0))
        tk.Label(side, text="히스토그램", bg=PANEL, fg=FG_DIM, font=("Malgun Gothic", 9)).pack(anchor="w")
        hist = tk.Canvas(side, width=round(300 * sc), height=round(78 * sc), bg="#f8f5ff",
                         highlightthickness=1, highlightbackground=PANEL2)
        hist.pack(pady=(2, 10))

        def pick_white():
            def got(rgb):
                t, m = correct.neutral_from_sample(rgb)
                vars_["temp"].set(round(t))
                vars_["tint"].set(round(m))
                nb.select(1)
                update()
                try:
                    d.grab_set()
                except tk.TclError:
                    pass
            self._pick_cb = got
            self.canvas.configure(cursor="tcross")
            d.grab_release()
            self.flash("사진에서 흰색이나 회색이어야 할 곳을 클릭하세요", 3500)

        ttk.Button(side, text="🎯 흰색 맞추기 (스포이드)", command=pick_white).pack(fill="x")
        tk.Label(side, text="흰 벽 · 회색 물건을 찍으면\n색 틀어짐을 바로잡습니다", bg=PANEL, fg=FG_DIM,
                 font=("Malgun Gothic", 8), justify="left").pack(anchor="w", pady=(2, 10))
        hold = tk.Label(side, text="👁 누르고 있으면 원본", bg=PANEL2, fg=FG, pady=6, cursor="hand2",
                        font=("Malgun Gothic", 9, "bold"))
        hold.pack(fill="x")
        saved = [None]

        def show_orig(on):
            if on:
                saved[0] = self.preview_src
                self.preview_src = None
            else:
                self.preview_src = saved[0]
            self.render()
        hold.bind("<ButtonPress-1>", lambda e: show_orig(True))
        hold.bind("<ButtonRelease-1>", lambda e: show_orig(False))

        # ── 아래: 버튼 ──
        def close(apply):
            if job[0]:
                d.after_cancel(job[0])
            p = params()
            self._pick_cb = None
            self.canvas.configure(cursor="arrow")
            self.preview_src = None
            self.cfg["last_adjust"] = p
            d.destroy()
            if apply and not correct.is_neutral(p):
                self.apply_edit(lambda im: correct.apply(im, p), "이미지 보정")
            else:
                self.render()

        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=(12, 0))
        ttk.Button(bf, text="모두 0으로", command=lambda: use_preset("원본", {})).pack(side="left")
        last = self.cfg.get("last_adjust")
        if last and not correct.is_neutral(last):
            ttk.Button(bf, text="지난번 보정 다시", command=lambda: set_values(last)).pack(side="left", padx=6)
        ttk.Button(bf, text="취소", command=lambda: close(False)).pack(side="right", padx=4)
        ttk.Button(bf, text="적용", style="Accent.TButton", command=lambda: close(True)).pack(side="right")
        d.protocol("WM_DELETE_WINDOW", lambda: close(False))
        d.bind("<Return>", lambda e: close(True))
        d.bind("<Escape>", lambda e: close(False))
        self._center(d)
        # 보정 창이 사진을 가리지 않게 오른쪽 아래로
        d.update_idletasks()
        x = self.root.winfo_rootx() + self.root.winfo_width() - d.winfo_width() - 20
        y = self.root.winfo_rooty() + self.root.winfo_height() - d.winfo_height() - 60
        d.geometry(f"+{max(0, x)}+{max(0, y)}")
        if preset:
            for name, vals in correct.PRESETS:
                if name == preset:
                    use_preset(name, vals)
        else:
            do_preview()

    def auto_correct(self):
        """✨ 한 번에 자동 보정"""
        if self.img is None:
            return
        p = correct.auto_params(self.img)
        self.apply_edit(lambda im: correct.apply(im, p), "자동 보정")

    def red_eye_mode(self):
        self.toggle_crop("redeye")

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
    def _write(self, path, fmt=None, img=None, meta=True):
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
        if meta and fmt in ("JPEG", "PNG", "WEBP", "TIFF"):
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
        if len(self.sel) > 1:
            return alsee.rename_dialog(self)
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

    def delete_file(self, permanent=False):
        paths = [p for p in self.selected_paths() if os.path.exists(p)]
        if not paths:
            return
        self.stop_slideshow()
        n = len(paths)
        what = f"{n}개 파일을" if n > 1 else f"'{os.path.basename(paths[0])}' 을(를)"
        if permanent:
            ok = messagebox.askyesno(APP_NAME, f"{what} 영구 삭제할까요?\n휴지통을 거치지 않아 되돌릴 수 없습니다.")
        else:
            ok = messagebox.askyesno(APP_NAME, f"{what} 휴지통으로 보낼까요?")
        if not ok:
            return
        err = None
        try:
            if permanent:
                for p in paths:
                    os.remove(p)
            else:
                send_to_recycle_bin(paths)
        except Exception as ex:
            err = str(ex)
        nc = os.path.normcase
        gone = {nc(p) for p in paths if not os.path.exists(p)}
        if self.path and nc(self.path) in gone:
            self.dirty = False
        for p in paths:
            self._gthumb.pop(p, None)
        old = self.index
        cur = self.path
        self.files = [f for f in self.files if nc(f) not in gone]
        self.sel.clear()
        self._rebuild_strip()
        if err:
            messagebox.showerror(APP_NAME, err)
        if self.files and cur in self.files:
            self.index = self.files.index(cur)
            self.render()
            self.update_status()
        elif self.files:
            self.load(min(max(0, old), len(self.files) - 1), ask=False)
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
        gps = alsee.gps_of(self.path)
        if gps:
            rows_n = len(rows)
            ttk.Label(f, text="촬영 위치", style="Dim.TLabel").grid(row=rows_n, column=0, sticky="nw", padx=(0, 12), pady=2)
            ttk.Label(f, text=f"📍 {gps[0]}, {gps[1]}").grid(row=rows_n, column=1, sticky="w", pady=2)
            rows.append(("", ""))
        bf = ttk.Frame(f)
        bf.grid(row=len(rows), column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(bf, text="닫기", command=d.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(bf, text="자세히 (EXIF 전체 · 지도)", command=lambda: (d.destroy(), alsee.exif_dialog(self))).pack(side="right")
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
            res, err, mine = None, None, []
            try:
                m = updater.check(retry=not silent)
                if m:
                    mine = updater.local_edits(m) if hasattr(updater, "local_edits") else []
                    if mine:
                        res = m  # 이 PC에서 고친 파일이 있으면 바로 덮어쓰지 않고 물어본다
                    else:
                        res = updater.install(m)
            except Exception as ex:
                err = ex
            self.root.after(0, lambda: self._update_done(res, err, silent, mine))
        threading.Thread(target=work, daemon=True).start()

    def _update_conflict(self, manifest, mine):
        names = ", ".join(mine[:6]) + (" …" if len(mine) > 6 else "")
        if not messagebox.askyesno(
                APP_NAME, f"GitHub 에 새 버전({manifest.get('version')})이 있지만, 이 PC에서 고친 파일이 있습니다:\n{names}\n\n"
                          "업데이트하면 이 PC에서 고친 내용이 GitHub 버전으로 바뀝니다.\n그래도 업데이트할까요?",
                icon="warning", default="no"):
            return
        try:
            updater.install(manifest)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, f"업데이트하지 못했습니다.\n{ex}")
        self._update_done(manifest, None, False)

    def _update_done(self, manifest, err, silent, mine=None):
        self._updating = False
        if err is None and manifest and mine:
            if silent:
                return self.flash("GitHub 에 새 버전이 있습니다 — 이 PC에서 고친 파일이 있어 자동으로 바꾸지 않았어요 (도움말 → 업데이트 확인)", 6000)
            return self._update_conflict(manifest, mine)
        if isinstance(err, updater.NeedInstaller):   # 자동으로는 한 번만 알린다 (그 버전은 막아 둠)
            if messagebox.askyesno(APP_NAME, "새 버전이 있지만 이 설치판에서는 자동으로 바꿀 수 없습니다.\n"
                                             "설치 파일을 새로 받아 설치해 주세요.\n\n다운로드 페이지를 열까요?"):
                import webbrowser
                webbrowser.open(updater.DOWNLOAD_PAGE)
            return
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
        args = [sys.executable]
        if not getattr(sys, "frozen", False):
            args.append(os.path.join(APP_DIR, "image_viewer.py"))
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
                ("Enter / F11", "전체 화면"), ("더블클릭 / F", "폴더 트리 + 썸네일 모아보기"), ("F5", "슬라이드쇼"),
                ("T", "사진 아래 목록 보이기 · 숨기기"), ("Ctrl+Shift+1 ~ 6", "목록 보기 방식 (목록에서 Ctrl+휠)"),
                ("U", "✨ 업스케일"), ("B (누르고 있기)", "편집 전과 비교"),
                ("C → 드래그 → Enter", "자르기"), ("L / R", "왼쪽 · 오른쪽 회전"), ("H / V", "좌우 · 상하 반전"),
                ("Ctrl+E / A", "이미지 보정 · 자동 보정"), ("Ctrl+R", "크기 변경"), ("Ctrl+Z / Ctrl+Y", "실행 취소 · 다시"),
                ("Ctrl+C / X / V", "파일 복사 · 잘라내기 · 붙여넣기 (탐색기와 주고받기)"),
                ("S → 드래그 → Ctrl+C", "영역을 지정해 복사 · 저장"),
                ("Ctrl+Alt+C / S", "보이는 부분 복사 · 저장 (원본 화질)"),
                ("Ctrl+Shift+Alt+C", "사진 전체를 원본 크기로 복사"),
                ("Ctrl+Alt+P", "화면에 보이는 그대로 캡처해 복사"),
                ("Ctrl+Shift+A / P", "화면 캡처 (영역 지정 / 전체 화면)"),
                ("D", "그리기 · 도형 · 스티커 · 말풍선"),
                ("Ctrl+D", "이 폴더 즐겨찾기 넣기 · 빼기"),
                ("F2 (여러 장 선택)", "이름 한꺼번에 바꾸기"),
                ("Shift / Ctrl + 클릭", "여러 장 고르기 · Ctrl+A 모두"),
                ("Alt+← / → / ↑", "뒤로 · 앞으로 · 위 폴더"),
                ("마우스 측면 버튼", "사진 보기: 이전 · 다음 사진 / 목록: 뒤로 · 앞으로"),
                ("Ctrl+L / Ctrl+F", "주소창 · 이 폴더에서 찾기"),
                ("F5", "목록에서 새로 고침 · 사진 보기에서 슬라이드쇼"),
                ("Shift+Delete", "영구 삭제"), ("Alt+Enter", "Windows 속성"),
                ("Ctrl+Shift+C / N", "경로 복사 · 새 폴더"), ("Ctrl+S / Ctrl+Shift+S", "저장 · 다른 이름 저장"),
                ("Ctrl+P", "인쇄"), ("Ctrl+T", "글자 넣기"), ("M → 드래그 → Enter", "모자이크 (여러 곳 연속 가능)"),
                ("꾸미기 메뉴", "테두리·액자 · 수평 맞추기 · 흐리게 · 색 반전"),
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
            for w in (self.toolbar, self.addr, self.status, self.strip_frame, self.strip_handle, self.tree_frame):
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
        for w in (self.toolbar, self.addr, self.status, self.strip_frame, self.strip_handle, self.tree_frame,
                  self.canvas):
            w.pack_forget()
        self.toolbar.pack(side="top", fill="x")
        self.addr.pack(side="top", fill="x")
        self.status.pack(side="bottom", fill="x")
        if self.show_strip and not self.show_tree:  # 모아보기 중에는 썸네일 띠가 필요 없음
            self.strip_frame.pack(side="bottom", fill="x")
        if not self.show_tree:
            self.strip_handle.configure(text="▼  아래 목록 숨기기" if self.show_strip else "▲  아래 목록 보이기")
            self.strip_handle.pack(side="bottom", fill="x")
        if self.show_tree:
            self.tree_frame.pack(side="left", fill="y")
        self.canvas.pack(side="top", fill="both", expand=True)

    def toggle_strip(self):
        if self.fullscreen:
            return
        self.show_strip = self.cfg["show_strip"] = not self.show_strip
        self._relayout()
        if self.show_strip:
            self.root.update_idletasks()
            self._highlight_thumb()
        if self.show_tree:  # 목록 화면에서는 눈에 보이는 변화가 없으니 알려 준다
            self.flash(f"사진을 크게 볼 때 아래 목록을 {'보입니다' if self.show_strip else '숨깁니다'}")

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
        roots = [("★ " + os.path.basename(p.rstrip("\\")) or p, p) for p in self.cfg.get("favorites", []) if os.path.isdir(p)]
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
        """(썸네일 크기, 칸 폭, 칸 높이, 위쪽 제목 높이, 한 줄 칸 수, 왼쪽 여백)"""
        sc, mode = self.ui_scale, self.list_mode
        head = round(46 * sc)
        if mode == "details":
            return round(24 * sc), max(200, cw - 24), round(32 * sc), head + self._colhead_h(), 1, 8
        if mode == "list":
            t, cell_w, cell_h = round(20 * sc), round(270 * sc), round(28 * sc)
        else:
            t = round({"xlarge": 256, "large": 150, "medium": 96, "small": 56}[mode] * sc)
            cell_w, cell_h = max(t + round(18 * sc), round(96 * sc)), t + round(40 * sc)
        cols = max(1, (cw - 16) // cell_w)
        if mode == "list":
            cell_w = max(cell_w, (cw - 24) // cols)
        x0 = max(8, (cw - cols * cell_w) // 2)
        return t, cell_w, cell_h, head, cols, x0

    def _colhead_h(self):
        """자세히 보기에서 위에 붙어 있는 열 제목 줄의 높이"""
        return round(28 * self.ui_scale) if self.list_mode == "details" else 0

    # 열: (이름, 제목, 폭, 처음 누르면 이 순서, 다시 누르면 이 순서)
    _COLS = [("name", "이름", 0, "name", "name_desc"), ("date", "수정한 날짜", 135, "date_new", "date_old"),
             ("type", "유형", 85, "type", None), ("dims", "사진 크기", 105, None, None),
             ("size", "파일 크기", 85, "size", "size_small"), ("taken", "찍은 날짜", 135, "taken_new", "taken_old")]

    def _details_cols(self, cell_w, x0):
        """창이 좁으면 덜 중요한 열부터 뺀다 → [(열, x0, x1)]"""
        sc, keep = self.ui_scale, list(self._COLS)
        for drop in ("taken", "dims", "type", "date", "size"):
            if cell_w - sum(round(c[2] * sc) for c in keep) >= round(220 * sc):
                break
            keep = [c for c in keep if c[0] != drop]
        out, x = [], x0
        for c in keep:
            w = round(c[2] * sc) or cell_w - sum(round(k[2] * sc) for k in keep)
            out.append((c, x, x + w))
            x += w
        return out

    def _details_head_at(self, x, y):
        if self.list_mode != "details" or not self._grid_cols_xy:
            return None
        y0 = max(0, round(46 * self.ui_scale) - self.grid_top)
        if not y0 <= y <= y0 + self._colhead_h():
            return None
        return next((c for c, a, b in self._grid_cols_xy if a <= x < b), self._grid_cols_xy[0][0])

    def _sort_by_col(self, col):
        a, b = col[3], col[4]
        if not a:
            return self.flash("이 열로는 정렬할 수 없습니다")
        mode = b if b and self.cfg.get("sort", "name") == a else a
        self.sort_var.set(mode)
        self.set_sort(mode)

    def _elide(self, text, fnt, width, middle=False):
        """폭에 맞게 줄인다 (이름은 끝의 번호 · 확장자가 보이게 가운데를 줄임)"""
        f = self._fonts.get(fnt)
        if f is None:
            import tkinter.font as tkfont
            f = self._fonts[fnt] = tkfont.Font(root=self.root, font=fnt)
        if f.measure(text) <= width:
            return text
        lo, hi = 1, len(text)
        cut = (lambda n: text[:(n + 1) // 2] + "…" + (text[-(n // 2):] if n // 2 else "")) if middle else (
            lambda n: text[:n] + "…")
        while lo < hi:
            m = (lo + hi + 1) // 2
            lo, hi = (m, hi) if f.measure(cut(m)) <= width else (lo, m - 1)
        return cut(lo)

    _fonts = {}

    def _grid_folder(self):
        """모아보기가 보여 주는 지금 폴더"""
        return self.current_folder()

    def current_folder(self):
        if self.path and self.files:
            return os.path.dirname(self.path)
        return self._cur_folder or self.cfg.get("last_dir") or ""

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
        key = (folder, self._filter)
        if self._grid_dirs[0] != key:
            dirs = self._subdirs(folder)
            if self._filter:
                q = self._filter.lower()
                dirs = [d for d in dirs if q in os.path.basename(d).lower()]
            up = None if self._filter else self._parent_of(folder)
            self._grid_has_up = up is not None
            self._grid_dirs = (key, ([up] if up else []) + dirs)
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
        name = os.path.basename(folder.rstrip("\\")) or folder
        c.create_text(x0 + 4, (head - self._colhead_h()) // 2 - top, anchor="w", fill=FG, font=("Malgun Gothic", 13, "bold"),
                      text=f"📁 {name}" + (f"   🔍 '{self._filter}'" if self._filter else ""))
        counts = (f"폴더 {nsub}개  ·  " if nsub else "") + f"사진 {n}장" + (
            f"  ·  {len(self.sel)}장 선택" if self.sel else "")
        c.create_text(cw - x0 - 4, (head - self._colhead_h()) // 2 - top, anchor="e", fill=FG_DIM, font=("Malgun Gothic", 9),
                      text=f"{counts}  ·  더블클릭 / Enter = 열기  ·  Backspace = 위 폴더")
        if not slots:
            c.create_text(cw // 2, ch // 2, fill=FG_DIM, font=("Malgun Gothic", 12),
                          text=f"'{self._filter}' 이(가) 들어간 사진이 없습니다 — Esc 로 찾기 지우기" if self._filter
                          else "이 폴더에는 사진이 없습니다 — 왼쪽에서 다른 폴더를 고르세요 (Ctrl+V 로 붙여넣기)")
            self._grid_cells = []
            return
        first = max(0, (top - head) // cell_h) * cols
        last = min(slots, ((top + ch - head) // cell_h + 1) * cols)
        self._grid_cells = []
        old_ph, self._grid_ph = self._grid_ph, {}
        px = round((256 if self.list_mode == "xlarge" else 150) * self.ui_scale)
        if px != self._gthumb_px:  # 큰 썸네일이 새로 필요하거나, 이제 필요 없으면 다시 만든다
            self._gthumb_px = px
            self._gthumb.clear()
        rows_mode = self.list_mode in ("list", "details")
        cols_xy = self._grid_cols_xy = self._details_cols(cell_w, x0) if self.list_mode == "details" else []
        want = []
        fnt = ("Malgun Gothic", 9)

        def thumb(p):
            im = self._gthumb.get(p)
            if not im:
                return im
            hit = old_ph.get(p)
            if hit is None or hit[0] is not im or hit[1] != t:
                sm = im
                if max(im.size) > t:
                    sm = im.copy()
                    sm.thumbnail((t, t), Image.BILINEAR)
                hit = (im, t, ImageTk.PhotoImage(sm))
            self._grid_ph[p] = hit
            return hit[2]
        for j in range(first, last):
            r, k = divmod(j, cols)
            x = x0 + k * cell_w
            y = head + r * cell_h - top
            self._grid_cells.append((j, x, y, x + cell_w, y + cell_h))
            if rows_mode:
                self._draw_row(j, x, y, cell_w, cell_h, t, dirs, nd, thumb, want, cols_xy, fnt)
                continue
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
                p = self.files[i]
                multi = p in self.sel
                sel = (multi or (i == self.index and not self.sel)) and self.grid_dir_sel is None
                if sel:
                    c.create_rectangle(x + 2, y + 2, x + cell_w - 2, y + cell_h - 2,
                                       fill=ACTIVE_BG, outline=ACCENT if i == self.index or not self.sel else "#b9a6f7",
                                       width=2)
                elif i == self.index and self.grid_dir_sel is None:  # 선택은 아니지만 지금 위치 (탐색기의 점선 테두리)
                    c.create_rectangle(x + 2, y + 2, x + cell_w - 2, y + cell_h - 2,
                                       outline=ACCENT, width=1, dash=(3, 3))
                im = thumb(p)
                if im is None:
                    c.create_rectangle(cx - t // 2, cy - t // 2, cx + t // 2, cy + t // 2, fill=PANEL2, outline="")
                    want.append(p)
                elif im is False:
                    c.create_text(cx, cy, text="✕", fill=FG_DIM, font=("Malgun Gothic", 14))
                else:
                    c.create_image(cx, cy, image=im)
                if multi:  # 여러 장 선택 표시
                    c.create_oval(x + 8, y + 8, x + 28, y + 28, fill=ACCENT, outline="white", width=2)
                    c.create_text(x + 18, y + 18, text="✓", fill="white", font=("Segoe UI Symbol", 9, "bold"))
                label = os.path.basename(p)
            label = self._elide(label, fnt, round((cell_w - 12) * (1.7 if t > 60 * self.ui_scale else 1.45)), middle=True)
            c.create_text(cx, y + t + 22, text=label, fill=FG if sel else FG_DIM, font=fnt, width=cell_w - 8,
                          justify="center")
        if cols_xy:  # 열 제목 줄은 스크롤해도 위에 붙어 있다
            hy, hh = max(0, round(46 * self.ui_scale) - top), self._colhead_h()
            c.create_rectangle(0, hy, cw, hy + hh, fill=PANEL, outline="")
            c.create_line(0, hy + hh, cw, hy + hh, fill="#d8d0ee")
            cur = self.cfg.get("sort", "name")
            for col, a, b in cols_xy:
                mark = "" if cur not in (col[3], col[4]) else (
                    "  ▲" if cur in ("name", "type", "date_old", "taken_old", "size_small") else "  ▼")
                right = col[0] == "size"
                c.create_text(b - 12 if right else a + 8, hy + hh // 2, anchor="e" if right else "w",
                              text=col[1] + mark, fill=ACCENT if mark else FG_DIM, font=("Malgun Gothic", 9, "bold"))
                if col[0] != "name":
                    c.create_line(a, hy + 6, a, hy + hh - 6, fill="#d8d0ee")
        # 스크롤 막대 (얇게)
        if total > ch:
            bh = max(30, ch * ch // total)
            by = (ch - bh) * top // max(1, total - ch)
            c.create_rectangle(cw - 7, by + 2, cw - 3, by + bh - 2, fill="#cfc6ea", outline="")
        # 보이는 것 먼저, 그다음 아래쪽 몇 줄 미리
        lo = max(0, last - nd)
        ahead = [self.files[i] for i in range(lo, min(n, lo + cols * 3)) if self.files[i] not in self._gthumb]
        self._grid_want = want + ahead
        self._grid_want_dirs = [dirs[j] for j in range(first, min(last, nd)) if dirs[j] not in self._gmeta
                                ] if cols_xy else []
        if self._grid_want or self._grid_want_dirs:
            self._grid_event.set()

    def _draw_row(self, j, x, y, w, h, t, dirs, nd, thumb, want, cols_xy, fnt):
        """목록 · 자세히 보기의 한 줄"""
        c, cy = self.canvas, y + h // 2
        is_dir = j < nd
        if is_dir:
            p, sel, cur = dirs[j], j == self.grid_dir_sel, False
        else:
            p = self.files[j - nd]
            here = j - nd == self.index and self.grid_dir_sel is None
            sel = (p in self.sel or (here and not self.sel)) and self.grid_dir_sel is None
            cur = here
        if sel:
            c.create_rectangle(x + 1, y + 1, x + w - 3, y + h - 1, fill=ACTIVE_BG, outline=ACCENT if cur else ACTIVE_BG)
        elif cur:
            c.create_rectangle(x + 1, y + 1, x + w - 3, y + h - 1, outline=ACCENT, dash=(3, 3))
        ix = x + 8 + t // 2
        up = is_dir and j == 0 and self._grid_has_up
        if is_dir:
            self._draw_folder_icon(c, ix, cy, t, sel)
            name = "⬆ 위 폴더" if up else os.path.basename(dirs[j])
        else:
            name = os.path.basename(p)
            im = thumb(p)
            if im is None:
                c.create_rectangle(ix - t // 2, cy - t // 2, ix + t // 2, cy + t // 2, fill=PANEL2, outline="")
                want.append(p)
            elif im is False:
                c.create_text(ix, cy, text="✕", fill=FG_DIM, font=fnt)
            else:
                c.create_image(ix, cy, image=im)
        tx = x + t + 18
        nx1 = cols_xy[0][2] if cols_xy else x + w
        c.create_text(tx, cy, anchor="w", text=self._elide(name, fnt, nx1 - tx - 12, middle=True), fill=FG, font=fnt)
        if not cols_xy or up:
            return
        meta = self._gmeta.get(p) or {}

        def when(v):
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(v)) if v else ""
        ext = os.path.splitext(p)[1][1:].upper()
        vals = {"date": when(meta.get("mtime")), "type": "파일 폴더" if is_dir else f"{ext} 파일",
                "dims": "" if is_dir or not meta.get("dims") else "{} × {}".format(*meta["dims"]),
                "size": "" if is_dir or "size" not in meta else self._size_text(meta["size"]),
                "taken": "" if is_dir else meta.get("taken", "")}
        for col, a, b in cols_xy[1:]:
            right = col[0] == "size"
            c.create_text(b - 12 if right else a + 8, cy, anchor="e" if right else "w", fill=FG_DIM if not sel else FG,
                          font=fnt, text=self._elide(vals[col[0]], fnt, b - a - 14))

    @staticmethod
    def _size_text(n):
        if n >= 1 << 30:
            return f"{n / (1 << 30):.2f} GB"
        if n >= 10 << 20:
            return f"{n / (1 << 20):,.0f} MB"
        if n >= 1 << 20:
            return f"{n / (1 << 20):.1f} MB"
        return f"{max(1, -(-n // 1024)) if n else 0} KB"

    def _grid_worker(self):
        def stat(q):
            try:
                st = os.stat(q)
                self._gmeta[q] = {"mtime": st.st_mtime, "size": st.st_size}
            except OSError:
                self._gmeta[q] = {}
        while True:
            self._grid_event.wait()
            self._grid_event.clear()
            if len(self._gmeta) > 20000:
                self._gmeta.clear()
            while True:
                want = self._grid_want
                news = [q for q in self._grid_want_dirs + want if q not in self._gmeta]
                if news and self.list_mode == "details":  # 큰 사진을 여는 동안 날짜 · 크기부터 먼저 보여 준다
                    for q in news:
                        stat(q)
                    self._grid_ready = True
                todo = [p for p in want if p not in self._gthumb]
                if not todo:
                    break
                p = todo[0]
                t = self._gthumb_px or round(150 * getattr(self, "ui_scale", 1.0))
                stat(p)
                meta = self._gmeta.get(p, {})
                try:
                    with Image.open(p) as im:
                        dims = im.size
                        try:
                            ex = im.getexif()
                            if ex.get(0x0112) in (5, 6, 7, 8):  # 세로로 찍은 사진
                                dims = dims[::-1]
                            raw = str(ex.get_ifd(0x8769).get(0x9003) or "").strip("\x00 ")[:16]
                            if len(raw) == 16 and raw[:4].isdigit() and raw[:4] != "0000":
                                meta["taken"] = raw[:10].replace(":", "-") + raw[10:]
                        except Exception:
                            pass
                        meta["dims"] = dims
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
                if t != self._gthumb_px:  # 만드는 사이에 보기 방식이 바뀌었다
                    continue
                self._gthumb[p] = im
                while len(self._gthumb) > max(300 if self.list_mode == "xlarge" else 800, len(want) + 100):
                    self._gthumb.popitem(last=False)
                self._grid_ready = True

    def _grid_hit(self, x, y):
        """모아보기에서 (x, y) 칸: ("dir", 폴더 번호) / ("img", 사진 번호) / None"""
        nd = len(self._grid_dirs[1])
        if self._details_head_at(x, y):
            return None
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
                self.grid_top = max(0, head + (k // cols) * cell_h - self._colhead_h() - 8)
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
        if y - self._colhead_h() < self.grid_top:
            self.grid_top = max(0, y - self._colhead_h() - 8)
        elif y + cell_h > self.grid_top + ch:
            self.grid_top = y + cell_h - ch + 8

    def _grid_move(self, d, extend=False):
        if not self.files:
            return
        if self.grid_dir_sel is not None:  # 폴더를 고른 상태에서 화살표 = 사진으로
            self.grid_dir_sel = None
            self._grid_see(self.index)
            return self.render()
        i = max(0, min(len(self.files) - 1, self.index + d))
        if extend:  # Shift+화살표 = 범위 선택
            if self._anchor is None or self._anchor >= len(self.files):
                self._anchor = max(0, self.index)
            lo, hi = sorted((self._anchor, i))
            self.sel = set(self.files[lo:hi + 1]) if hi > lo else set()
        else:
            had = bool(self.sel)
            self.sel.clear()
            self._anchor = i
            if had and i == self.index:
                self._draw_strip_sel()
                self.render()
                self.update_status()
        if i != self.index:
            self._grid_see(i)
            self.load(i)
        elif extend:
            self.render()
            self.update_status()
        self._draw_strip_sel()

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
        self.sel &= set(self.files)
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
        self._draw_strip_sel()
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
        if not 0 <= i < len(self.files):
            return
        if self._select_click(i, e):
            return
        if self.files[i] in self.sel:  # 고른 무리를 누르면 그대로 (끌어서 내보내기용)
            if i != self.index:
                self.load(i)
            return
        if self.sel:
            self.sel.clear()
            self._draw_strip_sel()
            self.update_status()
        self._anchor = i
        if i != self.index:
            self.load(i)

    def _strip_motion(self, e):
        sp = getattr(self, "_strip_press", None)
        if sp and abs(e.x - sp[0]) + abs(e.y - sp[1]) > 10:
            self._strip_press = None
            self._drag_out(self._drag_idxs(sp[2]))

    # ---------- 창 아이콘 · 기본 뷰어 ----------
    def _set_window_icon(self):
        try:
            if not os.path.exists(winassoc.ICON):
                icons.save_app_ico(winassoc.ICON)
            self.root.iconbitmap(default=winassoc.ICON)
        except Exception:
            pass
        self.root.after(200, self._set_taskbar_icon)

    def _set_taskbar_icon(self):
        """작업 표시줄 아이콘: 창에 큰/작은 아이콘을 직접 넣고, 작업 표시줄이 포토뷰 앱으로 알아보게 한다."""
        try:
            u32 = ctypes.windll.user32
            u32.GetParent.restype = wintypes.HWND
            u32.GetParent.argtypes = [wintypes.HWND]
            hwnd = u32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            u32.LoadImageW.restype = wintypes.HANDLE
            u32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                       ctypes.c_int, ctypes.c_int, wintypes.UINT]
            u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            u32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            u32.SetClassLongPtrW.restype = ctypes.c_void_p
            self._hicons = []
            # (ICON_SMALL=0, GCLP_HICONSM=-34, SM_CXSMICON=49) / (ICON_BIG=1, GCLP_HICON=-14, SM_CXICON=11)
            for which, gcl, metric, mult in ((0, -34, 49, 1), (1, -14, 11, 2)):
                sz = u32.GetSystemMetrics(metric) * mult  # 큰 아이콘은 넉넉하게 (작업 표시줄 확대 대비)
                h = u32.LoadImageW(None, winassoc.ICON, 1, sz, sz, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
                if h:
                    self._hicons.append(h)
                    u32.SendMessageW(hwnd, 0x0080, which, h)  # WM_SETICON
                    u32.SetClassLongPtrW(hwnd, gcl, h)
        except Exception:
            pass
        try:  # 작업 표시줄 고정 시에도 포토뷰 아이콘 · 이름 · 실행 파일을 쓰도록
            from win32com.propsys import propsys, pscon
            ps = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
            ps.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
            ps.SetValue(pscon.PKEY_AppUserModel_RelaunchIconResource,
                        propsys.PROPVARIANTType(winassoc.ICON + ",0"))
            ps.SetValue(pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, propsys.PROPVARIANTType(APP_NAME))
            if os.path.exists(winassoc.LAUNCHER):
                ps.SetValue(pscon.PKEY_AppUserModel_RelaunchCommand,
                            propsys.PROPVARIANTType(f'"{winassoc.LAUNCHER}"'))
            ps.Commit()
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
    a = sys.argv[1:]
    if a and a[0] == "--print":        # 설치판에서 인쇄 창 띄우기
        import print_helper
        return print_helper.main(a[1:])
    if a and a[0] == "--selftest":     # 설치판 점검: 필요한 부품이 다 들어 있는지
        out = []
        for m in ("numpy", "cv2", "PIL.ImageTk", "win32com.shell.shell", "win32com.propsys.propsys",
                  "win32print", "win32ui", "dragout", "print_helper", "setup_tasks", "upscale",
                  "print_dialog", "cute_dialogs", "correct", "fileclip", "sidebuttons", "alsee"):
            try:
                __import__(m)
                out.append(f"ok   {m}")
            except Exception as ex:
                out.append(f"FAIL {m}: {ex!r}")
        try:
            import onnxruntime as ort
            out.append(f"ok   onnxruntime {ort.__version__} {ort.get_available_providers()}")
        except Exception as ex:
            out.append(f"FAIL onnxruntime: {ex!r}")
        out.append("models: " + ", ".join(os.listdir(os.path.join(APP_DIR, "models"))))
        with open(a[1], "w", encoding="utf-8") as f:
            f.write("\n".join(out))
        return
    if a and a[0] in ("--install", "--uninstall"):  # 설치 프로그램 · 제거
        import setup_tasks
        return setup_tasks.main(a)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:  # 창을 만들기 전에: 작업 표시줄에서 pythonw 대신 포토뷰로 묶이게
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass
    root = tk.Tk()
    start = sys.argv[1] if len(sys.argv) > 1 else None
    App(root, start)
    root.mainloop()


if __name__ == "__main__":
    main()
