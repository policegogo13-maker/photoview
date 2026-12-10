# -*- coding: utf-8 -*-
"""포토뷰 팝업 (Windows 기본 회색 메시지 상자 대신 파스텔 테마)

install() 을 부르면 tkinter.messagebox · simpledialog 의 함수들이 이 모양으로 바뀐다.
그래서 기존 코드(messagebox.askyesno(...) 등)를 고치지 않아도 된다.
"""
import tkinter as tk
from tkinter import messagebox, simpledialog

BG = "#ffffff"
SOFT = "#f6f2ff"
FG = "#4b4560"
FG_DIM = "#9b94ad"
ACCENT = "#8a6cf0"
ACCENT_HOVER = "#a48cf5"
SECOND = "#ede8f7"
SECOND_HOVER = "#e0d6fb"

KINDS = {  # 아이콘 글자, 동그라미 색, 글자 색, 위쪽 띠 색
    "info": ("i", "#d9f5e6", "#2f9e6b", "#7fd8a8"),
    "warning": ("!", "#fff1c9", "#d08a00", "#ffcf5c"),
    "error": ("×", "#ffe1e4", "#e05565", "#ff8a95"),
    "question": ("?", "#e7dcff", "#7a5ce6", "#b9a6f7"),
}
FONT = "Malgun Gothic"


def _root(parent):
    if parent is not None:
        return parent
    return tk._default_root


def _pill(parent, text, cmd, primary):
    bg, hov, fg = (ACCENT, ACCENT_HOVER, "white") if primary else (SECOND, SECOND_HOVER, FG)
    b = tk.Label(parent, text=text, bg=bg, fg=fg, padx=18, pady=7, cursor="hand2",
                 font=(FONT, 10, "bold" if primary else "normal"))
    b.bind("<Button-1>", lambda e: cmd())
    b.bind("<Enter>", lambda e: b.configure(bg=hov))
    b.bind("<Leave>", lambda e: b.configure(bg=bg))
    return b


def _popup(title, message, kind, buttons, default, cancel, parent=None, entry=None):
    """buttons: [(라벨, 돌려줄 값)] — 오른쪽부터 놓인다. 첫 번째가 강조 버튼"""
    master = _root(parent)
    if master is None:  # Tk 창이 아직 없는 경우
        master = tk.Tk()
        master.withdraw()
    d = tk.Toplevel(master)
    d.withdraw()
    d.title(title or "포토뷰")
    d.configure(bg=BG)
    d.resizable(False, False)
    try:
        top = master.winfo_toplevel()
        if top.winfo_viewable():
            d.transient(top)
    except tk.TclError:
        top = None
    result = {"v": cancel}

    sym, circ, sym_fg, band = KINDS.get(kind, KINDS["info"])
    tk.Frame(d, bg=band, height=5).pack(fill="x")
    body = tk.Frame(d, bg=BG)
    body.pack(fill="both", expand=True, padx=22, pady=(18, 10))
    ic = tk.Canvas(body, width=44, height=44, bg=BG, highlightthickness=0)
    ic.create_oval(2, 2, 42, 42, fill=circ, outline="")
    ic.create_text(22, 22, text=sym, fill=sym_fg, font=(FONT, 17, "bold"))
    ic.pack(side="left", anchor="n", padx=(0, 14))
    txt = tk.Frame(body, bg=BG)
    txt.pack(side="left", fill="both", expand=True)
    lines = str(message or "").split("\n", 1)
    tk.Label(txt, text=lines[0], bg=BG, fg=FG, font=(FONT, 11, "bold"), justify="left",
             anchor="w", wraplength=380).pack(anchor="w", pady=(2, 0))
    if len(lines) > 1 and lines[1].strip():
        tk.Label(txt, text=lines[1].strip("\n"), bg=BG, fg=FG_DIM, font=(FONT, 10), justify="left",
                 anchor="w", wraplength=380).pack(anchor="w", pady=(6, 0))
    ent = None
    if entry is not None:
        var = tk.StringVar(value=entry)
        box = tk.Frame(txt, bg=SECOND, padx=2, pady=2)
        box.pack(fill="x", pady=(10, 0))
        ent = tk.Entry(box, textvariable=var, relief="flat", bg=SOFT, fg=FG, insertbackground=FG,
                       selectbackground="#cdbdfa", selectforeground=FG,
                       font=(FONT, 11), width=34)
        ent.pack(fill="x", ipady=5, ipadx=6)
        ent.select_range(0, "end")

    foot = tk.Frame(d, bg=SOFT)
    foot.pack(fill="x")
    inner = tk.Frame(foot, bg=SOFT)
    inner.pack(side="right", padx=16, pady=10)

    def finish(v):
        if entry is not None and v is not None and v is not cancel:
            v = ent.get()
        result["v"] = v
        try:
            d.grab_release()
        except tk.TclError:
            pass
        d.destroy()

    for i, (label, val) in enumerate(buttons):
        _pill(inner, label, lambda v=val: finish(v), primary=(i == 0)).pack(side="right", padx=(6, 0))

    d.bind("<Return>", lambda e: finish(default))
    d.bind("<KP_Enter>", lambda e: finish(default))
    d.bind("<Escape>", lambda e: finish(cancel))
    d.protocol("WM_DELETE_WINDOW", lambda: finish(cancel))
    # 버튼 글자 첫 키로도 고를 수 있게 (예 · 아니요 등은 Y/N)
    for label, val in buttons:
        if label in ("예", "저장"):
            d.bind("<y>", lambda e, v=val: finish(v))
        if label in ("아니요", "저장 안 함"):
            d.bind("<n>", lambda e, v=val: finish(v))

    d.update_idletasks()
    w, h = max(360, d.winfo_reqwidth()), d.winfo_reqheight()
    try:
        if top is not None and top.winfo_viewable():
            x = top.winfo_rootx() + (top.winfo_width() - w) // 2
            y = top.winfo_rooty() + (top.winfo_height() - h) // 3
        else:
            raise tk.TclError
    except tk.TclError:
        x = (d.winfo_screenwidth() - w) // 2
        y = (d.winfo_screenheight() - h) // 3
    d.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
    d.deiconify()
    d.lift()
    d.attributes("-topmost", True)
    d.after(200, lambda: d.winfo_exists() and d.attributes("-topmost", False))
    try:
        d.grab_set()
    except tk.TclError:
        pass
    (ent or d).focus_force()
    d.wait_window()
    return result["v"]


