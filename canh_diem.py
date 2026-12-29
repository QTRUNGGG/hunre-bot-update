import base64
import gc
import json
import logging
import os
import py_compile
import shutil
import signal
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.cookiejar import DefaultCookiePolicy
from logging.handlers import RotatingFileHandler
from pathlib import Path
import requests
from requests.adapters import HTTPAdapter
import auth_mod
import tkb_mod
import caithien_mod

try:
    import psutil
except ImportError:
    psutil = None

try:
    from zoneinfo import ZoneInfo
    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    VN_TZ = timezone(timedelta(hours=7))


def now_vn():
    return datetime.now(VN_TZ)


def from_ts_vn(ts):
    return datetime.fromtimestamp(ts, tz=VN_TZ)


ROOT_DIR = Path(__file__).resolve().parent
USER_DIR = ROOT_DIR
LOG_FILE = ROOT_DIR / "log_diem.txt"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 2


def _user_path(filename):
    return Path(USER_DIR) / filename


class _VNFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created, tz=VN_TZ)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S")


def _setup_logging():
    log = logging.getLogger("hunre_bot")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    log.propagate = False
    fmt = _VNFormatter("[%(asctime)s] %(levelname)s: %(message)s")
    fh = RotatingFileHandler(
        str(LOG_FILE),
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    log.addHandler(fh)

    same_as_log = False
    try:
        if LOG_FILE.exists():
            same_as_log = os.path.samefile(sys.stdout.fileno(), LOG_FILE)
    except Exception:
        same_as_log = False
    if not same_as_log:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        log.addHandler(sh)
    return log


logger = _setup_logging()


def _tao_session(pool_size=4):
    s = requests.Session()
    s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


_TELE_SESSION = _tao_session(pool_size=4)
_HUNRE_SESSION = _tao_session(pool_size=4)


def _load_tele_token():
    token = os.environ.get("TELE_TOKEN", "").strip()
    if token:
        return token
    cfg_path = ROOT_DIR / "config.json"
    if cfg_path.exists():
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                tok = cfg.get("TELE_TOKEN") or cfg.get("tele_token")
                if tok:
                    return str(tok).strip()
        except Exception:
            pass
    return "__TELE_TOKEN__"


TELE_TOKEN = _load_tele_token()
TELE_CHAT_ID = "__TELE_CHAT_ID__"
BASE_URL = "https://student.hunre.edu.vn/sinhvienapi/api/"
KEY_AD = "AzzSystem"
USER_ID = "__USER_ID__"
CHUCNANG_ID = "458922CCB7064213A3D94F7511852261"
CHUONGTRINH_ID = "__CHUONGTRINH_ID__"
KEY_TEN_MON = "P.DAOTAO_HOCPHAN_TEN||CASEWHENCT.DAOTAO_HOCPHAN_IDISNULLTHEN'(NGOAICHUONGTRINH)'ELSE''END"
PHUT_CHECK_API = 15
GIO_BAT_DAU_NHAC = 24
GIO_YEN_TINH_BAT_DAU = 23
GIO_YEN_TINH_KET_THUC = 6
FILE_DIEM = "diem_cu.json"
FILE_DIEM_CHU = "diem_chu.json"
FILE_LICHTHI = "lichthi_cu.json"
FILE_NHAC = "nhac_thi.json"


def _trong_gio_yen_tinh(now=None):
    dt = now_vn() if now is None else (now.astimezone(VN_TZ) if now.tzinfo else now)
    gio = dt.hour
    if GIO_YEN_TINH_BAT_DAU > GIO_YEN_TINH_KET_THUC:
        return gio >= GIO_YEN_TINH_BAT_DAU or gio < GIO_YEN_TINH_KET_THUC
    return GIO_YEN_TINH_BAT_DAU <= gio < GIO_YEN_TINH_KET_THUC


def _to_int(v, default=0):
    try:
        return int(float(v))
    except (ValueError, TypeError):
        return default


def _doc_json_an_toan(path, default=None):
    fallback = {} if default is None else default
    p = Path(path)
    if not p.exists():
        return fallback
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(fallback)) else fallback
    except Exception as e:
        logger.warning("[JSON] Lỗi đọc %s: %s", p, e)
        return fallback


def _ghi_json_an_toan(path, data, mode=None):
    p = Path(path)
    tmp = Path(f"{p}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
    os.replace(tmp, p)
    if mode is not None:
        try:
            os.chmod(p, mode)
        except OSError:
            pass


def _chia_tin_nhan(text, limit=4000):
    text = str(text or "")
    if len(text) <= limit:
        return [text]
    parts, buf = [], ""
    for line in text.split("\n"):
        if len(line) > limit:
            if buf:
                parts.append(buf)
                buf = ""
            for i in range(0, len(line), limit):
                parts.append(line[i:i + limit])
            continue
        candidate = f"{buf}\n{line}" if buf else line
        if len(candidate) > limit:
            parts.append(buf)
            buf = line
        else:
            buf = candidate
    if buf:
        parts.append(buf)
    return parts or [""]


def ae(text, key):
    x = "".join(chr(ord(c) ^ ord(key[i % len(key)])) for i, c in enumerate(text))
    return base64.b64encode(x.encode("utf-8")).decode("utf-8")


def ad(b64_text, key):
    raw = base64.b64decode(b64_text).decode("utf-8")
    return "".join(chr(ord(c) ^ ord(key[i % len(key)])) for i, c in enumerate(raw))


def _tao_keyboard(is_admin, bat_canh_dk):
    nut_canh = "🔔 Canh ĐK: BẬT" if bat_canh_dk else "🔕 Canh ĐK: TẮT"
    rows = [
        [{"text": "📅 TKB hôm nay"}, {"text": "🗓 TKB tuần này"}],
        [{"text": "📆 TKB tuần sau"}, {"text": "📝 Lịch thi"}],
        [{"text": "📊 Bảng điểm"}, {"text": "🎓 Xem GPA"}],
        [{"text": "💰 Học phí"}, {"text": "💳 Thanh toán QR"}],
        [{"text": "🎯 Học cải thiện"}, {"text": "📡 Đợt ĐK"}],
        [{"text": "💵 Đơn giá TC"}, {"text": nut_canh}],
        [{"text": "🔐 Đăng nhập"}, {"text": "🚪 Đăng xuất"}],
        [{"text": "🧹 Xóa tin nhắn"}, {"text": "🖥 Máy chủ"}] if is_admin else [{"text": "🧹 Xóa tin nhắn"}],
    ]
    return {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": False,
        "one_time_keyboard": False,
    }


MENU_KEYBOARD = _tao_keyboard(False, False)
ADMIN_MENU_KEYBOARD = _tao_keyboard(True, False)

NUT_LENH = {
    "📅 TKB hôm nay": "/tkb",
    "🗓 TKB tuần này": "/tkbtuan",
    "📆 TKB tuần sau": "/tkbsau",
    "📝 Lịch thi": "/lichthi",
    "📊 Bảng điểm": "/diem",
    "🎓 Xem GPA": "/gpa",
    "💰 Học phí": "/hocphi",
    "💳 Thanh toán QR": "/thanhtoan",
    "🎯 Học cải thiện": "/caithien",
    "📡 Đợt ĐK": "/dotdk",
    "💵 Đơn giá TC": "/dongia",
    "🔔 Canh ĐK: BẬT": "/canhdk",
    "🔕 Canh ĐK: TẮT": "/canhdk",
    "🧹 Xóa tin nhắn": "/clear",
    "🔐 Đăng nhập": "/login",
    "🚪 Đăng xuất": "/logout",
    "🖥 Máy chủ": "/may",
}


def _lay_keyboard(chat_id=None):
    cid = str(chat_id if chat_id is not None else TELE_CHAT_ID)
    admin_id = str(globals().get("ADMIN_CHAT_ID", TELE_CHAT_ID))
    is_admin = cid == admin_id
    udir = ROOT_DIR if is_admin else ROOT_DIR / "users" / cid
    cfg_path = udir / caithien_mod.FILE_CFG
    bat_canh_dk = caithien_mod.doc_bat_canh_dk(_doc_json_an_toan(cfg_path, {}))
    return _tao_keyboard(is_admin=is_admin, bat_canh_dk=bat_canh_dk)


def gui_anh_telegram(img_bytes, caption="", chat_id=None):
    cid = str(chat_id or TELE_CHAT_ID)
    try:
        with _TELE_SESSION.post(
            f"https://api.telegram.org/bot{TELE_TOKEN}/sendPhoto",
            data={
                "chat_id": cid,
                "caption": caption[:1024],
                "reply_markup": json.dumps(_lay_keyboard(cid)),
            },
            files={"photo": ("qr_hocphi_hunre.png", img_bytes, "image/png")},
            timeout=(10, 25),
        ) as r:
            if not r.ok:
                logger.warning("Lỗi gửi ảnh Telegram: %s", r.text)
    except Exception as e:
        logger.warning("Lỗi gửi ảnh Telegram: %s", e)


def _bo_dau_vn(s):
    s = str(s or "").replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def lay_qr_hoc_phi():
    taichinh_base = "https://student.hunre.edu.vn/taichinhapi/api/"
    qr_base = "https://student.hunre.edu.vn/qrpaymentreadapi/api/"
    tt_base = "https://student.hunre.edu.vn/thanhtoantructuyen/api/"

    # Buoc 1: Lay danh sach khoan can thanh toan online (cong BIDV_ONLINE)
    dt = goi_api("TC_ThanhToan_MH/DSA4FSkuLyYVKC8VICgCKSgvKQPP", {
        "action": "TC_ThanhToan_MH/DSA4FSkuLyYVKC8VICgCKSgvKQPP",
        "func": "pkg_thanhtoan.LayThongTinTaiChinh",
        "iM": KEY_AD,
        "strMaSinhVien": USER_ID,
        "strMaNganHang": "BIDV_ONLINE",
    }, base_url=taichinh_base)
    if not isinstance(dt, dict):
        return None, "⚠️ Không đọc được dữ liệu thanh toán từ cổng trường."

    rs = dt.get("rs") or []
    ct = dt.get("rsChiTiet") or []
    if not ct:
        return None, "✅ Hiện tại bạn không có khoản học phí nào cần thanh toán online (0 VNĐ)."

    arr_ids = [str(x.get("ID")) for x in ct if x.get("ID")]
    arr_ids_tien = [
        f"{x.get('ID')}#{int(round(float(x.get('SOTIEN') or 0)))}"
        for x in ct if x.get("ID")
    ]
    tong_tien = int(round(sum(float(x.get("SOTIEN") or 0) for x in ct)))
    if not arr_ids or tong_tien <= 0:
        return None, "✅ Hiện tại bạn không có khoản học phí nào cần thanh toán online (0 VNĐ)."

    sv = rs[0] if rs else {}
    service_id = str(sv.get("SERVICEID") or "06Q001").strip()
    if service_id.upper() == "PENDING":
        return None, "⚠️ Tài khoản chưa có mã dịch vụ thanh toán (PENDING). Vui lòng liên hệ phòng Kế toán trường."

    ma_sv = str(sv.get("MASINHVIEN") or "").strip()
    ho_ten = str(sv.get("HOVATEN") or "").strip()

    # Buoc 2: Tao / xac nhan ma don hang moi nhat tren he thong truong (khong retry POST)
    code = goi_api("TC_TCThanhToan/XacNhanThanhToanDonHang", {
        "action": "TC_TCThanhToan/XacNhanThanhToanDonHang",
        "type": "POST",
        "strThanhToan_DonHang_CT_Id": ",".join(arr_ids_tien),
        "strNguoiThucHien_Id": USER_ID,
    }, base_url=taichinh_base, retry=False)
    code = str(code or "").strip()
    if not code:
        return None, "⚠️ Không tạo được mã đơn hàng mới trên hệ thống trường."

    # Buoc 3: Lay thong tin noi dung QR xac thuc tu QRP
    qr_info = goi_api("QRP_ThanhToan/LayThongTinQRCode", {
        "action": "QRP_ThanhToan/LayThongTinQRCode",
        "strMaDonHang_Gui_NganHang": code,
        "strIds": ",".join(arr_ids),
    }, base_url=qr_base)
    if not isinstance(qr_info, dict) or not qr_info.get("Description"):
        return None, "⚠️ Không lấy được thông tin xác thực QR từ cổng trường."
    if str(qr_info.get("Code") or "").strip() != code:
        return None, "⚠️ Mã đơn hàng QR không khớp, vui lòng thử lại."
    if int(round(float(qr_info.get("Amount") or 0))) != tong_tien:
        return None, "⚠️ Số tiền xác thực QR thay đổi, vui lòng thử lại."

    noi_dung = _bo_dau_vn(qr_info.get("Description")).replace("_", " ").strip()

    # Buoc 4: Goi cong thanh toan BIDV lay anh QR PNG goc (base64, khong retry POST)
    str_val = {
        "serviceId": service_id,
        "code": code,
        "name": f"{ma_sv} {ho_ten}".strip(),
        "amount": str(tong_tien),
        "description": noi_dung,
    }
    raw_qr = goi_api("CTT_BIDVPayment/VanTinQRCode", {
        "action": "CTT_BIDVPayment/VanTinQRCode",
        "type": "POST",
        "strKey": "",
        "strVal": json.dumps(str_val, ensure_ascii=False),
        "strNguoiThucHien_Id": USER_ID,
    }, base_url=tt_base, retry=False)
    try:
        obj = json.loads(raw_qr) if isinstance(raw_qr, str) else raw_qr
    except (ValueError, TypeError):
        return None, "⚠️ Phản hồi từ cổng BIDV không đúng định dạng."

    qr_b64 = ""
    if isinstance(obj, dict):
        if obj.get("errorCode") == "000":
            qr_b64 = obj.get("vietQRImage") or ""
        elif isinstance(obj.get("msg"), dict):
            hdr = obj["msg"].get("header") or {}
            if hdr.get("errorCode") == "000":
                qr_b64 = (obj["msg"].get("body") or {}).get("vietQRImage") or ""
            else:
                return None, f"⚠️ Ngân hàng BIDV báo lỗi: {hdr.get('errorCode')} - {hdr.get('errorDesc')}"
        elif obj.get("errorCode"):
            return None, f"⚠️ Ngân hàng BIDV báo lỗi: {obj.get('errorCode')} - {obj.get('errorDesc')}"

    if not qr_b64:
        return None, "⚠️ Không nhận được ảnh QR gốc từ ngân hàng BIDV."
    if "," in qr_b64 and qr_b64.startswith("data:image"):
        qr_b64 = qr_b64.split(",", 1)[1]

    png_bytes = base64.b64decode(qr_b64)
    caption = (
        f"💳 MÃ QR THANH TOÁN HỌC PHÍ HUNRE (BIDV)\n"
        f"👤 {ma_sv} - {ho_ten}\n"
        f"🧾 Mã đơn mới nhất: {code}\n"
        f"💰 Số tiền: {tong_tien:,} VNĐ ({len(ct)} khoản)\n"
        f"📝 Nội dung: {noi_dung}\n"
        f"⚠️ Kiểm tra đúng tên trường & số tiền trên app ngân hàng trước khi xác nhận chuyển."
    )
    return png_bytes, caption


PENDING_FILE = ROOT_DIR / "pending_msg.json"
_PENDING_LOCK = threading.Lock()
_QR_LOCK = threading.Lock()
_QR_WATCH = {}


def _dat_canh_thanh_toan(chat_id, phut=10):
    cid = str(chat_id or "").strip()
    if not cid:
        return
    with _QR_LOCK:
        _QR_WATCH[cid] = time.time() + phut * 60


def _them_hang_doi(chat_id, text):
    cid = str(chat_id or "").strip()
    txt = str(text or "")
    if not cid or not txt:
        return
    with _PENDING_LOCK:
        ds = _doc_json_an_toan(PENDING_FILE, [])
        if not isinstance(ds, list):
            ds = []
        ds.append({"chat_id": cid, "text": txt, "ts": time.time()})
        if len(ds) > 50:
            ds = ds[-50:]
        try:
            _ghi_json_an_toan(PENDING_FILE, ds, mode=0o600)
        except Exception as e:
            logger.warning("Lỗi lưu hàng đợi tin nhắn: %s", e)


def _xa_hang_doi():
    with _PENDING_LOCK:
        if not PENDING_FILE.exists():
            return 0
        ds = _doc_json_an_toan(PENDING_FILE, [])
        if not isinstance(ds, list) or not ds:
            try:
                os.remove(PENDING_FILE)
            except OSError:
                pass
            return 0
        con_lai = []
        da_gui = 0
        for i, item in enumerate(ds):
            if not isinstance(item, dict):
                continue
            cid = str(item.get("chat_id") or "")
            txt = str(item.get("text") or "")
            if not cid or not txt:
                continue
            try:
                with _TELE_SESSION.post(
                    f"https://api.telegram.org/bot{TELE_TOKEN}/sendMessage",
                    json={"chat_id": cid, "text": txt, "reply_markup": _lay_keyboard(cid)},
                    timeout=(10, 15),
                ) as r:
                    if r.ok:
                        da_gui += 1
                        continue
                    if r.status_code >= 500 or r.status_code == 429:
                        con_lai.extend(ds[i:])
                        break
            except Exception:
                con_lai.extend(ds[i:])
                break
        if con_lai:
            try:
                _ghi_json_an_toan(PENDING_FILE, con_lai, mode=0o600)
            except Exception:
                pass
        else:
            try:
                os.remove(PENDING_FILE)
            except OSError:
                pass
        return da_gui


def gui_telegram(noi_dung, queue_on_fail=False):
    kb = _lay_keyboard(TELE_CHAT_ID)
    ok_all = True
    for chunk in _chia_tin_nhan(noi_dung):
        try:
            with _TELE_SESSION.post(
                f"https://api.telegram.org/bot{TELE_TOKEN}/sendMessage",
                json={"chat_id": TELE_CHAT_ID, "text": chunk, "reply_markup": kb, "disable_web_page_preview": True},
                timeout=(10, 15),
            ) as r:
                if not r.ok:
                    ok_all = False
                    logger.warning("Lỗi Telegram: %s", r.text)
                    if queue_on_fail and (r.status_code >= 500 or r.status_code == 429):
                        _them_hang_doi(TELE_CHAT_ID, chunk)
        except Exception as e:
            ok_all = False
            logger.warning("Lỗi kết nối Telegram: %s", e)
            if queue_on_fail:
                _them_hang_doi(TELE_CHAT_ID, chunk)
    return ok_all


def thong_bao(tieu_de, noi_dung, queue_on_fail=True):
    full_msg = f"🔔 {tieu_de}\n\n{noi_dung}"
    logger.info(">>> %s", full_msg.replace("\n", " | "))
    return gui_telegram(full_msg, queue_on_fail=queue_on_fail)


class ApiNghiepVuError(RuntimeError):
    pass


def goi_api(action, payload, base_url=None, retry=True):
    cookie_path = _user_path("cookie.txt")
    jwt_path = _user_path("jwt.txt")
    if not (cookie_path.exists() and jwt_path.exists()):
        auth_mod.dang_nhap_lai()
    try:
        return _goi_api_goc(action, payload, base_url=base_url)
    except ApiNghiepVuError:
        raise
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
        raise RuntimeError(f"Mất kết nối/timeout cổng HUNRE ({type(e).__name__})") from e
    except Exception as e:
        if not retry:
            raise
        logger.info("[Auth] Lỗi API (%s), đang tự đăng nhập lại...", e)
        auth_mod.dang_nhap_lai()
        return _goi_api_goc(action, payload, base_url=base_url)


def _goi_api_goc(action, payload, base_url=None):
    with open(_user_path("cookie.txt"), encoding="utf-8") as f:
        cookie = f.read().strip()
    with open(_user_path("jwt.txt"), encoding="utf-8") as f:
        jwt = f.read().strip()
    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36",
        "Cookie": cookie,
        "Authorization": f"Bearer {jwt}",
        "Content-Type": "application/json",
        "Referer": "https://student.hunre.edu.vn/congthongtin/Index.aspx",
    }
    url_base = base_url or BASE_URL
    if "_MH/" in action:
        body = {"A": ae(json.dumps(payload, separators=(",", ":")), action.split("/", 1)[1])}
    else:
        body = payload
    with _HUNRE_SESSION.post(url_base + action, headers=headers, json=body, timeout=(10, 30)) as res:
        res.raise_for_status()
        data = res.json()
    if not data.get("Success"):
        msg = str(data.get("Message") or "")
        if "ORA-" in msg.upper():
            raise ApiNghiepVuError(f"API báo lỗi ({action}): {msg}")
        raise RuntimeError(f"API báo lỗi ({action}): {msg}")
    raw_data = data.get("Data")
    if isinstance(raw_data, dict) and raw_data.get("B"):
        return json.loads(ad(raw_data["B"], KEY_AD))
    return raw_data


