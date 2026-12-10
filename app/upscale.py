# -*- coding: utf-8 -*-
"""업스케일링 엔진

1) 클래식 고품질: 2배씩 단계적 Lanczos 확대 + 노이즈 게이트/헤일로 억제 샤프닝
2) AI 모델: models 폴더의 ONNX 초해상도 모델(Real-ESRGAN 등)을 타일 단위로 실행
"""
import math
import os
import sys

import numpy as np
import cv2
from PIL import Image

# 앱 폴더의 gpu_libs (onnxruntime-directml) 를 우선 사용 → 그래픽카드(DirectML)로 AI 실행
_GPU_LIBS = os.path.join((os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))), "gpu_libs")
if os.path.isdir(_GPU_LIBS) and _GPU_LIBS not in sys.path:
    sys.path.insert(0, _GPU_LIBS)

try:
    import onnxruntime as ort
except Exception:  # pragma: no cover
    ort = None


class Cancelled(Exception):
    pass


def _split_alpha(img):
    """PIL 이미지 → (RGB uint8 배열, 알파 배열 또는 None)"""
    has_alpha = img.mode in ("RGBA", "LA", "PA") or (
        img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        arr = np.asarray(img.convert("RGBA"))
        return np.ascontiguousarray(arr[..., :3]), np.ascontiguousarray(arr[..., 3])
    return np.ascontiguousarray(np.asarray(img.convert("RGB"))), None


def _merge_alpha(rgb, alpha, tw, th):
    if alpha is None:
        return Image.fromarray(rgb, "RGB")
    a = cv2.resize(alpha, (tw, th), interpolation=cv2.INTER_LANCZOS4)
    return Image.fromarray(np.dstack([rgb, a]), "RGBA")


def _edge_sharpen(arr, amount, sigma=1.0, strip=1024):
    """헤일로(테두리 번짐)와 노이즈 증폭을 억제한 언샤프 마스크. uint8 HxWx3 입력/출력.
    메모리 절약을 위해 가로 띠 단위로 처리한다."""
    if amount <= 0:
        return arr
    h = arr.shape[0]
    out = np.empty_like(arr)
    ov = 8
    k = np.ones((3, 3), np.uint8)
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        a0, a1 = max(0, y0 - ov), min(h, y1 + ov)
        f = arr[a0:a1].astype(np.float32)
        blur = cv2.GaussianBlur(f, (0, 0), sigma)
        detail = f - blur
        mag = np.abs(detail).max(axis=2, keepdims=True)
        gate = (mag * mag) / (mag * mag + 6.0)          # 평탄한 영역의 미세 노이즈는 덜 강조
        sharp = f + amount * 1.6 * detail * gate
        lo = cv2.erode(f, k) - 3.0                       # 주변 최소/최대 범위로 제한 → 헤일로 억제
        hi = cv2.dilate(f, k) + 3.0
        sharp = np.minimum(np.maximum(sharp, lo), hi)
        out[y0:y1] = np.clip(sharp[y0 - a0:y0 - a0 + (y1 - y0)], 0, 255).astype(np.uint8)
    return out


def classic_upscale(img, scale, sharpen=0.6, denoise=False, progress=None, cancel=None):
    rgb, alpha = _split_alpha(img)
    w, h = img.size
    tw, th = max(1, round(w * scale)), max(1, round(h * scale))
    if denoise:
        rgb = cv2.fastNlMeansDenoisingColored(rgb, None, 4, 4, 7, 21)
    steps = max(1, math.ceil(math.log2(scale) - 1e-9)) if scale > 1 else 1
    cur = rgb
    for i in range(steps):
        if cancel and cancel():
            raise Cancelled()
        if i == steps - 1:
            nw, nh = tw, th
        else:
            nw, nh = cur.shape[1] * 2, cur.shape[0] * 2
        interp = cv2.INTER_LANCZOS4 if nw >= cur.shape[1] else cv2.INTER_AREA
        cur = cv2.resize(cur, (nw, nh), interpolation=interp)
        # 단계마다 약하게, 마지막에 조금 더
        amt = sharpen * (0.55 if i < steps - 1 else 1.0)
        cur = _edge_sharpen(cur, amt)
        if progress:
            progress((i + 1) / steps)
    return _merge_alpha(cur, alpha, tw, th)


def list_models():
    if not os.path.isdir(MODEL_DIR):
        return []
    return sorted(f for f in os.listdir(MODEL_DIR) if f.lower().endswith(".onnx"))


MODEL_DIR = os.path.join((os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))), "models")