# ── tkinter.messagebox 와 같은 모양의 함수들 ──
def showinfo(title=None, message=None, **kw):
    _popup(title, message, "info", [("확인", "ok")], "ok", "ok", kw.get("parent"))
    return "ok"


def showwarning(title=None, message=None, **kw):
    _popup(title, message, "warning", [("확인", "ok")], "ok", "ok", kw.get("parent"))
    return "ok"


def showerror(title=None, message=None, **kw):
    _popup(title, message, "error", [("확인", "ok")], "ok", "ok", kw.get("parent"))
    return "ok"


def askyesno(title=None, message=None, **kw):
    return _popup(title, message, "question", [("예", True), ("아니요", False)], True, False, kw.get("parent"))


def askokcancel(title=None, message=None, **kw):
    return _popup(title, message, "question", [("확인", True), ("취소", False)], True, False, kw.get("parent"))


def askyesnocancel(title=None, message=None, **kw):
    return _popup(title, message, "question", [("예", True), ("아니요", False), ("취소", None)],
                  True, None, kw.get("parent"))


def askquestion(title=None, message=None, **kw):
    return "yes" if askyesno(title, message, **kw) else "no"


def askretrycancel(title=None, message=None, **kw):
    return _popup(title, message, "warning", [("다시 시도", True), ("취소", False)], True, False, kw.get("parent"))


# ── simpledialog ──
def askstring(title, prompt, **kw):
    v = _popup(title, prompt, "question", [("확인", True), ("취소", None)], True, None,
               kw.get("parent"), entry=kw.get("initialvalue") or "")
    return v if isinstance(v, str) else None


def askinteger(title, prompt, **kw):
    init = kw.get("initialvalue")
    lo, hi = kw.get("minvalue"), kw.get("maxvalue")
    while True:
        v = _popup(title, prompt, "question", [("확인", True), ("취소", None)], True, None,
                   kw.get("parent"), entry="" if init is None else str(init))
        if not isinstance(v, str):
            return None
        try:
            n = int(v.strip())
            if (lo is None or n >= lo) and (hi is None or n <= hi):
                return n
        except ValueError:
            pass
        rng = f" ({lo}~{hi})" if lo is not None and hi is not None else ""
        showwarning(title, "올바른 숫자를 넣어 주세요" + rng, parent=kw.get("parent"))
        init = v


def install():
    for name in ("showinfo", "showwarning", "showerror", "askyesno", "askokcancel",
                 "askyesnocancel", "askquestion", "askretrycancel"):
        setattr(messagebox, name, globals()[name])
    simpledialog.askstring = askstring
    simpledialog.askinteger = askinteger