def _trich_xuat_diem_chu(res):
    if not isinstance(res, dict):
        return {}
    out = {}
    for rs_name, rows in res.items():
        if rs_name in ("rsDiemThanhPhan", "rsDiemTrungBinhChung") or not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            chu = ""
            for k in ("DIEMCHU", "DIEM_CHU", "DIEMQUYDOI_TEN", "DIEMCHU_TEN"):
                val = str(r.get(k) or "").strip()
                if val:
                    chu = val
                    break
            if not chu:
                continue
            ma = str(r.get("DAOTAO_HOCPHAN_MA") or r.get("MAHOCPHAN") or r.get("DAOTAO_HOCPHAN_ID") or "").strip()
            if not ma:
                continue
            tk = ""
            for k in ("DIEM", "DIEMTONGKET", "DIEMTK", "DIEMSO", "DIEM_HP"):
                v = r.get(k)
                if v is not None and str(v).strip() != "":
                    tk = str(v).strip()
                    break
            nam = _to_int(r.get("NAMHOC") or r.get("DAOTAO_THOIGIANDAOTAO_NAMHOC"))
            ky = _to_int(r.get("HOCKY") or r.get("DAOTAO_THOIGIANDAOTAO_KY"))
            lan = _to_int(r.get("LANHOC"), 1)
            rank = (nam, ky, lan)
            info = {"diem_chu": chu, "diem_tk": tk, "_rank": list(rank)}
            if nam > 0 and ky > 0:
                key_ky = f"{nam}_{ky}_{ma}"
                if key_ky not in out or tuple(out[key_ky].get("_rank", (0, 0, 0))) <= rank:
                    out[key_ky] = info
            if ma not in out or tuple(out[ma].get("_rank", (0, 0, 0))) <= rank:
                out[ma] = info
    return out


def _lay_info_chu(map_chu, ma, nam=0, ky=0):
    if not isinstance(map_chu, dict) or not ma:
        return None
    if nam > 0 and ky > 0:
        v = map_chu.get(f"{nam}_{ky}_{ma}")
        if isinstance(v, dict):
            return v
    v = map_chu.get(ma)
    return v if isinstance(v, dict) else None


def _ten_loai_ngan(item):
    loai_raw = str(item.get("DIEM_THANHPHANDIEM_TEN") or "Điểm").strip()
    loai_l = loai_raw.lower()
    ma_tp = str(item.get("DIEM_THANHPHANDIEM_MA") or "").strip().upper()
    if "kiểm tra số 1" in loai_l or "kiem tra so 1" in loai_l or ma_tp == "KT1":
        return "KT1"
    if "kiểm tra số 2" in loai_l or "kiem tra so 2" in loai_l or ma_tp == "KT2":
        return "KT2"
    if "kết thúc" in loai_l or "ket thuc" in loai_l or ma_tp == "THI":
        lan = _to_int(item.get("LANTHI"), 1)
        return f"Thi KTHP (L{lan})" if lan > 1 else "Thi KTHP"
    return loai_raw


def _tom_tat_mon(items_mon, info_chu=None):
    kt1 = kt2 = thi = None
    thi_lan = 0
    khac = []
    for x in items_mon:
        loai_raw = str(x.get("DIEM_THANHPHANDIEM_TEN") or "").strip()
        loai_l = loai_raw.lower()
        ma_tp = str(x.get("DIEM_THANHPHANDIEM_MA") or "").strip().upper()
        diem = x.get("DIEM")
        diem_str = "—" if diem is None or str(diem).strip() == "" else str(diem)

        if "kiểm tra số 1" in loai_l or "kiem tra so 1" in loai_l or ma_tp == "KT1":
            kt1 = diem_str
        elif "kiểm tra số 2" in loai_l or "kiem tra so 2" in loai_l or ma_tp == "KT2":
            kt2 = diem_str
        elif "kết thúc" in loai_l or "ket thuc" in loai_l or ma_tp == "THI":
            lan = _to_int(x.get("LANTHI"), 1)
            if lan >= thi_lan:
                thi_lan = lan
                thi = f"{diem_str} (L{lan})" if lan > 1 and diem_str != "—" else diem_str
        elif loai_raw:
            khac.append(f"{loai_raw}: {diem_str}")

    lines = []
    if kt1 is not None or kt2 is not None or thi is not None or not khac:
        lines.append(
            f"• KT1: {kt1 if kt1 is not None else '—'} | "
            f"KT2: {kt2 if kt2 is not None else '—'} | "
            f"Thi KTHP: {thi if thi is not None else '—'}"
        )
    if khac:
        lines.append("• Khác: " + " | ".join(khac))
    if isinstance(info_chu, dict) and info_chu.get("diem_chu"):
        chu = info_chu["diem_chu"]
        tk = info_chu.get("diem_tk")
        if tk:
            lines.append(f"• Tổng kết: {tk} ({chu})")
        else:
            lines.append(f"• Điểm chữ: {chu}")
    return lines


def kiem_tra_diem():
    act = "SV_ThongTin_MH/CiQ1EDQgCS4iFSAxAiAPKSAv"
    payload = {
        "action": act,
        "func": "pkg_congthongtin_hssv_thongtin.KetQuaHocTapCaNhan",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_ID,
        "strQLSV_NguoiHoc_Id": USER_ID,
        "strDaoTao_ChuongTrinh_Id": CHUONGTRINH_ID,
        "strNguoiThucHien_Id": USER_ID,
    }
    res = goi_api(act, payload)
    ds = (res.get("rsDiemThanhPhan") or []) if isinstance(res, dict) else []
    map_moi = {x["ID"]: x for x in ds if isinstance(x, dict) and "ID" in x}
    map_chu = _trich_xuat_diem_chu(res)
    diem_path = _user_path(FILE_DIEM)
    chu_path = _user_path(FILE_DIEM_CHU)
    if map_chu or not chu_path.exists():
        _ghi_json_an_toan(chu_path, map_chu)
    if not diem_path.exists():
        _ghi_json_an_toan(diem_path, map_moi)
        return f"Điểm: {len(map_moi)}"
    map_cu = _doc_json_an_toan(diem_path, {})

    thay_doi_mon = {}
    for k, item in map_moi.items():
        diem = item.get("DIEM")
        if k not in map_cu:
            dong = f"🆕 {_ten_loai_ngan(item)}: {diem}"
        elif map_cu[k].get("DIEM") != diem:
            dong = f"✏️ {_ten_loai_ngan(item)}: {diem} (cũ: {map_cu[k].get('DIEM')})"
        else:
            continue
        ma = str(item.get("DAOTAO_HOCPHAN_MA") or "").strip()
        ten = str(item.get(KEY_TEN_MON) or ma or "Môn học").strip()
        nam = _to_int(item.get("NAMHOC"))
        ky = _to_int(item.get("HOCKY"))
        thay_doi_mon.setdefault((nam, ky, ma, ten), []).append(dong)

    if thay_doi_mon:
        blocks = []
        for (nam, ky, ma, ten), ds_dong in sorted(thay_doi_mon.items(), key=lambda kv: kv[0][3].lower()):
            head = f"📚 {ten}" + (f" ({ma})" if ma and ma not in ten else "")
            items_mon = [
                x for x in map_moi.values()
                if str(x.get("DAOTAO_HOCPHAN_MA") or "").strip() == ma
                and str(x.get(KEY_TEN_MON) or ma or "Môn học").strip() == ten
                and _to_int(x.get("NAMHOC")) == nam
                and _to_int(x.get("HOCKY")) == ky
            ]
            info_chu = _lay_info_chu(map_chu, ma, nam, ky)
            block = [head] + ds_dong + _tom_tat_mon(items_mon, info_chu)
            blocks.append("\n".join(block))
        thong_bao("Có điểm mới HUNRE!", "\n\n".join(blocks))
        _ghi_json_an_toan(diem_path, map_moi)
    return f"Điểm: {len(map_moi)}"


def dinh_dang_thi(x):
    mon = x.get("TENHOCPHAN") or x.get("DAOTAO_HOCPHAN_TEN") or x.get("MAHOCPHAN", "Môn thi")
    gb, pb = _to_int(x.get("GIOBATDAU")), _to_int(x.get("PHUTBATDAU"))
    phong = x.get("PHONGHOC_TEN") or x.get("PHONGHOC_MA") or "Chưa có"
    return (
        f"📚 Môn: {mon} ({x.get('MAHOCPHAN', '')})\n"
        f"🪪 SBD: {x.get('SOBAODANH') or '?'} | 🏫 Phòng: {phong}\n"
        f"⏰ {gb:02d}:{pb:02d} - {x.get('NGAYHOC', '?')} ({x.get('CATHI') or ''}) | {x.get('DANGKY_LOPHOCPHAN_TEN') or ''}"
    )


