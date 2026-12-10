# -*- coding: utf-8 -*-
"""설치판(PhotoView.exe) 설치 마무리 · 제거

  PhotoView.exe --install [--desktop] [--assoc]   바로가기 · 연결 프로그램 · 제거 정보 등록
  PhotoView.exe --uninstall [--quiet]             위에서 한 것을 모두 지우고 설치 폴더 삭제
현재 사용자(HKCU)에만 기록하므로 관리자 권한이 필요 없다.
"""
import ctypes
import os
import subprocess
import sys
import winreg

import pythoncom
from win32com.shell import shell, shellcon
from win32com.propsys import propsys, pscon

import winassoc

APP_NAME = "포토뷰"
APP_ID = "PhotoView.Viewer"
VERSION = "1.0.0"
UNINST = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PhotoView"
EXTS = [".jpg", ".jpeg", ".jpe", ".png", ".bmp", ".gif", ".tif", ".tiff",
        ".webp", ".ico", ".jfif", ".tga", ".ppm", ".pcx"]


def _exe():
    return sys.executable


def _dir():
    return os.path.dirname(_exe())


def _icon():
    return os.path.join(_dir(), "photoview.ico")


def _shortcut_paths():
    desk = shell.SHGetFolderPath(0, shellcon.CSIDL_DESKTOPDIRECTORY, None, 0)
    progs = shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, None, 0)
    return os.path.join(desk, APP_NAME + ".lnk"), os.path.join(progs, APP_NAME + ".lnk")


def _make_shortcut(lnk):
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                      pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.SetPath(_exe())
    link.SetWorkingDirectory(_dir())
    link.SetIconLocation(_icon(), 0)
    link.SetDescription("사진 보기 · 편집 · AI 업스케일")
    ps = link.QueryInterface(propsys.IID_IPropertyStore)
    ps.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
    ps.Commit()
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(lnk, True)


def _dir_size_kb(d):
    total = 0
    for root, _, files in os.walk(d):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total // 1024


def install(desktop=True, assoc=True):
    desk_lnk, start_lnk = _shortcut_paths()
    _make_shortcut(start_lnk)
    if desktop:
        _make_shortcut(desk_lnk)
    if assoc:
        winassoc.register(EXTS)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, UNINST, 0, winreg.KEY_WRITE) as k:
        for name, val in (("DisplayName", APP_NAME), ("DisplayVersion", VERSION),
                          ("Publisher", APP_NAME), ("DisplayIcon", _icon()),
                          ("InstallLocation", _dir()),
                          ("UninstallString", f'"{_exe()}" --uninstall'),
                          ("QuietUninstallString", f'"{_exe()}" --uninstall --quiet')):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, _dir_size_kb(_dir()))
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


def uninstall(quiet=False):
    import cute_dialogs
    if not quiet and not cute_dialogs.askyesno("포토뷰 제거", "포토뷰를 이 PC에서 제거할까요?\n사진 파일은 지워지지 않습니다."):
        return
    try:
        winassoc.unregister(EXTS)
    except Exception:
        pass
    for lnk in _shortcut_paths():
        try:
            os.remove(lnk)
        except OSError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINST)
    except OSError:
        pass
    # 실행 중인 exe 는 스스로 지울 수 없으니, 끝난 뒤 cmd 가 설치 폴더를 지운다
    d = _dir()
    if os.path.basename(d) and os.path.exists(os.path.join(d, "PhotoView.exe")):
        subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 3 >nul & rmdir /s /q "{d}"',
                         cwd=os.environ.get("TEMP", "C:\\"), creationflags=0x08000000)
    if not quiet:
        cute_dialogs.showinfo("포토뷰 제거", "포토뷰를 제거했습니다.")


def main(args):
    if args[0] == "--install":
        install(desktop="--desktop" in args, assoc="--assoc" in args)
    elif args[0] == "--uninstall":
        uninstall(quiet="--quiet" in args)
