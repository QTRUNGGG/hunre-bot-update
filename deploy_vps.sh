#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="${SERVICE_NAME:-hunre-bot}"
BRANCH="${BRANCH:-main}"

cd "$SCRIPT_DIR"

echo ">>> [1/5] Kiểm tra cấu hình ngoài code (config.json)..."
if [ ! -f "$SCRIPT_DIR/config.json" ]; then
    python3 - "$SCRIPT_DIR" << 'PYEOF'
import json, os, re, sys
from pathlib import Path

root = Path(sys.argv[1])
candidates = [root / "canh_diem.py", root / "canh_diem.py.bak", Path.home() / "canh_diem.py", Path.home() / "canh_diem.py.bak"]
texts = []
for p in candidates:
    if p.exists():
        try:
            texts.append(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass

def valid(v):
    v = str(v or "").strip()
    return bool(v) and not (v.startswith("__") and v.endswith("__"))

def grab(name):
    for t in texts:
        m = re.search(rf'^{name}\s*=\s*["\']([^"\']*)["\']', t, re.M)
        if m and valid(m.group(1)):
            return m.group(1).strip()
        if name == "TELE_TOKEN":
            m2 = re.search(r'return\s+["\'](\d+:[A-Za-z0-9_-]+)["\']', t)
            if m2 and valid(m2.group(1)):
                return m2.group(1).strip()
    return ""

tok = grab("TELE_TOKEN")
cid = grab("ADMIN_CHAT_ID") or grab("TELE_CHAT_ID")
uid = grab("USER_ID")
ct = grab("CHUONGTRINH_ID")

if tok and cid:
    cfg = {
        "TELE_TOKEN": tok,
        "ADMIN_CHAT_ID": cid,
        "USER_ID": uid,
        "CHUONGTRINH_ID": ct,
        "BG_WORKERS": 3,
        "CMD_WORKERS": 4,
        "PHUT_CHECK_API": 15,
    }
    out = root / "config.json"
    out.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(out, 0o600)
    print("Đã tự động trích cấu hình cũ sang config.json (chmod 600).")
PYEOF
fi

echo ">>> [2/5] Cập nhật mã nguồn từ Git ($BRANCH)..."
if [ -d "$SCRIPT_DIR/.git" ]; then
    if [ -f "$SCRIPT_DIR/config.json" ] && ! git diff --quiet -- canh_diem.py 2>/dev/null; then
        cp -f "$SCRIPT_DIR/canh_diem.py" "$SCRIPT_DIR/canh_diem.py.bak"
        git checkout -- canh_diem.py
        echo "Đã sao lưu canh_diem.py cũ sang canh_diem.py.bak để git pull sạch."
    fi
    git fetch origin "$BRANCH"
    git pull --ff-only origin "$BRANCH"
else
    echo "Cảnh báo: Không thấy thư mục .git, bỏ qua git pull."
fi

echo ">>> [3/5] Kiểm tra môi trường Python & thư viện..."
if [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
    PY="$SCRIPT_DIR/.venv/bin/python"
    PIP="$SCRIPT_DIR/.venv/bin/pip"
elif [ -x "$SCRIPT_DIR/venv/bin/python" ]; then
    PY="$SCRIPT_DIR/venv/bin/python"
    PIP="$SCRIPT_DIR/venv/bin/pip"
else
    PY="$(command -v python3)"
    PIP="$(command -v pip3 || true)"
fi

if [ -f "$SCRIPT_DIR/requirements.txt" ]; then
    if [ -x "$SCRIPT_DIR/.venv/bin/pip" ] || [ -x "$SCRIPT_DIR/venv/bin/pip" ]; then
        "$PIP" install -q -r "$SCRIPT_DIR/requirements.txt"
    elif [ -n "${PIP:-}" ]; then
        "$PIP" install -q --break-system-packages -r "$SCRIPT_DIR/requirements.txt" 2>/dev/null || \
        "$PIP" install -q -r "$SCRIPT_DIR/requirements.txt" || true
    fi
fi

echo ">>> [4/5] Kiểm tra cú pháp & chạy unit test..."
"$PY" -m py_compile common.py auth_mod.py tkb_mod.py caithien_mod.py canh_diem.py
if [ -d "$SCRIPT_DIR/tests" ]; then
    "$PY" -m unittest discover -s "$SCRIPT_DIR/tests" -q
fi

SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
HAS_SYSTEMD_ENV=0
if [ -f "$SERVICE_FILE" ] && grep -Eq 'TELE_TOKEN|EnvironmentFile' "$SERVICE_FILE" 2>/dev/null; then
    HAS_SYSTEMD_ENV=1
fi

if [ ! -f "$SCRIPT_DIR/config.json" ] && [ -z "${TELE_TOKEN:-}" ] && [ "$HAS_SYSTEMD_ENV" -eq 0 ]; then
    echo "⚠️  Chưa có config.json! Hãy tạo từ mẫu trước khi chạy:"
    echo "    cp config.example.json config.json && chmod 600 config.json && nano config.json"
    exit 1
fi

echo ">>> [5/5] Khởi động lại dịch vụ ($SERVICE_NAME)..."
SUDO=""
if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then
    SUDO="sudo"
fi

if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files | grep -q "^${SERVICE_NAME}\.service"; then
    $SUDO systemctl restart "$SERVICE_NAME"
    sleep 2
    $SUDO systemctl --no-pager -l status "$SERVICE_NAME" | head -n 20 || true
else
    echo "ℹ️  Chưa cài systemd service '${SERVICE_NAME}.service'."
    echo "    Gợi ý cài nhanh:"
    echo "      sed \"s|__WORKDIR__|$SCRIPT_DIR|g; s|__USER__|$(whoami)|g; s|__PYTHON__|$PY|g\" hunre-bot.service | $SUDO tee /etc/systemd/system/${SERVICE_NAME}.service >/dev/null"
    echo "      $SUDO systemctl daemon-reload && $SUDO systemctl enable --now ${SERVICE_NAME}"
fi

echo "=== CẬP NHẬT VPS HOÀN TẤT ==="
if [ -f "$SCRIPT_DIR/log_diem.txt" ]; then
    tail -n 10 "$SCRIPT_DIR/log_diem.txt" || true
fi
