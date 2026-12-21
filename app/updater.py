# -*- coding: utf-8 -*-
"""포토뷰 자동 업데이트

GitHub 저장소의 version.json 을 읽어, 지금 버전보다 새 버전이 있으면
목록에 있는 파일들을 내려받아(SHA-256 확인) 앱 폴더의 파일을 바꾼다.
AI 모델 · gpu_libs 같은 큰 파일은 업데이트 대상이 아니다.

설치판(exe)에서는 .py 만 받아 설치 폴더의 update\\v<버전>\\ 에 새로 놓고,
다음에 켤 때 installer/pv_boot.py 가 그 코드로 실행한다.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request

REPO = "policegogo13-maker/photoview"
BRANCH = "main"
RAW = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_VERSION = os.path.join(APP_DIR, "version.json")
TIMEOUT = 15
FROZEN = getattr(sys, "frozen", False)
UPDATE_DIR = os.path.join(os.path.dirname(sys.executable), "update")   # 설치판에서만 쓴다
DOWNLOAD_PAGE = f"https://github.com/{REPO}/releases/latest"


class NeedInstaller(Exception):
    """새 버전이 이 설치판에 없는 부품을 써서 설치 파일을 새로 받아야 한다"""


def local_version():
    if FROZEN:
        return int(getattr(sys, "photoview_version", 0))
    try:
        with open(LOCAL_VERSION, encoding="utf-8") as f:
            return int(json.load(f).get("version", 0))
    except Exception:
        return 0


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "PhotoView-Updater",
                                               "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def remote_manifest():
    """GitHub 의 version.json (없거나 실패하면 None)"""
    try:
        return json.loads(_get(RAW + "version.json").decode("utf-8"))
    except Exception:
        return None


def _blocked_version():
    """이 설치판에서 돌지 않아 막아 둔 버전"""
    try:
        with open(os.path.join(UPDATE_DIR, "bad.txt"), encoding="ascii") as f:
            return int(f.read())
    except (OSError, ValueError):
        return 0


def check(retry=False):
    """새 버전이 있으면 manifest, 없으면 None  (retry: 막아 둔 버전도 다시 시도)"""
    m = remote_manifest()
    v = int(m.get("version", 0)) if m else 0
    if v <= local_version():
        return None
    if FROZEN and not retry:
        # 막아 둔 버전이거나, 이미 받아 두고 다시 켜기만 기다리는 버전
        if v == _blocked_version() or os.path.isdir(os.path.join(UPDATE_DIR, f"v{v}")):
            return None
    return m


def local_edits(manifest):
    """마지막 업데이트 뒤 이 PC에서 고친 파일 (덮어쓰면 그 작업이 사라짐)"""
    if FROZEN:
        return []
    try:
        since = os.path.getmtime(LOCAL_VERSION)
    except OSError:
        since = 0
    out = []
    for rel, sha in manifest.get("files", {}).items():
        try:
            p = os.path.join(APP_DIR, *_safe(rel).split("/"))
            if not os.path.isfile(p) or os.path.getmtime(p) <= since + 5:
                continue
            with open(p, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() != sha:
                    out.append(rel)
        except (OSError, ValueError):
            pass
    return out


def _safe(rel):
    rel = rel.replace("\\", "/")
    if rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
        raise ValueError(f"잘못된 파일 경로: {rel}")
    return rel


def _install_frozen(manifest):
    """새 폴더에 받아 이 exe 로 점검한 뒤에만 쓰게 한다. 쓰던 코드는 건드리지 않는다."""
    ver = int(manifest.get("version", 0))
    final, stage = os.path.join(UPDATE_DIR, f"v{ver}"), os.path.join(UPDATE_DIR, f"_tmp{os.getpid()}")
    bad, report = os.path.join(UPDATE_DIR, "bad.txt"), stage + ".txt"
    if os.path.isdir(final) and ver != _blocked_version():
        return manifest
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    try:
        for rel, sha in manifest.get("files", {}).items():
            rel = _safe(rel)
            if "/" in rel or not rel.endswith(".py"):
                continue
            data = _get(RAW + "app/" + urllib.request.quote(rel))
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError(f"파일 확인 실패: {rel}")
            with open(os.path.join(stage, rel), "wb") as f:
                f.write(data)
        subprocess.run([sys.executable, "--check-update", stage, report], timeout=180)
        with open(report, encoding="utf-8") as f:
            text = f.read()
        if "FAIL" in text or not text.endswith("done"):
            with open(bad, "w", encoding="ascii") as f:
                f.write(str(ver))
            with open(os.path.join(UPDATE_DIR, "error.txt"), "w", encoding="utf-8") as f:
                f.write(text)
            raise NeedInstaller(f"버전 {ver}")
        shutil.rmtree(os.path.join(stage, "__pycache__"), ignore_errors=True)
        shutil.rmtree(final, ignore_errors=True)
        try:
            os.rename(stage, final)
        except OSError:
            if not os.path.isdir(final):   # 다른 창이 먼저 받아 두었으면 그대로 쓴다
                raise
        if os.path.exists(bad):
            os.remove(bad)
        for n in os.listdir(UPDATE_DIR):   # 지금 쓰는 것보다 오래된 버전은 치운다
            if n[:1] == "v" and n[1:].isdigit() and int(n[1:]) < local_version():
                shutil.rmtree(os.path.join(UPDATE_DIR, n), ignore_errors=True)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        try:
            os.remove(report)
        except OSError:
            pass
    return manifest


def install(manifest):
    """manifest 의 파일을 내려받아 확인한 뒤 한꺼번에 바꾼다. 실패하면 아무것도 바꾸지 않는다."""
    if FROZEN:
        return _install_frozen(manifest)
    stage = os.path.join(APP_DIR, "_update_tmp")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    try:
        files = manifest.get("files", {})
        for rel, sha in files.items():
            rel = _safe(rel)
            data = _get(RAW + "app/" + urllib.request.quote(rel))
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError(f"파일 확인 실패: {rel}")
            dst = os.path.join(stage, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(data)
        for rel in files:
            rel = _safe(rel)
            src = os.path.join(stage, *rel.split("/"))
            dst = os.path.join(APP_DIR, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst) and dst.lower().endswith(".exe"):
                # 실행 중인 exe 는 덮어쓸 수 없지만 이름은 바꿀 수 있다
                old = dst + ".old"
                try:
                    if os.path.exists(old):
                        os.remove(old)
                except OSError:
                    pass
                try:
                    os.replace(dst, old)
                except OSError:
                    pass
            os.replace(src, dst)
        with open(LOCAL_VERSION, "w", encoding="utf-8") as f:
            json.dump({"version": int(manifest.get("version", 0)),
                       "notes": manifest.get("notes", "")}, f, ensure_ascii=False)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return manifest