class AIUpscaler:
    _cache = {}

    @classmethod
    def get(cls, path):
        if path not in cls._cache:
            cls._cache[path] = cls(path)
        return cls._cache[path]

    def __init__(self, path):
        if ort is None:
            raise RuntimeError("onnxruntime 이 설치되어 있지 않습니다.\n pip install onnxruntime")
        avail = ort.get_available_providers()
        prov = [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider") if p in avail]
        prov.append("CPUExecutionProvider")
        so = ort.SessionOptions()
        if "DmlExecutionProvider" in prov:  # DirectML 권장 설정
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        try:
            self.sess = ort.InferenceSession(path, sess_options=so, providers=prov)
        except Exception:
            self.sess = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
        # GPU 면 타일을 크게 해서 더 빠르게
        self.tile = 512 if self.sess.get_providers()[0] != "CPUExecutionProvider" else 256
        self.provider = self.sess.get_providers()[0]
        inp = self.sess.get_inputs()[0]
        self.in_name = inp.name
        self.fp16 = "float16" in inp.type
        shp = inp.shape
        self.fixed = shp[2] if (len(shp) == 4 and isinstance(shp[2], int) and shp[2] > 0) else None
        self.scale = None

    def _run(self, patch):
        x = patch.transpose(2, 0, 1)[None].astype(np.float16 if self.fp16 else np.float32)
        y = self.sess.run(None, {self.in_name: x})[0]
        return np.clip(y[0].astype(np.float32), 0, 1).transpose(1, 2, 0)

    def upscale_array(self, rgb, progress=None, cancel=None, tile=None, pad=12):
        img = rgb.astype(np.float32) / 255.0
        H, W = img.shape[:2]
        T = self.fixed or tile or getattr(self, "tile", 256)
        core = max(16, T - 2 * pad)
        ys = list(range(0, H, core))
        xs = list(range(0, W, core))
        total = len(ys) * len(xs)
        out = None
        n = 0
        for y0 in ys:
            for x0 in xs:
                if cancel and cancel():
                    raise Cancelled()
                y1, x1 = min(H, y0 + core), min(W, x0 + core)
                py0, px0 = max(0, y0 - pad), max(0, x0 - pad)
                py1, px1 = min(H, y1 + pad), min(W, x1 + pad)
                patch = img[py0:py1, px0:px1]
                ph, pw = patch.shape[:2]
                if self.fixed:
                    patch = np.pad(patch, ((0, T - ph), (0, T - pw), (0, 0)), mode="edge")
                res = self._run(patch)
                if self.scale is None:
                    self.scale = max(1, round(res.shape[0] / patch.shape[0]))
                s = self.scale
                if out is None:
                    out = np.zeros((H * s, W * s, 3), np.float32)
                oy, ox = (y0 - py0) * s, (x0 - px0) * s
                out[y0 * s:y1 * s, x0 * s:x1 * s] = res[oy:oy + (y1 - y0) * s, ox:ox + (x1 - x0) * s]
                n += 1
                if progress:
                    progress(n / total)
        return (out * 255.0 + 0.5).astype(np.uint8)


def ai_upscale(img, model_path, scale, progress=None, cancel=None):
    up = AIUpscaler.get(model_path)
    rgb, alpha = _split_alpha(img)
    w, h = img.size
    tw, th = max(1, round(w * scale)), max(1, round(h * scale))
    cur = rgb
    # 목표 배율에 도달할 때까지 모델 반복 (예: 2x 모델로 4배). 최대 3회.
    p, passes = 0, 1
    while True:
        def prog(f, p=p):
            if progress:
                progress(min(1.0, (p + f) / passes))
        cur = up.upscale_array(cur, prog, cancel)
        p += 1
        if up.scale <= 1:
            break
        passes = max(1, math.ceil(math.log(scale) / math.log(up.scale) - 1e-9))
        if cur.shape[1] >= tw * 0.999 or p >= min(passes, 3):
            break
    if (cur.shape[1], cur.shape[0]) != (tw, th):
        interp = cv2.INTER_AREA if cur.shape[1] > tw else cv2.INTER_LANCZOS4
        cur = cv2.resize(cur, (tw, th), interpolation=interp)
    return _merge_alpha(cur, alpha, tw, th), up.provider
