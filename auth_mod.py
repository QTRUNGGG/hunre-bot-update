import base64
import html
import json
import os
import re
from pathlib import Path
import requests

BASE_DIR = Path(__file__).resolve().parent
LOGIN_URL = "https://student.hunre.edu.vn/congthongtin/login.aspx"
INDEX_URL = "https://student.hunre.edu.vn/congthongtin/Index.aspx"
UA = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"


def ad_decode(b64_str, key="AzzS"):
    raw = base64.b64decode(b64_str).decode("utf-8")
    return "".join(chr(ord(c) ^ ord(key[i % len(key)])) for i, c in enumerate(raw))


def _lay_input(text, name):
    m = re.search(rf'<input[^>]*name="{re.escape(name)}"[^>]*value="([^"]*)"', text, re.I)
    if not m:
        m = re.search(rf'<input[^>]*value="([^"]*)"[^>]*name="{re.escape(name)}"', text, re.I)
    return html.unescape(m.group(1)) if m else ""


def _ghi_file_an_toan(path, content, mode=0o600):
    p = Path(path)
    tmp = Path(f"{p}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
        f.flush()
    os.replace(tmp, p)
    if mode is not None:
        try:
            os.chmod(p, mode)
        except OSError:
            pass


_CO_FORM_LOGIN_RE = re.compile(r'name=["\']username["\']|type=["\']password["\']|cms_authenticate_do_login', re.I)


def dang_nhap_lai():
    base = Path(BASE_DIR)
    acc_path = base / "acc.json"
    with open(acc_path, "r", encoding="utf-8") as f:
        acc = json.load(f)

    try:
        with requests.Session() as s:
            s.headers.update({"User-Agent": UA})

            # 1. Lay __VIEWSTATE va cookie khoi tao
            r1 = s.get(LOGIN_URL, timeout=(10, 20))
            r1.raise_for_status()
            if not _CO_FORM_LOGIN_RE.search(r1.text):
                raise RuntimeError("Cong HUNRE dang bao tri hoac loi trang dang nhap")

            payload = {
                "__VIEWSTATE": _lay_input(r1.text, "__VIEWSTATE"),
                "__VIEWSTATEGENERATOR": _lay_input(r1.text, "__VIEWSTATEGENERATOR"),
                "__EVENTVALIDATION": _lay_input(r1.text, "__EVENTVALIDATION"),
                "username": acc["username"],
                "password": acc["password"],
                "cms_authenticate_do_login": "ĐĂNG NHẬP",
            }

            # 2. Gui form dang nhap -> tu dong redirect sang Index.aspx
            r2 = s.post(
                LOGIN_URL,
                data=payload,
                headers={"Origin": "https://student.hunre.edu.vn", "Referer": LOGIN_URL},
                timeout=(10, 20),
                allow_redirects=True,
            )
            r2.raise_for_status()

            page = r2.text
            if "AXYZCLRVN" not in page:
                r_idx = s.get(INDEX_URL, timeout=(10, 20))
                r_idx.raise_for_status()
                page = r_idx.text

            m = re.search(r'AXYZCLRVN\s*=\s*\(\)\s*=>\s*["\']([^"\']+)["\']', page)
            if not m:
                if _CO_FORM_LOGIN_RE.search(page):
                    raise RuntimeError("Dang nhap that bai (kiem tra lai MSV/mat khau trong acc.json)")
                raise RuntimeError("Cong HUNRE dang bao tri hoac phan hoi bat thuong (khong thay AXYZCLRVN)")

            # 3. Giai ma AXYZCLRVN lay tokenJWT + gom cookie
            info = json.loads(ad_decode(m.group(1), "AzzS"))
            jwt_token = info.get("tokenJWT", "")
            ck_dict = {c.name: c.value for c in s.cookies}
            cookie_str = "; ".join(f"{k}={v}" for k, v in ck_dict.items())

            if not jwt_token or ".Auth" not in ck_dict:
                raise RuntimeError("Thieu .Auth hoac tokenJWT sau khi dang nhap")
    except requests.RequestException as e:
        raise RuntimeError(f"Loi ket noi/timeout cong HUNRE khi dang nhap: {e}") from e

    _ghi_file_an_toan(base / "cookie.txt", cookie_str, 0o600)
    _ghi_file_an_toan(base / "jwt.txt", jwt_token, 0o600)
    if info.get("userId"):
        _ghi_file_an_toan(base / "userid.txt", str(info["userId"]), 0o600)

    return cookie_str, jwt_token


if __name__ == "__main__":
    ck, jwt = dang_nhap_lai()
    print("Dang nhap OK!")
    print("Cookie keys:", [x.split("=")[0] for x in ck.split("; ")])
    print("JWT:", jwt[:25] + "... (len " + str(len(jwt)) + ")")
