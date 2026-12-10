# -*- coding: utf-8 -*-
"""탐색기와 주고받는 파일 복사 · 잘라내기 · 붙여넣기 (클립보드의 CF_HDROP)"""
import io
import os
import struct

import win32clipboard as wc
import win32con
from win32com.shell import shell, shellcon

CF_HDROP = win32con.CF_HDROP
DROPEFFECT_COPY, DROPEFFECT_MOVE = 1, 2
_EFFECT = wc.RegisterClipboardFormat("Preferred DropEffect")


def _open():
    import time
    for _ in range(10):  # 다른 프로그램이 클립보드를 잡고 있으면 잠깐 기다린다
        try:
            wc.OpenClipboard()
            return
        except Exception:
            time.sleep(0.05)
    wc.OpenClipboard()


def put_files(paths, cut=False, image=None):
    """파일을 클립보드에 올린다. 탐색기에서 붙여넣으면 파일이, 그림판·카톡에서는 image 가 붙는다."""
    names = "\0".join(os.path.abspath(p) for p in paths) + "\0\0"
    drop = struct.pack("<IiiII", 20, 0, 0, 0, 1) + names.encode("utf-16-le")
    dib = None
    if image is not None:
        from PIL import Image
        bg = image
        if image.mode == "RGBA":
            bg = Image.new("RGB", image.size, (255, 255, 255))
            bg.paste(image, mask=image.getchannel("A"))
        buf = io.BytesIO()
        bg.convert("RGB").save(buf, "BMP")
        dib = buf.getvalue()[14:]
    _open()
    try:
        wc.EmptyClipboard()
        wc.SetClipboardData(CF_HDROP, drop)
        wc.SetClipboardData(_EFFECT, struct.pack("<I", DROPEFFECT_MOVE if cut else DROPEFFECT_COPY))
        if dib:
            wc.SetClipboardData(win32con.CF_DIB, dib)
    finally:
        wc.CloseClipboard()


def get_files():
    """클립보드의 파일 목록과 잘라내기 여부 → (paths, cut). 파일이 없으면 ([], False)"""
    try:
        _open()
    except Exception:
        return [], False
    try:
        if not wc.IsClipboardFormatAvailable(CF_HDROP):
            return [], False
        paths = list(wc.GetClipboardData(CF_HDROP))
        cut = False
        if wc.IsClipboardFormatAvailable(_EFFECT):
            raw = wc.GetClipboardData(_EFFECT)
            if isinstance(raw, str):
                raw = raw.encode("latin-1", "ignore")
            if len(raw) >= 4:
                cut = bool(struct.unpack("<I", raw[:4])[0] & DROPEFFECT_MOVE)
        return paths, cut
    finally:
        wc.CloseClipboard()


def clear_if_ours(paths):
    """잘라낸 파일을 붙여넣었으면 클립보드를 비운다 (탐색기와 같은 동작)"""
    try:
        cur, cut = get_files()
        if cut and [os.path.normcase(p) for p in cur] == [os.path.normcase(p) for p in paths]:
            _open()
            try:
                wc.EmptyClipboard()
            finally:
                wc.CloseClipboard()
    except Exception:
        pass


def transfer(paths, folder, move=False, hwnd=0):
    """Windows 탐색기와 같은 방식으로 복사 · 이동 (진행 창, 같은 이름이면 '(2)' 붙이기, Ctrl+Z 로 되돌리기 가능).
    돌려주는 값: 새 위치의 파일 경로 목록 (알 수 있는 만큼)"""
    folder = os.path.abspath(folder)
    srcs = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    if not srcs:
        return []
    before = set(os.listdir(folder)) if os.path.isdir(folder) else set()
    flags = (shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMMKDIR)
    same = [p for p in srcs if os.path.normcase(os.path.dirname(p)) == os.path.normcase(folder)]
    if same and not move:
        flags |= shellcon.FOF_RENAMEONCOLLISION  # 같은 폴더에 붙여넣으면 '- 복사본' 으로
    op = shellcon.FO_MOVE if move else shellcon.FO_COPY
    try:
        res, aborted = shell.SHFileOperation((hwnd, op, "\0".join(srcs) + "\0", folder + "\0", flags, None, None))
    except Exception as ex:
        raise OSError(str(ex))
    if res not in (0,) and not aborted:
        raise OSError(f"파일을 {'옮기지' if move else '복사하지'} 못했습니다 (코드 {res})")
    after = set(os.listdir(folder))
    new = sorted(after - before)
    out = [os.path.join(folder, n) for n in new]
    if not out:  # 덮어쓴 경우 등
        out = [os.path.join(folder, os.path.basename(p)) for p in srcs if
               os.path.exists(os.path.join(folder, os.path.basename(p)))]
    return out
