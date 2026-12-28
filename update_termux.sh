#!/usr/bin/env bash
set -euo pipefail

cd ~
PY=$(command -v python3 || command -v python)
RAW="https://raw.githubusercontent.com/QTRUNGGG/hunre-bot-update/main"

[ -f ~/auth_mod.py ] && [ ! -f ~/auth_mod.py.bak ] && cp ~/auth_mod.py ~/auth_mod.py.bak
[ -f ~/canh_diem.py ] && [ ! -f ~/canh_diem.py.bak ] && cp ~/canh_diem.py ~/canh_diem.py.bak
[ -f ~/tkb_mod.py ] && [ ! -f ~/tkb_mod.py.bak ] && cp ~/tkb_mod.py ~/tkb_mod.py.bak
[ -f ~/caithien_mod.py ] && [ ! -f ~/caithien_mod.py.bak ] && cp ~/caithien_mod.py ~/caithien_mod.py.bak

rm -rf ~/tmp_upd
mkdir -p ~/tmp_upd

echo ">>> Dang tai auth_mod.py, tkb_mod.py, caithien_mod.py va canh_diem.py..."
curl -fsSL "$RAW/auth_mod.py" -o ~/tmp_upd/auth_mod.py
curl -fsSL "$RAW/tkb_mod.py" -o ~/tmp_upd/tkb_mod.py
curl -fsSL "$RAW/caithien_mod.py" -o ~/tmp_upd/caithien_mod.py
curl -fsSL "$RAW/canh_diem.py" -o ~/tmp_upd/canh_diem.py

echo ">>> Dang nap lai token & ID tu ban cu tren may..."
"$PY" - << 'PYEOF'
import os, re

src_candidates = [os.path.expanduser("~/canh_diem.py.bak"), os.path.expanduser("~/canh_diem.py")]
old_txt = ""
for p in src_candidates:
    if os.path.exists(p):
        t = open(p, encoding="utf-8", errors="ignore").read()
        if "TELE_CHAT_ID" in t and "USER_ID" in t:
            old_txt = t
            break

if not old_txt:
    raise SystemExit("Khong tim thay canh_diem.py.bak hoac canh_diem.py cu de lay token/ID!")

def grab(name):
    m = re.search(rf'^{name}\s*=\s*["\']([^"\']+)["\']', old_txt, re.M)
    if m:
        return m.group(1)
    if name == "TELE_TOKEN":
        m2 = re.search(r'return\s+["\'](\d+:[A-Za-z0-9_-]+)["\']', old_txt)
        if m2:
            return m2.group(1)
    raise SystemExit(f"Khong doc duoc {name} tu file cu!")

vals = {
    "__TELE_TOKEN__": grab("TELE_TOKEN"),
    "__TELE_CHAT_ID__": grab("TELE_CHAT_ID"),
    "__USER_ID__": grab("USER_ID"),
    "__CHUONGTRINH_ID__": grab("CHUONGTRINH_ID"),
}

new_path = os.path.expanduser("~/tmp_upd/canh_diem.py")
new_txt = open(new_path, encoding="utf-8").read()
for k, v in vals.items():
    new_txt = new_txt.replace(k, v)
for k in vals:
    if k in new_txt:
        raise SystemExit(f"Chua thay the duoc {k}!")
open(new_path, "w", encoding="utf-8").write(new_txt)
open(os.path.expanduser("~/.restart_cid"), "w", encoding="utf-8").write(vals["__TELE_CHAT_ID__"])
print("Nap cau hinh OK!")
PYEOF

echo ">>> Kiem tra cu phap..."
"$PY" -m py_compile ~/tmp_upd/auth_mod.py ~/tmp_upd/tkb_mod.py ~/tmp_upd/caithien_mod.py ~/tmp_upd/canh_diem.py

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