def kiem_tra_lichthi(cho_phep_yen_tinh=False):
    act = "SV_ThongTin_MH/DSA4BRINKCIpFSkoHgokCS4gIikVKSgP"
    payload = {
        "action": act,
        "func": "pkg_congthongtin_hssv_thongtin.LayDSLichThi_KeHoachThi",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_ID,
        "strNguoiThucHien_Id": USER_ID,
        "strQLSV_NguoiHoc_Id": USER_ID,
        "strDaoTao_ThoiGianDaoTao_Id": "",
        "strDaoTao_HocPhan_Id": None,
    }
    res = goi_api(act, payload)
    ds = (res.get("rsLichThiCaNhan") or []) if isinstance(res, dict) else []
    map_moi = {
        f"{x.get('MAHOCPHAN')}_{x.get('NGAYHOC')}_{x.get('CATHI')}_{x.get('LANTHI')}": x
        for x in ds if isinstance(x, dict)
    }
    lt_path = _user_path(FILE_LICHTHI)
    if not lt_path.exists():
        _ghi_json_an_toan(lt_path, map_moi)
        return f"Lịch thi: {len(map_moi)}"
    map_cu = _doc_json_an_toan(lt_path, {})
    thay_doi = []
    for k, item in map_moi.items():
        if k not in map_cu:
            thay_doi.append("[LỊCH MỚI]\n" + dinh_dang_thi(item))
        else:
            cu = map_cu[k]
            if (cu.get("PHONGHOC_TEN"), cu.get("GIOBATDAU"), cu.get("SOBAODANH")) != (
                item.get("PHONGHOC_TEN"), item.get("GIOBATDAU"), item.get("SOBAODANH")
            ):
                thay_doi.append("[ĐỔI LỊCH/PHÒNG]\n" + dinh_dang_thi(item))
    if thay_doi:
        if not cho_phep_yen_tinh and _trong_gio_yen_tinh():
            return f"Lịch thi: {len(map_moi)} (chờ hết giờ yên tĩnh)"
        thong_bao("Cập nhật Lịch thi HUNRE!", "\n\n".join(thay_doi))
        _ghi_json_an_toan(lt_path, map_moi)
    elif map_moi != map_cu:
        _ghi_json_an_toan(lt_path, map_moi)
    return f"Lịch thi: {len(map_moi)}"


