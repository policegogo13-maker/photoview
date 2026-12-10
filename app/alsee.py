# -*- coding: utf-8 -*-
"""포토뷰 — 알씨 같은 사진 도구 모음

일괄 이름 바꾸기 · 사진 합치기/콜라주 · GIF 만들기 · 효과 필터 · 그리기/스티커/말풍선 ·
워터마크 · 촬영 날짜별 폴더 정리 · 중복 사진 찾기 · EXIF/GPS 자세히 · 화면 캡처
"""
import datetime as dt
import hashlib
import math
import os
import re
import threading
import time
import webbrowser

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser, simpledialog

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps, ImageEnhance, ImageTk, ExifTags

APP_NAME = "포토뷰"
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
SWATCHES = ["#ffffff", "#111111", "#ff5c5c", "#ffb020", "#ffe14d", "#3ccf7a", "#3d9bff", "#8a6cf0", "#ff8ac2"]
BG_SWATCHES = ["#ffffff", "#111111", "#f3f0f9", "#ffd6e5", "#d6ecff", "#d9f5e6", "#fff1c9"]
WRITE_FMT = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP", ".bmp": "BMP",
             ".gif": "GIF", ".tif": "TIFF", ".tiff": "TIFF"}


# ═════════════════════ 공통 ═════════════════════
def _hex(c):
    c = str(c).lstrip("#")
    if len(c) == 3:
        c = "".join(x * 2 for x in c)
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (0, 0, 0)


def font(size, bold=True, name=None):
    for f in ([name] if name else []) + (["malgunbd.ttf", "malgun.ttf"] if bold else ["malgun.ttf"]):
        try:
            return ImageFont.truetype(os.path.join(FONT_DIR, f), max(6, int(size)))
        except OSError:
            continue
    return ImageFont.load_default()


def load(path, limit=None):
    """사진 열기 (회전 정보 반영, RGB/RGBA). limit 을 주면 긴 변을 그만큼으로 빠르게 줄여 읽는다"""
    with Image.open(path) as im:
        if limit:
            im.draft("RGB", (limit, limit))
        im = ImageOps.exif_transpose(im)
        if im.mode in ("P", "LA", "PA", "RGBA"):
            im = im.convert("RGBA")
        elif im.mode != "RGB":
            im = im.convert("RGB")
        if limit and max(im.size) > limit:
            im.thumbnail((limit, limit), Image.LANCZOS)
        else:
            im.load()
    return im


def flatten(im, color=(255, 255, 255)):
    if im.mode == "RGBA":
        bg = Image.new("RGB", im.size, color)
        bg.paste(im, mask=im.split()[3])
        return bg
    return im.convert("RGB")


def unique(path):
    if not os.path.exists(path):
        return path
    b, e = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{b} ({n}){e}"):
        n += 1
    return f"{b} ({n}){e}"


def save_image(im, path, quality=92, exif=None):
    fmt = WRITE_FMT.get(os.path.splitext(path)[1].lower(), "PNG")
    kw = {}
    if fmt in ("JPEG", "BMP"):
        im = flatten(im)
    if fmt in ("JPEG", "WEBP"):
        kw["quality"] = quality
    if exif and fmt in ("JPEG", "WEBP", "PNG", "TIFF"):
        kw["exif"] = exif
    tmp = path + ".tmp_save"
    im.save(tmp, fmt, **kw)
    os.replace(tmp, path)


_DATE_CACHE = {}


