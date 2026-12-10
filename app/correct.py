# -*- coding: utf-8 -*-
"""포토뷰 이미지 보정 엔진

모든 값은 0 이 '그대로'. 순서: 화이트밸런스 → 노출 → 톤(대비·하이라이트·그림자·밝기·흰/검정) → 안개 제거
→ 명료도 → 색(생동감·채도·색조) → 노이즈 제거 → 선명하게 → 페이드 → 비네팅
"""
import numpy as np
from PIL import Image

try:
    import cv2
except Exception:  # cv2 가 없으면 일부 기능(노이즈 제거 · 색조)만 빠진다
    cv2 = None

NEUTRAL = dict(exposure=0.0, contrast=0, highlights=0, shadows=0, midtones=0, whites=0, blacks=0,
               temp=0, tint=0, vibrance=0, saturation=0, hue=0,
               dehaze=0, clarity=0, sharpen=0, denoise=0, fade=0, vignette=0)

# (키, 이름, 최소, 최대) — 탭별
GROUPS = [
    ("☀ 빛", [("exposure", "노출", -2.0, 2.0), ("contrast", "대비", -100, 100),
              ("highlights", "밝은 부분", -100, 100), ("shadows", "어두운 부분", -100, 100),
              ("midtones", "중간 밝기", -100, 100), ("whites", "흰색 계열", -100, 100),
              ("blacks", "검정 계열", -100, 100)]),
    ("🎨 색", [("temp", "색온도 (차갑게 ↔ 따뜻하게)", -100, 100), ("tint", "색조 (초록 ↔ 자홍)", -100, 100),
              ("vibrance", "생동감", -100, 100), ("saturation", "채도", -100, 100),
              ("hue", "색상 돌리기", -180, 180)]),
    ("🔍 디테일", [("dehaze", "안개 제거", -100, 100), ("clarity", "명료도 (또렷함)", -100, 100),
                  ("sharpen", "선명하게", 0, 100), ("denoise", "노이즈 제거", 0, 100),
                  ("fade", "바랜 느낌", 0, 100), ("vignette", "비네팅 (가장자리)", -100, 100)]),
]

PRESETS = [
    ("원본", {}),
    ("✨ 자동", None),        # 사진을 보고 계산
    ("화사하게", dict(exposure=0.2, contrast=10, shadows=15, vibrance=30, saturation=5)),
    ("따뜻하게", dict(temp=35, tint=5, vibrance=10)),
    ("시원하게", dict(temp=-35, vibrance=10)),
    ("또렷하게", dict(clarity=35, sharpen=40, contrast=10, dehaze=10)),
    ("부드럽게", dict(clarity=-30, contrast=-10, highlights=-20, shadows=15)),
    ("인물", dict(exposure=0.15, temp=8, vibrance=10, clarity=-15, highlights=-15)),
    ("풍경", dict(dehaze=25, vibrance=35, clarity=25, highlights=-25, shadows=20)),
    ("음식", dict(exposure=0.15, temp=18, vibrance=25, saturation=10, clarity=15, sharpen=25)),
    ("흑백", dict(saturation=-100, contrast=25, clarity=15)),
    ("빈티지", dict(saturation=-30, temp=25, contrast=-15, fade=35, vignette=30)),
    ("영화처럼", dict(contrast=20, saturation=-15, temp=-10, highlights=-30, shadows=20, vignette=25, fade=10)),
]


def _lum(a):
    return a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114


def _blur(x, sigma):
    if cv2 is not None:
        return cv2.GaussianBlur(x, (0, 0), sigma)
    from PIL import ImageFilter
    im = Image.fromarray(np.clip(x * 255, 0, 255).astype(np.uint8))
    return np.asarray(im.filter(ImageFilter.GaussianBlur(sigma)), dtype=np.float32) / 255


def is_neutral(p):
    return all(abs(float(p.get(k, 0)) - v) < 1e-6 for k, v in NEUTRAL.items())


