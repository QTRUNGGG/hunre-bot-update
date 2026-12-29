"""Tiện ích dùng chung cho toàn bộ bot HUNRE (múi giờ, JSON/file nguyên tử, mã hóa, GPA, ngữ cảnh user)."""

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
import threading
import unicodedata

try:
    from zoneinfo import ZoneInfo
    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    VN_TZ = timezone(timedelta(hours=7))

logger = logging.getLogger("hunre_bot")

KEY_AD = "AzzSystem"
KEY_TEN_MON = "P.DAOTAO_HOCPHAN_TEN||CASEWHENCT.DAOTAO_HOCPHAN_IDISNULLTHEN'(NGOAICHUONGTRINH)'ELSE''END"
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)
GIO_YEN_TINH_BAT_DAU = 23
GIO_YEN_TINH_KET_THUC = 6


@dataclass
class UserContext:
    """Ngữ cảnh độc lập theo từng user, giúp chạy đa luồng an toàn không dùng biến toàn cục."""

    chat_id: str
    user_id: str
    chuongtrinh_id: str
    user_dir: Path
    is_admin: bool = False

    def __post_init__(self):
        self.chat_id = str(self.chat_id or "").strip()
        self.user_id = str(self.user_id or "").strip()
        self.chuongtrinh_id = str(self.chuongtrinh_id or "").strip()
        self.user_dir = Path(self.user_dir)

    def path(self, filename):
        return self.user_dir / filename


class VNFormatter(logging.Formatter):
    """Định dạng timestamp log theo múi giờ Việt Nam (UTC+7)."""

    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created, tz=VN_TZ)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S")


def now_vn():
    return datetime.now(VN_TZ)


def from_ts_vn(ts):
    return datetime.fromtimestamp(ts, tz=VN_TZ)


def trong_gio_yen_tinh(now=None, bat_dau=GIO_YEN_TINH_BAT_DAU, ket_thuc=GIO_YEN_TINH_KET_THUC):
    dt = now_vn() if now is None else (now.astimezone(VN_TZ) if now.tzinfo else now)
    gio = dt.hour
    if bat_dau > ket_thuc:
        return gio >= bat_dau or gio < ket_thuc
    return bat_dau <= gio < ket_thuc


def to_int(v, default=0):
    try:
        return int(float(v))
    except (ValueError, TypeError):
        return default


def to_float(v, default=0.0):
    try:
        if isinstance(v, str):
            v = v.strip().replace(",", ".")
        return float(v)
    except (ValueError, TypeError):
        return default


def parse_nam_hoc(v, default=0):
    """Trích năm bắt đầu (4 chữ số) từ năm học dạng int/str như 2024 hoặc '2024-2025'."""
    if v is None:
        return default
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        val = int(v)
        return val if val > 0 else default
    s = str(v).strip()
    if not s:
        return default
    m = re.search(r"((?:19|20)\d{2})", s)
    if m:
        return int(m.group(1))
    val = to_int(s, default)
    return val if val > 0 else default


def bo_dau_vn(s):
    s = str(s or "").replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def norm_text(s):
    return " ".join(bo_dau_vn(s).lower().split())


def fmt_tien(v):
    try:
        return f"{int(round(float(v or 0))):,}".replace(",", ".") + "đ"
    except Exception:
        return str(v or 0)


def ae(text, key):
    x = "".join(chr(ord(c) ^ ord(key[i % len(key)])) for i, c in enumerate(text))
    return base64.b64encode(x.encode("utf-8")).decode("utf-8")


def ad(b64_text, key):
    raw = base64.b64decode(b64_text).decode("utf-8")
    return "".join(chr(ord(c) ^ ord(key[i % len(key)])) for i, c in enumerate(raw))


