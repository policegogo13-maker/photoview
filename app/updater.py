# -*- coding: utf-8 -*-
"""포토뷰 자동 업데이트

GitHub 저장소의 version.json 을 읽어, 지금 버전보다 새 버전이 있으면
목록에 있는 파일들을 내려받아(SHA-256 확인) 앱 폴더의 파일을 바꾼다.
AI 모델 · gpu_libs 같은 큰 파일은 업데이트 대상이 아니다.
"""
import hashlib
import json
import os
import shutil
import urllib.request

REPO = "policegogo13-maker/photoview"
BRANCH = "main"
RAW = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_VERSION = os.path.join(APP_DIR, "version.json")
TIMEOUT = 15


def local_version():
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


def check():
    """새 버전이 있으면 manifest, 없으면 None"""
    m = remote_manifest()
    if m and int(m.get("version", 0)) > local_version():
        return m
    return None


def local_edits(manifest):
    """마지막 업데이트 뒤 이 PC에서 고친 파일 (덮어쓰면 그 작업이 사라짐)"""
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


def install(manifest):
    """manifest 의 파일을 내려받아 확인한 뒤 한꺼번에 바꾼다. 실패하면 아무것도 바꾸지 않는다."""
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
