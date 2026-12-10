# -*- coding: utf-8 -*-
"""포토뷰에서 사진을 끌어 다른 프로그램(탐색기, 카카오톡, 포토샵, 브라우저 …)에 놓기.

탐색기가 쓰는 것과 같은 셸 데이터 개체(IShellFolder.GetUIObjectOf → IDataObject)를 만들어
OLE DoDragDrop 으로 넘긴다. 그래서 받는 쪽에서는 탐색기에서 끌어온 파일과 똑같이 보인다.
"""
import os

import pythoncom
from win32com.server.util import wrap
from win32com.shell import shell

DROPEFFECT_COPY, DROPEFFECT_MOVE, DROPEFFECT_LINK = 1, 2, 4
DRAGDROP_S_DROP = 0x00040100
DRAGDROP_S_CANCEL = 0x00040101
DRAGDROP_S_USEDEFAULTCURSORS = 0x00040102
MK_LBUTTON = 0x0001

_ole_ready = False


def init():
    """DoDragDrop 은 OleInitialize 가 된 스레드(= Tk 메인 스레드)에서만 동작한다."""
    global _ole_ready
    if not _ole_ready:
        try:
            pythoncom.OleInitialize()
        except pythoncom.com_error:
            pass
        _ole_ready = True


class _DropSource:
    _com_interfaces_ = [pythoncom.IID_IDropSource]
    _public_methods_ = ["QueryContinueDrag", "GiveFeedback"]

    def QueryContinueDrag(self, escape, key_state):
        if escape:
            return DRAGDROP_S_CANCEL
        if not key_state & MK_LBUTTON:
            return DRAGDROP_S_DROP
        return 0

    def GiveFeedback(self, effect):
        return DRAGDROP_S_USEDEFAULTCURSORS


def _data_object(paths):
    desktop = shell.SHGetDesktopFolder()
    groups = {}
    for p in paths:
        groups.setdefault(os.path.dirname(p), []).append(os.path.basename(p))
    # 셸 데이터 개체는 한 폴더 안의 항목만 묶을 수 있다 → 가장 많은 폴더 것을 쓴다
    folder, names = max(groups.items(), key=lambda kv: len(kv[1]))
    _, pidl, _ = desktop.ParseDisplayName(0, None, folder)
    sf = desktop.BindToObject(pidl, None, shell.IID_IShellFolder)
    kids = [sf.ParseDisplayName(0, None, n)[1] for n in names]
    res = sf.GetUIObjectOf(0, kids, pythoncom.IID_IDataObject, 0)
    return res[1] if isinstance(res, tuple) else res


def drag_files(paths):
    """파일을 끌기 시작한다 (마우스 버튼을 놓을 때까지 돌아오지 않음).
    돌려주는 값: 받은 쪽이 한 동작(1 복사 · 2 이동 · 4 바로가기) 또는 0(취소)."""
    paths = [os.path.abspath(p) for p in paths if p and os.path.exists(p)]
    if not paths:
        return 0
    init()
    data = _data_object(paths)
    src = wrap(_DropSource(), pythoncom.IID_IDropSource)
    try:
        # 이동은 허용하지 않는다: 원본 사진이 다른 곳으로 옮겨져 사라지는 일이 없도록
        res = pythoncom.DoDragDrop(data, src, DROPEFFECT_COPY | DROPEFFECT_LINK)
    except pythoncom.com_error:
        return 0
    if isinstance(res, tuple):
        res = res[-1]
    return res or 0
