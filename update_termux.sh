#!/usr/bin/env bash
set -euo pipefail

cd ~
PY=$(command -v python3 || command -v python)
RAW="https://raw.githubusercontent.com/QTRUNGGG/hunre-bot-update/main"
TS=$(date +%s)

rm -rf ~/tmp_upd
mkdir -p ~/tmp_upd

echo ">>> Dang tai auth_mod.py, tkb_mod.py, caithien_mod.py va canh_diem.py..."
curl -fsSL -H "Cache-Control: no-cache" "$RAW/auth_mod.py?t=$TS" -o ~/tmp_upd/auth_mod.py
curl -fsSL -H "Cache-Control: no-cache" "$RAW/tkb_mod.py?t=$TS" -o ~/tmp_upd/tkb_mod.py
curl -fsSL -H "Cache-Control: no-cache" "$RAW/caithien_mod.py?t=$TS" -o ~/tmp_upd/caithien_mod.py
curl -fsSL -H "Cache-Control: no-cache" "$RAW/canh_diem.py?t=$TS" -o ~/tmp_upd/canh_diem.py

echo ">>> Dang nap lai token & ID tu ban cu tren may..."
"$PY" - << 'PYEOF'
import os, re

src_candidates = [os.path.expanduser("~/canh_diem.py"), os.path.expanduser("~/canh_diem.py.bak")]
src_contents = []
for p in src_candidates:
    if os.path.exists(p):
        t = open(p, encoding="utf-8", errors="ignore").read()
        if "TELE_CHAT_ID" in t and "USER_ID" in t:
            src_contents.append(t)

if not src_contents:
    raise SystemExit("Khong tim thay canh_diem.py hoac canh_diem.py.bak cu de lay token/ID!")

def _hop_le(val):
    v = str(val or "").strip()
    return bool(v) and not (v.startswith("__") and v.endswith("__"))

def grab(name, optional=False):
    for old_txt in src_contents:
        m = re.search(rf'^{name}\s*=\s*["\']([^"\']*)["\']', old_txt, re.M)
        if m and _hop_le(m.group(1)):
            return m.group(1).strip()
        if name == "TELE_TOKEN":
            m2 = re.search(r'return\s+["\'](\d+:[A-Za-z0-9_-]+)["\']', old_txt)
            if m2 and _hop_le(m2.group(1)):
                return m2.group(1).strip()
    if optional:
        return ""
    raise SystemExit(f"Khong doc duoc {name} tu file cu!")

vals = {
    "__TELE_TOKEN__": grab("TELE_TOKEN"),
    "__TELE_CHAT_ID__": grab("TELE_CHAT_ID"),
    "__USER_ID__": grab("USER_ID"),
    "__CHUONGTRINH_ID__": grab("CHUONGTRINH_ID", optional=True),
}

new_path = os.path.expanduser("~/tmp_upd/canh_diem.py")
new_txt = open(new_path, encoding="utf-8").read()
for k, v in vals.items():
    var = k.strip("_")
    new_txt, n = re.subn(
        rf'^({var}\s*=\s*["\']?){re.escape(k)}(["\']?)',
        lambda m, val=v: m.group(1) + val + m.group(2),
        new_txt,
        count=1,
        flags=re.M,
    )
    if n == 0 and k != "__CHUONGTRINH_ID__" and k in new_txt:
        new_txt = new_txt.replace(k, v)
        n = 1
    if n == 0:
        raise SystemExit(f"Chua thay the duoc {k}")
        
open(new_path, "w", encoding="utf-8").write(new_txt)
open(os.path.expanduser("~/.restart_cid"), "w", encoding="utf-8").write(vals["__TELE_CHAT_ID__"])
print("Nap cau hinh OK!")
PYEOF

echo ">>> Kiem tra cu phap..."
"$PY" -m py_compile ~/tmp_upd/auth_mod.py ~/tmp_upd/tkb_mod.py ~/tmp_upd/caithien_mod.py ~/tmp_upd/canh_diem.py

for f in auth_mod.py tkb_mod.py caithien_mod.py; do
    [ -f "$HOME/$f" ] && cp -f "$HOME/$f" "$HOME/$f.bak" || true
done
if [ -f ~/canh_diem.py ] && ! grep -q "__TELE_TOKEN__" ~/canh_diem.py; then
    cp -f ~/canh_diem.py ~/canh_diem.py.bak
else
    cp -f ~/tmp_upd/canh_diem.py ~/canh_diem.py.bak
fi

mv -f ~/tmp_upd/auth_mod.py ~/auth_mod.py
mv -f ~/tmp_upd/tkb_mod.py ~/tkb_mod.py
mv -f ~/tmp_upd/caithien_mod.py ~/caithien_mod.py
mv -f ~/tmp_upd/canh_diem.py ~/canh_diem.py
rm -rf ~/tmp_upd

pkill -9 -f canh_diem.py 2>/dev/null || true
sleep 1
nohup "$PY" -u ~/canh_diem.py >> ~/log_diem.txt 2>&1 &
sleep 2

echo "=== CAP NHAT THANH CONG 100% ==="
ps aux | grep canh_diem.py | grep -v grep || echo "Canh bao: Khong thay tien trinh canh_diem.py"
tail -n 10 ~/log_diem.txt 2>/dev/null || true
