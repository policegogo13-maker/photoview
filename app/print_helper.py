# -*- coding: utf-8 -*-
"""포토뷰 인쇄 도우미 (별도 프로세스로 실행)

Windows 기본 '사진 인쇄' 창을 연다. 프린터 · 용지 크기 · 배치(전체 페이지, 4x6, 여러 장)를
고를 수 있다. 그 창을 쓸 수 없는 PC 에서는 기본 프린터로 용지에 맞춰 바로 인쇄한다.

사용: pythonw print_helper.py <이미지 경로> [...]
"""
import ctypes
import os
import sys

MB_OK, MB_YESNO, MB_ICONINFO, MB_ICONWARN, IDYES = 0x0, 0x4, 0x40, 0x30, 6


def _msg(text, flags=MB_OK | MB_ICONINFO):
    return ctypes.windll.user32.MessageBoxW(None, text, "포토뷰 인쇄", flags | 0x10000)  # 맨 앞에


def wizard(paths):
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    vec = win32com.client.Dispatch("WIA.Vector")
    for p in paths:
        vec.Add(os.path.abspath(p))
    dlg = win32com.client.Dispatch("WIA.CommonDialog")
    try:
        dlg.ShowPhotoPrintingWizard(vec)
    except Exception as ex:  # 사용자가 취소하면 예외가 나는 경우가 있음
        if "0x80210064" in str(ex) or "-2145320860" in str(ex):
            return
        raise


def direct_print(paths):
    import win32print
    import win32ui
    from PIL import Image, ImageOps, ImageWin
    printer = win32print.GetDefaultPrinter()
    if _msg(f"사진 인쇄 창을 열 수 없어서 기본 프린터로 바로 인쇄합니다.\n\n프린터: {printer}\n사진: {len(paths)}장\n\n인쇄할까요?",
            MB_YESNO | MB_ICONWARN) != IDYES:
        return
    hdc = win32ui.CreateDC()
    hdc.CreatePrinterDC(printer)
    pw, ph = hdc.GetDeviceCaps(8), hdc.GetDeviceCaps(10)      # HORZRES, VERTRES
    hdc.StartDoc("포토뷰")
    for p in paths:
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode == "RGBA":
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im, mask=im.split()[3])
                im = bg
            im = im.convert("RGB")
            if (im.width > im.height) != (pw > ph):           # 용지 방향에 맞춰 돌리기
                im = im.rotate(90, expand=True)
            z = min(pw / im.width, ph / im.height)
            w, h = int(im.width * z), int(im.height * z)
            x, y = (pw - w) // 2, (ph - h) // 2
            hdc.StartPage()
            ImageWin.Dib(im).draw(hdc.GetHandleOutput(), (x, y, x + w, y + h))
            hdc.EndPage()
    hdc.EndDoc()
    hdc.DeleteDC()


def main(args=None):
    args = sys.argv[1:] if args is None else args
    paths = [p for p in args if os.path.isfile(p)]
    if not paths:
        _msg("인쇄할 사진을 찾지 못했습니다.", MB_OK | MB_ICONWARN)
        return
    try:
        wizard(paths)
    except Exception:
        try:
            direct_print(paths)
        except Exception as ex:
            _msg(f"인쇄하지 못했습니다.\n{ex}", MB_OK | MB_ICONWARN)


if __name__ == "__main__":
    main()