def kiem_tra_nhac_thi():
    lt_path = _user_path(FILE_LICHTHI)
    nhac_path = _user_path(FILE_NHAC)
    if not lt_path.exists():
        return
    now, now_ts = now_vn(), time.time()
    if _trong_gio_yen_tinh(now):
        return
    map_thi = _doc_json_an_toan(lt_path, {})
    if not map_thi:
        return
    nhac_cu = _doc_json_an_toan(nhac_path, {})
    nhac_moi = {k: v for k, v in nhac_cu.items() if k in map_thi}
    co_thay_doi = len(nhac_moi) != len(nhac_cu)
    for k, x in map_thi.items():
        try:
            dt_thi = datetime.strptime(x.get("NGAYHOC", ""), "%d/%m/%Y").replace(
                hour=_to_int(x.get("GIOBATDAU")), minute=_to_int(x.get("PHUTBATDAU")), tzinfo=VN_TZ
            )
        except ValueError:
            continue
        con_lai = (dt_thi - now).total_seconds()
        if con_lai <= 0 or con_lai > GIO_BAT_DAU_NHAC * 3600:
            continue
        chu_ky = 30 * 60 if con_lai <= 2 * 3600 else 2 * 3600
        if now_ts - nhac_moi.get(k, 0) >= chu_ky:
            gio, phut = int(con_lai // 3600), int((con_lai % 3600) // 60)
            tieu_de = "🚨 SẮP ĐẾN GIỜ THI!" if con_lai <= 2 * 3600 else "⏰ NHẮC LỊCH THI HUNRE"
            thong_bao(tieu_de, f"{dinh_dang_thi(x)}\n\n⏳ Còn khoảng: {gio} giờ {phut} phút nữa\n⚠️ Nhớ mang thẻ SV/CCCD, bút và đến sớm 15–30 phút nhé!")
            nhac_moi[k] = now_ts
            co_thay_doi = True
    if co_thay_doi:
        _ghi_json_an_toan(nhac_path, nhac_moi)


# === HOCPHI_MODULE ===

def lay_thong_tin_hoc_phi():
    action = "TC_ThongTin_MH/DSA4BRIVKC8pFTMgLyYVICgCKSgvKQPP"
    uid = globals().get("USER_ID", "")
    payload = {
        "action": action,
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_ID,
        "strQLSV_NguoiHoc_Id": uid,
        "strNguoiThucHien_Id": uid,
        "strNguonDuLieu_Id": "",
    }
    return goi_api(action, payload, base_url="https://student.hunre.edu.vn/taichinhapi/api/")


def _fmt_tien(v):
    try:
        return f"{int(round(float(v or 0))):,}".replace(",", ".") + "đ"
    except Exception:
        return str(v or 0)


def format_hoc_phi(data):
    if not isinstance(data, dict):
        return "⚠️ Không có dữ liệu học phí."

    ds_no = data.get("rsPhaiNopTongHopChung") or []
    if not ds_no:
        return "✅ Hiện không có khoản học phí nào phải nộp."

    tong = sum(float(x.get("SOTIEN") or 0) for x in ds_no)
    lines = [f"💳 HỌC PHÍ PHẢI NỘP ({len(ds_no)} khoản)", ""]
    for x in ds_no:
        ten = x.get("NOIDUNG") or x.get("TAICHINH_CACKHOANTHU_TEN") or "Khoản thu"
        tien = _fmt_tien(x.get("SOTIEN", 0))
        lines.append(f"• {ten}: {tien}")
    lines.append("")
    lines.append(f"💰 Tổng phải nộp: {_fmt_tien(tong)}")
    return "\n".join(lines)


FILE_HOCPHI = "hocphi_da_biet.json"


def kiem_tra_hoc_phi():
    try:
        data = lay_thong_tin_hoc_phi()
        if not isinstance(data, dict):
            return "Học phí: lỗi"
        ds_no = data.get("rsPhaiNopTongHopChung") or []

        hp_path = _user_path(FILE_HOCPHI)
        lan_dau = not hp_path.exists()
        da_biet_raw = {} if lan_dau else _doc_json_an_toan(hp_path, {})
        la_format_cu = any(not isinstance(v, dict) for v in da_biet_raw.values())
        da_biet = {}
        for k, v in da_biet_raw.items():
            if isinstance(v, dict):
                da_biet[k] = {"ten": str(v.get("ten") or "Khoản học phí"), "tien": float(v.get("tien") or 0)}
            else:
                da_biet[k] = {"ten": "Khoản học phí", "tien": float(v or 0)}

        hien_tai = {}
        moi = []
        da_nop = []
        for x in ds_no:
            ten = str(x.get("NOIDUNG") or x.get("TAICHINH_CACKHOANTHU_TEN") or "Khoản thu").strip()
            tien = float(x.get("SOTIEN") or 0)
            k = str(x.get("ID") or f"{ten}|{tien}")
            hien_tai[k] = {"ten": ten, "tien": tien}
            if k not in da_biet:
                moi.append((ten, tien))
            elif tien > da_biet[k]["tien"]:
                moi.append((ten, tien))
            elif tien < da_biet[k]["tien"]:
                da_nop.append((ten, da_biet[k]["tien"] - tien))

        for k, old in da_biet.items():
            if k not in hien_tai and old["tien"] > 0:
                da_nop.append((old["ten"], old["tien"]))

        tong_cu = sum(v["tien"] for v in da_biet.values())
        tong = sum(float(x.get("SOTIEN") or 0) for x in ds_no)

        if not lan_dau and not la_format_cu:
            if moi and tong > tong_cu:
                lines = [f"• {ten}: {_fmt_tien(tien)}" for ten, tien in moi]
                lines.append(f"\n💰 Tổng đang nợ: {_fmt_tien(tong)}")
                thong_bao("💳 PHÁT SINH HỌC PHÍ MỚI!", "\n".join(lines))

            if da_nop and tong < tong_cu:
                lines = [f"• {ten}: {_fmt_tien(tien)}" for ten, tien in da_nop]
                con_lai = "0đ (Đã hết công nợ!)" if tong <= 0 else _fmt_tien(tong)
                lines.append(f"\n💰 Công nợ còn lại: {con_lai}")
                thong_bao("✅ THANH TOÁN HỌC PHÍ THÀNH CÔNG!", "\n".join(lines))

        if hien_tai != da_biet or la_format_cu or not hp_path.exists():
            _ghi_json_an_toan(hp_path, hien_tai)

        return f"Học phí nợ: {len(ds_no)}"
    except Exception as e:
        return f"Học phí lỗi: {e}"


def lay_du_lieu_gpa():
    act = "SV_ThongTin_MH/CiQ1EDQgCS4iFSAxAiAPKSAv"
    payload = {
        "action": act,
        "func": "pkg_congthongtin_hssv_thongtin.KetQuaHocTapCaNhan",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_ID,
        "strQLSV_NguoiHoc_Id": USER_ID,
        "strDaoTao_ChuongTrinh_Id": CHUONGTRINH_ID,
        "strNguoiThucHien_Id": USER_ID,
    }
    return goi_api(act, payload)


def format_gpa(data):
    if not isinstance(data, dict):
        return "⚠️ Không lấy được dữ liệu GPA."
    rows = data.get("rsDiemTrungBinhChung") or []
    if not rows:
        return "⚠️ Chưa có dữ liệu điểm trung bình."

    def _lan(x):
        return _to_int(x.get("THUOCTINHLANTINH"))

    def _ky(x):
        return _to_int(x.get("DAOTAO_THOIGIANDAOTAO_KY"))

    def _nam(x):
        return str(x.get("DAOTAO_THOIGIANDAOTAO_NAMHOC") or x.get("NAMHOC") or "")

    def _loai(x):
        return str(x.get("LOAIDIEMTRUNGBINH_MA") or "").upper()

    def _pv(x):
        return str(x.get("PHAMVITONGHOPDIEM_TEN") or "").upper()

    def _thang(x):
        return str(x.get("THANGDIEM_MA") or "").strip()

    def _diem(x):
        try:
            return float(x.get("DIEMTRUNGBINH") or 0)
        except Exception:
            return 0.0

    base = [x for x in rows if _lan(x) == 0] or rows

    # 1. GPA kỳ này (kỳ mới nhất đã có điểm > 0)
    ky_pool = [
        x for x in base
        if _pv(x) in ("HOCKY", "KY", "MOTKY") and _nam(x) and _ky(x) > 0 and _diem(x) > 0
    ]
    ky_chung = [x for x in ky_pool if "CHUNG" in _loai(x)] or ky_pool
    by_ky = {}
    for x in ky_chung:
        k = (_nam(x), _ky(x))
        item = by_ky.setdefault(k, {})
        t = _thang(x)
        if t in ("4", "10"):
            item[t] = _diem(x)
        tc = _to_int(x.get("TONGSOTINCHI"))
        if tc > item.get("tc", 0):
            item["tc"] = tc
    ky_nay = max(by_ky.items(), key=lambda kv: kv[0]) if by_ky else None

    # 2. GPA tích lũy (lấy bản ghi mới nhất có điểm > 0)
    tong_pool = [x for x in base if _pv(x) in ("TOANKHOA", "CAKHOA") and _diem(x) > 0]
    if not tong_pool:
        tong_pool = [x for x in base if _pv(x) == "NHIEUKY" and _diem(x) > 0]
    tl_pool = (
        [x for x in tong_pool if "TICHLUY" in _loai(x)]
        or [x for x in tong_pool if "CHUNG" in _loai(x)]
        or tong_pool
    )

    tong_info = {}
    if tl_pool:
        max_key = max(((_nam(x), _ky(x)) for x in tl_pool), default=("", 0))
        latest = [x for x in tl_pool if (_nam(x), _ky(x)) == max_key]
        for x in latest:
            t = _thang(x)
            if t in ("4", "10"):
                tong_info[t] = _diem(x)
        tc_dat = max((_to_int(x.get("SOTCDAT")) for x in latest), default=0)
        if tc_dat == 0:
            tc_dat = max(
                (_to_int(x.get("SOTCDAT")) for x in base if _pv(x) in ("TOANKHOA", "CAKHOA", "NHIEUKY")),
                default=0,
            )
        if tc_dat == 0:
            tc_dat = max((_to_int(x.get("SOTCDAT")) for x in rows), default=0)
        tc_ctdt = max((_to_int(x.get("TONGSOTINCHICTDT")) for x in rows), default=0)
        tong_info["tc_dat"] = tc_dat
        tong_info["tc_ctdt"] = tc_ctdt

    lines = ["🎓 BẢNG ĐIỂM GPA HUNRE"]

    if ky_nay:
        (nam, ky), v = ky_nay
        lines.append("")
        lines.append(f"─── Kỳ này ({nam} - Kỳ {ky}) ───")
        if v.get("4") is not None:
            lines.append(f"• Hệ 4: {v['4']:.2f}")
        if v.get("10") is not None:
            lines.append(f"• Hệ 10: {v['10']:.2f}")
        if v.get("tc"):
            lines.append(f"• Tín chỉ kỳ: {v['tc']}")

    if tong_info:
        lines.append("")
        lines.append("─── GPA Tích lũy ───")
        if tong_info.get("4") is not None:
            lines.append(f"• Hệ 4: {tong_info['4']:.2f}")
        if tong_info.get("10") is not None:
            lines.append(f"• Hệ 10: {tong_info['10']:.2f}")
        tc_str = f"{tong_info['tc_dat']}"
        if tong_info.get("tc_ctdt"):
            tc_str += f"/{tong_info['tc_ctdt']}"
        lines.append(f"• Tín chỉ đạt: {tc_str}")

    if not ky_nay and not tong_info:
        return "⚠️ Chưa có dữ liệu GPA hợp lệ."

    return "\n".join(lines)


def _luu_ctdt_cache(ct_moi):
    global CHUONGTRINH_ID, ADMIN_CHUONGTRINH_ID
    ct_moi = str(ct_moi or "").strip()
    if not ct_moi or ct_moi == "__CHUONGTRINH_ID__":
        return ""
    CHUONGTRINH_ID = ct_moi
    cid = str(TELE_CHAT_ID or "").strip()
    if cid and cid == str(globals().get("ADMIN_CHAT_ID", "")):
        ADMIN_CHUONGTRINH_ID = ct_moi
    try:
        caithien_mod.luu_ctdt_cache(ct_moi)
    except Exception:
        pass
    try:
        if cid:
            users = _doc_users()
            entry = users.setdefault(cid, {"user_id": USER_ID})
            if not isinstance(entry, dict):
                entry = {"user_id": USER_ID}
                users[cid] = entry
            if not entry.get("user_id") and USER_ID:
                entry["user_id"] = USER_ID
            entry["chuongtrinh_id"] = ct_moi
            _luu_users(users)
    except Exception:
        pass
    return ct_moi


def _lay_ctdt_hoac_cap_nhat():
    ct_id = str(CHUONGTRINH_ID or "").strip()
    if ct_id and ct_id != "__CHUONGTRINH_ID__":
        return ct_id
    try:
        cfg_ct = str(caithien_mod.doc_cfg_caithien().get("chuongtrinh_id") or "").strip()
    except Exception:
        cfg_ct = ""
    if cfg_ct and cfg_ct != "__CHUONGTRINH_ID__":
        return _luu_ctdt_cache(cfg_ct)
    ct_moi = ""
    try:
        ct_moi = lay_chuongtrinh_id(USER_ID)
    except Exception:
        ct_moi = ""
    if not ct_moi:
        ct_moi = caithien_mod.lay_ctdt_dkh(goi_api, USER_ID)
    if ct_moi:
        return _luu_ctdt_cache(ct_moi)
    return ""


def _lay_du_lieu_phu_caithien(ct_id="", dot_list=None):
    tc_data = None
    tc_dkh_data = None
    try:
        tc_data = lay_thong_tin_hoc_phi()
    except Exception as e:
        logger.warning("[DonGia Auto] Lỗi lay_thong_tin_hoc_phi: %s", e)
    kh_id = next((kh["id"] for kh in (dot_list or []) if isinstance(kh, dict) and kh.get("loai") == "dkh" and kh.get("id")), "")
    if ct_id and kh_id:
        try:
            tc_dkh_data = caithien_mod.lay_tinh_trang_taichinh_dkh(goi_api, USER_ID, ct_id, kh_id)
        except Exception as e:
            logger.warning("[DonGia Auto] Lỗi lay_tinh_trang_taichinh_dkh: %s", e)
    return tc_data, tc_dkh_data


def _lay_match_hp_keys(gpa_data):
    if gpa_data is None:
        return set()
    try:
        pt = caithien_mod.phan_tich_bang_diem(gpa_data)
    except Exception:
        return set()
    keys = set()
    for m in pt["mon_f_gpa"] + pt["mon_f_khong_gpa"] + pt["mon_cai_thien"]:
        if m.get("ma"):
            keys.add(m["ma"])
        if m.get("hp_id"):
            keys.add(m["hp_id"])
    return keys


def _kiem_tra_dot_dk_user():
    if not caithien_mod.doc_bat_canh_dk():
        return "ĐK Học: tắt"
    ct_id = _lay_ctdt_hoac_cap_nhat()
    res = caithien_mod.kiem_tra_dot_api_user(
        goi_api, USER_ID, ct_id, _trong_gio_yen_tinh, persist_on_new=False
    )
    res_ct = str(res.get("ct_id") or "").strip()
    if res_ct and (not CHUONGTRINH_ID or CHUONGTRINH_ID == "__CHUONGTRINH_ID__"):
        _luu_ctdt_cache(res_ct)
    ct_dung = res_ct or ct_id
    moi = res.get("moi") or []
    errors = res.get("errors") or {}
    chua_gui_duoc = False
    if moi:
        gpa_data = None
        try:
            gpa_data = lay_du_lieu_gpa()
        except Exception:
            pass
        cfg = caithien_mod.doc_cfg_caithien()
        tracuu_info = None
        if not (isinstance(cfg, dict) and int(cfg.get("don_gia_tc") or 0) > 0):
            try:
                tracuu_info = caithien_mod.suy_don_gia_tu_tracuu(
                    goi_api, USER_ID, ct_dung, gpa_data=gpa_data, force_refresh=False, cfg=cfg
                )
            except Exception:
                tracuu_info = None
        tc_data, tc_dkh_data = _lay_du_lieu_phu_caithien(ct_dung, res.get("hien_tai"))
        noi_dung = caithien_mod.tao_tom_tat_dot_moi(
            dot_moi=moi,
            gpa_data=gpa_data,
            taichinh_data=tc_data,
            taichinh_dkh_data=tc_dkh_data,
            phi_hp_map=res.get("phi_hp_map"),
            cfg=cfg,
            tracuu_info=tracuu_info,
        )
        da_gui = thong_bao("🎉 MỞ ĐỢT ĐĂNG KÝ HỌC LẠI / CẢI THIỆN!", noi_dung, queue_on_fail=False)
        if da_gui is True:
            if res.get("pending_map") is not None:
                caithien_mod.luu_moc_dot_api(res["pending_map"])
        else:
            chua_gui_duoc = True
    if "ctdt" in errors and not res.get("hien_tai"):
        return f"ĐK Học lỗi: {errors['ctdt']}"
    if "dkh" in errors and "nv" in errors:
        return f"ĐK Học lỗi: {errors['dkh']}"
    so_dot = len(res.get("hien_tai") or [])
    if chua_gui_duoc:
        return f"ĐK Học: {so_dot} đợt (chờ gửi lại TB)"
    so_moi = len(moi)
    suffix = f" ({so_moi} mới)" if so_moi else ""
    if "dkh" in errors or "nv" in errors:
        suffix += " (1 nguồn lỗi)"
    return f"ĐK Học: {so_dot} đợt{suffix}"


def xu_ly_lenh(raw_text):
    parts = str(raw_text or "").strip().split(maxsplit=1)
    cmd = parts[0].lower().split("@")[0] if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""
    if cmd in ("/start", "/help"):
        msg = (
            "🤖 Bot HUNRE vẫn đang chạy ngon!\n\n"
            "• /tkb — Lịch hôm nay & ngày mai\n"
            "• /tkbtuan — TKB tuần này\n"
            "• /tkbsau — TKB tuần sau\n"
            "• /lichthi — Các môn sắp thi (có SBD)\n"
            "• /diem — Điểm các môn học kỳ hiện tại (KT1, KT2, Thi KTHP)\n"
            "• /gpa — Xem GPA kỳ & tích lũy\n"
            "• /caithien [gpa] — Đề xuất môn học lại / cải thiện, giả lập GPA & học phí 1,5x\n"
            "• /dongia [tiền | auto] — Xem/cài đơn giá 1 tín chỉ thường\n"
            "• /dotdk — Kiểm tra đợt đăng ký học / nguyện vọng (cổng SV)\n"
            "• /canhdk [bat | tat] — Bật/tắt thông báo tự động kỳ đăng ký học (mặc định tắt)\n"
            "• /hocphi — Xem công nợ học phí\n"
            "• /thanhtoan — Tạo mã QR thanh toán BIDV\n"
            "• /login <msv> <mk> — Đăng nhập tài khoản riêng\n"
            "• /logout — Xóa tài khoản khỏi bot\n"
            "• /clear [số] — Xóa tin nhắn gần đây"
        )
        if str(TELE_CHAT_ID) == str(globals().get("ADMIN_CHAT_ID", "")):
            msg += (
                "\n• /may — Giám sát máy chủ VPS (Admin)"
                "\n• /users — Danh sách user & trạng thái check (Admin)"
                "\n• /baotri [lý do | xong] — Bật/tắt & thông báo bảo trì (Admin)"
                "\n• /restart — Khởi động lại bot từ xa (Admin)"
            )
        gui_telegram(msg)
    elif cmd == "/gpa":
        try:
            gui_telegram(format_gpa(lay_du_lieu_gpa()))
        except Exception as e:
            gui_telegram(f"⚠️ Lỗi tra GPA: {e}")
    elif cmd == "/caithien":
        try:
            gpa_muc_tieu = None
            if arg:
                try:
                    gpa_muc_tieu = float(arg.split()[0].replace(",", "."))
                except ValueError:
                    gui_telegram("⚠️ GPA mục tiêu không hợp lệ. Ví dụ: /caithien 3.2")
                    return
                if not (0.0 < gpa_muc_tieu <= 4.0):
                    gui_telegram("⚠️ GPA mục tiêu phải nằm trong khoảng 0 < GPA ≤ 4.0 (ví dụ: /caithien 3.2).")
                    return
            gpa_data = lay_du_lieu_gpa()
            match_hp_keys = _lay_match_hp_keys(gpa_data)
            dot_state = None
            ct_id = ""
            try:
                ct_id = _lay_ctdt_hoac_cap_nhat()
                dot_state = caithien_mod.lay_trang_thai_dot_api(
                    goi_api, USER_ID, ct_id, match_hp_keys=match_hp_keys
                )
                if dot_state and dot_state.get("ct_id") and (not CHUONGTRINH_ID or CHUONGTRINH_ID == "__CHUONGTRINH_ID__"):
                    ct_id = _luu_ctdt_cache(dot_state["ct_id"])
            except Exception:
                dot_state = None
            cfg = caithien_mod.doc_cfg_caithien()
            tracuu_info = None
            if not (isinstance(cfg, dict) and int(cfg.get("don_gia_tc") or 0) > 0):
                try:
                    tracuu_info = caithien_mod.suy_don_gia_tu_tracuu(
                        goi_api, USER_ID, ct_id, gpa_data=gpa_data, force_refresh=False, cfg=cfg
                    )
                except Exception:
                    tracuu_info = None
            tc_data, tc_dkh_data = _lay_du_lieu_phu_caithien(ct_id, (dot_state or {}).get("dot_list"))
            gui_telegram(
                caithien_mod.tao_bao_cao_cai_thien(
                    gpa_data=gpa_data,
                    taichinh_data=tc_data,
                    taichinh_dkh_data=tc_dkh_data,
                    dot_state=dot_state,
                    gpa_muc_tieu=gpa_muc_tieu,
                    cfg=cfg,
                    tracuu_info=tracuu_info,
                )
            )
        except Exception as e:
            gui_telegram(f"⚠️ Lỗi phân tích học cải thiện: {e}")
    elif cmd == "/dongia":
        try:
            mode, val = caithien_mod.parse_don_gia(arg)
            if mode == "error":
                gui_telegram(
                    f"⚠️ {val}\n"
                    "Ví dụ: /dongia 450k | /dongia 450.000 | /dongia auto"
                )
                return
            if mode == "value":
                caithien_mod.luu_don_gia_thu_cong(val)
                hp_3tc = caithien_mod.tinh_hoc_phi_du_tinh(3, val)
                gui_telegram(
                    f"✅ Đã lưu đơn giá 1 TC thường: {_fmt_tien(val)}\n"
                    f"• Hệ số học lại / cải thiện (1,5x): {_fmt_tien(val * caithien_mod.HE_SO_HOC_LAI)}/TC\n"
                    f"• Ví dụ môn 3 TC: {_fmt_tien(hp_3tc)}\n"
                    "💡 Gõ /dongia auto để chuyển về tự suy từ API."
                )
                return
            if mode == "auto":
                caithien_mod.luu_don_gia_thu_cong(None)
                gpa_data = None
                tc_theo_ky = {}
                try:
                    gpa_data = lay_du_lieu_gpa()
                    tc_theo_ky = caithien_mod.phan_tich_bang_diem(gpa_data)["tc_theo_ky"]
                except Exception as e:
                    logger.warning("[DonGia Auto] Lỗi lay_du_lieu_gpa: %s", e)
                ct_id = ""
                try:
                    ct_id = _lay_ctdt_hoac_cap_nhat()
                except Exception as e:
                    logger.warning("[DonGia Auto] Lỗi _lay_ctdt_hoac_cap_nhat: %s", e)
                    ct_id = ""
                tracuu_info = None
                try:
                    tracuu_info = caithien_mod.suy_don_gia_tu_tracuu(
                        goi_api, USER_ID, ct_id, gpa_data=gpa_data, force_refresh=True
                    )
                except Exception as e:
                    logger.warning("[DonGia Auto] Lỗi suy_don_gia_tu_tracuu: %s", e)
                    tracuu_info = None
                if tracuu_info:
                    info = tracuu_info
                else:
                    tc_data, tc_dkh_data = _lay_du_lieu_phu_caithien()
                    info = caithien_mod.uoc_luong_don_gia_tc(
                        taichinh_data=tc_data,
                        taichinh_dkh_data=tc_dkh_data,
                        tc_theo_ky=tc_theo_ky,
                        allow_tracuu_cache=False,
                    )
            else:
                cfg = caithien_mod.doc_cfg_caithien()
                if isinstance(cfg, dict) and int(cfg.get("don_gia_tc") or 0) > 0:
                    info = caithien_mod.uoc_luong_don_gia_tc(cfg=cfg)
                else:
                    gpa_data = None
                    tc_theo_ky = {}
                    try:
                        gpa_data = lay_du_lieu_gpa()
                        tc_theo_ky = caithien_mod.phan_tich_bang_diem(gpa_data)["tc_theo_ky"]
                    except Exception:
                        pass
                    ct_id = ""
                    try:
                        ct_id = _lay_ctdt_hoac_cap_nhat()
                    except Exception:
                        ct_id = ""
                    tracuu_info = None
                    try:
                        tracuu_info = caithien_mod.suy_don_gia_tu_tracuu(
                            goi_api, USER_ID, ct_id, gpa_data=gpa_data, force_refresh=False, cfg=cfg
                        )
                    except Exception:
                        tracuu_info = None
                    if tracuu_info:
                        info = tracuu_info
                    else:
                        tc_data, tc_dkh_data = _lay_du_lieu_phu_caithien()
                        info = caithien_mod.uoc_luong_don_gia_tc(
                            taichinh_data=tc_data,
                            taichinh_dkh_data=tc_dkh_data,
                            tc_theo_ky=tc_theo_ky,
                            cfg=cfg,
                        )
            prefix = "✅ Đã chuyển về chế độ tự suy đơn giá.\n" if mode == "auto" else "💰 Đơn giá tín chỉ\n"
            if info["don_gia_tc"] > 0:
                dg = info["don_gia_tc"]
                gui_telegram(
                    f"{prefix}"
                    f"• Đơn giá 1 TC thường: {_fmt_tien(dg)} ({info['mo_ta']})\n"
                    f"• Đơn giá học lại / cải thiện (1,5x): {_fmt_tien(dg * caithien_mod.HE_SO_HOC_LAI)}/TC\n"
                    f"• Ví dụ môn 3 TC: {_fmt_tien(caithien_mod.tinh_hoc_phi_du_tinh(3, dg))}\n\n"
                    "💡 Đổi tay: /dongia 450k | Tự suy: /dongia auto"
                )
            else:
                gui_telegram(
                    f"{prefix}"
                    "• Chưa suy được tự động — cài tay: /dongia 450k hoặc /dongia 450.000"
                )
        except Exception as e:
            gui_telegram(f"⚠️ Lỗi cấu hình đơn giá: {e}")
    elif cmd == "/dotdk":
        try:
            ct_id = _lay_ctdt_hoac_cap_nhat()
            dot_state = caithien_mod.lay_trang_thai_dot_api(goi_api, USER_ID, ct_id)
            gpa_data = None
            if dot_state.get("dot_list"):
                try:
                    gpa_data = lay_du_lieu_gpa()
                except Exception:
                    gpa_data = None
            gui_telegram(
                caithien_mod.format_bao_cao_dot_dk(
                    dot_state,
                    gpa_data=gpa_data,
                    bat_canh_dk=caithien_mod.doc_bat_canh_dk(),
                )
            )
        except Exception as e:
            gui_telegram(f"⚠️ Lỗi kiểm tra đợt đăng ký: {e}")
    elif cmd == "/canhdk":
        try:
            arg_n = " ".join(_bo_dau_vn(arg).lower().split())
            if not arg_n:
                moi = not caithien_mod.doc_bat_canh_dk()
                caithien_mod.luu_bat_canh_dk(moi)
                chi_xem = False
            elif arg_n in ("bat", "on", "mo", "1", "true"):
                moi = True
                caithien_mod.luu_bat_canh_dk(True)
                chi_xem = False
            elif arg_n in ("tat", "off", "0", "false"):
                moi = False
                caithien_mod.luu_bat_canh_dk(False)
                chi_xem = False
            elif arg_n in ("status", "xem", "trangthai"):
                moi = caithien_mod.doc_bat_canh_dk()
                chi_xem = True
            else:
                gui_telegram("⚠️ Cú pháp: /canhdk (bật/tắt nhanh) | /canhdk bat | /canhdk tat")
                return

            if moi:
                tieu_de = (
                    "🔔 Thông báo tự động kỳ đăng ký học: ĐANG BẬT."
                    if chi_xem
                    else "🔔 Đã BẬT thông báo tự động kỳ đăng ký học lại / cải thiện."
                )
                gui_telegram(
                    f"{tieu_de}\n"
                    "Bot sẽ canh 2 cổng SV (#dangkyhoc, #nguyenvong) mỗi 15 phút (im lặng 23h–06h).\n"
                    "💡 Kiểm tra ngay: /dotdk"
                )
            else:
                tieu_de = (
                    "🔕 Thông báo tự động kỳ đăng ký học: ĐANG TẮT."
                    if chi_xem
                    else "🔕 Đã TẮT thông báo tự động kỳ đăng ký học."
                )
                gui_telegram(
                    f"{tieu_de}\n"
                    "Bạn vẫn có thể bấm 📡 Đợt ĐK (/dotdk) hoặc 🎯 Học cải thiện (/caithien) bất cứ lúc nào."
                )
        except Exception as e:
            gui_telegram(f"⚠️ Lỗi cấu hình canh đợt đăng ký: {e}")
    elif cmd == "/thanhtoan":
        try:
            img_bytes, msg = lay_qr_hoc_phi()
            if img_bytes:
                _dat_canh_thanh_toan(TELE_CHAT_ID, phut=10)
                gui_anh_telegram(
                    img_bytes,
                    msg + "\n⏱ Bot sẽ tự kiểm tra thanh toán mỗi 1 phút trong 10 phút tới.",
                )
            else:
                gui_telegram(msg)
        except Exception as e:
            gui_telegram(f"⚠️ Lỗi lấy mã QR thanh toán: {e}")
    elif cmd == "/hocphi":
        try:
            gui_telegram(format_hoc_phi(lay_thong_tin_hoc_phi()))
        except Exception as e:
            gui_telegram(f"⚠️ Lỗi tra học phí: {e}")
    elif cmd == "/tkb":
        tkb_mod.gui_tkb_ngay(goi_api, USER_ID, gui_telegram)
    elif cmd == "/tkbtuan":
        tkb_mod.gui_tkb_tuan(goi_api, USER_ID, gui_telegram, 0)
    elif cmd == "/tkbsau":
        tkb_mod.gui_tkb_tuan(goi_api, USER_ID, gui_telegram, 1)
    elif cmd == "/lichthi":
        lt_path = _user_path(FILE_LICHTHI)
        try:
            kiem_tra_lichthi(cho_phep_yen_tinh=True)
        except Exception as e:
            if not lt_path.exists():
                gui_telegram(f"⚠️ Lỗi kéo lịch thi: {e}")
                return
        ds = list(_doc_json_an_toan(lt_path, {}).values())
        now, sap_thi = now_vn(), []
        for x in ds:
            try:
                dt = datetime.strptime(x.get("NGAYHOC", ""), "%d/%m/%Y").replace(
                    hour=_to_int(x.get("GIOBATDAU")), minute=_to_int(x.get("PHUTBATDAU")), tzinfo=VN_TZ
                )
                if dt >= now:
                    sap_thi.append((dt, dinh_dang_thi(x)))
            except ValueError:
                pass
        sap_thi.sort(key=lambda t: t[0])
        gui_telegram("📅 Lịch thi sắp tới:\n\n" + "\n\n".join(t[1] for t in sap_thi) if sap_thi else "🎉 Không còn môn nào sắp thi!")
    elif cmd == "/diem":
        diem_path = _user_path(FILE_DIEM)
        try:
            kiem_tra_diem()
        except Exception as e:
            if not diem_path.exists():
                gui_telegram(f"⚠️ Lỗi kéo bảng điểm: {e}")
                return
        gui_telegram(
            format_diem_ky_hien_tai(
                _doc_json_an_toan(diem_path, {}),
                _doc_json_an_toan(_user_path(FILE_DIEM_CHU), {}),
            )
        )
    else:
        gui_telegram("❓ Lệnh không hợp lệ. Gõ /help để xem danh sách lệnh.")


def format_diem_ky_hien_tai(map_diem, map_chu=None):
    ds = [x for x in (map_diem or {}).values() if isinstance(x, dict)]
    if not ds:
        return "📊 Chưa có dữ liệu điểm."

    ky_list = [(_to_int(x.get("NAMHOC")), _to_int(x.get("HOCKY"))) for x in ds if _to_int(x.get("NAMHOC")) > 0]
    if ky_list:
        nam_moi, ky_moi = max(ky_list)
        ds_ky = [x for x in ds if (_to_int(x.get("NAMHOC")), _to_int(x.get("HOCKY"))) == (nam_moi, ky_moi)]
        tieu_de = f"📊 BẢNG ĐIỂM HỌC KỲ {ky_moi} ({nam_moi}-{nam_moi + 1})"
    else:
        nam_moi, ky_moi = 0, 0
        ds_ky = ds
        tieu_de = "📊 BẢNG ĐIỂM HIỆN TẠI"

    mons = {}
    for x in ds_ky:
        ma = str(x.get("DAOTAO_HOCPHAN_MA") or "").strip()
        ten = str(x.get(KEY_TEN_MON) or ma or "Môn học").strip()
        mons.setdefault((ma, ten), []).append(x)

    lines = [tieu_de, ""]
    for (ma, ten), items_mon in sorted(mons.items(), key=lambda kv: kv[0][1].lower()):
        head = f"📚 {ten}" + (f" ({ma})" if ma and ma not in ten else "")
        lines.append(head)
        info_chu = _lay_info_chu(map_chu, ma, nam_moi, ky_moi)
        lines.extend(_tom_tat_mon(items_mon, info_chu))
        lines.append("")

    return "\n".join(lines).strip()

ADMIN_CHAT_ID = str(TELE_CHAT_ID)
ADMIN_USER_ID = USER_ID
ADMIN_CHUONGTRINH_ID = CHUONGTRINH_ID
USERS_FILE = ROOT_DIR / "users.json"
_USER_LOCK = threading.RLock()
_KNOWN_USERS_LOCK = threading.Lock()
_KNOWN_USER_CIDS = set()
_BUSY_LOCK = threading.Lock()
_BUSY_USERS = set()


def _cap_nhat_known_users(cids):
    global _KNOWN_USER_CIDS
    with _KNOWN_USERS_LOCK:
        _KNOWN_USER_CIDS = {str(x) for x in cids}


def _user_da_dang_nhap_nhanh(cid):
    with _KNOWN_USERS_LOCK:
        return str(cid) in _KNOWN_USER_CIDS


def _doc_users():
    with _USER_LOCK:
        return _doc_json_an_toan(USERS_FILE, {})


def _luu_users(d):
    with _USER_LOCK:
        _ghi_json_an_toan(USERS_FILE, d, mode=0o600)


def _tat_ca_users():
    with _USER_LOCK:
        users = _doc_users()
        ds = {}
        if (ROOT_DIR / "acc.json").exists():
            adm_info = users.get(ADMIN_CHAT_ID) if isinstance(users.get(ADMIN_CHAT_ID), dict) else {}
            adm_uid = adm_info.get("user_id") or ADMIN_USER_ID
            adm_ct = adm_info.get("chuongtrinh_id") or (ADMIN_CHUONGTRINH_ID if adm_uid == ADMIN_USER_ID else "")
            if adm_ct == "__CHUONGTRINH_ID__":
                adm_ct = ""
            ds[ADMIN_CHAT_ID] = {
                "user_id": adm_uid,
                "chuongtrinh_id": adm_ct,
                "dir": ROOT_DIR,
            }
        for cid, info in users.items():
            cid = str(cid)
            if cid == ADMIN_CHAT_ID or not isinstance(info, dict):
                continue
            udir = ROOT_DIR / "users" / cid
            if (udir / "acc.json").exists() and info.get("user_id"):
                ds[cid] = {
                    "user_id": info["user_id"],
                    "chuongtrinh_id": info.get("chuongtrinh_id") or "",
                    "dir": udir,
                }
        _cap_nhat_known_users(ds.keys())
        return ds


def _gui_tele_rieng(chat_id, text, queue_on_fail=False):
    kb = _lay_keyboard(chat_id)
    ok_all = True
    for chunk in _chia_tin_nhan(text):
        try:
            with _TELE_SESSION.post(
                f"https://api.telegram.org/bot{TELE_TOKEN}/sendMessage",
                json={"chat_id": str(chat_id), "text": chunk, "reply_markup": kb, "disable_web_page_preview": True},
                timeout=(10, 15),
            ) as r:
                if not r.ok:
                    ok_all = False
                    logger.warning("Lỗi Telegram: %s", r.text)
                    if queue_on_fail and (r.status_code >= 500 or r.status_code == 429):
                        _them_hang_doi(chat_id, chunk)
        except Exception as e:
            ok_all = False
            logger.warning("Lỗi gửi Telegram: %s", e)
            if queue_on_fail:
                _them_hang_doi(chat_id, chunk)
    return ok_all


def _xoa_tin_nhan(chat_id, msg_id):
    if not msg_id:
        return
    try:
        with _TELE_SESSION.post(
            f"https://api.telegram.org/bot{TELE_TOKEN}/deleteMessage",
            json={"chat_id": str(chat_id), "message_id": msg_id},
            timeout=(5, 10),
        ):
            pass
    except Exception:
        pass


@contextmanager
def _chuyen_user(chat_id):
    global TELE_CHAT_ID, USER_ID, CHUONGTRINH_ID, USER_DIR
    with _USER_LOCK:
        ds = _tat_ca_users()
        u = ds.get(str(chat_id))
        if not u:
            raise RuntimeError("Chưa đăng nhập")
        udir = Path(u["dir"])
        old_user_dir = USER_DIR
        old_auth_base = auth_mod.BASE_DIR
        old_tkb_base = tkb_mod.BASE_DIR
        old_ct_base = caithien_mod.BASE_DIR
        old_cid, old_uid, old_ct = TELE_CHAT_ID, USER_ID, CHUONGTRINH_ID
        try:
            udir.mkdir(parents=True, exist_ok=True)
            USER_DIR = udir
            auth_mod.BASE_DIR = udir
            tkb_mod.BASE_DIR = udir
            caithien_mod.BASE_DIR = udir
            TELE_CHAT_ID = str(chat_id)
            USER_ID = u["user_id"]
            CHUONGTRINH_ID = u["chuongtrinh_id"]
            yield u
        finally:
            USER_DIR = old_user_dir
            auth_mod.BASE_DIR = old_auth_base
            tkb_mod.BASE_DIR = old_tkb_base
            caithien_mod.BASE_DIR = old_ct_base
            TELE_CHAT_ID, USER_ID, CHUONGTRINH_ID = old_cid, old_uid, old_ct


def lay_chuongtrinh_id(uid):
    act = "SV_ThongTin_MH/DSA4FSkuLyYVKC8CKTQuLyYVMygvKQkuIgPP"
    payload = {
        "action": act,
        "func": "pkg_congthongtin_hssv_thongtin.LayThongTinChuongTrinhHoc",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_ID,
        "strQLSV_NguoiHoc_Id": uid,
    }
    try:
        res = goi_api(act, payload)
        rows = res if isinstance(res, list) else (
            [x for v in res.values() if isinstance(v, list) for x in v] if isinstance(res, dict) else []
        )
        for r in rows:
            if not isinstance(r, dict):
                continue
            for k in ("DAOTAO_TOCHUCCHUONGTRINH_ID", "DAOTAO_CHUONGTRINH_ID", "ID"):
                val = str(r.get(k) or "").strip()
                if val:
                    return val
    except Exception as e:
        logger.warning("Lỗi lấy CHUONGTRINH_ID: %s", e)
    return ""


def _xu_ly_login(chat_id, username, password):
    global USER_DIR
    cid = str(chat_id)
    _gui_tele_rieng(cid, "⏳ Đang đăng nhập cổng HUNRE và lấy cookie riêng cho bạn...")
    try:
        with _USER_LOCK:
            udir = ROOT_DIR if cid == ADMIN_CHAT_ID else ROOT_DIR / "users" / cid
            udir.mkdir(parents=True, exist_ok=True)
            acc_path = udir / "acc.json"
            old_acc = None
            if acc_path.exists():
                with open(acc_path, "r", encoding="utf-8") as f:
                    old_acc = f.read()
            old_user_dir = USER_DIR
            old_auth_base = auth_mod.BASE_DIR
            old_tkb_base = tkb_mod.BASE_DIR
            old_ct_base = caithien_mod.BASE_DIR
            try:
                _ghi_json_an_toan(acc_path, {"username": username, "password": password}, mode=0o600)
                USER_DIR = udir
                auth_mod.BASE_DIR = udir
                tkb_mod.BASE_DIR = udir
                caithien_mod.BASE_DIR = udir
                auth_mod.dang_nhap_lai()
                uid_path = udir / "userid.txt"
                uid = ""
                if uid_path.exists():
                    with open(uid_path, "r", encoding="utf-8") as f:
                        uid = f.read().strip()
                if not uid:
                    raise RuntimeError("Không lấy được userId sau khi đăng nhập.")
                users = _doc_users()
                old_info = users.get(cid) if isinstance(users.get(cid), dict) else {}
                old_uid = old_info.get("user_id") or (ADMIN_USER_ID if cid == ADMIN_CHAT_ID else "")
                if old_uid and old_uid != uid:
                    for fname in (
                        FILE_DIEM, FILE_DIEM_CHU, FILE_LICHTHI, FILE_NHAC, FILE_HOCPHI,
                        "tkb_cu.json", "nhac_hoc.json", "nhac_tkb.json",
                        caithien_mod.FILE_CFG, caithien_mod.FILE_DOT_API,
                    ):
                        fpath = udir / fname
                        if fpath.exists():
                            try:
                                os.remove(fpath)
                            except OSError:
                                pass
                ct_moi = lay_chuongtrinh_id(uid)
                ct_cu = old_info.get("chuongtrinh_id", "") if old_uid == uid else ""
                if not ct_cu and cid == ADMIN_CHAT_ID and old_uid == uid:
                    ct_cu = ADMIN_CHUONGTRINH_ID
                users[cid] = {"user_id": uid, "chuongtrinh_id": ct_moi or ct_cu}
                _luu_users(users)
                with _KNOWN_USERS_LOCK:
                    _KNOWN_USER_CIDS.add(cid)
                _xoa_co_bao_mat_khau(udir)
                with _STATUS_LOCK:
                    _USER_STATUS[cid] = {"ok": True, "time": time.time(), "err": ""}
                _gui_tele_rieng(
                    cid,
                    "✅ Đăng nhập thành công! Bot đã lưu cookie riêng và tự động gia hạn cho bạn.\n"
                    "📌 Bạn có thể dùng các lệnh (/tkb, /lichthi, /diem, /gpa, /hocphi...) và nhận thông báo tự động.\n"
                    "🚪 Nhắn /logout bất cứ lúc nào để xóa tài khoản khỏi bot.",
                )
            except Exception as e:
                if old_acc is not None:
                    tmp = Path(f"{acc_path}.tmp")
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(old_acc)
                        f.flush()
                    os.replace(tmp, acc_path)
                elif acc_path.exists():
                    try:
                        os.remove(acc_path)
                    except OSError:
                        pass
                _gui_tele_rieng(cid, f"❌ Đăng nhập thất bại: {e}\nKiểm tra lại mã sinh viên và mật khẩu nhé.")
            finally:
                USER_DIR = old_user_dir
                auth_mod.BASE_DIR = old_auth_base
                tkb_mod.BASE_DIR = old_tkb_base
                caithien_mod.BASE_DIR = old_ct_base
    finally:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


def _xu_ly_logout(cid):
    try:
        with _USER_LOCK:
            users = _doc_users()
            users.pop(cid, None)
            _luu_users(users)
            with _KNOWN_USERS_LOCK:
                _KNOWN_USER_CIDS.discard(str(cid))
            with _STATUS_LOCK:
                _USER_STATUS.pop(cid, None)
            with _QR_LOCK:
                _QR_WATCH.pop(cid, None)
            if cid == ADMIN_CHAT_ID:
                for fname in (
                    "acc.json", "cookie.txt", "jwt.txt", "userid.txt",
                    FILE_DIEM, FILE_DIEM_CHU, FILE_LICHTHI, FILE_NHAC, FILE_HOCPHI,
                    "tkb_cu.json", "nhac_hoc.json", "nhac_tkb.json", "auth_alert.txt",
                    caithien_mod.FILE_CFG, caithien_mod.FILE_DOT_API,
                ):
                    fpath = ROOT_DIR / fname
                    if fpath.exists():
                        try:
                            os.remove(fpath)
                        except OSError:
                            pass
            else:
                shutil.rmtree(ROOT_DIR / "users" / cid, ignore_errors=True)
        _gui_tele_rieng(cid, "✅ Đã đăng xuất và xóa sạch dữ liệu tài khoản của bạn khỏi bot.")
    except Exception as e:
        _gui_tele_rieng(cid, f"❌ Lỗi đăng xuất: {e}")
    finally:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


def _chay_lenh_user(cid, text):
    try:
        with _chuyen_user(cid):
            xu_ly_lenh(text)
    except Exception as e:
        _gui_tele_rieng(cid, f"❌ Lỗi xử lý lệnh: {e}")
    finally:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


_WORKER_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bot-worker")


def _bat_dau_tac_vu_user(cid, target, args):
    with _BUSY_LOCK:
        if cid in _BUSY_USERS:
            _gui_tele_rieng(cid, "⏳ Đang xử lý yêu cầu trước đó, vui lòng chờ giây lát...")
            return
        _BUSY_USERS.add(cid)
    try:
        _WORKER_POOL.submit(target, *args)
    except Exception as e:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)
        logger.warning("Lỗi gửi tác vụ user %s vào worker pool: %s", cid, e)