def apply(im, p):
    """PIL 이미지 → 보정된 PIL 이미지 (RGBA 의 알파는 그대로)"""
    p = {**NEUTRAL, **{k: float(v) for k, v in p.items() if k in NEUTRAL}}
    if is_neutral(p):
        return im.copy()
    alpha = None
    if im.mode == "RGBA":
        alpha = im.getchannel("A")
        im = im.convert("RGB")
    elif im.mode != "RGB":
        im = im.convert("RGB")
    a = np.asarray(im, dtype=np.float32) / 255.0
    H, W = a.shape[:2]
    size = max(H, W)

    # 화이트밸런스
    t, m = p["temp"] / 100, p["tint"] / 100
    if t or m:
        a = a * np.array([1 + 0.2 * t, 1 - 0.2 * m, 1 - 0.2 * t], np.float32)

    # 노출 (EV)
    if p["exposure"]:
        a = a * (2.0 ** p["exposure"])

    # 흰색 · 검정 계열 (레벨)
    if p["whites"] or p["blacks"]:
        lo = -p["blacks"] / 100 * 0.15          # 검정 + → 들어올림, - → 더 검게
        hi = 1 - p["whites"] / 100 * 0.15
        L = np.clip(_lum(a), 1e-4, None)       # 밝기에만 적용해 색이 틀어지지 않게
        L2 = np.clip((L - lo) / max(1e-3, hi - lo), 0, None)
        a = a * (L2 / L)[..., None]

    # 톤: 밝은 부분 · 어두운 부분 · 중간 밝기 · 대비 (휘도로 계산해 색은 유지)
    if p["highlights"] or p["shadows"] or p["midtones"] or p["contrast"]:
        L = np.clip(_lum(a), 1e-4, None)
        Ls = np.clip(_blur(L, max(1.0, size / 300)), 0, 1)     # 부드러운 마스크 (번짐 방지)
        L2 = L.copy()
        if p["shadows"]:
            L2 = L2 + p["shadows"] / 100 * 0.45 * (1 - Ls) ** 2.2 * (1 - L2) * (0.35 + L2)
        if p["highlights"]:
            L2 = L2 + p["highlights"] / 100 * 0.45 * Ls ** 2.2 * np.clip(L2, 0, 1.5) * 0.9
        if p["midtones"]:
            g = 2.0 ** (-p["midtones"] / 100)
            L2 = np.clip(L2, 0, None) ** g
        if p["contrast"]:
            c = p["contrast"] / 100
            x = np.clip(L2, 0, 1)
            s = x * x * (3 - 2 * x)                       # S 곡선
            L2 = x + c * (s - x) * 1.2 if c > 0 else x + c * (x - 0.5) * 0.6   # 음수면 회색 쪽으로 납작하게
        gain = np.clip(L2, 0, None) / L
        a = a * gain[..., None]

    # 안개 제거 (간단한 dark-channel)
    if p["dehaze"]:
        k = p["dehaze"] / 100
        dark = a.min(axis=2)
        dark = _blur(dark, max(2.0, size / 80))
        if k > 0:
            haze = np.clip(dark, 0, 1)[..., None] * k * 0.8
            a = (a - haze) / np.clip(1 - haze, 0.2, 1)
        else:  # 안개 넣기
            a = a * (1 + k * 0.5) - k * 0.5 * 0.85

    # 명료도 (중간 톤의 국소 대비)
    if p["clarity"]:
        L = np.clip(_lum(a), 0, 1)
        base = _blur(L, max(2.0, size / 60))
        detail = L - base
        w = 4 * L * (1 - L)                               # 중간 톤에 가장 세게
        a = a + (detail * w * p["clarity"] / 100 * 1.4)[..., None]

    a = np.clip(a, 0, 1)

    # 색: 생동감 · 채도 · 색상 돌리기
    if p["vibrance"] or p["saturation"]:
        L = _lum(a)[..., None]
        mx, mn = a.max(axis=2, keepdims=True), a.min(axis=2, keepdims=True)
        sat = (mx - mn)
        amt = p["saturation"] / 100
        if p["vibrance"]:
            v = p["vibrance"] / 100
            amt = amt + v * (1 - np.clip(sat * 1.6, 0, 1))   # 덜 진한 색을 더 많이
        a = L + (a - L) * (1 + amt)
        a = np.clip(a, 0, 1)
    if p["hue"] and cv2 is not None:
        hsv = cv2.cvtColor(a, cv2.COLOR_RGB2HSV)
        hsv[..., 0] = (hsv[..., 0] + p["hue"]) % 360
        a = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)

    # 노이즈 제거 · 선명하게 (8비트에서)
    out = (np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8)
    if p["denoise"] and cv2 is not None:
        h = 2 + p["denoise"] / 100 * 12
        out = cv2.fastNlMeansDenoisingColored(out, None, h, h, 7, 21)
    if p["sharpen"]:
        f = out.astype(np.float32)
        bl = _blur(f / 255, max(0.8, size / 2500)) * 255
        out = np.clip(f + (f - bl) * (p["sharpen"] / 100 * 1.8), 0, 255).astype(np.uint8)

    # 바랜 느낌 · 비네팅
    if p["fade"] or p["vignette"]:
        f = out.astype(np.float32) / 255
        if p["fade"]:
            k = p["fade"] / 100
            f = f * (1 - 0.25 * k) + 0.12 * k
        if p["vignette"]:
            yy, xx = np.ogrid[:H, :W]
            r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / np.sqrt(2)
            mask = np.clip((r - 0.35) / 0.65, 0, 1) ** 1.6
            v = p["vignette"] / 100
            f = f * (1 - v * 0.75 * mask)[..., None] if v > 0 else f + (-v) * 0.6 * mask[..., None] * (1 - f)
        out = (np.clip(f, 0, 1) * 255 + 0.5).astype(np.uint8)

    res = Image.fromarray(out, "RGB")
    if alpha is not None:
        res.putalpha(alpha)
    return res