def taken_date(path):
    """촬영 날짜 (EXIF), 없으면 수정한 날짜. datetime"""
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return dt.datetime.fromtimestamp(0)
    key = (path, mt)
    hit = _DATE_CACHE.get(key)
    if hit is not None:
        return hit
    d = None
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            raw = None
            try:
                raw = ex.get_ifd(0x8769).get(0x9003)  # DateTimeOriginal
            except Exception:
                pass
            raw = raw or ex.get(0x0132)
            if raw:
                d = dt.datetime.strptime(str(raw).strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        d = None
    if d is None:
        d = dt.datetime.fromtimestamp(mt)
    _DATE_CACHE[key] = d
    return d


def targets(app, need=1, what="사진"):
    """여러 장 고른 게 있으면 그것, 아니면 지금 목록 전체"""
    paths = app.selected_paths() if len(app.sel) > 1 else list(app.files)
    paths = [p for p in paths if os.path.isfile(p)]
    if len(paths) < need:
        messagebox.showinfo(APP_NAME, f"{what}을(를) {need}장 이상 고르세요.\n(썸네일에서 Shift·Ctrl+클릭으로 여러 장 선택)")
        return None
    return paths


def scope_text(app, n):
    return f"고른 사진 {n}장" if len(app.sel) > 1 else f"이 폴더의 사진 {n}장"


class PreviewBox(tk.Canvas):
    """대화상자 안의 미리보기 칸"""

    def __init__(self, parent, w=420, h=300, bg="#ede8f7"):
        super().__init__(parent, width=w, height=h, bg=bg, highlightthickness=0)
        self.W, self.H, self._ph = w, h, None

    def show(self, im, note=None):
        self.delete("all")
        if im is None:
            return
        p = im.copy()
        p.thumbnail((self.W - 8, self.H - 8), Image.LANCZOS)
        if p.mode == "RGBA":
            bg = Image.new("RGBA", p.size, (255, 255, 255, 255))
            g = ImageDraw.Draw(bg)
            for y in range(0, p.height, 10):
                for x in range((y // 10) % 2 * 10, p.width, 20):
                    g.rectangle([x, y, x + 9, y + 9], fill=(225, 220, 235, 255))
            bg.alpha_composite(p)
            p = bg.convert("RGB")
        self._ph = ImageTk.PhotoImage(p)
        self.create_image(self.W // 2, self.H // 2, image=self._ph)
        if note:
            self.create_text(8, self.H - 6, anchor="sw", text=note, fill="#6b6380", font=("Malgun Gothic", 9))


def color_row(parent, d, init, on_pick, swatches=SWATCHES, title="색"):
    fr = ttk.Frame(parent)
    cur = tk.Label(fr, width=3, bg=init, relief="solid", bd=1)

    def pick(c):
        if c:
            cur.configure(bg=c)
            on_pick(c)
    for c in swatches:
        lb = tk.Label(fr, width=2, bg=c, relief="solid", bd=1, cursor="hand2")
        lb.pack(side="left", padx=1)
        lb.bind("<Button-1>", lambda e, c=c: pick(c))
    ttk.Button(fr, text="다른 색…", command=lambda: pick(colorchooser.askcolor(cur.cget("bg"), parent=d, title=title)[1])).pack(side="left", padx=(6, 4))
    cur.pack(side="left", padx=4)
    return fr


def slider(parent, row, label, var, lo, hi, fmt, cmd=None, length=220):
    ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=2)
    lb = ttk.Label(parent, width=7, style="Dim.TLabel")
    lb.grid(row=row, column=2, sticky="w")

    def ch(*_):
        lb.configure(text=fmt(var.get()))
        if cmd:
            cmd()
    ttk.Scale(parent, from_=lo, to=hi, variable=var, length=length, command=ch).grid(row=row, column=1, sticky="w", pady=2)
    lb.configure(text=fmt(var.get()))


def progress_run(d, items, work, done, label_widget, bar):
    """items 를 스레드에서 하나씩 work(item) → 끝나면 done(ok, fails, stopped)"""
    st = {"i": 0, "fail": [], "stop": False, "run": True}

    def worker():
        for it in items:
            if st["stop"]:
                break
            try:
                work(it)
            except Exception as ex:
                st["fail"].append(f"{os.path.basename(str(it if not isinstance(it, tuple) else it[0]))}: {ex}")
            st["i"] += 1
        st["run"] = False

    def poll():
        try:
            bar.configure(value=st["i"])
            label_widget.configure(text=f"{st['i']} / {len(items)}  처리 중…")
        except tk.TclError:
            return
        if st["run"]:
            d.after(100, poll)
        else:
            done(st["i"] - len(st["fail"]), st["fail"], st["stop"])
    bar.configure(maximum=max(1, len(items)), value=0)
    threading.Thread(target=worker, daemon=True).start()
    poll()
    return st


def _save_dialog(app, title, name, exts):
    types = [(e.upper().lstrip("."), "*" + e) for e in exts] + [("모든 파일", "*.*")]
    return filedialog.asksaveasfilename(title=title, initialfile=name, defaultextension=exts[0], filetypes=types,
                                        initialdir=app.current_folder() or os.path.expanduser("~"))


def _after_save(app, p, open_it=True):
    folder = app.current_folder()
    if folder and os.path.normcase(os.path.dirname(os.path.abspath(p))) == os.path.normcase(os.path.abspath(folder)):
        app.refresh(quiet=True)
    if open_it and messagebox.askyesno(APP_NAME, f"저장했습니다.\n{p}\n\n지금 열어 볼까요?"):
        app.open_path(p)
    else:
        app.flash(f"저장했습니다: {os.path.basename(p)}", 3000)


# ═════════════════════ 1. 일괄 이름 바꾸기 ═════════════════════
BAD = re.compile(r'[\\/:*?"<>|]')


def make_names(paths, o):
    out = []
    n = int(o["start"])
    for p in paths:
        base, ext = os.path.splitext(os.path.basename(p))
        name = o["pattern"] or "{name}"
        if "{date" in name or "{time" in name:
            d = taken_date(p)
            name = name.replace("{date}", d.strftime("%Y-%m-%d")).replace("{time}", d.strftime("%H%M%S"))
        name = name.replace("{name}", base).replace("{folder}", os.path.basename(os.path.dirname(p)))
        name = name.replace("{n}", str(n).zfill(int(o["digits"])))
        if o["find"]:
            name = name.replace(o["find"], o["replace"])
        if o["case"] == "lower":
            name = name.lower()
        elif o["case"] == "upper":
            name = name.upper()
        ext = ext.lower() if o["lowext"] else ext
        out.append(name.strip() + ext)
        n += 1
    return out


def rename_dialog(app):
    paths = targets(app, 1)
    if not paths:
        return
    if app.dirty and app.path in paths:
        return messagebox.showinfo(APP_NAME, "편집 중인 사진이 있습니다. 먼저 저장하거나 편집을 취소하세요.")
    d, f = app._dialog("일괄 이름 바꾸기")
    cfg = app.cfg.setdefault("rename_opts", {})
    v = {k: tk.StringVar(value=str(cfg.get(k, dv))) for k, dv in
         (("pattern", "사진_{n}"), ("start", "1"), ("digits", "3"), ("find", ""), ("replace", ""), ("case", "keep"))}
    lowext = tk.BooleanVar(value=cfg.get("lowext", True))
    ttk.Label(f, text=f"대상: {scope_text(app, len(paths))}  (지금 정렬 순서대로 번호를 붙입니다)").grid(row=0, column=0, columnspan=4, sticky="w")
    ttk.Label(f, text="새 이름 틀").grid(row=1, column=0, sticky="w", pady=(8, 2))
    ent = ttk.Entry(f, textvariable=v["pattern"], width=34)
    ent.grid(row=1, column=1, columnspan=2, sticky="w", pady=(8, 2))
    tf = ttk.Frame(f)
    tf.grid(row=2, column=1, columnspan=3, sticky="w")
    for t, tok in (("번호", "{n}"), ("원래 이름", "{name}"), ("촬영 날짜", "{date}"), ("시각", "{time}"), ("폴더 이름", "{folder}")):
        ttk.Button(tf, text=t, width=len(t) + 3, command=lambda tok=tok: (ent.insert("insert", tok), refresh())).pack(side="left", padx=(0, 3))
    nf = ttk.Frame(f)
    nf.grid(row=3, column=1, columnspan=3, sticky="w", pady=4)
    ttk.Label(nf, text="시작 번호").pack(side="left")
    ttk.Spinbox(nf, from_=0, to=99999, textvariable=v["start"], width=6, command=lambda: refresh()).pack(side="left", padx=4)
    ttk.Label(nf, text="자릿수").pack(side="left", padx=(10, 0))
    ttk.Spinbox(nf, from_=1, to=8, textvariable=v["digits"], width=4, command=lambda: refresh()).pack(side="left", padx=4)
    rf = ttk.Frame(f)
    rf.grid(row=4, column=1, columnspan=3, sticky="w", pady=2)
    ttk.Label(f, text="글자 바꾸기").grid(row=4, column=0, sticky="w")
    ttk.Entry(rf, textvariable=v["find"], width=12).pack(side="left")
    ttk.Label(rf, text=" → ").pack(side="left")
    ttk.Entry(rf, textvariable=v["replace"], width=12).pack(side="left")
    cf = ttk.Frame(f)
    cf.grid(row=5, column=1, columnspan=3, sticky="w", pady=2)
    ttk.Label(f, text="대소문자").grid(row=5, column=0, sticky="w")
    for t, val in (("그대로", "keep"), ("소문자", "lower"), ("대문자", "upper")):
        ttk.Radiobutton(cf, text=t, value=val, variable=v["case"], command=lambda: refresh()).pack(side="left", padx=(0, 8))
    ttk.Checkbutton(cf, text="확장자는 소문자로", variable=lowext, command=lambda: refresh()).pack(side="left", padx=(8, 0))

    tv = ttk.Treeview(f, columns=("old", "new"), show="headings", height=11)
    tv.heading("old", text="지금 이름")
    tv.heading("new", text="바뀔 이름")
    tv.column("old", width=240)
    tv.column("new", width=260)
    tv.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(10, 2))
    tv.tag_configure("bad", foreground="#e0405a")
    msg = ttk.Label(f, text="", style="Dim.TLabel")
    msg.grid(row=7, column=0, columnspan=4, sticky="w")
    state = {"names": [], "ok": False, "undo": None}

    def opts():
        try:
            st, dg = int(v["start"].get() or 0), int(v["digits"].get() or 1)
        except ValueError:
            st, dg = 1, 3
        return {"pattern": v["pattern"].get(), "start": st, "digits": max(1, min(8, dg)), "find": v["find"].get(),
                "replace": v["replace"].get(), "case": v["case"].get(), "lowext": lowext.get()}

    def refresh(*_):
        tv.delete(*tv.get_children())
        names = make_names(paths, opts())
        state["names"] = names
        low = [n.lower() for n in names]
        bad = 0
        others = set()
        folder_sets = {}
        for p in paths:
            fd = os.path.dirname(p)
            if fd not in folder_sets:
                try:
                    folder_sets[fd] = {x.lower() for x in os.listdir(fd)}
                except OSError:
                    folder_sets[fd] = set()
        mine = {os.path.basename(p).lower() for p in paths}
        for p, n in zip(paths, names):
            why = ""
            if not os.path.splitext(n)[0].strip() or BAD.search(n):
                why = "쓸 수 없는 글자"
            elif low.count(n.lower()) > 1:
                why = "이름이 겹침"
            elif n.lower() in folder_sets[os.path.dirname(p)] - mine:
                why = "같은 이름 파일 있음"
            if why:
                bad += 1
            tv.insert("", "end", values=(os.path.basename(p), n + (f"   ⚠ {why}" if why else "")), tags=("bad",) if why else ())
        state["ok"] = bad == 0
        msg.configure(text=f"⚠ 문제가 있는 이름 {bad}개 — 고친 뒤 바꿀 수 있습니다" if bad else f"{len(names)}개 파일 이름을 바꿉니다")
        go.configure(state="normal" if bad == 0 else "disabled")

    for k in ("pattern", "find", "replace"):
        v[k].trace_add("write", lambda *a: refresh())

    def apply():
        if not state["ok"]:
            return
        pairs = [(p, os.path.join(os.path.dirname(p), n)) for p, n in zip(paths, state["names"])
                 if os.path.basename(p) != n]
        if not pairs:
            return app.flash("바뀌는 이름이 없습니다")
        tmp = []
        try:
            for i, (a, b) in enumerate(pairs):  # 1단계: 임시 이름 (서로 이름을 바꿔 갖는 경우 대비)
                t = os.path.join(os.path.dirname(a), f"~pv_rename_{os.getpid()}_{i}{os.path.splitext(a)[1]}")
                os.rename(a, t)
                tmp.append((a, t, b))
            for a, t, b in tmp:
                os.rename(t, b)
        except OSError as ex:
            for a, t, b in tmp:  # 되돌리기
                for src in (t, b):
                    if os.path.exists(src) and not os.path.exists(a):
                        try:
                            os.rename(src, a)
                        except OSError:
                            pass
            return messagebox.showerror(APP_NAME, f"이름을 바꾸지 못했습니다:\n{ex}", parent=d)
        app.cfg["rename_opts"] = {k: (vv.get()) for k, vv in v.items()} | {"lowext": lowext.get()}
        mp = {a: b for a, _, b in tmp}
        if app.path in mp:
            app.path = mp[app.path]
        app.sel = {mp.get(p, p) for p in app.sel}
        app.refresh(quiet=True)
        state["undo"] = [(b, a) for a, b in mp.items()]
        d.destroy()
        app.flash(f"{len(mp)}개 파일 이름을 바꿨습니다 — 되돌리려면 도구 → 이름 바꾸기 되돌리기", 5000)
        app._rename_undo = state["undo"]

    bb = ttk.Frame(f)
    bb.grid(row=8, column=0, columnspan=4, sticky="e", pady=(10, 0))
    ttk.Button(bb, text="취소", command=d.destroy).pack(side="right", padx=4)
    go = ttk.Button(bb, text="이름 바꾸기", style="Accent.TButton", command=apply)
    go.pack(side="right")
    d.bind("<Escape>", lambda e: d.destroy())
    refresh()
    app._center(d)
    ent.focus_set()
    ent.icursor("end")
    return d


def rename_undo(app):
    pairs = getattr(app, "_rename_undo", None)
    if not pairs:
        return app.flash("되돌릴 이름 바꾸기가 없습니다")
    n = 0
    for cur, old in pairs:
        if os.path.exists(cur) and not os.path.exists(old):
            try:
                os.rename(cur, old)
                n += 1
                if app.path == cur:
                    app.path = old
            except OSError:
                pass
    app._rename_undo = None
    app.sel = set()
    app.refresh(quiet=True)
    app.flash(f"{n}개 파일 이름을 되돌렸습니다", 3000)


# ═════════════════════ 2. 사진 합치기 · 콜라주 ═════════════════════
def compose(images, o, limit):
    """images: PIL 목록. o: mode(h/v/grid) gap bg fit cols round. limit: 결과 긴 변 최대"""
    n = len(images)
    pct = float(o["gap"]) / 100  # 간격: 사진 한 칸 크기의 %
    bg = _hex(o["bg"]) + (255,)
    mode = o["mode"]
    if mode == "h":
        H = min(im.height for im in images)
        gap = round(H * pct)
        ws = [max(1, round(im.width * H / im.height)) for im in images]
        W = sum(ws) + gap * (n + 1)
        HH = H + 2 * gap
        k = min(1.0, limit / max(W, HH))
        H2 = max(1, round(H * k))
        g = round(gap * k)
        tiles = [im.resize((max(1, round(w * k)), H2), Image.LANCZOS) for im, w in zip(images, ws)]
        out = Image.new("RGBA", (sum(t.width for t in tiles) + g * (n + 1), H2 + 2 * g), bg)
        x = g
        for t in tiles:
            out.alpha_composite(t.convert("RGBA"), (x, g))
            x += t.width + g
    elif mode == "v":
        Wd = min(im.width for im in images)
        gap = round(Wd * pct)
        hs = [max(1, round(im.height * Wd / im.width)) for im in images]
        Ht = sum(hs) + gap * (n + 1)
        WW = Wd + 2 * gap
        k = min(1.0, limit / max(Ht, WW))
        W2 = max(1, round(Wd * k))
        g = round(gap * k)
        tiles = [im.resize((W2, max(1, round(h * k))), Image.LANCZOS) for im, h in zip(images, hs)]
        out = Image.new("RGBA", (W2 + 2 * g, sum(t.height for t in tiles) + g * (n + 1)), bg)
        y = g
        for t in tiles:
            out.alpha_composite(t.convert("RGBA"), (g, y))
            y += t.height + g
    else:
        cols = int(o["cols"]) or max(1, math.ceil(math.sqrt(n)))
        rows = math.ceil(n / cols)
        asp = sorted(im.height / im.width for im in images)[n // 2]
        cw = min(im.width for im in images)
        ch = max(1, round(cw * asp))
        gap = round(min(cw, ch) * pct)
        W = cols * cw + gap * (cols + 1)
        Ht = rows * ch + gap * (rows + 1)
        k = min(1.0, limit / max(W, Ht))
        cw2, ch2, g = max(1, round(cw * k)), max(1, round(ch * k)), round(gap * k)
        out = Image.new("RGBA", (cols * cw2 + g * (cols + 1), rows * ch2 + g * (rows + 1)), bg)
        for i, im in enumerate(images):
            r, c = divmod(i, cols)
            if o["fit"] == "fill":
                t = ImageOps.fit(im.convert("RGBA"), (cw2, ch2), Image.LANCZOS)
                off = (0, 0)
            else:
                t = im.convert("RGBA")
                t.thumbnail((cw2, ch2), Image.LANCZOS)
                off = ((cw2 - t.width) // 2, (ch2 - t.height) // 2)
            out.alpha_composite(t, (g + c * (cw2 + g) + off[0], g + r * (ch2 + g) + off[1]))
    if o.get("round"):
        rad = round(min(out.size) * 0.04)
        m = Image.new("L", out.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, out.width - 1, out.height - 1], radius=rad, fill=255)
        out.putalpha(m)
        return out
    return out.convert("RGB")


def combine_dialog(app, mode="grid"):
    paths = targets(app, 2, "합칠 사진")
    if not paths:
        return
    if len(paths) > 60:
        return messagebox.showinfo(APP_NAME, f"{len(paths)}장은 너무 많습니다. 60장 이하로 골라 주세요.")
    d, f = app._dialog("사진 합치기 · 콜라주")
    cfg = app.cfg.setdefault("combine_opts", {})
    o = {"mode": mode, "gap": min(10, cfg.get("gap", 2.0)), "bg": cfg.get("bg", "#ffffff"), "fit": cfg.get("fit", "fill"),
         "cols": cfg.get("cols", 0), "round": cfg.get("round", False), "limit": cfg.get("limit", 4000)}
    app.root.configure(cursor="watch")
    app.root.update_idletasks()
    try:
        smalls = [load(p, 360) for p in paths]
    finally:
        app.root.configure(cursor="")
    left = ttk.Frame(f)
    left.grid(row=0, column=0, sticky="n")
    pv = PreviewBox(f, 460, 380)
    pv.grid(row=0, column=1, padx=(14, 0), sticky="n")
    ttk.Label(left, text=f"{scope_text(app, len(paths))}").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
    mv = tk.StringVar(value=o["mode"])
    mf = ttk.Frame(left)
    mf.grid(row=1, column=0, columnspan=3, sticky="w")
    for t, val in (("가로로 잇기", "h"), ("세로로 잇기", "v"), ("바둑판 (콜라주)", "grid")):
        ttk.Radiobutton(mf, text=t, value=val, variable=mv, command=lambda: upd()).pack(side="left", padx=(0, 8))
    gv = tk.DoubleVar(value=o["gap"])
    slider(left, 2, "간격", gv, 0, 10, lambda x: f"{x:.1f}%", lambda: upd(), 180)
    cv_ = tk.IntVar(value=o["cols"])
    colf = ttk.Frame(left)
    colf.grid(row=3, column=1, columnspan=2, sticky="w")
    ttk.Label(left, text="한 줄 칸 수").grid(row=3, column=0, sticky="w")
    ttk.Spinbox(colf, from_=0, to=12, textvariable=cv_, width=4, command=lambda: upd()).pack(side="left")
    ttk.Label(colf, text=" (0 = 자동)", style="Dim.TLabel").pack(side="left")
    fv = tk.StringVar(value=o["fit"])
    ff = ttk.Frame(left)
    ff.grid(row=4, column=1, columnspan=2, sticky="w")
    ttk.Label(left, text="칸 채우기").grid(row=4, column=0, sticky="w")
    for t, val in (("꽉 채우기(잘림)", "fill"), ("전체 보이기", "fit")):
        ttk.Radiobutton(ff, text=t, value=val, variable=fv, command=lambda: upd()).pack(side="left", padx=(0, 6))
    ttk.Label(left, text="바탕색").grid(row=5, column=0, sticky="w", pady=4)
    color_row(left, d, o["bg"], lambda c: (o.__setitem__("bg", c), upd()), BG_SWATCHES, "바탕색").grid(row=5, column=1, columnspan=2, sticky="w")
    rv = tk.BooleanVar(value=o["round"])
    ttk.Checkbutton(left, text="바깥 모서리 둥글게 (PNG)", variable=rv, command=lambda: upd()).grid(row=6, column=1, columnspan=2, sticky="w")
    ttk.Label(left, text="결과 크기").grid(row=7, column=0, sticky="w", pady=4)
    lv = tk.IntVar(value=o["limit"])
    lf = ttk.Frame(left)
    lf.grid(row=7, column=1, columnspan=2, sticky="w")
    for nn in (1600, 2400, 4000, 8000):
        ttk.Radiobutton(lf, text=f"{nn}", value=nn, variable=lv).pack(side="left", padx=(0, 4))
    ttk.Label(left, text="긴 변 최대 px (원본보다 크게 늘리지는 않음)", style="Dim.TLabel").grid(row=8, column=1, columnspan=2, sticky="w")
    order = list(range(len(paths)))
    ordf = ttk.Frame(left)
    ordf.grid(row=9, column=0, columnspan=3, sticky="w", pady=(8, 0))
    ttk.Label(ordf, text="순서").pack(side="left")
    ttk.Button(ordf, text="거꾸로", command=lambda: (order.reverse(), upd())).pack(side="left", padx=4)
    ttk.Button(ordf, text="섞기", command=lambda: (__import__("random").shuffle(order), upd())).pack(side="left")
    job = [None]

    def cur_opts():
        return {"mode": mv.get(), "gap": gv.get(), "bg": o["bg"], "fit": fv.get(), "cols": cv_.get() if str(cv_.get()).isdigit() else 0,
                "round": rv.get(), "limit": lv.get()}

    def upd():
        if job[0]:
            d.after_cancel(job[0])
        job[0] = d.after(80, draw)

    def draw():
        job[0] = None
        oo = cur_opts()
        im = compose([smalls[i] for i in order], oo, 1400)
        pv.show(im)

    def save():
        oo = cur_opts()
        app.cfg["combine_opts"] = oo
        p = _save_dialog(app, "합친 사진 저장", "합친사진_" + time.strftime("%Y%m%d_%H%M%S") + (".png" if oo["round"] else ".jpg"),
                         [".png", ".jpg", ".webp"] if oo["round"] else [".jpg", ".png", ".webp"])
        if not p:
            return
        d.configure(cursor="watch")
        d.update()
        try:
            full = [load(paths[i], 6000) for i in order]
            out = compose(full, oo, int(oo["limit"]))
            save_image(out, p)
        except Exception as ex:
            d.configure(cursor="")
            return messagebox.showerror(APP_NAME, f"저장하지 못했습니다:\n{ex}", parent=d)
        d.destroy()
        _after_save(app, p)

    bb = ttk.Frame(f)
    bb.grid(row=1, column=0, columnspan=2, sticky="e", pady=(12, 0))
    ttk.Button(bb, text="닫기", command=d.destroy).pack(side="right", padx=4)
    ttk.Button(bb, text="저장…", style="Accent.TButton", command=save).pack(side="right")
    d.bind("<Escape>", lambda e: d.destroy())
    draw()
    app._center(d)
    return d


# ═════════════════════ 3. GIF(움짤) 만들기 ═════════════════════
def gif_frames(paths, size, bg="#ffffff", limit=None):
    first = load(paths[0], size)
    W, H = first.size
    k = min(1.0, size / max(W, H))
    W, H = max(1, round(W * k)), max(1, round(H * k))
    frames = []
    for p in paths:
        im = load(p, max(size, 64))
        im = flatten(im, _hex(bg))
        frames.append(ImageOps.pad(im, (W, H), Image.LANCZOS, color=_hex(bg)))
    return frames


def gif_dialog(app):
    paths = targets(app, 2, "움짤로 만들 사진")
    if not paths:
        return
    if len(paths) > 300:
        return messagebox.showinfo(APP_NAME, "300장 이하로 골라 주세요.")
    d, f = app._dialog("GIF 움짤 만들기")
    cfg = app.cfg.setdefault("gif_opts", {})
    ttk.Label(f, text=f"{scope_text(app, len(paths))}을 차례로 보여 주는 움직이는 그림을 만듭니다").grid(row=0, column=0, columnspan=3, sticky="w")
    pv = PreviewBox(f, 420, 300)
    pv.grid(row=1, column=0, columnspan=3, pady=8)
    dv = tk.DoubleVar(value=cfg.get("delay", 700))
    slider(f, 2, "한 장 보여 줄 시간", dv, 80, 3000, lambda x: f"{x / 1000:.1f}초")
    sv = tk.IntVar(value=cfg.get("size", 640))
    sf = ttk.Frame(f)
    sf.grid(row=3, column=1, columnspan=2, sticky="w")
    ttk.Label(f, text="크기 (긴 변)").grid(row=3, column=0, sticky="w")
    for nn in (320, 480, 640, 800, 1080):
        ttk.Radiobutton(sf, text=str(nn), value=nn, variable=sv).pack(side="left", padx=(0, 4))
    loopv = tk.BooleanVar(value=cfg.get("loop", True))
    ttk.Checkbutton(f, text="계속 반복", variable=loopv).grid(row=4, column=1, sticky="w")
    bounce = tk.BooleanVar(value=cfg.get("bounce", False))
    ttk.Checkbutton(f, text="갔다가 되돌아오기 (1→끝→1)", variable=bounce).grid(row=5, column=1, sticky="w")
    small = [None]
    anim = {"i": 0, "job": None}

    def frames_small():
        if small[0] is None:
            d.configure(cursor="watch")
            d.update()
            small[0] = gif_frames(paths, 400)
            d.configure(cursor="")
        fr = small[0]
        return fr + fr[-2:0:-1] if bounce.get() else fr

    def tick():
        try:
            fr = frames_small()
            pv.show(fr[anim["i"] % len(fr)], f"{anim['i'] % len(fr) + 1} / {len(fr)}")
            anim["i"] += 1
            anim["job"] = d.after(max(60, int(dv.get())), tick)
        except tk.TclError:
            pass

    def save():
        opts = {"delay": int(dv.get()), "size": sv.get(), "loop": loopv.get(), "bounce": bounce.get()}
        app.cfg["gif_opts"] = opts
        p = _save_dialog(app, "움짤 저장", "움짤_" + time.strftime("%Y%m%d_%H%M%S") + ".gif", [".gif", ".webp"])
        if not p:
            return
        d.configure(cursor="watch")
        d.update()
        try:
            fr = gif_frames(paths, opts["size"])
            if opts["bounce"]:
                fr = fr + fr[-2:0:-1]
            kw = {"save_all": True, "append_images": fr[1:], "duration": opts["delay"]}
            if opts["loop"]:
                kw["loop"] = 0
            if p.lower().endswith(".webp"):
                fr[0].save(p, "WEBP", quality=85, **kw)
            else:
                pal = [im.convert("P", palette=Image.ADAPTIVE, colors=256, dither=Image.FLOYDSTEINBERG) for im in fr]
                kw["append_images"] = pal[1:]
                pal[0].save(p, "GIF", optimize=False, disposal=2, **kw)
        except Exception as ex:
            d.configure(cursor="")
            return messagebox.showerror(APP_NAME, f"만들지 못했습니다:\n{ex}", parent=d)
        close()
        _after_save(app, p)

    def close():
        if anim["job"]:
            d.after_cancel(anim["job"])
        d.destroy()
    bb = ttk.Frame(f)
    bb.grid(row=6, column=0, columnspan=3, sticky="e", pady=(12, 0))
    ttk.Button(bb, text="닫기", command=close).pack(side="right", padx=4)
    ttk.Button(bb, text="저장…", style="Accent.TButton", command=save).pack(side="right")
    d.protocol("WM_DELETE_WINDOW", close)
    d.bind("<Escape>", lambda e: close())
    app._center(d)
    d.after(50, tick)
    return d


# ═════════════════════ 4. 효과 필터 (RGB → RGB) ═════════════════════
def _arr(im):
    return np.asarray(im, dtype=np.float32)


def _img(a):
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGB")


def vignette(im, strength=0.55):
    w, h = im.size
    y, x = np.ogrid[:h, :w]
    r = np.sqrt(((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2) / math.sqrt(2)
    m = 1 - strength * np.clip(r, 0, 1) ** 2.2
    return _img(_arr(im) * m[..., None])


def vintage(im):
    a = _arr(im)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    out = np.stack([r * 0.9 + g * 0.1 + 18, r * 0.05 + g * 0.85 + b * 0.05 + 10, b * 0.75 + g * 0.1 + 12], -1)
    out = out * 0.92 + 14  # 바랜 검정
    return vignette(_img(out), 0.45)


def warm(im, k=1.0):
    a = _arr(im)
    a[..., 0] *= 1 + 0.08 * k
    a[..., 2] *= 1 - 0.08 * k
    return _img(a)


def cool(im):
    return warm(im, -1.0)


def vivid(im):
    return ImageEnhance.Contrast(ImageEnhance.Color(im).enhance(1.35)).enhance(1.06)


def pencil(im):
    g = ImageOps.grayscale(im)
    inv = ImageOps.invert(g).filter(ImageFilter.GaussianBlur(max(2, min(im.size) / 180)))
    a, b = np.asarray(g, np.float32), np.asarray(inv, np.float32)
    dodge = np.clip(a * 255 / np.maximum(1, 255 - b), 0, 255)
    return Image.fromarray(dodge.astype(np.uint8)).convert("RGB")


def color_pencil(im):
    s = np.asarray(pencil(im), np.float32) / 255
    return _img(_arr(ImageEnhance.Color(im).enhance(0.8)) * (0.35 + 0.65 * s))


def _cv():
    import cv2
    return cv2


def painting(im):
    cv2 = _cv()
    a = np.asarray(im)[..., ::-1].copy()
    k = min(1.0, 1600 / max(im.size))
    if k < 1:
        a = cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    out = cv2.stylization(a, sigma_s=60, sigma_r=0.45)
    if k < 1:
        out = cv2.resize(out, im.size, interpolation=cv2.INTER_CUBIC)
    return Image.fromarray(out[..., ::-1].copy())


def cartoon(im):
    cv2 = _cv()
    a = np.asarray(im)[..., ::-1].copy()
    col = cv2.bilateralFilter(a, 9, 80, 80)
    col = cv2.bilateralFilter(col, 9, 80, 80)
    g = cv2.medianBlur(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), 7)
    edge = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 9, 4)
    q = (col // 40) * 40 + 20
    out = cv2.bitwise_and(q, q, mask=edge)
    return Image.fromarray(out[..., ::-1].copy())


def emboss(im):
    return ImageOps.autocontrast(ImageOps.grayscale(im.filter(ImageFilter.EMBOSS))).convert("RGB")


def posterize(im):
    return ImageOps.posterize(im, 3)


def pixelate(im):
    s = max(4, round(min(im.size) / 60))
    small = im.resize((max(1, im.width // s), max(1, im.height // s)), Image.BILINEAR)
    return small.resize(im.size, Image.NEAREST)


def miniature(im):
    """틸트시프트: 가운데 띠만 선명, 위아래 흐림 + 채도 올림"""
    w, h = im.size
    blur = im.filter(ImageFilter.GaussianBlur(max(2, min(w, h) / 120)))
    y = np.linspace(-1, 1, h)
    m = np.clip((np.abs(y) - 0.18) / 0.35, 0, 1)
    mask = Image.fromarray((m * 255).astype(np.uint8)).resize((1, h)).resize((w, h))
    out = Image.composite(blur, im, mask)
    return ImageEnhance.Contrast(ImageEnhance.Color(out).enhance(1.45)).enhance(1.08)


def grain(im):
    rng = np.random.default_rng(7)
    n = rng.normal(0, 14, (im.height, im.width, 1)).astype(np.float32)
    return _img(_arr(im) + n)


def soft_glow(im):
    blur = im.filter(ImageFilter.GaussianBlur(max(3, min(im.size) / 90)))
    a, b = _arr(im), _arr(blur)
    return _img(255 - (255 - a) * (255 - b * 0.6) / 255)


def film_bw(im):
    g = ImageOps.grayscale(im)
    g = ImageEnhance.Contrast(g).enhance(1.25)
    return grain(vignette(g.convert("RGB"), 0.4))


def cyanotype(im):
    g = np.asarray(ImageOps.grayscale(im), np.float32)[..., None] / 255
    dark, light = np.array([20, 45, 95], np.float32), np.array([225, 240, 250], np.float32)
    return _img(dark + (light - dark) * g)


FILTERS = [
    ("선명한 색", vivid), ("따뜻하게", warm), ("차갑게", cool), ("빈티지", vintage),
    ("필름 흑백", film_bw), ("청사진", cyanotype), ("뽀샤시 (부드러운 빛)", soft_glow), ("비네팅 (가장자리 어둡게)", vignette),
    None,
    ("연필 스케치", pencil), ("색연필", color_pencil), ("유화 느낌", painting), ("만화 느낌", cartoon),
    ("미니어처 (틸트시프트)", miniature), ("엠보싱", emboss), ("포스터", posterize), ("픽셀 (도트)", pixelate),
    ("필름 노이즈", grain),
]


# ═════════════════════ 5. 그리기 · 도형 · 스티커 · 말풍선 ═════════════════════
STICKERS = ["❤️", "💕", "⭐", "✨", "😀", "😍", "🥰", "😎", "😂", "😭", "👍", "👏", "🙏", "🎉", "🎂", "🌸",
            "🌈", "☀️", "🔥", "💯", "✅", "❌", "❓", "❗", "📍", "👉", "👆", "🐶", "🐱", "🍀", "🎁", "💡"]
_EMOJI_CACHE = {}


def emoji_image(ch, size):
    """컬러 이모지 한 글자를 투명 배경 그림으로"""
    size = max(8, int(size))
    key = (ch, size)
    if key in _EMOJI_CACHE:
        return _EMOJI_CACHE[key]
    base = 109  # Segoe UI Emoji 가 가장 깨끗하게 나오는 크기
    im = None
    try:
        f = ImageFont.truetype(os.path.join(FONT_DIR, "seguiemj.ttf"), base)
        box = f.getbbox(ch)
        w, h = max(1, box[2] - box[0]), max(1, box[3] - box[1])
        im = Image.new("RGBA", (w + 8, h + 8), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((4 - box[0], 4 - box[1]), ch, font=f, embedded_color=True)
        bb = im.getbbox()
        im = im.crop(bb) if bb else None
    except Exception:
        im = None
    if im is None:
        im = Image.new("RGBA", (base, base), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((base / 2, base / 2), ch, font=font(base * 0.8), fill=(255, 90, 90, 255), anchor="mm")
    k = size / max(im.size)
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    if len(_EMOJI_CACHE) > 200:
        _EMOJI_CACHE.clear()
    _EMOJI_CACHE[key] = im
    return im


def _wrap(text, f, maxw, draw):
    lines = []
    for para in text.split("\n"):
        cur = ""
        for ch in para:
            t = cur + ch
            if draw.textlength(t, font=f) > maxw and cur:
                lines.append(cur)
                cur = ch
            else:
                cur = t
        lines.append(cur)
    return "\n".join(lines)


def _contrast(rgb):
    return (0, 0, 0, 255) if sum(c * w for c, w in zip(rgb, (0.299, 0.587, 0.114))) > 150 else (255, 255, 255, 255)


def render_objects(objs, size, scale=1.0):
    """도형 목록을 투명 레이어에 그린다 (좌표는 원본 픽셀 기준, scale 배로)"""
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    for o in objs:
        col = _hex(o["color"]) + (255,)
        w = max(1, round(o.get("width", 4) * scale))
        pts = [(x * scale, y * scale) for x, y in o.get("pts", [])]
        t = o["type"]
        if t in ("pen", "marker"):
            lay = Image.new("RGBA", size, (0, 0, 0, 0)) if t == "marker" else layer
            g = ImageDraw.Draw(lay)
            ww = w * 3 if t == "marker" else w
            if len(pts) == 1:
                pts = pts * 2
            g.line(pts, fill=col, width=ww, joint="curve")
            for x, y in (pts[0], pts[-1]):
                g.ellipse([x - ww / 2, y - ww / 2, x + ww / 2, y + ww / 2], fill=col)
            if t == "marker":
                lay.putalpha(lay.split()[3].point(lambda v: int(v * 0.42)))
                layer.alpha_composite(lay)
            continue
        g = ImageDraw.Draw(layer)
        if t in ("line", "arrow") and len(pts) >= 2:
            (x0, y0), (x1, y1) = pts[0], pts[-1]
            if t == "arrow":
                ang = math.atan2(y1 - y0, x1 - x0)
                hl = max(10, w * 4)
                bx, by = x1 - hl * 0.8 * math.cos(ang), y1 - hl * 0.8 * math.sin(ang)
                g.line([(x0, y0), (bx, by)], fill=col, width=w)
                p1 = (x1 - hl * math.cos(ang - 0.45), y1 - hl * math.sin(ang - 0.45))
                p2 = (x1 - hl * math.cos(ang + 0.45), y1 - hl * math.sin(ang + 0.45))
                g.polygon([(x1, y1), p1, p2], fill=col)
            else:
                g.line([(x0, y0), (x1, y1)], fill=col, width=w)
                for x, y in ((x0, y0), (x1, y1)):
                    g.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=col)
        elif t in ("rect", "ellipse", "bubble") and len(pts) >= 2:
            (x0, y0), (x1, y1) = pts[0], pts[-1]
            x0, x1 = sorted((x0, x1))
            y0, y1 = sorted((y0, y1))
            if t == "rect":
                g.rectangle([x0, y0, x1, y1], outline=col, width=w, fill=col if o.get("fill") else None)
            elif t == "ellipse":
                g.ellipse([x0, y0, x1, y1], outline=col, width=w, fill=col if o.get("fill") else None)
            else:
                bw, bh = x1 - x0, y1 - y0
                fillc = col if o.get("fill") else (255, 255, 255, 255)
                r = min(bw, bh) * 0.3
                tail = [(x0 + bw * 0.22, y1 - r * 0.5), (x0 + bw * 0.42, y1 - r * 0.5), (x0 + bw * 0.12, y1 + bh * 0.38)]
                g.polygon(tail, fill=col)
                g.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=col)
                inner = [(x0 + bw * 0.22 + w * 1.6, y1 - w), (x0 + bw * 0.42 - w * 1.2, y1 - w),
                         (x0 + bw * 0.12 + w * 0.8, y1 + bh * 0.38 - w * 2.6)]
                g.polygon(inner, fill=fillc)
                g.rounded_rectangle([x0 + w, y0 + w, x1 - w, y1 - w], radius=max(1, r - w), fill=fillc)
                txt = o.get("text", "").strip()
                if txt and bw > 20 and bh > 16:
                    tc = _contrast(fillc[:3])
                    fs = max(8, bh * 0.36)
                    while True:
                        f = font(fs)
                        wrapped = _wrap(txt, f, bw * 0.8, g)
                        bb = g.multiline_textbbox((0, 0), wrapped, font=f, spacing=fs * 0.15, align="center")
                        if fs <= 8 or (bb[2] - bb[0] <= bw * 0.84 and bb[3] - bb[1] <= bh * 0.72):
                            break
                        fs *= 0.9
                    g.multiline_text(((x0 + x1) / 2, (y0 + y1) / 2), wrapped, font=f, fill=tc, anchor="mm",
                                     spacing=fs * 0.15, align="center")
        elif t == "text" and pts:
            fs = max(6, o.get("size", 40) * scale)
            f = font(fs)
            sw = max(1, round(fs / 14))
            g.multiline_text(pts[0], o.get("text", ""), font=f, fill=col, anchor="mm", align="center",
                             stroke_width=sw, stroke_fill=_contrast(col[:3]), spacing=fs * 0.15)
        elif t == "sticker" and pts:
            em = emoji_image(o["emoji"], o.get("size", 80) * scale)
            x, y = pts[0]
            layer.alpha_composite(em, (round(x - em.width / 2), round(y - em.height / 2)))
    return layer


class DrawEditor:
    TOOLS = [("pen", "✏ 펜"), ("marker", "🖍 형광펜"), ("line", "╱ 직선"), ("arrow", "➜ 화살표"),
             ("rect", "▭ 네모"), ("ellipse", "◯ 동그라미"), ("bubble", "💬 말풍선"), ("text", "Ａ 글자"),
             ("sticker", "😀 스티커")]

    def __init__(self, app):
        self.app = app
        app._ensure_single()
        cfg = app.cfg.setdefault("draw_opts", {})
        self.tool = tk.StringVar(value=cfg.get("tool", "pen"))
        self.color = cfg.get("color", "#ff5c5c")
        self.wv = tk.DoubleVar(value=cfg.get("width", 6))
        self.sv = tk.DoubleVar(value=cfg.get("size", 90))
        self.fill = tk.BooleanVar(value=cfg.get("fill", False))
        self.emoji = cfg.get("emoji", "❤️")
        self.objs, self.redo = [], []
        self.cur = None
        self.k, self.ox, self.oy = 1.0, 0, 0
        self.base = None
        w = self.w = tk.Toplevel(app.root)
        w.title("그리기 · 도형 · 스티커 · 말풍선")
        w.configure(bg="#ffffff")
        w.transient(app.root)
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        W, H = int(sw * 0.82), int(sh * 0.82)
        w.geometry(f"{W}x{H}+{(sw - W) // 2}+{max(0, (sh - H) // 3)}")
        tk.Frame(w, bg="#b9a6f7", height=5).pack(fill="x")
        bar = ttk.Frame(w, padding=(10, 6))
        bar.pack(fill="x")
        for key, label in self.TOOLS:
            ttk.Radiobutton(bar, text=label, value=key, variable=self.tool, command=self._tool_changed).pack(side="left", padx=(0, 6))
        bar2 = self.bar2 = ttk.Frame(w, padding=(10, 0, 10, 6))
        bar2.pack(fill="x")
        ttk.Label(bar2, text="색").pack(side="left")
        color_row(bar2, w, self.color, self._set_color).pack(side="left", padx=(4, 12))
        ttk.Label(bar2, text="굵기").pack(side="left")
        ttk.Scale(bar2, from_=1, to=40, variable=self.wv, length=110).pack(side="left", padx=(4, 10))
        ttk.Label(bar2, text="글자·스티커 크기").pack(side="left")
        ttk.Scale(bar2, from_=16, to=400, variable=self.sv, length=110).pack(side="left", padx=(4, 10))
        ttk.Checkbutton(bar2, text="속 채우기", variable=self.fill).pack(side="left")
        self.stk = ttk.Frame(w, padding=(10, 0, 10, 6))
        self.stk_btns = []
        for ch in STICKERS:
            ph = ImageTk.PhotoImage(emoji_image(ch, 26))
            b = tk.Label(self.stk, image=ph, bg="#ffffff", cursor="hand2", bd=0, padx=3, pady=3)
            b.image = ph
            b.pack(side="left", padx=1)
            b.bind("<Button-1>", lambda e, ch=ch: self._pick_emoji(ch))
            self.stk_btns.append((ch, b))
        foot = ttk.Frame(w, padding=(10, 6))
        foot.pack(side="bottom", fill="x")
        self.hint = ttk.Label(foot, text="", style="Dim.TLabel")
        self.hint.pack(side="left")
        ttk.Button(foot, text="취소", command=self.close).pack(side="right", padx=4)
        ttk.Button(foot, text="적용", style="Accent.TButton", command=self.apply).pack(side="right")
        ttk.Button(foot, text="다시 (Ctrl+Y)", command=self.do_redo).pack(side="right", padx=(0, 10))
        ttk.Button(foot, text="되돌리기 (Ctrl+Z)", command=self.undo).pack(side="right", padx=4)
        ttk.Button(foot, text="모두 지우기", command=self.clear).pack(side="right", padx=4)
        self.cv = tk.Canvas(w, bg="#f3f0f9", highlightthickness=0, cursor="crosshair")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self._layout())
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._motion)
        self.cv.bind("<ButtonRelease-1>", self._release)
        w.bind("<Control-z>", lambda e: self.undo())
        w.bind("<Control-y>", lambda e: self.do_redo())
        w.bind("<Escape>", lambda e: self.close())
        w.protocol("WM_DELETE_WINDOW", self.close)
        self._mark_emoji()
        self._tool_changed()
        w.grab_set()
        w.focus_set()

    def _to_img(self, x, y):
        return ((x - self.ox) / self.k, (y - self.oy) / self.k)

    def _layout(self):
        cw, ch = max(10, self.cv.winfo_width()), max(10, self.cv.winfo_height())
        W, H = self.app.img.size
        self.k = min((cw - 20) / W, (ch - 20) / H, 1.0)
        dw, dh = max(1, round(W * self.k)), max(1, round(H * self.k))
        self.ox, self.oy = (cw - dw) // 2, (ch - dh) // 2
        base = self.app.img
        base = base.resize((dw, dh), Image.LANCZOS) if (dw, dh) != base.size else base.copy()
        self.base = base.convert("RGBA")
        self._redraw()

    def _redraw(self):
        if self.base is None:
            return
        im = self.base.copy()
        if self.objs:
            im.alpha_composite(render_objects(self.objs, im.size, self.k))
        self._ph = ImageTk.PhotoImage(im)
        self.cv.delete("all")
        self.cv.create_image(self.ox, self.oy, image=self._ph, anchor="nw")
        self.hint.configure(text=f"{len(self.objs)}개  ·  " + self._tool_hint())

    def _tool_hint(self):
        return {"pen": "드래그해서 자유롭게 그리기", "marker": "드래그해서 반투명 형광펜", "line": "드래그해서 직선",
                "arrow": "드래그해서 화살표 (놓은 쪽에 머리)", "rect": "드래그해서 네모", "ellipse": "드래그해서 동그라미",
                "bubble": "드래그해서 말풍선 → 글자 입력", "text": "누른 곳에 글자 넣기",
                "sticker": "누른 곳에 스티커 (위에서 고르기)"}[self.tool.get()]

    def _tool_changed(self):
        if self.tool.get() == "sticker":
            self.stk.pack(fill="x", after=self.bar2)
        else:
            self.stk.pack_forget()
        self._redraw()

    def _mark_emoji(self):
        for c, b in self.stk_btns:
            b.configure(bg="#e6ddff" if c == self.emoji else "#ffffff")

    def _pick_emoji(self, ch):
        self.emoji = ch
        self._mark_emoji()
        self.tool.set("sticker")
        self._tool_changed()

    def _set_color(self, c):
        self.color = c

    def _press(self, e):
        t = self.tool.get()
        if t in ("text", "sticker"):
            self.cur = None
            return
        self.cur = {"type": t, "color": self.color, "width": self.wv.get() / self.k, "fill": self.fill.get(),
                    "pts": [self._to_img(e.x, e.y)]}
        self._sx, self._sy = e.x, e.y
        self._last = (e.x, e.y)

    def _motion(self, e):
        if not self.cur:
            return
        t = self.cur["type"]
        p = self._to_img(e.x, e.y)
        wd = max(1, round(self.wv.get()))
        if t in ("pen", "marker"):
            self.cur["pts"].append(p)
            self.cv.create_line(*self._last, e.x, e.y, fill=self.color, width=wd * (3 if t == "marker" else 1),
                                capstyle="round", tags="tmp")
            self._last = (e.x, e.y)
            return
        self.cur["pts"] = [self.cur["pts"][0], p]
        self.cv.delete("tmp")
        x0, y0 = self._sx, self._sy
        if t in ("line", "arrow"):
            self.cv.create_line(x0, y0, e.x, e.y, fill=self.color, width=wd, arrow="last" if t == "arrow" else "none",
                                arrowshape=(wd * 4, wd * 4.5, wd * 1.6), tags="tmp")
        elif t == "ellipse":
            self.cv.create_oval(x0, y0, e.x, e.y, outline=self.color, width=wd, tags="tmp")
        else:
            self.cv.create_rectangle(x0, y0, e.x, e.y, outline=self.color, width=wd, tags="tmp")

    def _release(self, e):
        t = self.tool.get()
        p = self._to_img(e.x, e.y)
        if t == "sticker":
            return self._add({"type": "sticker", "emoji": self.emoji, "size": self.sv.get() / self.k, "pts": [p], "color": "#000000"})
        if t == "text":
            txt = simpledialog.askstring("글자 넣기", "넣을 글자  (줄 바꾸기는 \\n)", parent=self.w)
            if txt:
                self._add({"type": "text", "text": txt.replace("\\n", "\n"), "size": self.sv.get() * 0.5 / self.k,
                           "pts": [p], "color": self.color})
            return
        o, self.cur = self.cur, None
        self.cv.delete("tmp")
        if not o:
            return
        if t != "pen" and t != "marker":
            (x0, y0), (x1, y1) = o["pts"][0], o["pts"][-1]
            if abs(x1 - x0) * self.k < 4 and abs(y1 - y0) * self.k < 4:
                if t != "bubble":
                    return self._redraw()
                o["pts"] = [(x0 - 110 / self.k, y0 - 60 / self.k), (x0 + 110 / self.k, y0 + 60 / self.k)]
        if t == "bubble":
            txt = simpledialog.askstring("말풍선", "말풍선에 넣을 글자", parent=self.w)
            if txt is None:
                return self._redraw()
            o["text"] = txt.replace("\\n", "\n")
        self._add(o)

    def _add(self, o):
        self.objs.append(o)
        self.redo.clear()
        self._redraw()

    def undo(self):
        if self.objs:
            self.redo.append(self.objs.pop())
            self._redraw()

    def do_redo(self):
        if self.redo:
            self.objs.append(self.redo.pop())
            self._redraw()

    def clear(self):
        if self.objs and messagebox.askyesno(APP_NAME, "그린 것을 모두 지울까요?", parent=self.w):
            self.redo = list(reversed(self.objs))
            self.objs = []
            self._redraw()

    def close(self):
        if self.objs and not messagebox.askyesno(APP_NAME, "그린 것을 버리고 닫을까요?", parent=self.w):
            return
        self._save_cfg()
        self.w.destroy()

    def _save_cfg(self):
        self.app.cfg["draw_opts"] = {"tool": self.tool.get(), "color": self.color, "width": self.wv.get(),
                                     "size": self.sv.get(), "fill": self.fill.get(), "emoji": self.emoji}

    def apply(self):
        objs = list(self.objs)
        self._save_cfg()
        self.w.destroy()
        if not objs:
            return

        def fn(im):
            had_alpha = im.mode == "RGBA"
            out = im.convert("RGBA")
            out.alpha_composite(render_objects(objs, out.size, 1.0))
            return out if had_alpha else out.convert("RGB")
        self.app.apply_edit(fn, "그리기 · 스티커")


def draw_dialog(app):
    if app.img is None:
        return app.flash("먼저 사진을 여세요")
    return DrawEditor(app)


# ═════════════════════ 6. 워터마크 · 서명 ═════════════════════
POS = {"tl": (0, 0), "t": (0.5, 0), "tr": (1, 0), "l": (0, 0.5), "c": (0.5, 0.5), "r": (1, 0.5),
       "bl": (0, 1), "b": (0.5, 1), "br": (1, 1)}


def watermark(im, o):
    W, H = im.size
    S = min(W, H)
    alpha = int(255 * o["opacity"] / 100)
    if o["kind"] == "image" and o.get("logo") and os.path.isfile(o["logo"]):
        mark = load(o["logo"]).convert("RGBA")
        tw = max(8, round(S * o["size"] / 100 * 2.2))
        mark = mark.resize((tw, max(1, round(mark.height * tw / mark.width))), Image.LANCZOS)
    else:
        txt = o.get("text") or " "
        f = font(max(8, S * o["size"] / 100))
        g0 = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        sw = max(1, round(f.size / 18)) if o.get("shadow", True) else 0
        bb = g0.multiline_textbbox((0, 0), txt, font=f, stroke_width=sw)
        mark = Image.new("RGBA", (bb[2] - bb[0] + 4 + sw * 2, bb[3] - bb[1] + 4 + sw * 2), (0, 0, 0, 0))
        col = _hex(o["color"])
        ImageDraw.Draw(mark).multiline_text((2 + sw - bb[0], 2 + sw - bb[1]), txt, font=f, fill=col + (255,),
                                            stroke_width=sw, stroke_fill=_contrast(col)[:3] + (150,))
    mark.putalpha(mark.split()[3].point(lambda v: v * alpha // 255))
    out = im.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    if o.get("tile"):
        rot = mark.rotate(30, expand=True, resample=Image.BICUBIC)
        sx, sy = rot.width + S // 6, rot.height + S // 8
        for j, y in enumerate(range(-rot.height // 2, H, sy)):
            for x in range(-rot.width // 2 + (j % 2) * sx // 2, W, sx):
                layer.paste(rot, (x, y), rot)
    else:
        m = round(S * o["margin"] / 100)
        fx, fy = POS[o["pos"]]
        x = round(m + (W - 2 * m - mark.width) * fx)
        y = round(m + (H - 2 * m - mark.height) * fy)
        layer.paste(mark, (x, y), mark)
    out.alpha_composite(layer)
    return out if im.mode == "RGBA" else out.convert("RGB")


def watermark_dialog(app):
    if app.img is None and not app.files:
        return app.flash("먼저 사진을 여세요")
    d, f = app._dialog("워터마크 · 서명 넣기")
    cfg = app.cfg.setdefault("wm_opts", {})
    o = {"kind": cfg.get("kind", "text"), "text": cfg.get("text", "© " + os.environ.get("USERNAME", "")),
         "size": cfg.get("size", 4.0), "color": cfg.get("color", "#ffffff"), "opacity": cfg.get("opacity", 70.0),
         "pos": cfg.get("pos", "br"), "margin": cfg.get("margin", 3.0), "tile": cfg.get("tile", False),
         "shadow": cfg.get("shadow", True), "logo": cfg.get("logo", "")}
    proxy, k = None, 1.0
    if app.img is not None:
        from extras import _proxy
        proxy, k = _proxy(app.img)
    job = [None]

    def prev(*_):
        if proxy is None:
            return
        if job[0]:
            d.after_cancel(job[0])
        job[0] = d.after(80, lambda: (job.__setitem__(0, None), app.set_preview(watermark(proxy, dict(o)), k)))

    kv = tk.StringVar(value=o["kind"])
    kf = ttk.Frame(f)
    kf.grid(row=0, column=0, columnspan=3, sticky="w")
    for t, val in (("글자", "text"), ("그림 (로고 · 서명 PNG)", "image")):
        ttk.Radiobutton(kf, text=t, value=val, variable=kv, command=lambda: (o.__setitem__("kind", kv.get()), prev())).pack(side="left", padx=(0, 12))
    ttk.Label(f, text="글자").grid(row=1, column=0, sticky="w", pady=4)
    tv = tk.StringVar(value=o["text"])
    ttk.Entry(f, textvariable=tv, width=32).grid(row=1, column=1, columnspan=2, sticky="w")
    tv.trace_add("write", lambda *a: (o.__setitem__("text", tv.get()), prev()))
    ttk.Label(f, text="그림 파일").grid(row=2, column=0, sticky="w")
    lv = tk.StringVar(value=os.path.basename(o["logo"]) or "(없음)")

    def pick_logo():
        p = filedialog.askopenfilename(parent=d, title="로고 · 서명 그림", filetypes=[("그림", "*.png *.jpg *.jpeg *.webp *.bmp")])
        if p:
            o["logo"] = p
            lv.set(os.path.basename(p))
            kv.set("image")
            o["kind"] = "image"
            prev()
    lf = ttk.Frame(f)
    lf.grid(row=2, column=1, columnspan=2, sticky="w")
    ttk.Label(lf, textvariable=lv, width=22).pack(side="left")
    ttk.Button(lf, text="고르기…", command=pick_logo).pack(side="left")
    vs = {}
    for r, (key, lab, lo, hi, fm) in enumerate((("size", "크기", 1, 20, lambda x: f"{x:.1f}%"),
                                                ("opacity", "진하기", 5, 100, lambda x: f"{x:.0f}%"),
                                                ("margin", "가장자리 여백", 0, 12, lambda x: f"{x:.1f}%")), start=3):
        vs[key] = tk.DoubleVar(value=o[key])
        slider(f, r, lab, vs[key], lo, hi, fm, (lambda key=key: (o.__setitem__(key, vs[key].get()), prev())))
    ttk.Label(f, text="색").grid(row=6, column=0, sticky="w", pady=4)
    color_row(f, d, o["color"], lambda c: (o.__setitem__("color", c), prev())).grid(row=6, column=1, columnspan=2, sticky="w")
    ttk.Label(f, text="위치").grid(row=7, column=0, sticky="nw", pady=4)
    pf = ttk.Frame(f)
    pf.grid(row=7, column=1, sticky="w", pady=4)
    pv_ = tk.StringVar(value=o["pos"])
    for i, key in enumerate(("tl", "t", "tr", "l", "c", "r", "bl", "b", "br")):
        ttk.Radiobutton(pf, value=key, variable=pv_, command=lambda: (o.__setitem__("pos", pv_.get()), prev())).grid(row=i // 3, column=i % 3, padx=6)
    of = ttk.Frame(f)
    of.grid(row=8, column=1, columnspan=2, sticky="w")
    tl = tk.BooleanVar(value=o["tile"])
    sh = tk.BooleanVar(value=o["shadow"])
    ttk.Checkbutton(of, text="사진 전체에 비스듬히 반복", variable=tl, command=lambda: (o.__setitem__("tile", tl.get()), prev())).pack(side="left")
    ttk.Checkbutton(of, text="글자 테두리", variable=sh, command=lambda: (o.__setitem__("shadow", sh.get()), prev())).pack(side="left", padx=8)
    pb = ttk.Progressbar(f, length=380, mode="determinate")
    st = ttk.Label(f, text="", style="Dim.TLabel")

    def remember():
        app.cfg["wm_opts"] = dict(o)

    def close():
        app.clear_preview()
        remember()
        d.destroy()

    def apply_one():
        oo = dict(o)
        close()
        app.apply_edit(lambda im: watermark(im, oo), "워터마크")

    def apply_many():
        paths = targets(app, 1)
        if not paths:
            return
        src = os.path.dirname(paths[0])
        out = filedialog.askdirectory(parent=d, title="워터마크 넣은 사진을 저장할 폴더 (원본은 그대로)", initialdir=src)
        if not out:
            return
        if os.path.normcase(os.path.abspath(out)) == os.path.normcase(os.path.abspath(src)):
            out = os.path.join(src, "워터마크")
        os.makedirs(out, exist_ok=True)
        oo = dict(o)
        remember()
        pb.grid(row=10, column=0, columnspan=3, sticky="ew", pady=(10, 2))
        st.grid(row=11, column=0, columnspan=3, sticky="w")

        def work(p):
            with Image.open(p) as raw:
                ex = raw.info.get("exif")
            res = watermark(load(p), oo)
            dst = unique(os.path.join(out, os.path.basename(p)))
            if os.path.splitext(dst)[1].lower() not in WRITE_FMT:
                dst = unique(os.path.splitext(dst)[0] + ".png")
            save_image(res, dst, 93, ex)

        def done(ok, fails, stopped):
            st.configure(text=f"완료: {ok}장 저장 → {out}" + (f", 실패 {len(fails)}장" if fails else ""))
            if fails:
                messagebox.showwarning(APP_NAME, "\n".join(fails[:10]), parent=d)
            if messagebox.askyesno(APP_NAME, f"{ok}장에 워터마크를 넣어 저장했습니다.\n{out}\n\n폴더를 열까요?", parent=d):
                os.startfile(out)
        progress_run(d, paths, work, done, st, pb)

    bb = ttk.Frame(f)
    bb.grid(row=9, column=0, columnspan=3, sticky="e", pady=(12, 0))
    ttk.Button(bb, text="닫기", command=close).pack(side="right", padx=4)
    n = len(app.sel) if len(app.sel) > 1 else len(app.files)
    ttk.Button(bb, text=f"여러 장에 넣어 새로 저장… ({n}장)", command=apply_many).pack(side="right", padx=4)
    if app.img is not None:
        ttk.Button(bb, text="이 사진에 적용", style="Accent.TButton", command=apply_one).pack(side="right")
    d.protocol("WM_DELETE_WINDOW", close)
    d.bind("<Escape>", lambda e: close())
    prev()
    app._center(d)
    return d


# ═════════════════════ 7. 촬영 날짜별 폴더 정리 ═════════════════════
DATE_PATTERNS = [("%Y\\%Y-%m-%d", "2024 \\ 2024-05-17"), ("%Y-%m-%d", "2024-05-17"),
                 ("%Y\\%Y-%m", "2024 \\ 2024-05"), ("%Y-%m", "2024-05"), ("%Y", "2024")]


def date_folder(d, pattern, suffix=""):
    sub = d.strftime(pattern)
    if suffix.strip():
        parts = sub.split("\\")
        parts[-1] = parts[-1] + " " + suffix.strip()
        sub = "\\".join(parts)
    return sub


def organize_dialog(app):
    paths = targets(app, 1)
    if not paths:
        return
    if app.dirty and app.path in paths:
        return messagebox.showinfo(APP_NAME, "편집 중인 사진이 있습니다. 먼저 저장하거나 편집을 취소하세요.")
    d, f = app._dialog("촬영 날짜별로 폴더 정리")
    cfg = app.cfg.setdefault("organize_opts", {})
    src = app.current_folder() or os.path.dirname(paths[0])
    ttk.Label(f, text=f"대상: {scope_text(app, len(paths))}  (촬영 날짜가 없으면 수정한 날짜)").grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(f, text="폴더 모양").grid(row=1, column=0, sticky="nw", pady=6)
    pv = tk.StringVar(value=cfg.get("pattern", DATE_PATTERNS[0][0]))
    pf = ttk.Frame(f)
    pf.grid(row=1, column=1, columnspan=2, sticky="w", pady=6)
    for i, (val, lab) in enumerate(DATE_PATTERNS):
        ttk.Radiobutton(pf, text=lab, value=val, variable=pv, command=lambda: refresh()).grid(row=i // 3, column=i % 3, sticky="w", padx=(0, 12))
    ttk.Label(f, text="폴더 이름 뒤에").grid(row=2, column=0, sticky="w")
    xv = tk.StringVar(value=cfg.get("suffix", ""))
    xe = ttk.Frame(f)
    xe.grid(row=2, column=1, columnspan=2, sticky="w")
    ttk.Entry(xe, textvariable=xv, width=16).pack(side="left")
    ttk.Label(xe, text="  예: '제주여행' → 2024-05-17 제주여행", style="Dim.TLabel").pack(side="left")
    xv.trace_add("write", lambda *a: refresh())
    ttk.Label(f, text="방법").grid(row=3, column=0, sticky="w", pady=4)
    mv = tk.StringVar(value=cfg.get("method", "move"))
    mf = ttk.Frame(f)
    mf.grid(row=3, column=1, columnspan=2, sticky="w")
    ttk.Radiobutton(mf, text="옮기기", value="move", variable=mv).pack(side="left", padx=(0, 12))
    ttk.Radiobutton(mf, text="복사하기 (원본 그대로)", value="copy", variable=mv).pack(side="left")
    ttk.Label(f, text="만들 곳").grid(row=4, column=0, sticky="w")
    ov = tk.StringVar(value=src)
    of = ttk.Frame(f)
    of.grid(row=4, column=1, columnspan=2, sticky="w")
    ttk.Entry(of, textvariable=ov, width=40).pack(side="left")
    ttk.Button(of, text="찾아보기", command=lambda: (ov.set(filedialog.askdirectory(parent=d, initialdir=ov.get()) or ov.get()), refresh())).pack(side="left", padx=4)
    tv = ttk.Treeview(f, columns=("n",), show="tree headings", height=10)
    tv.heading("#0", text="만들어질 폴더")
    tv.heading("n", text="사진")
    tv.column("#0", width=330)
    tv.column("n", width=70, anchor="e")
    tv.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(10, 2))
    pb = ttk.Progressbar(f, length=420, mode="determinate")
    pb.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(6, 2))
    st = ttk.Label(f, text="촬영 날짜를 읽는 중…", style="Dim.TLabel")
    st.grid(row=7, column=0, columnspan=3, sticky="w")
    dates = {}

    def refresh():
        if len(dates) < len(paths):
            return
        tv.delete(*tv.get_children())
        cnt = {}
        for p in paths:
            k = date_folder(dates[p], pv.get(), xv.get())
            cnt[k] = cnt.get(k, 0) + 1
        for k in sorted(cnt):
            tv.insert("", "end", text="📁 " + k, values=(cnt[k],))
        st.configure(text=f"폴더 {len(cnt)}개에 사진 {len(paths)}장")

    def read_dates():
        for p in paths:
            dates[p] = taken_date(p)
        try:
            d.after(0, lambda: (refresh(), go.configure(state="normal")))
        except Exception:
            pass
    threading.Thread(target=read_dates, daemon=True).start()

    def start():
        base = ov.get().strip()
        if not base:
            return
        move = mv.get() == "move"
        if move and not messagebox.askyesno(APP_NAME, f"사진 {len(paths)}장을 날짜 폴더로 옮길까요?", parent=d):
            return
        app.cfg["organize_opts"] = {"pattern": pv.get(), "suffix": xv.get(), "method": mv.get()}
        jobs = [(p, os.path.join(base, date_folder(dates[p], pv.get(), xv.get()))) for p in paths]
        go.configure(state="disabled")
        import shutil

        def work(job):
            p, folder = job
            os.makedirs(folder, exist_ok=True)
            dst = os.path.join(folder, os.path.basename(p))
            if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(p)):
                return
            (shutil.move if move else shutil.copy2)(p, unique(dst))

        def done(ok, fails, stopped):
            st.configure(text=f"완료: {ok}장 {'옮김' if move else '복사함'}" + (f", 실패 {len(fails)}장" if fails else ""))
            if fails:
                messagebox.showwarning(APP_NAME, "\n".join(fails[:10]), parent=d)
            app.sel = set()
            app.refresh(quiet=True)
            go.configure(text="만든 곳 열기", state="normal", command=lambda: (d.destroy(), app.open_path(base)))
        progress_run(d, jobs, work, done, st, pb)

    bb = ttk.Frame(f)
    bb.grid(row=8, column=0, columnspan=3, sticky="e", pady=(10, 0))
    ttk.Button(bb, text="닫기", command=d.destroy).pack(side="right", padx=4)
    go = ttk.Button(bb, text="정리하기", style="Accent.TButton", command=start, state="disabled")
    go.pack(side="right")
    d.bind("<Escape>", lambda e: d.destroy())
    app._center(d)
    return d


# ═════════════════════ 8. 중복 · 비슷한 사진 찾기 ═════════════════════
def dhash(path):
    """(모양 지문 64비트, 색 지문 4×4 평균색) — 모양과 색이 모두 비슷해야 '비슷한 사진'"""
    im = flatten(load(path, 96))
    a = np.asarray(im.convert("L").resize((9, 8), Image.BILINEAR), dtype=np.int16)
    v = 0
    for b in (a[:, 1:] > a[:, :-1]).flatten():
        v = (v << 1) | int(b)
    col = np.asarray(im.resize((4, 4), Image.BILINEAR), dtype=np.float32).flatten()
    return v, col


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_groups(paths, similar, thresh, prog=None, stop=None):
    """[(종류, [경로…])] — 종류: '같은 파일' / '비슷한 사진'"""
    groups, used = [], set()
    by_size = {}
    for p in paths:
        try:
            by_size.setdefault(os.path.getsize(p), []).append(p)
        except OSError:
            pass
    for same in by_size.values():
        if len(same) < 2:
            continue
        by_md5 = {}
        for p in same:
            try:
                by_md5.setdefault(md5(p), []).append(p)
            except OSError:
                pass
        for g in by_md5.values():
            if len(g) > 1:
                groups.append(("같은 파일", g))
                used.update(g[1:])
    if not similar:
        return groups
    rest = [p for p in paths if p not in used]
    hs, cols, ok = [], [], []
    for i, p in enumerate(rest):
        if stop and stop():
            return groups
        try:
            h, c = dhash(p)
            hs.append(h)
            cols.append(c)
            ok.append(p)
        except Exception:
            pass
        if prog:
            prog(i + 1, len(rest))
    if len(ok) < 2:
        return groups
    arr = np.array(hs, dtype=np.uint64)
    carr = np.array(cols, dtype=np.float32)
    ctol = 3 + thresh * 1.0  # 색 차이 허용 (4×4 칸 평균색 차이, 0~255)
    parent = list(range(len(ok)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(ok) - 1):
        x = np.bitwise_xor(arr[i + 1:], arr[i])
        cnt = np.unpackbits(x.view(np.uint8).reshape(-1, 8), axis=1).sum(axis=1)
        cd = np.abs(carr[i + 1:] - carr[i]).mean(axis=1)
        for j in np.nonzero((cnt <= thresh) & (cd <= ctol))[0]:
            a, b = root(i), root(i + 1 + int(j))
            if a != b:
                parent[b] = a
    clusters = {}
    for i in range(len(ok)):
        clusters.setdefault(root(i), []).append(ok[i])
    exact = [set(g) for _, g in groups]
    for g in clusters.values():
        if len(g) > 1 and not any(set(g) <= e for e in exact):
            groups.append(("비슷한 사진", g))
    return groups


def _best(paths):
    def score(p):
        try:
            with Image.open(p) as im:
                px = im.width * im.height
        except Exception:
            px = 0
        n = os.path.splitext(os.path.basename(p))[0].lower()
        orig = not re.search(r"복사|copy|사본|\(\d+\)$|- \d+$", n)  # 복사본처럼 보이는 이름은 뒤로
        try:
            st = os.stat(p)
            return (px, orig, st.st_size, -st.st_mtime, -len(n))
        except OSError:
            return (px, orig, 0, 0, -len(n))
    return max(paths, key=score)


def duplicates_dialog(app, exts):
    folder = app.current_folder()
    if not folder:
        return app.flash("먼저 폴더를 여세요")
    d, f = app._dialog("중복 · 비슷한 사진 찾기")
    cfg = app.cfg.setdefault("dup_opts", {})
    ttk.Label(f, text=f"찾을 곳: {folder}", wraplength=460).grid(row=0, column=0, columnspan=3, sticky="w")
    sub = tk.BooleanVar(value=cfg.get("sub", False))
    ttk.Checkbutton(f, text="하위 폴더까지", variable=sub).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
    sim = tk.BooleanVar(value=cfg.get("similar", True))
    ttk.Checkbutton(f, text="비슷한 사진도 찾기 (연속 촬영 · 크기만 다른 사진)", variable=sim).grid(row=2, column=0, columnspan=3, sticky="w")
    th = tk.DoubleVar(value=cfg.get("thresh", 6))
    slider(f, 3, "비슷한 정도", th, 1, 16, lambda x: "아주 비슷" if x < 4 else "비슷" if x < 9 else "조금 비슷")
    pb = ttk.Progressbar(f, length=440, mode="determinate")
    pb.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(10, 2))
    st = ttk.Label(f, text="", style="Dim.TLabel")
    st.grid(row=5, column=0, columnspan=3, sticky="w")
    state = {"stop": False}

    def collect():
        if sub.get():
            out = []
            for r, dirs, files in os.walk(folder):
                dirs[:] = [x for x in dirs if not x.startswith((".", "$"))]
                out += [os.path.join(r, n) for n in files if os.path.splitext(n)[1].lower() in exts]
            return out
        return [os.path.join(folder, n) for n in os.listdir(folder) if os.path.splitext(n)[1].lower() in exts]

    def start():
        app.cfg["dup_opts"] = {"sub": sub.get(), "similar": sim.get(), "thresh": th.get()}
        go.configure(state="disabled")
        res = {}

        def work():
            try:
                paths = collect()
                res["n"] = len(paths)
                res["g"] = find_groups(paths, sim.get(), int(th.get()), lambda i, n: res.__setitem__("p", (i, n)),
                                       lambda: state["stop"])
            except Exception as ex:
                res["err"] = ex
            res["done"] = True

        def poll():
            try:
                if not d.winfo_exists():
                    return
            except tk.TclError:
                return
            if "p" in res:
                i, n = res["p"]
                pb.configure(maximum=n, value=i)
                st.configure(text=f"사진 비교 중… {i} / {n}")
            else:
                st.configure(text="파일을 읽는 중…")
            if not res.get("done"):
                return d.after(150, poll)
            if "err" in res:
                go.configure(state="normal")
                return messagebox.showerror(APP_NAME, str(res["err"]), parent=d)
            g = res["g"]
            st.configure(text=f"사진 {res['n']}장 중 겹치는 묶음 {len(g)}개")
            go.configure(state="normal")
            if not g:
                return messagebox.showinfo(APP_NAME, "겹치는 사진이 없습니다 🎉", parent=d)
            d.destroy()
            dup_results(app, g)
        threading.Thread(target=work, daemon=True).start()
        poll()

    def close():
        state["stop"] = True
        d.destroy()
    bb = ttk.Frame(f)
    bb.grid(row=6, column=0, columnspan=3, sticky="e", pady=(10, 0))
    ttk.Button(bb, text="닫기", command=close).pack(side="right", padx=4)
    go = ttk.Button(bb, text="찾기", style="Accent.TButton", command=start)
    go.pack(side="right")
    d.protocol("WM_DELETE_WINDOW", close)
    d.bind("<Escape>", lambda e: close())
    app._center(d)
    d._start = start
    return d


def dup_results(app, groups):
    w = tk.Toplevel(app.root)
    w.title(f"중복 · 비슷한 사진 — {len(groups)}묶음")
    w.configure(bg="#ffffff")
    w.transient(app.root)
    sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
    w.geometry(f"{int(sw * 0.7)}x{int(sh * 0.75)}+{int(sw * 0.15)}+{int(sh * 0.08)}")
    tk.Frame(w, bg="#b9a6f7", height=5).pack(fill="x")
    top = ttk.Frame(w, padding=(12, 8))
    top.pack(fill="x")
    ttk.Label(top, text="✓ 표시한 사진을 지웁니다. 묶음마다 가장 좋은 사진(★, 해상도가 큰 것) 한 장은 남겨 두었어요. 사진을 누르면 크게 봅니다.",
              style="Dim.TLabel").pack(side="left")
    foot = ttk.Frame(w, padding=(12, 8))
    foot.pack(side="bottom", fill="x")
    cnt = ttk.Label(foot, text="")
    cnt.pack(side="left")
    body = tk.Frame(w, bg="#ffffff")
    body.pack(fill="both", expand=True)
    cv = tk.Canvas(body, bg="#ffffff", highlightthickness=0)
    sb = ttk.Scrollbar(body, orient="vertical", command=cv.yview)
    cv.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    cv.pack(side="left", fill="both", expand=True)
    inner = tk.Frame(cv, bg="#ffffff")
    cv.create_window(0, 0, window=inner, anchor="nw")
    inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
    w.bind("<MouseWheel>", lambda e: cv.yview_scroll(-1 * (e.delta // 120), "units"))
    checks, photos = {}, []
    T = 130
    base_dir = app.current_folder() or ""

    def upd():
        n = sum(v.get() for v in checks.values())
        cnt.configure(text=f"표시한 사진 {n}장")
        delb.configure(state="normal" if n else "disabled")
    for gi, (kind, paths) in enumerate(groups):
        gf = tk.Frame(inner, bg="#f7f5fb", padx=8, pady=6)
        gf.pack(fill="x", padx=10, pady=5)
        tk.Label(gf, text=f"{gi + 1}. {kind} · {len(paths)}장", bg="#f7f5fb", fg="#4b4560",
                 font=("Malgun Gothic", 10, "bold")).pack(anchor="w")
        row = tk.Frame(gf, bg="#f7f5fb")
        row.pack(anchor="w")
        best = _best(paths)
        for p in paths:
            cell = tk.Frame(row, bg="#f7f5fb", padx=4)
            cell.pack(side="left", anchor="n")
            try:
                im = load(p, T * 2)
                im.thumbnail((T, T))
                ph = ImageTk.PhotoImage(flatten(im))
            except Exception:
                ph = ImageTk.PhotoImage(Image.new("RGB", (T, T), "#dddddd"))
            photos.append(ph)
            lb = tk.Label(cell, image=ph, bg="#f7f5fb", cursor="hand2")
            lb.pack()
            lb.bind("<Button-1>", lambda e, p=p: app.open_path(p))
            try:
                with Image.open(p) as im0:
                    res = f"{im0.width}×{im0.height}"
            except Exception:
                res = ""
            try:
                sz = os.path.getsize(p)
                szs = f"{sz / 1048576:.1f}MB" if sz > 1 << 20 else f"{sz // 1024}KB"
            except OSError:
                szs = ""
            v = tk.BooleanVar(value=p != best)
            checks[p] = v
            try:
                name = os.path.relpath(p, base_dir) if base_dir else os.path.basename(p)
            except ValueError:
                name = os.path.basename(p)
            ttk.Checkbutton(cell, text=(name[:21] + "…" if len(name) > 22 else name), variable=v, command=upd).pack(anchor="w")
            tk.Label(cell, text=f"{res}  {szs}" + ("  ★" if p == best else ""), bg="#f7f5fb", fg="#9b94ad",
                     font=("Malgun Gothic", 8)).pack(anchor="w")

    def delete():
        sel = [p for p, v in checks.items() if v.get() and os.path.exists(p)]
        if not sel:
            return
        if not messagebox.askyesno(APP_NAME, f"표시한 사진 {len(sel)}장을 휴지통으로 보낼까요?\n(휴지통에서 되살릴 수 있어요)", parent=w):
            return
        try:
            app.recycle_paths(sel)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, str(ex), parent=w)
        w.destroy()
        app.flash(f"{len(sel)}장을 휴지통으로 보냈습니다", 3000)

    def none():
        for v in checks.values():
            v.set(False)
        upd()
    ttk.Button(foot, text="닫기", command=w.destroy).pack(side="right", padx=4)
    delb = ttk.Button(foot, text="표시한 사진 휴지통으로", style="Accent.TButton", command=delete)
    delb.pack(side="right")
    ttk.Button(foot, text="표시 모두 풀기", command=none).pack(side="right", padx=8)
    w.bind("<Escape>", lambda e: w.destroy())
    w._photos = photos
    w._checks = checks
    w._delete = delete
    upd()
    return w


# ═════════════════════ 9. EXIF · GPS 자세히 ═════════════════════
KO_TAGS = {"Make": "제조사", "Model": "카메라 모델", "LensModel": "렌즈", "DateTime": "수정 일시",
           "DateTimeOriginal": "촬영 일시", "DateTimeDigitized": "디지털화 일시", "ExposureTime": "노출 시간",
           "FNumber": "조리개 값", "ISOSpeedRatings": "ISO", "PhotographicSensitivity": "ISO",
           "FocalLength": "초점 거리", "FocalLengthIn35mmFilm": "35mm 환산 초점 거리", "Flash": "플래시",
           "WhiteBalance": "화이트 밸런스", "ExposureProgram": "노출 프로그램", "MeteringMode": "측광 방식",
           "ExposureBiasValue": "노출 보정", "Orientation": "방향", "Software": "소프트웨어", "Artist": "작성자",
           "Copyright": "저작권", "ImageDescription": "설명", "XResolution": "가로 해상도(dpi)", "YResolution": "세로 해상도(dpi)",
           "ExifImageWidth": "이미지 너비", "ExifImageHeight": "이미지 높이", "ColorSpace": "색 공간",
           "GPSLatitude": "위도", "GPSLongitude": "경도", "GPSAltitude": "고도", "GPSDateStamp": "GPS 날짜",
           "GPSTimeStamp": "GPS 시각", "GPSLatitudeRef": "위도 기준", "GPSLongitudeRef": "경도 기준",
           "LensMake": "렌즈 제조사", "BodySerialNumber": "카메라 일련번호", "SubjectDistance": "피사체 거리",
           "ShutterSpeedValue": "셔터 속도 값", "ApertureValue": "조리개 값(APEX)", "BrightnessValue": "밝기 값",
           "OffsetTime": "시간대", "OffsetTimeOriginal": "촬영 시간대", "SceneCaptureType": "장면 유형",
           "ExposureMode": "노출 모드", "DigitalZoomRatio": "디지털 줌"}
SKIP_TAGS = {"MakerNote", "PrintImageMatching", "ComponentsConfiguration", "UserComment", "ExifOffset", "GPSInfo",
             "InteropOffset", "XMLPacket", "IPTCNAA", "InterColorProfile"}


def _fmt(v):
    if isinstance(v, bytes):
        s = v.decode("utf-8", "ignore").strip("\x00 ")
        return s if s and s.isprintable() else f"({len(v)} 바이트)"
    if isinstance(v, tuple):
        if len(v) > 8:
            return f"({len(v)}개 값)"
        return ", ".join(_fmt(x) for x in v)
    try:
        if hasattr(v, "denominator") and v.denominator not in (0, 1):
            return f"{float(v):g}"
    except Exception:
        pass
    return str(v).strip("\x00 ")


def gps_of(path):
    try:
        with Image.open(path) as im:
            g = im.getexif().get_ifd(0x8825)
        if not g or 2 not in g or 4 not in g:
            return None

        def deg(v):
            dd, mm, ss = (float(x) for x in v)
            return dd + mm / 60 + ss / 3600
        lat, lon = deg(g[2]), deg(g[4])
        if str(g.get(1, "N")).upper().startswith("S"):
            lat = -lat
        if str(g.get(3, "E")).upper().startswith("W"):
            lon = -lon
        return (round(lat, 6), round(lon, 6))
    except Exception:
        return None


def exif_rows(path):
    rows = []
    with Image.open(path) as im:
        ex = im.getexif()
        for k, v in ex.items():
            rows.append(("기본", ExifTags.TAGS.get(k, hex(k)), v))
        for ifd, label, names in ((0x8769, "촬영", ExifTags.TAGS), (0x8825, "위치", ExifTags.GPSTAGS)):
            try:
                for k, v in ex.get_ifd(ifd).items():
                    rows.append((label, names.get(k, hex(k)), v))
            except Exception:
                pass
    return [(g, KO_TAGS.get(n, n), n, _fmt(v)) for g, n, v in rows if n not in SKIP_TAGS]


def exif_dialog(app, path=None):
    path = path or app.path
    if not path or not os.path.isfile(path):
        return app.flash("파일로 저장된 사진이 아닙니다")
    d, f = app._dialog("자세한 촬영 정보 (EXIF)")
    try:
        rows = exif_rows(path)
    except Exception:
        rows = []
    ttk.Label(f, text=os.path.basename(path), font=("Malgun Gothic", 10, "bold")).grid(row=0, column=0, sticky="w")
    tv = ttk.Treeview(f, columns=("v",), show="tree headings", height=18)
    tv.heading("#0", text="항목")
    tv.heading("v", text="값")
    tv.column("#0", width=250)
    tv.column("v", width=330)
    tv.grid(row=1, column=0, sticky="nsew", pady=6)
    parents = {}
    for grp, ko, en, val in rows:
        if grp not in parents:
            parents[grp] = tv.insert("", "end", text=grp, open=True)
        tv.insert(parents[grp], "end", text=ko if ko == en else f"{ko}  ({en})", values=(val,))
    if not rows:
        tv.insert("", "end", text="촬영 정보가 없습니다", values=("",))
    gps = gps_of(path)
    if gps:
        lat, lon = gps
        gf = ttk.Frame(f)
        gf.grid(row=2, column=0, sticky="w")
        ttk.Label(gf, text=f"📍 촬영 위치  {lat}, {lon}", font=("Malgun Gothic", 10, "bold")).pack(side="left")
        ttk.Button(gf, text="카카오맵", command=lambda: webbrowser.open(f"https://map.kakao.com/link/map/{lat},{lon}")).pack(side="left", padx=(10, 2))
        ttk.Button(gf, text="구글 지도", command=lambda: webbrowser.open(f"https://www.google.com/maps?q={lat},{lon}")).pack(side="left", padx=2)
        ttk.Button(gf, text="좌표 복사", command=lambda: (d.clipboard_clear(), d.clipboard_append(f"{lat}, {lon}"),
                                                      app.flash("좌표를 복사했습니다"))).pack(side="left", padx=2)

    def copy_all():
        d.clipboard_clear()
        d.clipboard_append("\n".join(f"[{g}] {ko}\t{val}" for g, ko, en, val in rows))
        app.flash("촬영 정보를 복사했습니다")
    bb = ttk.Frame(f)
    bb.grid(row=3, column=0, sticky="ew", pady=(6, 0))
    ttk.Button(bb, text="닫기", command=d.destroy).pack(side="right", padx=4)
    ttk.Button(bb, text="모두 복사", command=copy_all).pack(side="right")
    d.bind("<Escape>", lambda e: d.destroy())
    app._center(d)
    return d


# ═════════════════════ 10. 화면 캡처 ═════════════════════
def _virtual_screen():
    import ctypes
    u = ctypes.windll.user32
    return (u.GetSystemMetrics(76), u.GetSystemMetrics(77), u.GetSystemMetrics(78), u.GetSystemMetrics(79))


def screen_capture(app, mode="region", delay=0):
    """mode: full / region. 포토뷰 창을 잠깐 숨기고 찍는다"""
    from PIL import ImageGrab
    root = app.root
    was_zoomed = root.state() == "zoomed"
    root.withdraw()

    def restore():
        root.deiconify()
        if was_zoomed:
            root.state("zoomed")
        root.lift()
        root.focus_force()

    def done(im):
        restore()
        if im is not None:
            app.show_generated(im, "화면 캡처")

    def grab():
        try:
            vx, vy, vw, vh = _virtual_screen()
            shot = ImageGrab.grab(bbox=(vx, vy, vx + vw, vy + vh), all_screens=True)
        except Exception as ex:
            restore()
            return messagebox.showerror(APP_NAME, f"캡처하지 못했습니다:\n{ex}")
        if mode == "full":
            return done(shot)
        app._region_picker = RegionPicker(root, shot, (vx, vy), done)
    root.after(int(delay * 1000) + 350, grab)


class RegionPicker:
    def __init__(self, root, shot, origin, done):
        self.shot, self.done = shot, done
        vx, vy = origin
        t = self.t = tk.Toplevel(root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.geometry(f"{shot.width}x{shot.height}+{vx}+{vy}")
        self.ph_dim = ImageTk.PhotoImage(ImageEnhance.Brightness(shot).enhance(0.55))
        c = self.c = tk.Canvas(t, width=shot.width, height=shot.height, highlightthickness=0, cursor="crosshair")
        c.pack()
        c.create_image(0, 0, image=self.ph_dim, anchor="nw")
        c.create_text(-vx + root.winfo_screenwidth() // 2, -vy + 40,
                      text="드래그해서 캡처할 영역을 고르세요  ·  Esc / 오른쪽 클릭 = 취소",
                      fill="white", font=("Malgun Gothic", 14, "bold"))
        self.start = None
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._motion)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Button-3>", lambda e: self._finish(None))
        t.bind("<Escape>", lambda e: self._finish(None))
        t.focus_force()
        try:
            t.grab_set()
        except tk.TclError:
            pass

    def _press(self, e):
        self.start = (e.x, e.y)

    def _box(self, e):
        x0, y0 = self.start
        return min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)

    def _motion(self, e):
        if not self.start:
            return
        c = self.c
        c.delete("sel")
        l, t_, r, b = self._box(e)
        if r - l < 2 or b - t_ < 2:
            return
        self._crop_ph = ImageTk.PhotoImage(self.shot.crop((l, t_, r, b)))
        c.create_image(l, t_, image=self._crop_ph, anchor="nw", tags="sel")
        c.create_rectangle(l, t_, r, b, outline="#8a6cf0", width=2, tags="sel")
        c.create_text(l + 4, t_ - 6 if t_ > 22 else b + 6, anchor="sw" if t_ > 22 else "nw", text=f"{r - l} × {b - t_}",
                      fill="white", font=("Malgun Gothic", 10, "bold"), tags="sel")

    def _release(self, e):
        if not self.start:
            return
        l, t_, r, b = self._box(e)
        if r - l < 3 or b - t_ < 3:
            self.start = None
            self.c.delete("sel")
            return
        self._finish(self.shot.crop((l, t_, r, b)))

    def _finish(self, im):
        try:
            self.t.grab_release()
            self.t.destroy()
        except tk.TclError:
            pass
        self.done(im)