def ghi_text_an_toan(path, content, mode=0o600):
    """Ghi file văn bản nguyên tử, an toàn đa luồng và khóa quyền file ngay lúc tạo."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.parent / f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    open_mode = mode if mode is not None else 0o666
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(str(tmp), flags, open_mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, p)
    except Exception:
        try:
            if tmp.exists():
                os.remove(tmp)
        except OSError:
            pass
        raise


def doc_json_an_toan(path, default=None, log_prefix="[JSON]"):
    fallback = {} if default is None else default
    p = Path(path)
    if not p.exists():
        return fallback
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(fallback)) else fallback
    except Exception as e:
        logger.warning("%s Lỗi đọc %s: %s", log_prefix, p, e)
        return fallback


def ghi_json_an_toan(path, data, mode=None):
    content = json.dumps(data, ensure_ascii=False, indent=2)
    ghi_text_an_toan(path, content, mode=mode)


def phan_tich_rs_dtb(data):
    """Phân tích bảng rsDiemTrungBinhChung dùng chung cho /gpa và /caithien."""
    rows = (data.get("rsDiemTrungBinhChung") or []) if isinstance(data, dict) else []
    if not rows:
        return {
            "ky_nay": None,
            "tong_info": {},
            "gpa_4": None,
            "tc_tl": 0,
            "tc_theo_ky": {},
        }

    def _lan(x):
        return to_int(x.get("THUOCTINHLANTINH"))

    def _ky(x):
        return to_int(x.get("DAOTAO_THOIGIANDAOTAO_KY") or x.get("HOCKY"))

    def _nam_str(x):
        return str(x.get("DAOTAO_THOIGIANDAOTAO_NAMHOC") or x.get("NAMHOC") or "").strip()

    def _nam_rank(nam_s):
        return (parse_nam_hoc(nam_s, 0), nam_s)

    def _loai(x):
        return str(x.get("LOAIDIEMTRUNGBINH_MA") or "").upper()

    def _pv(x):
        return str(x.get("PHAMVITONGHOPDIEM_TEN") or "").upper()

    def _thang(x):
        return str(x.get("THANGDIEM_MA") or "").strip()

    def _diem(x):
        return to_float(x.get("DIEMTRUNGBINH"), 0.0)

    valid_rows = [x for x in rows if isinstance(x, dict)]
    if not valid_rows:
        return {
            "ky_nay": None,
            "tong_info": {},
            "gpa_4": None,
            "tc_tl": 0,
            "tc_theo_ky": {},
        }

    base = [x for x in valid_rows if _lan(x) == 0] or valid_rows

    # 1. Tổng hợp số tín chỉ theo từng học kỳ + tìm kỳ mới nhất có điểm > 0
    tc_theo_ky = {}
    for x in base:
        if _pv(x) in ("HOCKY", "KY", "MOTKY"):
            nam_s = _nam_str(x)
            ky_i = _ky(x)
            tc = to_int(x.get("TONGSOTINCHI"))
            if nam_s and ky_i > 0 and tc > 0:
                tc_theo_ky[(nam_s, ky_i)] = max(tc_theo_ky.get((nam_s, ky_i), 0), tc)

    ky_pool = [
        x for x in base
        if _pv(x) in ("HOCKY", "KY", "MOTKY") and _nam_str(x) and _ky(x) > 0 and _diem(x) > 0
    ]
    ky_chung = [x for x in ky_pool if "CHUNG" in _loai(x)] or ky_pool
    by_ky = {}
    for x in ky_chung:
        k = (_nam_str(x), _ky(x))
        item = by_ky.setdefault(k, {})
        t = _thang(x)
        if t in ("4", "10"):
            item[t] = _diem(x)
        tc = to_int(x.get("TONGSOTINCHI"))
        if tc > item.get("tc", 0):
            item["tc"] = tc
    ky_nay = max(by_ky.items(), key=lambda kv: (_nam_rank(kv[0][0]), kv[0][1])) if by_ky else None

    # 2. GPA tích lũy (lấy bản ghi mới nhất có điểm > 0)
    tong_pool = [x for x in base if _pv(x) in ("TOANKHOA", "CAKHOA") and _diem(x) > 0]
    if not tong_pool:
        tong_pool = [x for x in base if _pv(x) == "NHIEUKY" and _diem(x) > 0]
    tl_pool = (
        [x for x in tong_pool if "TICHLUY" in _loai(x)]
        or [x for x in tong_pool if "CHUNG" in _loai(x)]
        or tong_pool
    )
    if not tl_pool:
        return {
            "ky_nay": ky_nay,
            "tong_info": {},
            "gpa_4": None,
            "tc_tl": 0,
            "tc_theo_ky": tc_theo_ky,
        }

    max_key = max(((_nam_rank(_nam_str(x)), _ky(x)) for x in tl_pool), default=((0, ""), 0))
    latest = [x for x in tl_pool if (_nam_rank(_nam_str(x)), _ky(x)) == max_key]

    tong_info = {}
    gpa_4 = None
    for x in latest:
        t = _thang(x)
        if t in ("4", "10"):
            tong_info[t] = _diem(x)
        if t == "4" and gpa_4 is None:
            gpa_4 = _diem(x)
    if gpa_4 is None:
        for x in latest:
            d = _diem(x)
            if 0 < d <= 4.0:
                gpa_4 = d
                tong_info.setdefault("4", d)
                break

    tc_dat = max((to_int(x.get("SOTCDAT")) for x in latest), default=0)
    if tc_dat == 0:
        tc_dat = max(
            (to_int(x.get("SOTCDAT")) for x in base if _pv(x) in ("TOANKHOA", "CAKHOA", "NHIEUKY")),
            default=0,
        )
    if tc_dat == 0:
        tc_dat = max((to_int(x.get("SOTCDAT")) for x in valid_rows), default=0)
    tc_ctdt = max((to_int(x.get("TONGSOTINCHICTDT")) for x in valid_rows), default=0)
    tong_info["tc_dat"] = tc_dat
    tong_info["tc_ctdt"] = tc_ctdt

    tc_tl = 0
    for key_tc in ("SOTCTINHTB", "TONGSOTINCHITICHLUY", "SOTCDAT", "TONGSOTINCHI"):
        tc_tl = max((to_int(x.get(key_tc)) for x in latest), default=0)
        if tc_tl > 0:
            break
    if tc_tl == 0:
        for key_tc in ("SOTCTINHTB", "SOTCDAT", "TONGSOTINCHI"):
            tc_tl = max(
                (to_int(x.get(key_tc)) for x in base if _pv(x) in ("TOANKHOA", "CAKHOA", "NHIEUKY")),
                default=0,
            )
            if tc_tl > 0:
                break

    return {
        "ky_nay": ky_nay,
        "tong_info": tong_info,
        "gpa_4": gpa_4,
        "tc_tl": tc_tl,
        "tc_theo_ky": tc_theo_ky,
    }