def auto_params(im):
    """사진을 분석해 알맞은 보정값을 정한다 (✨ 자동 보정)"""
    s = im.convert("RGB")
    s.thumbnail((600, 600))
    a = np.asarray(s, dtype=np.float32) / 255
    L = _lum(a)
    p = dict(NEUTRAL)
    # 화이트밸런스: 원래 회색이어야 할 '거의 무채색' 부분만 보고 고친다 (일부러 파란 하늘 등은 건드리지 않음)
    mx, mn = a.max(axis=2), a.min(axis=2)
    chroma = (mx - mn) / np.maximum(mx, 1e-3)
    gray = (chroma < 0.12) & (L > 0.2) & (L < 0.95)
    if gray.mean() > 0.03:
        r, g, b = (a[..., i][gray].mean() for i in range(3))
        t, m = neutral_from_sample((r, g, b))
        p["temp"] = float(np.clip(t * 0.6, -25, 25))
        p["tint"] = float(np.clip(m * 0.6, -12, 12))
    # 노출: 확실히 어둡거나 밝을 때만
    med = float(np.median(L))
    if med < 0.33:
        p["exposure"] = float(np.clip(np.log2(0.42 / max(med, 0.02)) * 0.6, 0, 1.0))
    elif med > 0.72:
        p["exposure"] = float(np.clip(np.log2(0.62 / med) * 0.6, -0.6, 0))
    # 흰 · 검정: 양 끝을 조금 펼친다
    lo, hi = np.percentile(L, 0.5), np.percentile(L, 99.5)
    p["blacks"] = float(np.clip(-lo / 0.15 * 100 * 0.8, -60, 0))
    p["whites"] = float(np.clip((1 - hi) / 0.15 * 100 * 0.6, 0, 40))
    # 어두운 부분 살리기 · 밝은 부분 누르기
    if (L < 0.12).mean() > 0.15:
        p["shadows"] = 25
    if (L > 0.92).mean() > 0.08:
        p["highlights"] = -25
    p["vibrance"] = 18
    p["clarity"] = 8
    return {k: round(v, 2) if k == "exposure" else round(v) for k, v in p.items()}


def neutral_from_sample(rgb):
    """스포이드로 찍은 회색(흰색)이 되도록 하는 색온도 · 색조"""
    r, g, b = [max(1e-3, float(x)) for x in rgb]
    q = b / r
    t = 5 * (q - 1) / (q + 1)
    r2 = r * (1 + 0.2 * t)
    m = 5 * (1 - r2 / g)
    return float(np.clip(t * 100, -100, 100)), float(np.clip(m * 100, -100, 100))


def red_eye(im, box):
    """영역 안의 빨간 눈동자를 어둡게"""
    x0, y0, x1, y1 = box
    region = im.crop(box)
    alpha = region.getchannel("A") if region.mode == "RGBA" else None
    a = np.asarray(region.convert("RGB"), dtype=np.float32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    redness = r - np.maximum(g, b)
    mask = np.clip((redness - 25) / 40, 0, 1) * (r > 60)
    mask = _blur(mask.astype(np.float32), 1.2)
    newr = (g + b) / 2 * 0.85
    a[..., 0] = r * (1 - mask) + newr * mask
    a[..., 1] = g * (1 - mask * 0.15)
    a[..., 2] = b * (1 - mask * 0.15)
    out = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGB")
    if alpha is not None:
        out.putalpha(alpha)
    res = im.copy()
    res.paste(out, (x0, y0))
    return res


def histogram(im, w=256, h=80):
    """RGB 히스토그램 그림 (테마 색)"""
    s = im.convert("RGB")
    s.thumbnail((400, 400))
    a = np.asarray(s)
    out = np.zeros((h, w, 3), np.float32)
    out[:] = (248 / 255, 245 / 255, 255 / 255)
    cols = [(1.0, 0.42, 0.45), (0.35, 0.8, 0.5), (0.4, 0.55, 1.0)]
    ys = np.arange(h)[:, None]
    for i in range(3):
        hist = np.bincount(a[..., i].ravel(), minlength=256).astype(np.float32)
        hist = np.convolve(hist, np.ones(3) / 3, mode="same")
        hist = hist / max(1.0, np.percentile(hist, 99.5)) * (h - 4)
        xs = np.interp(np.linspace(0, 255, w), np.arange(256), hist)
        fill = (ys >= (h - xs[None, :])).astype(np.float32)[..., None]
        out = out * (1 - fill * 0.45) + np.array(cols[i], np.float32) * fill * 0.45
    return Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8))