BOT_START_TIME = time.time()
_LAST_CHECK_TIME = 0.0
_LAST_CHECK_OK = 0
_LAST_CHECK_ERR = 0
_STATUS_LOCK = threading.Lock()
_USER_STATUS = {}


def _fmt_uptime(sec):
    sec = max(0, int(sec))
    ngay, rem = divmod(sec, 86400)
    gio, rem = divmod(rem, 3600)
    phut = rem // 60
    if ngay > 0:
        return f"{ngay}d {gio}h {phut}m"
    if gio > 0:
        return f"{gio}h {phut}m"
    return f"{phut}m"


def _doc_cpu_proc_stat():
    def _read():
        with open("/proc/stat", "r", encoding="utf-8") as f:
            line = f.readline()
        parts = line.split()
        if not parts or parts[0] != "cpu" or len(parts) < 5:
            return None
        vals = [int(x) for x in parts[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return total, idle

    s1 = _read()
    if not s1:
        return None
    time.sleep(0.5)
    s2 = _read()
    if not s2:
        return None
    dt = s2[0] - s1[0]
    di = s2[1] - s1[1]
    if dt <= 0:
        return None
    return max(0.0, min(100.0, (dt - di) * 100.0 / dt))


def _doc_cpu():
    cpu_pct = None
    if psutil is not None:
        try:
            cpu_pct = float(psutil.cpu_percent(interval=0.5))
        except Exception:
            cpu_pct = None
    if cpu_pct is None:
        try:
            cpu_pct = _doc_cpu_proc_stat()
        except Exception:
            cpu_pct = None

    load1 = None
    try:
        load1 = float(os.getloadavg()[0])
    except Exception:
        try:
            with open("/proc/loadavg", "r", encoding="utf-8") as f:
                load1 = float(f.read().split()[0])
        except Exception:
            load1 = None
    return cpu_pct, load1


def _doc_ram():
    sys_ram = None
    bot_ram = None
    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
            used_mb = (vm.total - vm.available) / (1024.0 ** 2)
            total_mb = vm.total / (1024.0 ** 2)
            pct = int(round((vm.total - vm.available) * 100.0 / vm.total)) if vm.total else 0
            sys_ram = f"{used_mb:.0f}/{total_mb:.0f} MB ({pct}%)"
        except Exception:
            sys_ram = None
        try:
            rss_mb = psutil.Process().memory_info().rss / (1024.0 ** 2)
            bot_ram = f"{rss_mb:.1f} MB"
        except Exception:
            bot_ram = None

    if sys_ram is None:
        try:
            mem = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2:
                        mem[parts[0].rstrip(":")] = int(parts[1])
            total_kb = mem.get("MemTotal", 0)
            avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0) + mem.get("Buffers", 0) + mem.get("Cached", 0))
            if total_kb > 0:
                used_mb = (total_kb - avail_kb) / 1024.0
                total_mb = total_kb / 1024.0
                pct = int(round((total_kb - avail_kb) * 100.0 / total_kb))
                sys_ram = f"{used_mb:.0f}/{total_mb:.0f} MB ({pct}%)"
        except Exception:
            pass

    if bot_ram is None:
        try:
            with open("/proc/self/status", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        kb = int(line.split()[1])
                        bot_ram = f"{kb / 1024.0:.1f} MB"
                        break
        except Exception:
            pass
    return sys_ram, bot_ram


def _kiem_tra_mang_hunre():
    t0 = time.time()
    try:
        with _HUNRE_SESSION.get("https://student.hunre.edu.vn/congthongtin/login.aspx", timeout=(4, 6)) as r:
            ms = int((time.time() - t0) * 1000)
            if r.ok:
                return f"🟢 OK ({ms} ms)"
            return f"🟡 HTTP {r.status_code} ({ms} ms)"
    except Exception as e:
        return f"🔴 Lỗi ({type(e).__name__})"


def _lay_thong_tin_may_chu():
    lines = ["🖥 GIÁM SÁT MÁY CHỦ VPS", ""]
    lines.append(f"⏱ Uptime bot: {_fmt_uptime(time.time() - BOT_START_TIME)} (PID {os.getpid()})")

    cpu_pct, load1 = _doc_cpu()
    if cpu_pct is not None and load1 is not None:
        lines.append(f"⚡ CPU: {cpu_pct:.1f}% | Load: {load1:.2f}")
    elif cpu_pct is not None:
        lines.append(f"⚡ CPU: {cpu_pct:.1f}%")
    elif load1 is not None:
        lines.append(f"⚡ Load: {load1:.2f}")
    else:
        lines.append("⚡ CPU: Không đọc được")

    sys_ram, bot_ram = _doc_ram()
    if sys_ram:
        ram_line = f"🧠 RAM VPS: {sys_ram}"
        if bot_ram:
            ram_line += f" | Bot: {bot_ram}"
        lines.append(ram_line)
    elif bot_ram:
        lines.append(f"🧠 RAM bot: {bot_ram}")

    try:
        if psutil is not None:
            du = psutil.disk_usage("/")
        else:
            du = shutil.disk_usage("/")
        free_gb = du.free / (1024 ** 3)
        total_gb = du.total / (1024 ** 3)
        used_pct = int(round(du.used * 100.0 / du.total)) if du.total else 0
        lines.append(f"💾 Ổ đĩa (/): còn {free_gb:.1f}/{total_gb:.1f} GB (đã dùng {used_pct}%)")
    except Exception:
        pass

    lines.append(f"⚙️ Luồng đang chạy: {threading.active_count()}")
    lines.append(f"🌐 Cổng HUNRE: {_kiem_tra_mang_hunre()}")
    yt_txt = "Đang bật" if _trong_gio_yen_tinh() else "Ngoài giờ"
    lines.append(f"🌙 Yên tĩnh: {GIO_YEN_TINH_BAT_DAU:02d}h–{GIO_YEN_TINH_KET_THUC:02d}h ({yt_txt})")
    bt = _doc_bao_tri()
    if bt:
        bt_ly_do = f" — {bt['reason']}" if bt.get("reason") else ""
        lines.append(f"🛠 Bảo trì: Đang BẬT{bt_ly_do}")
    lines.append("")

    ds_users = _tat_ca_users()
    lines.append(f"👥 User hoạt động: {len(ds_users)}")
    if _LAST_CHECK_TIME > 0:
        cach_day = int((time.time() - _LAST_CHECK_TIME) // 60)
        gio_check = from_ts_vn(_LAST_CHECK_TIME).strftime("%H:%M:%S")
        lines.append(f"🔄 Canh API gần nhất: {gio_check} ({cach_day} phút trước | OK: {_LAST_CHECK_OK}, Lỗi: {_LAST_CHECK_ERR})")
    else:
        lines.append("🔄 Canh API gần nhất: Chưa chạy chu kỳ đầu")

    if LOG_FILE.exists():
        try:
            kb = LOG_FILE.stat().st_size / 1024.0
            lines.append(f"📄 File log: {kb:.1f} KB")
        except OSError:
            pass

    return "\n".join(lines)


def _xu_ly_may_chu(cid):
    try:
        _gui_tele_rieng(cid, _lay_thong_tin_may_chu())
    except Exception as e:
        _gui_tele_rieng(cid, f"❌ Lỗi đọc trạng thái máy chủ: {e}")
    finally:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


def _la_loi_dang_nhap(err_text):
    s = str(err_text or "").lower()
    return ("dang nhap that bai" in s) or ("thieu .auth" in s)


def _xoa_co_bao_mat_khau(udir):
    p = Path(udir) / "auth_alert.txt"
    if p.exists():
        try:
            os.remove(p)
        except OSError:
            pass


def _bao_loi_mat_khau_neu_can(cid, udir, err_text):
    if not _la_loi_dang_nhap(err_text):
        return
    p = Path(udir) / "auth_alert.txt"
    now_ts = time.time()
    last_ts = 0.0
    if p.exists():
        try:
            with open(p, "r", encoding="utf-8") as f:
                last_ts = float(f.read().strip() or 0)
        except Exception:
            last_ts = 0.0
    if now_ts - last_ts < 24 * 3600:
        return
    try:
        tmp = Path(f"{p}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(str(now_ts))
            f.flush()
        os.replace(tmp, p)
    except OSError:
        pass
    _gui_tele_rieng(
        cid,
        "⚠️ Bot không đăng nhập được cổng HUNRE cho tài khoản của bạn.\n"
        "Nếu bạn mới đổi mật khẩu cổng trường, vui lòng cập nhật lại bằng lệnh:\n"
        "/login <mã_sv> <mật_khẩu_mới>\n"
        "(Bot sẽ tự xóa tin nhắn chứa mật khẩu ngay lập tức)",
    )


def _lay_danh_sach_users():
    ds = _tat_ca_users()
    if not ds:
        return "👥 Hiện chưa có user nào đăng nhập."
    with _STATUS_LOCK:
        status_snap = dict(_USER_STATUS)
    lines = [f"👥 DANH SÁCH USER ĐANG DÙNG ({len(ds)})", ""]
    for i, (cid, u) in enumerate(ds.items(), 1):
        acc = _doc_json_an_toan(Path(u["dir"]) / "acc.json", {})
        msv = str(acc.get("username") or "?").strip()
        tag = " [Admin]" if cid == ADMIN_CHAT_ID else ""
        st = status_snap.get(cid)
        if not st:
            st_str = "⚪ Chưa check"
        elif st.get("ok"):
            gio = from_ts_vn(st["time"]).strftime("%H:%M")
            st_str = f"🟢 OK ({gio})"
        else:
            gio = from_ts_vn(st["time"]).strftime("%H:%M")
            err = str(st.get("err") or "Lỗi")[:60]
            st_str = f"🔴 Lỗi ({gio}): {err}"
        lines.append(f"{i}. {msv}{tag} | ID: {cid}")
        lines.append(f"   {st_str}")
    return "\n".join(lines)


def _xu_ly_users(cid):
    try:
        _gui_tele_rieng(cid, _lay_danh_sach_users())
    except Exception as e:
        _gui_tele_rieng(cid, f"❌ Lỗi lấy danh sách user: {e}")
    finally:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


BAOTRI_FILE = ROOT_DIR / "baotri.json"
_BAOTRI_LOCK = threading.Lock()


def _doc_bao_tri():
    with _BAOTRI_LOCK:
        d = _doc_json_an_toan(BAOTRI_FILE, {})
        if isinstance(d, dict) and d.get("active"):
            return d
        return {}


def _dang_bao_tri():
    return bool(_doc_bao_tri())


def _luu_bao_tri(active, reason=""):
    with _BAOTRI_LOCK:
        if active:
            cu = _doc_json_an_toan(BAOTRI_FILE, {})
            since = float(cu.get("since") or time.time()) if isinstance(cu, dict) and cu.get("active") else time.time()
            data = {"active": True, "reason": str(reason or "").strip(), "since": since}
            _ghi_json_an_toan(BAOTRI_FILE, data, mode=0o600)
        else:
            if BAOTRI_FILE.exists():
                try:
                    os.remove(BAOTRI_FILE)
                except OSError:
                    pass


def _tin_bao_tri_tu_dong(st=None):
    st = st if isinstance(st, dict) else _doc_bao_tri()
    ly_do = str(st.get("reason") or "").strip()
    lines = ["🛠 Bot HUNRE hiện đang tạm bảo trì."]
    if ly_do:
        lines.append(f"📝 Nội dung: {ly_do}")
    lines.append("⏳ Vui lòng chờ thông báo khi bot hoạt động trở lại nhé!")
    return "\n".join(lines)


def _gui_hang_loat(ds_cid, text):
    ok_cnt = 0
    fail_cnt = 0
    total = len(ds_cid)
    for i, u_cid in enumerate(ds_cid):
        if _gui_tele_rieng(u_cid, text, queue_on_fail=True):
            ok_cnt += 1
        else:
            fail_cnt += 1
        if total > 1 and i < total - 1:
            time.sleep(0.05)
    return ok_cnt, fail_cnt


def _xu_ly_bao_tri(cid, text):
    try:
        parts = text.split(maxsplit=1)
        arg_raw = parts[1].strip() if len(parts) > 1 else ""
        arg_norm = " ".join(_bo_dau_vn(arg_raw).lower().split())

        if (
            arg_norm in ("xong", "off", "tat", "mo", "het", "end", "stop")
            or arg_norm.startswith("xong ")
            or arg_norm.startswith("off ")
        ):
            note = ""
            if arg_norm.startswith("xong ") or arg_norm.startswith("off "):
                note = arg_raw.split(maxsplit=1)[1].strip()
            st = _doc_bao_tri()
            if not st:
                _gui_tele_rieng(cid, "ℹ️ Bot hiện không ở chế độ bảo trì.")
                return
            downtime = _fmt_uptime(time.time() - float(st.get("since") or time.time()))
            _luu_bao_tri(False)
            msg_lines = ["✅ BOT HUNRE ĐÃ HOẠT ĐỘNG TRỞ LẠI!", "", "Quá trình bảo trì đã hoàn tất."]
            if note:
                msg_lines.append(f"📝 Ghi chú: {note}")
            msg_lines.append("Bạn có thể sử dụng bot bình thường trở lại nhé!")
            msg_user = "\n".join(msg_lines)
            ds_khac = [u for u in _tat_ca_users().keys() if u != ADMIN_CHAT_ID]
            if ds_khac:
                ok_cnt, fail_cnt = _gui_hang_loat(ds_khac, msg_user)
                _gui_tele_rieng(
                    cid,
                    f"✅ Đã TẮT chế độ bảo trì (gián đoạn ~{downtime}).\n"
                    f"📨 Đã báo hoạt động lại: {ok_cnt}/{len(ds_khac)} user"
                    + (f" (lỗi: {fail_cnt})" if fail_cnt else ""),
                )
            else:
                _gui_tele_rieng(
                    cid,
                    f"✅ Đã TẮT chế độ bảo trì (gián đoạn ~{downtime}).\n"
                    "ℹ️ Hiện chưa có user nào khác ngoài Admin.",
                )
            return

        if arg_norm in ("status", "trangthai", "xem") or (arg_raw == "" and _dang_bao_tri()):
            st = _doc_bao_tri()
            if not st:
                _gui_tele_rieng(
                    cid,
                    "🟢 Chế độ bảo trì hiện đang TẮT.\n"
                    "• /baotri [lý do] — Bật bảo trì & thông báo mọi người\n"
                    "• /baotri xong — Tắt bảo trì & báo hoạt động lại",
                )
            else:
                since_ts = float(st.get("since") or time.time())
                since_str = from_ts_vn(since_ts).strftime("%H:%M")
                dur = _fmt_uptime(time.time() - since_ts)
                ly_do = str(st.get("reason") or "").strip()
                lines = [f"🛠 Chế độ bảo trì đang BẬT (từ {since_str}, khoảng {dur})."]
                if ly_do:
                    lines.append(f"📝 Nội dung: {ly_do}")
                lines.append("• /baotri xong — Tắt bảo trì & báo hoạt động lại")
                lines.append("• /baotri <ghi chú mới> — Cập nhật nội dung & gửi lại thông báo")
                _gui_tele_rieng(cid, "\n".join(lines))
            return

        da_bat = _dang_bao_tri()
        _luu_bao_tri(True, reason=arg_raw)
        msg_lines = ["🛠 THÔNG BÁO BẢO TRÌ BOT HUNRE", "", "Bot tạm dừng để bảo trì/nâng cấp hệ thống."]
        if arg_raw:
            msg_lines.append(f"📝 Nội dung: {arg_raw}")
        msg_lines.extend(["", "⏳ Khi nào hoạt động trở lại bot sẽ nhắn báo ngay cho bạn nhé!"])
        msg_user = "\n".join(msg_lines)
        ds_khac = [u for u in _tat_ca_users().keys() if u != ADMIN_CHAT_ID]
        if ds_khac:
            ok_cnt, fail_cnt = _gui_hang_loat(ds_khac, msg_user)
            tieu_de = "Đã cập nhật thông báo bảo trì" if da_bat else "Đã BẬT chế độ bảo trì"
            _gui_tele_rieng(
                cid,
                f"🛠 {tieu_de}.\n"
                f"📨 Đã gửi thông báo: {ok_cnt}/{len(ds_khac)} user"
                + (f" (lỗi: {fail_cnt})" if fail_cnt else "")
                + "\n\n💡 User khác sẽ tạm nhận thông báo bảo trì; riêng Admin vẫn dùng mọi lệnh bình thường.\n"
                "👉 Xong việc gõ /baotri xong để mở lại bot.",
            )
        else:
            _gui_tele_rieng(
                cid,
                f"🛠 {'Đã cập nhật' if da_bat else 'Đã BẬT'} chế độ bảo trì.\n"
                "ℹ️ Hiện chưa có user nào khác ngoài Admin để gửi thông báo.\n"
                "👉 Xong việc gõ /baotri xong để mở lại bot.",
            )
    except Exception as e:
        _gui_tele_rieng(cid, f"❌ Lỗi xử lý chế độ bảo trì: {e}")
    finally:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


RESTART_MARKER = ROOT_DIR / ".restart_cid"


def _xu_ly_restart(cid, next_offset=None):
    try:
        if next_offset:
            try:
                with _TELE_SESSION.get(
                    f"https://api.telegram.org/bot{TELE_TOKEN}/getUpdates",
                    params={"offset": next_offset, "timeout": 0},
                    timeout=(5, 5),
                ):
                    pass
            except Exception:
                pass
        for fname in (Path(__file__).name, "auth_mod.py", "tkb_mod.py", "caithien_mod.py"):
            fpath = ROOT_DIR / fname
            if fpath.exists():
                try:
                    py_compile.compile(str(fpath), doraise=True)
                except Exception as ce:
                    _gui_tele_rieng(cid, f"❌ Hủy restart vì lỗi cú pháp ở {fname}:\n{ce}")
                    with _BUSY_LOCK:
                        _BUSY_USERS.discard(cid)
                    return
        _gui_tele_rieng(cid, "🔄 Đang khởi động lại bot...")
        try:
            with open(RESTART_MARKER, "w", encoding="utf-8") as f:
                f.write(str(cid))
        except OSError:
            pass
        time.sleep(0.5)
        with _USER_LOCK:
            os.chdir(str(ROOT_DIR))
            for sess in (_TELE_SESSION, _HUNRE_SESSION):
                try:
                    sess.close()
                except Exception:
                    pass
            sys.stdout.flush()
            sys.stderr.flush()
            _nha_khoa_tien_trinh()
            logging.shutdown()
            script_path = str(ROOT_DIR / Path(__file__).name)
            os.execv(sys.executable, [sys.executable, "-u", script_path])
    except Exception as e:
        try:
            if RESTART_MARKER.exists():
                os.remove(RESTART_MARKER)
        except OSError:
            pass
        _gui_tele_rieng(cid, f"❌ Lỗi khởi động lại bot: {e}")
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


def _dong_bo_menu_lenh():
    user_cmds = [
        {"command": "tkb", "description": "TKB hôm nay & ngày mai"},
        {"command": "tkbtuan", "description": "TKB tuần này"},
        {"command": "tkbsau", "description": "TKB tuần sau"},
        {"command": "lichthi", "description": "Các môn sắp thi (có SBD)"},
        {"command": "diem", "description": "Điểm học kỳ hiện tại (KT1, KT2, Thi, chữ)"},
        {"command": "gpa", "description": "Xem GPA kỳ & tích lũy"},
        {"command": "caithien", "description": "Đề xuất môn học lại / cải thiện & học phí 1,5x"},
        {"command": "dongia", "description": "Xem/cài đơn giá 1 tín chỉ thường"},
        {"command": "dotdk", "description": "Kiểm tra đợt đăng ký học / nguyện vọng"},
        {"command": "canhdk", "description": "Bật/tắt tự canh đợt đăng ký học (mặc định tắt)"},
        {"command": "hocphi", "description": "Xem công nợ học phí"},
        {"command": "thanhtoan", "description": "Tạo mã QR thanh toán BIDV"},
        {"command": "login", "description": "Đăng nhập tài khoản sinh viên"},
        {"command": "logout", "description": "Đăng xuất khỏi bot"},
        {"command": "clear", "description": "Xóa tin nhắn gần đây"},
        {"command": "help", "description": "Xem hướng dẫn lệnh"},
    ]
    admin_cmds = user_cmds + [
        {"command": "may", "description": "Giám sát máy chủ VPS (Admin)"},
        {"command": "users", "description": "Danh sách user & trạng thái check (Admin)"},
        {"command": "baotri", "description": "Bật/tắt & thông báo bảo trì bot (Admin)"},
        {"command": "restart", "description": "Khởi động lại bot từ xa (Admin)"},
    ]
    try:
        with _TELE_SESSION.post(
            f"https://api.telegram.org/bot{TELE_TOKEN}/setMyCommands",
            json={"commands": user_cmds, "scope": {"type": "default"}},
            timeout=(10, 15),
        ):
            pass
        with _TELE_SESSION.post(
            f"https://api.telegram.org/bot{TELE_TOKEN}/setMyCommands",
            json={"commands": admin_cmds, "scope": {"type": "chat", "chat_id": int(ADMIN_CHAT_ID)}},
            timeout=(10, 15),
        ):
            pass
    except Exception as e:
        logger.warning("Lỗi đồng bộ menu lệnh Telegram: %s", e)


def _xu_ly_clear(cid, msg_id, so_luong):
    try:
        ids = list(range(msg_id, max(0, msg_id - so_luong), -1))
        try:
            with _TELE_SESSION.post(
                f"https://api.telegram.org/bot{TELE_TOKEN}/deleteMessages",
                json={"chat_id": cid, "message_ids": ids},
                timeout=(10, 15),
            ):
                pass
        except Exception:
            pass
        _gui_tele_rieng(cid, "🧹 Đã dọn tin nhắn.")
    finally:
        with _BUSY_LOCK:
            _BUSY_USERS.discard(cid)


def lang_nghe_telegram():
    offset = 0
    backoff = 0
    consecutive_net_err = 0
    poll_session = _tao_session(pool_size=2)
    try:
        try:
            with poll_session.get(f"https://api.telegram.org/bot{TELE_TOKEN}/getUpdates", timeout=(10, 15)) as resp:
                if resp.ok:
                    r = resp.json()
                    if isinstance(r, dict) and r.get("ok") and r.get("result"):
                        offset = r["result"][-1]["update_id"] + 1
        except Exception:
            pass
        while not _STOP_EVENT.is_set():
            try:
                with poll_session.get(
                    f"https://api.telegram.org/bot{TELE_TOKEN}/getUpdates",
                    params={"offset": offset, "timeout": 25},
                    timeout=(10, 35),
                ) as resp:
                    if not resp.ok:
                        logger.warning("Lỗi HTTP getUpdates Telegram: %s", resp.status_code)
                        backoff = min(30, max(5, backoff * 2))
                        _STOP_EVENT.wait(backoff)
                        continue
                    try:
                        r = resp.json()
                    except ValueError as je:
                        logger.warning("Phản hồi JSON getUpdates không hợp lệ: %s", je)
                        backoff = min(30, max(5, backoff * 2))
                        _STOP_EVENT.wait(backoff)
                        continue
                if not isinstance(r, dict) or not r.get("ok"):
                    logger.warning("Lỗi getUpdates Telegram: %s", r)
                    backoff = min(30, max(5, backoff * 2))
                    _STOP_EVENT.wait(backoff)
                    continue
                backoff = 0
                consecutive_net_err = 0
                for u in r.get("result", []):
                    offset = u["update_id"] + 1
                    msg = u.get("message", {})
                    chat_info = msg.get("chat") or {}
                    if chat_info.get("type") != "private":
                        continue
                    cid = str(chat_info.get("id") or "")
                    msg_id = msg.get("message_id")
                    text = (msg.get("text") or "").strip()
                    if not cid or not text:
                        continue
                    text = NUT_LENH.get(text, text)
                    cmd_head = text.split()[0].split("@")[0].lower()

                    if cid == ADMIN_CHAT_ID:
                        if cmd_head == "/may":
                            _bat_dau_tac_vu_user(cid, _xu_ly_may_chu, (cid,))
                            continue
                        if cmd_head == "/users":
                            _bat_dau_tac_vu_user(cid, _xu_ly_users, (cid,))
                            continue
                        if cmd_head == "/baotri":
                            _bat_dau_tac_vu_user(cid, _xu_ly_bao_tri, (cid, text))
                            continue
                        if cmd_head == "/restart":
                            _bat_dau_tac_vu_user(cid, _xu_ly_restart, (cid, offset))
                            continue

                    if cid != ADMIN_CHAT_ID and _dang_bao_tri():
                        if cmd_head == "/login":
                            _xoa_tin_nhan(cid, msg_id)
                        if cmd_head != "/clear":
                            _gui_tele_rieng(cid, _tin_bao_tri_tu_dong())
                            continue

                    if cmd_head == "/login":
                        _xoa_tin_nhan(cid, msg_id)
                        parts = text.split(maxsplit=2)
                        if len(parts) < 3:
                            _gui_tele_rieng(
                                cid,
                                "🔐 Cách đăng nhập:\n/login <mã_sv> <mật_khẩu>\n(Bot sẽ tự xóa tin nhắn chứa mật khẩu ngay lập tức)",
                            )
                        else:
                            _bat_dau_tac_vu_user(cid, _xu_ly_login, (cid, parts[1].strip(), parts[2].strip()))
                        continue

                    if cmd_head == "/clear":
                        parts = text.split()
                        try:
                            so_luong = min(100, max(1, int(parts[1]))) if len(parts) > 1 else 50
                        except ValueError:
                            so_luong = 50
                        if msg_id:
                            _bat_dau_tac_vu_user(cid, _xu_ly_clear, (cid, msg_id, so_luong))
                        continue

                    if cmd_head == "/logout":
                        _bat_dau_tac_vu_user(cid, _xu_ly_logout, (cid,))
                        continue

                    if not _user_da_dang_nhap_nhanh(cid):
                        _gui_tele_rieng(
                            cid,
                            "👋 Chào bạn! Để dùng bot HUNRE, hãy đăng nhập tài khoản sinh viên của bạn:\n"
                            "/login <mã_sv> <mật_khẩu>\n"
                            "(Bot tự xóa tin nhắn chứa mật khẩu ngay sau khi nhận)",
                        )
                        continue

                    if text.startswith("/"):
                        _bat_dau_tac_vu_user(cid, _chay_lenh_user, (cid, text))
                    else:
                        lenh_tu_nhien = _doan_lenh_tu_nhien(text, is_admin=(cid == ADMIN_CHAT_ID))
                        if lenh_tu_nhien == "/may":
                            _bat_dau_tac_vu_user(cid, _xu_ly_may_chu, (cid,))
                        elif lenh_tu_nhien == "/users":
                            _bat_dau_tac_vu_user(cid, _xu_ly_users, (cid,))
                        elif lenh_tu_nhien:
                            _bat_dau_tac_vu_user(cid, _chay_lenh_user, (cid, lenh_tu_nhien))
            except requests.RequestException as e:
                consecutive_net_err += 1
                backoff = min(30, max(5, backoff * 2))
                logger.warning("Lỗi mạng/timeout polling Telegram (lần %s, thử lại sau %ss): %s", consecutive_net_err, backoff, e)
                if consecutive_net_err >= 3:
                    try:
                        poll_session.close()
                    except Exception:
                        pass
                    poll_session = _tao_session(pool_size=2)
                    consecutive_net_err = 0
                _STOP_EVENT.wait(backoff)
            except Exception as e:
                backoff = min(30, max(5, backoff * 2))
                logger.warning("Lỗi polling Telegram (thử lại sau %ss): %s", backoff, e)
                _STOP_EVENT.wait(backoff)
    finally:
        try:
            poll_session.close()
        except Exception:
            pass


def _bao_da_restart_neu_co():
    if not RESTART_MARKER.exists():
        return
    try:
        with open(RESTART_MARKER, "r", encoding="utf-8") as f:
            rcid = f.read().strip()
        os.remove(RESTART_MARKER)
        if rcid:
            msg_rs = f"✅ Bot đã khởi động lại thành công! (PID {os.getpid()})"
            if _dang_bao_tri():
                msg_rs += "\n🛠 Lưu ý: chế độ bảo trì vẫn đang BẬT. Gõ /baotri xong khi sẵn sàng mở lại bot."
            _gui_tele_rieng(rcid, msg_rs)
    except Exception as e:
        logger.warning("Lỗi gửi thông báo sau restart: %s", e)


def _doan_lenh_tu_nhien(text, is_admin=False):
    s = " ".join(_bo_dau_vn(text).lower().split())
    if not s or len(s) > 80:
        return None
    rules = [
        (("mai hoc gi", "hom nay hoc gi", "tkb hom nay", "lich hoc hom nay", "lich hoc mai", "co hoc khong", "hom nay co hoc", "mai co hoc", "lich mai", "lich hom nay"), "/tkb"),
        (("tuan sau",), "/tkbsau"),
        (("tuan nay", "lich hoc", "tkb"), "/tkbtuan"),
        (("lich thi", "khi nao thi", "bao gio thi", "sap thi", "mon thi", "co thi khong", "phong thi", "sbd"), "/lichthi"),
        (("bat canh", "mo canh", "bat thong bao dang ky"), "/canhdk on"),
        (("tat canh", "ngung canh", "tat thong bao dang ky"), "/canhdk off"),
        (("canh dk", "canh dang ky", "thong bao dang ky"), "/canhdk"),
        (("don gia", "gia tin chi", "1 tin chi bao nhieu"), "/dongia"),
        (("dot dang ky", "ky dang ky", "mo lop hoc lai", "dang ky hoc lai", "nguyen vong"), "/dotdk"),
        (("cai thien", "hoc lai", "mon nao nen hoc", "keo gpa", "nang gpa", "hoc phi hoc lai", "hoc lai bao nhieu"), "/caithien"),
        (("gpa", "diem trung binh", "diem tich luy", "tich luy", "diem tb"), "/gpa"),
        (("bang diem", "diem ra chua", "co diem chua", "xem diem", "diem ky", "ket qua hoc tap", "diem mon"), "/diem"),
        (("thanh toan", "ma qr", "chuyen khoan", "dong tien", "nop tien", "dong hoc phi", "nop hoc phi", "lay qr"), "/thanhtoan"),
        (("hoc phi", "no bao nhieu", "cong no", "con no", "phai nop", "no tien"), "/hocphi"),
        (("huong dan", "tro giup", "cach dung", "dung sao"), "/help"),
    ]
    if is_admin:
        rules.extend([
            (("may chu", "vps", "cpu", "ram may", "kiem tra may"), "/may"),
            (("danh sach user", "nguoi dung", "ai dang dung"), "/users"),
        ])
    for keywords, cmd in rules:
        if any(kw in s for kw in keywords):
            return cmd
    return None


def _tong_hoc_phi_hien_luu():
    data = _doc_json_an_toan(_user_path(FILE_HOCPHI), {})
    tong = 0.0
    for v in data.values():
        if isinstance(v, dict):
            tong += float(v.get("tien") or 0)
        else:
            try:
                tong += float(v or 0)
            except (ValueError, TypeError):
                pass
    return tong


BOT_LOCK_FILE = ROOT_DIR / ".bot.lock"
_BOT_LOCK_FH = None
_STOP_EVENT = threading.Event()


def _xu_ly_tin_hieu_dung(signum, frame):
    logger.info("Nhận tín hiệu dừng (%s), đang tắt bot an toàn...", signum)
    _STOP_EVENT.set()


def _don_bo_nho_tam(active_cids):
    active_set = {str(x) for x in active_cids}
    now_ts = time.time()
    with _STATUS_LOCK:
        stale_status = [k for k in list(_USER_STATUS.keys()) if k not in active_set]
        for k in stale_status:
            _USER_STATUS.pop(k, None)
    with _QR_LOCK:
        stale_qr = [k for k, han in list(_QR_WATCH.items()) if k not in active_set or now_ts > han]
        for k in stale_qr:
            _QR_WATCH.pop(k, None)


def _giu_khoa_tien_trinh():
    global _BOT_LOCK_FH
    try:
        import fcntl
    except ImportError:
        return True
    fh = open(BOT_LOCK_FILE, "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            fh.seek(0)
            old_pid = fh.read().strip()
        except Exception:
            old_pid = "?"
        fh.close()
        logger.warning("[Lock] Bot đang chạy rồi (PID %s), hủy khởi động bản trùng!", old_pid)
        return False
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    _BOT_LOCK_FH = fh
    return True


def _nha_khoa_tien_trinh():
    global _BOT_LOCK_FH
    if _BOT_LOCK_FH is not None:
        try:
            _BOT_LOCK_FH.close()
        except Exception:
            pass
        _BOT_LOCK_FH = None


if __name__ == "__main__":
    if not _giu_khoa_tien_trinh():
        sys.exit(0)
    signal.signal(signal.SIGTERM, _xu_ly_tin_hieu_dung)
    signal.signal(signal.SIGINT, _xu_ly_tin_hieu_dung)
    _tat_ca_users()
    logger.info("Bắt đầu canh Điểm + Lịch thi + TKB (Đa người dùng) + Nghe lệnh Telegram trên VPS...")
    threading.Thread(target=_bao_da_restart_neu_co, daemon=True).start()
    threading.Thread(target=_dong_bo_menu_lenh, daemon=True).start()
    poll_thread = threading.Thread(target=lang_nghe_telegram, name="tele-poll", daemon=True)
    poll_thread.start()
    lan_check_api = 0.0
    loi_cong_lien_tiep = 0
    da_bao_cong_sap = False
    cong_sap_tu = 0.0
    try:
        while not _STOP_EVENT.is_set():
            try:
                if not poll_thread.is_alive() and not _STOP_EVENT.is_set():
                    logger.warning("Luồng polling Telegram đã dừng, đang khởi động lại...")
                    poll_thread = threading.Thread(target=lang_nghe_telegram, name="tele-poll", daemon=True)
                    poll_thread.start()
                _xa_hang_doi()
                if not _dang_bao_tri():
                    now_ts = time.time()
                    den_gio_api = (now_ts - lan_check_api >= PHUT_CHECK_API * 60)
                    ds_users = list(_tat_ca_users().keys())
                    _don_bo_nho_tam(ds_users)
                    ok_cnt, err_cnt = 0, 0
                    loi_khong_phai_mk = False
                    for cid in ds_users:
                        if _STOP_EVENT.is_set():
                            break
                        try:
                            with _chuyen_user(cid) as u_info:
                                if den_gio_api:
                                    if not CHUONGTRINH_ID or CHUONGTRINH_ID == "__CHUONGTRINH_ID__":
                                        _lay_ctdt_hoac_cap_nhat()
                                    kq_log = []
                                    ds_loi = []
                                    for ten, fn in [
                                        ("Điểm", kiem_tra_diem),
                                        ("Lịch thi", kiem_tra_lichthi),
                                        ("TKB", lambda: tkb_mod.kiem_tra_tkb(goi_api, USER_ID, thong_bao)),
                                        ("Học phí", kiem_tra_hoc_phi),
                                        ("ĐK Học", _kiem_tra_dot_dk_user),
                                    ]:
                                        try:
                                            res_str = str(fn())
                                            kq_log.append(res_str)
                                            if res_str.lower().startswith(("học phí lỗi:", "đk học lỗi:")):
                                                ds_loi.append(res_str)
                                        except Exception as e:
                                            err_str = f"{ten} lỗi: {e}"
                                            ds_loi.append(err_str)
                                            kq_log.append(err_str)
                                    if ds_loi:
                                        err_cnt += 1
                                        err_tom_tat = ds_loi[0]
                                        with _STATUS_LOCK:
                                            _USER_STATUS[cid] = {"ok": False, "time": time.time(), "err": err_tom_tat}
                                        co_loi_mk = False
                                        for msg_loi in ds_loi:
                                            if _la_loi_dang_nhap(msg_loi):
                                                co_loi_mk = True
                                                _bao_loi_mat_khau_neu_can(cid, u_info["dir"], msg_loi)
                                                break
                                        if not co_loi_mk:
                                            loi_khong_phai_mk = True
                                    else:
                                        ok_cnt += 1
                                        with _STATUS_LOCK:
                                            _USER_STATUS[cid] = {"ok": True, "time": time.time(), "err": ""}
                                        _xoa_co_bao_mat_khau(u_info["dir"])
                                    logger.info("User %s | %s", cid, " | ".join(kq_log))
                                else:
                                    with _QR_LOCK:
                                        han_qr = _QR_WATCH.get(cid, 0)
                                        if han_qr and now_ts > han_qr:
                                            _QR_WATCH.pop(cid, None)
                                            han_qr = 0
                                    if han_qr > now_ts:
                                        try:
                                            cu_tong = _tong_hoc_phi_hien_luu()
                                            kiem_tra_hoc_phi()
                                            moi_tong = _tong_hoc_phi_hien_luu()
                                            if moi_tong < cu_tong or moi_tong <= 0:
                                                with _QR_LOCK:
                                                    _QR_WATCH.pop(cid, None)
                                        except Exception as e:
                                            logger.warning("Lỗi check nhanh QR user %s: %s", cid, e)
                                try:
                                    kiem_tra_nhac_thi()
                                except Exception as e:
                                    logger.warning("Lỗi nhắc thi user %s: %s", cid, e)
                                try:
                                    tkb_mod.kiem_tra_nhac_tkb(lambda m: gui_telegram(m, queue_on_fail=True), thong_bao)
                                except Exception as e:
                                    logger.warning("Lỗi nhắc TKB user %s: %s", cid, e)
                        except Exception as e:
                            if den_gio_api:
                                err_cnt += 1
                                if not _la_loi_dang_nhap(e):
                                    loi_khong_phai_mk = True
                                with _STATUS_LOCK:
                                    _USER_STATUS[cid] = {"ok": False, "time": time.time(), "err": str(e)}
                            logger.warning("Lỗi user %s: %s", cid, e)
                    if den_gio_api:
                        lan_check_api = time.time()
                        _LAST_CHECK_TIME = lan_check_api
                        _LAST_CHECK_OK = ok_cnt
                        _LAST_CHECK_ERR = err_cnt
                        if ok_cnt == 0 and err_cnt > 0 and loi_khong_phai_mk:
                            loi_cong_lien_tiep += 1
                            if loi_cong_lien_tiep >= 3 and not da_bao_cong_sap:
                                da_bao_cong_sap = True
                                cong_sap_tu = time.time()
                                _gui_tele_rieng(
                                    ADMIN_CHAT_ID,
                                    "⚠️ Cổng HUNRE đang lỗi/bảo trì liên tục (3 lần check gần nhất đều thất bại). "
                                    "Bot vẫn đang tự thử lại, có lại sẽ báo ngay!",
                                    queue_on_fail=True,
                                )
                        elif ok_cnt > 0:
                            if da_bao_cong_sap:
                                downtime = _fmt_uptime(time.time() - cong_sap_tu)
                                _gui_tele_rieng(
                                    ADMIN_CHAT_ID,
                                    f"🟢 Cổng HUNRE đã hoạt động trở lại! (gián đoạn ~{downtime})",
                                    queue_on_fail=True,
                                )
                            loi_cong_lien_tiep = 0
                            da_bao_cong_sap = False
                            cong_sap_tu = 0.0
                        gc.collect()
            except Exception as e:
                logger.exception("Lỗi vòng lặp chính: %s", e)
            _STOP_EVENT.wait(60)
    finally:
        _STOP_EVENT.set()
        try:
            _WORKER_POOL.shutdown(wait=False)
        except Exception:
            pass
        for sess in (_TELE_SESSION, _HUNRE_SESSION):
            try:
                sess.close()
            except Exception:
                pass
        _nha_khoa_tien_trinh()
        logger.info("Bot đã dừng sạch.")
        logging.shutdown()
