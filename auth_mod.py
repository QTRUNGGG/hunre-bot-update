import html
import json
from pathlib import Path
import re
import requests

import common

BASE_DIR = Path(__file__).resolve().parent
LOGIN_URL = "https://student.hunre.edu.vn/congthongtin/login.aspx"
INDEX_URL = "https://student.hunre.edu.vn/congthongtin/Index.aspx"
UA = common.USER_AGENT


class AuthError(RuntimeError):
    """Lỗi sai thông tin đăng nhập hoặc không nhận được phiên hợp lệ."""


class PortalUnavailableError(RuntimeError):
    """Lỗi cổng HUNRE bảo trì, phản hồi 5xx hoặc mất kết nối/timeout."""


def ad_decode(b64_str, key="AzzS"):
    return common.ad(b64_str, key)


_INPUT_TAG_RE = re.compile(r"<input\b[^>]*>", re.I | re.S)


def _lay_attr(tag, attr_name):
    m = re.search(rf'\b{re.escape(attr_name)}\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag, re.I | re.S)
    if not m:
        return None
    val = m.group(1) if m.group(1) is not None else m.group(2)
    return html.unescape(val)


def _lay_input(text, name):
    target = str(name or "").lower()
    for m in _INPUT_TAG_RE.finditer(text or ""):
        tag = m.group(0)
        n = _lay_attr(tag, "name")
        if n is not None and n.lower() == target:
            val = _lay_attr(tag, "value")
            return val if val is not None else ""
    return ""


def _ghi_file_an_toan(path, content, mode=0o600):
    common.ghi_text_an_toan(path, content, mode=mode)


_CO_FORM_LOGIN_RE = re.compile(r'name=["\']username["\']|type=["\']password["\']|cms_authenticate_do_login', re.I)


def dang_nhap_lai(base_dir=None):
    base = Path(base_dir) if base_dir is not None else Path(BASE_DIR)
    acc_path = base / "acc.json"
    try:
        with open(acc_path, "r", encoding="utf-8") as f:
            acc = json.load(f)
    except Exception as e:
        raise AuthError(f"Khong doc duoc thong tin dang nhap trong acc.json: {e}") from e

    username = str((acc or {}).get("username") or "").strip()
    password = str((acc or {}).get("password") or "")
    if not username or not password:
        raise AuthError("Thieu username hoac password trong acc.json")

    try:
        with requests.Session() as s:
            s.headers.update({"User-Agent": UA})

            # 1. Lay __VIEWSTATE va cookie khoi tao
            r1 = s.get(LOGIN_URL, timeout=(10, 20))
            if r1.status_code >= 500:
                raise PortalUnavailableError(f"Cong HUNRE dang loi HTTP {r1.status_code}")
            r1.raise_for_status()
            if not _CO_FORM_LOGIN_RE.search(r1.text):
                raise PortalUnavailableError("Cong HUNRE dang bao tri hoac loi trang dang nhap")

            payload = {
                "__VIEWSTATE": _lay_input(r1.text, "__VIEWSTATE"),
                "__VIEWSTATEGENERATOR": _lay_input(r1.text, "__VIEWSTATEGENERATOR"),
                "__EVENTVALIDATION": _lay_input(r1.text, "__EVENTVALIDATION"),
                "username": username,
                "password": password,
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
            if r2.status_code >= 500:
                raise PortalUnavailableError(f"Cong HUNRE dang loi HTTP {r2.status_code}")
            r2.raise_for_status()

            page = r2.text
            if "AXYZCLRVN" not in page:
                r_idx = s.get(INDEX_URL, timeout=(10, 20))
                if r_idx.status_code >= 500:
                    raise PortalUnavailableError(f"Cong HUNRE dang loi HTTP {r_idx.status_code}")
                r_idx.raise_for_status()
                page = r_idx.text

            m = re.search(r'AXYZCLRVN\s*=\s*\(\)\s*=>\s*["\']([^"\']+)["\']', page)
            if not m:
                if _CO_FORM_LOGIN_RE.search(page):
                    raise AuthError("Dang nhap that bai (kiem tra lai MSV/mat khau trong acc.json)")
                raise PortalUnavailableError(
                    "Cong HUNRE dang bao tri hoac phan hoi bat thuong (khong thay AXYZCLRVN)"
                )

            # 3. Giai ma AXYZCLRVN lay tokenJWT + gom cookie
            try:
                info = json.loads(ad_decode(m.group(1), "AzzS"))
            except Exception as e:
                raise PortalUnavailableError(f"Khong giai ma duoc phien dang nhap HUNRE: {e}") from e

            jwt_token = str(info.get("tokenJWT") or "").strip()
            ck_dict = {c.name: c.value for c in s.cookies}
            cookie_str = "; ".join(f"{k}={v}" for k, v in ck_dict.items())

            if not jwt_token or ".Auth" not in ck_dict:
                raise AuthError("Thieu .Auth hoac tokenJWT sau khi dang nhap")
    except (AuthError, PortalUnavailableError):
        raise
    except requests.RequestException as e:
        raise PortalUnavailableError(f"Loi ket noi/timeout cong HUNRE khi dang nhap: {e}") from e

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
