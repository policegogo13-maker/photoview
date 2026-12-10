# -*- coding: utf-8 -*-
"""Windows 연결 프로그램 등록 (현재 사용자 HKCU 에만 기록, 관리자 권한 불필요)

Windows 10/11 은 보안상 프로그램이 스스로 '기본 앱'을 바꾸지 못하게 막는다.
그래서 여기서는 포토뷰를 이미지 뷰어로 '등록'만 하고, 마지막 선택은
설정 > 기본 앱 화면에서 사용자가 한 번 고르게 한다.
"""
import ctypes
import os
import sys
import winreg

PROGID = "PhotoView.Image"
APP_REG = r"Software\PhotoView"
CAPS = APP_REG + r"\Capabilities"
APP_NAME = "포토뷰"
HK = winreg.HKEY_CURRENT_USER
APP_DIR = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(APP_DIR, "image_viewer.py")
ICON = os.path.join(APP_DIR, "photoview.ico")


def _pythonw():
    d = os.path.dirname(sys.executable)
    p = os.path.join(d, "pythonw.exe")
    return p if os.path.exists(p) else sys.executable


LAUNCHER = os.path.join(APP_DIR, "PhotoView.exe")


FROZEN = getattr(sys, "frozen", False)
if FROZEN:  # 설치판: 포토뷰 자체가 PhotoView.exe
    LAUNCHER = sys.executable


def command():
    # 실행기 exe 가 있으면 그걸 쓴다 (Windows 기본 앱 목록에 '포토뷰'로 표시됨)
    if os.path.exists(LAUNCHER):
        return f'"{LAUNCHER}" "%1"'
    return f'"{_pythonw()}" "{SCRIPT}" "%1"'


def _set(path, name, value, kind=winreg.REG_SZ):
    with winreg.CreateKeyEx(HK, path, 0, winreg.KEY_WRITE) as k:
        winreg.SetValueEx(k, name, 0, kind, value)


def _notify():
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


def register(exts):
    if not os.path.exists(ICON):
        import icons
        icons.save_app_ico(ICON)
    icon = f'"{ICON}",0'
    base = rf"Software\Classes\{PROGID}"
    _set(base, "", f"{APP_NAME} 이미지")
    _set(base, "FriendlyTypeName", f"{APP_NAME} 이미지")
    _set(base + r"\DefaultIcon", "", icon)
    _set(base + r"\Application", "ApplicationName", APP_NAME)
    _set(base + r"\Application", "ApplicationIcon", icon)
    _set(base + r"\Application", "ApplicationDescription", "이미지 뷰어 · 편집기 · AI 업스케일")
    _set(base + r"\shell\open", "FriendlyAppName", APP_NAME)
    _set(base + r"\shell\open\command", "", command())
    _set(CAPS, "ApplicationName", APP_NAME)
    _set(CAPS, "ApplicationDescription", "이미지 뷰어 · 편집기 · AI 업스케일")
    _set(CAPS, "ApplicationIcon", icon)
    for e in exts:
        _set(rf"Software\Classes\{e}\OpenWithProgids", PROGID, b"", winreg.REG_NONE)
        _set(CAPS + r"\FileAssociations", e, PROGID)
    _set(r"Software\RegisteredApplications", "PhotoView", CAPS)
    if os.path.exists(LAUNCHER):
        app = r"Software\Classes\Applications\PhotoView.exe"
        _set(app, "FriendlyAppName", APP_NAME)
        _set(app + r"\DefaultIcon", "", icon)
        _set(app + r"\shell\open\command", "", command())
        for e in exts:
            _set(app + r"\SupportedTypes", e, "")
    _notify()


def registered_command():
    try:
        with winreg.OpenKey(HK, rf"Software\Classes\{PROGID}\shell\open\command") as k:
            return winreg.QueryValueEx(k, "")[0]
    except OSError:
        return None


def is_registered():
    return registered_command() is not None


def refresh_if_moved(exts):
    """앱 폴더를 옮긴 뒤 처음 실행하면 등록된 경로를 새 위치로 고친다."""
    cur = registered_command()
    if cur is not None and cur != command():
        register(exts)
        return True
    return False


def _delete_tree(path):
    try:
        with winreg.OpenKey(HK, path, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _delete_tree(path + "\\" + sub)
        winreg.DeleteKey(HK, path)
    except FileNotFoundError:
        pass


def unregister(exts):
    for e in exts:
        try:
            with winreg.OpenKey(HK, rf"Software\Classes\{e}\OpenWithProgids", 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, PROGID)
        except OSError:
            pass
    try:
        with winreg.OpenKey(HK, r"Software\RegisteredApplications", 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "PhotoView")
    except OSError:
        pass
    _delete_tree(rf"Software\Classes\{PROGID}")
    _delete_tree(r"Software\Classes\Applications\PhotoView.exe")
    _delete_tree(APP_REG)
    _notify()


def open_default_apps():
    try:
        os.startfile("ms-settings:defaultapps?registeredAppUser=PhotoView")
    except OSError:
        os.startfile("ms-settings:defaultapps")
