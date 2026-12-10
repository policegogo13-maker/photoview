# -*- coding: utf-8 -*-
"""마우스 측면 버튼(뒤로 · 앞으로). Tk 8.6 은 이 버튼을 전달하지 않아서
이 프로그램 스레드에만 걸리는 마우스 훅(WH_MOUSE)으로 받는다."""
import collections
import ctypes
from ctypes import wintypes

WH_MOUSE = 7
WM_XBUTTONDOWN, WM_XBUTTONUP, WM_NCXBUTTONUP = 0x020B, 0x020C, 0x00AC
LRESULT = ctypes.c_ssize_t


class MOUSEHOOKSTRUCTEX(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("hwnd", wintypes.HWND), ("wHitTestCode", wintypes.UINT),
                ("dwExtraInfo", ctypes.c_void_p), ("mouseData", wintypes.DWORD)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
_u32 = ctypes.windll.user32
_u32.SetWindowsHookExW.restype = ctypes.c_void_p
_u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
_u32.CallNextHookEx.restype = LRESULT
_u32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
_u32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]


class SideButtons:
    def __init__(self, root, on_back, on_forward):
        self.root, self.on_back, self.on_forward = root, on_back, on_forward
        self._proc = HOOKPROC(self._hook)  # 참조 유지
        tid = ctypes.windll.kernel32.GetCurrentThreadId()
        self.h = _u32.SetWindowsHookExW(WH_MOUSE, self._proc, None, tid)
        # 훅 안에서 Tk 를 부르면 tkinter 의 스레드 상태가 꼬여 앱이 죽을 수 있다
        # → 훅은 큐에 넣기만 하고, Tk 타이머가 꺼내서 처리한다
        self._q = collections.deque()
        self._job = root.after(40, self._poll) if self.h else None

    def _poll(self):
        while self._q:
            fn = self._q.popleft()
            try:
                fn()
            except Exception:
                pass
        if self.h:
            self._job = self.root.after(40, self._poll)

    def _hook(self, code, wp, lp):
        try:
            if code == 0 and wp in (WM_XBUTTONUP, WM_NCXBUTTONUP):  # 0 = HC_ACTION (엿보기 중복 제외)
                ms = ctypes.cast(lp, ctypes.POINTER(MOUSEHOOKSTRUCTEX)).contents
                btn = (ms.mouseData >> 16) & 0xFFFF
                fn = self.on_back if btn == 1 else self.on_forward if btn == 2 else None
                if fn:
                    self._q.append(fn)  # 훅 안에서는 Tk 를 부르지 않는다
        except Exception:
            pass
        return _u32.CallNextHookEx(self.h, code, wp, lp)

    def close(self):
        if self.h:
            _u32.UnhookWindowsHookEx(self.h)
            self.h = None
        if self._job:
            try:
                self.root.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
