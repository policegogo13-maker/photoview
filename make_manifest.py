# 새 버전 올릴 때: python make_manifest.py <버전번호> "바뀐 점"
import hashlib, json, os, sys
root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app")
files = {}
for d, _, fs in os.walk(root):
    for f in sorted(fs):
        if f.endswith((".pyc", ".old")) or f == "version.json":
            continue
        p = os.path.join(d, f)
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        files[rel] = hashlib.sha256(open(p, "rb").read()).hexdigest()
m = {"version": int(sys.argv[1]), "notes": sys.argv[2] if len(sys.argv) > 2 else "", "files": dict(sorted(files.items()))}
json.dump(m, open(os.path.join(os.path.dirname(root), "version.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(m, ensure_ascii=False, indent=1))
