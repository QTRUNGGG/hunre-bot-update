"""Module canh đợt đăng ký học lại / cải thiện, dự tính học phí 1,5x & đề xuất môn cải thiện."""

import json
import logging
import os
import re
import threading
import time
from collections import Counter
from logging.handlers import RotatingFileHandler
from pathlib import Path

import common

VN_TZ = common.VN_TZ
logger = logging.getLogger("hunre_bot")
ROOT_DIR = Path(__file__).resolve().parent
BASE_DIR = ROOT_DIR


def _path(filename, base_dir=None):
    return Path(base_dir if base_dir is not None else BASE_DIR) / filename


KEY_AD = common.KEY_AD
HE_SO_HOC_LAI = 1.5

API_BASES = {
    "DKH": "https://student.hunre.edu.vn/dangkyhocapi/api/",
    "TS": "https://student.hunre.edu.vn/quanlytuyensinhapi/api/",
    "NS": "https://student.hunre.edu.vn/nhansuapi/api/",
    "XLHV": "https://student.hunre.edu.vn/xulyhocvuapi/api/",
    "TN": "https://student.hunre.edu.vn/totnghiepapi/api/",
    "TC": "https://student.hunre.edu.vn/taichinhapi/api/",
    "SV": "https://student.hunre.edu.vn/sinhvienapi/api/",
    "CMS": "https://student.hunre.edu.vn/cmsapi/api/",
    "HLTL": "https://student.hunre.edu.vn/hoclaithilaiapi/api/",
    "D": "https://student.hunre.edu.vn/quanlydiemapi/api/",
    "KHCT": "https://student.hunre.edu.vn/kehoachchuongtrinhapi/api/",
}

CHUCNANG_IDS = {
    "DKH": "6D01F8288B3146BAA9864693699E6CD0",
    "NV": "FFAE40F92EF444F2A1506B376D7AFCD6",
    "TRACUU": "A9CE858670AE453B90BB0A74458EFA34",
}
KIEUHOC_HOCDI_ID = "6B0AA24EB43A4C67A82D5C015E6267F0"
TRACUU_MIN_DON_GIA = 200_000
TRACUU_MAX_DON_GIA = 2_000_000
TRACUU_CACHE_TTL_SEC = 7 * 86400

FILE_CFG = "caithien_cfg.json"
FILE_DOT_API = "dot_dkh_api_cu.json"
RAW_SAMPLE_LOG = ROOT_DIR / "caithien_raw_samples.log"
MAX_RAW_LOG_BYTES = 256 * 1024

KEY_TEN_MON = common.KEY_TEN_MON

THANG_DIEM_CHU = {
    "A": 4.0,
    "B+": 3.5,
    "B": 3.0,
    "C+": 2.5,
    "C": 2.0,
    "D+": 1.5,
    "D": 1.0,
    "F": 0.0,
}

TU_KHOA_KHONG_TINH_GPA = (
    "giao duc the chat",
    "the duc",
    "gdtc",
    "dien kinh",
    "bong chuyen",
    "bong da",
    "bong ro",
    "cau long",
    "vo thuat",
    "giao duc quoc phong",
    "quoc phong",
    "gdqp",
    "ngoai chuong trinh",
    "ngoaichuongtrinh",
)

TU_KHOA_LOAI_TRU_HOC_PHI = (
    "hoc lai",
    "cai thien",
    "ky phu",
    "ki phu",
    "bao hiem",
    "bhyt",
    "bhtn",
    "le phi",
    "the sinh vien",
    "kham suc khoe",
    "ky tuc xa",
    "ktx",
    "dong phuc",
    "tai khoan",
    "gia han",
    "hoan tien",
    "mien giam",
)

MIN_DON_GIA_TC = 50_000
MAX_DON_GIA_TC = 5_000_000

bo_dau_vn = common.bo_dau_vn
_norm = common.norm_text
_to_int = common.to_int
_to_float = common.to_float
_fmt_tien = common.fmt_tien


def _doc_json_an_toan(path, default=None):
    return common.doc_json_an_toan(path, default=default, log_prefix="[CaiThien JSON]")


def _ghi_json_an_toan(path, data, mode=0o600):
    common.ghi_json_an_toan(path, data, mode=mode)


_META_TABLE_KEYWORDS = ("thongtinchung", "tonghop", "thongke", "paging", "meta", "header", "count")
_MAIN_ROW_KEYS = (
    "ID",
    "DAOTAO_HOCPHAN_ID",
    "DAOTAO_HOCPHAN_MA",
    "MAHOCPHAN",
    "TENKEHOACH",
    "DANGKY_KEHOACHDANGKY_ID",
    "DAOTAO_TOCHUCCHUONGTRINH_ID",
    "PHIPHAIDONG",
    "TEMP_PHIPHAIDONG",
    "THOIGIAN",
)
_STD_TABLE_NAMES = ("rsDanhSach", "rsChiTiet", "rsKetQua", "rs", "Table")


def _trich_ds_rows(res):
    if isinstance(res, list):
        return [x for x in res if isinstance(x, dict)]
    if isinstance(res, dict):
        candidates = []
        for k, v in res.items():
            if isinstance(v, list):
                rows = [x for x in v if isinstance(x, dict)]
                if rows:
                    candidates.append((str(k), rows))
        if not candidates:
            return []
        non_meta = [
            (k, rows) for k, rows in candidates
            if not any(kw in k.lower() for kw in _META_TABLE_KEYWORDS)
        ]
        pool = non_meta or candidates
        best_rows = pool[0][1]
        best_score = (-1, -1)
        for k, rows in pool:
            first = rows[0]
            has_main = 1 if any(rk in first for rk in _MAIN_ROW_KEYS) else 0
            is_std = 1 if k in _STD_TABLE_NAMES else 0
            score = (has_main, is_std)
            if score > best_score:
                best_score = score
                best_rows = rows
        return best_rows
    return []


def _lay_str(d, keys, default=""):
    if not isinstance(d, dict):
        return default
    for k in keys:
        v = d.get(k)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return default


def _lay_so(d, keys, default=0.0):
    if not isinstance(d, dict):
        return default
    for k in keys:
        v = d.get(k)
        if v is not None and str(v).strip() != "":
            val = _to_float(v, default=None)
            if val is not None:
                return val
    return default


def _la_co_dung(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return _norm(v) in ("1", "true", "yes", "co", "x")


def _la_co_sai_ro_rang(v):
    if v is None or str(v).strip() == "":
        return False
    if isinstance(v, bool):
        return not v
    if isinstance(v, (int, float)):
        return v == 0
    return _norm(v) in ("0", "false", "no", "khong")


# ============================================================
# A. Bộ gọi API Đăng ký học, Nguyện vọng & Tài chính (Read-Only)
# ============================================================

_LOGGED_RAW_SAMPLES = set()
_RAW_LOG_LOCK = threading.Lock()


def _get_raw_sample_logger():
    raw_logger = logging.getLogger("hunre_bot.raw_samples")
    if not raw_logger.handlers:
        raw_logger.setLevel(logging.INFO)
        raw_logger.propagate = False
        handler = RotatingFileHandler(
            str(RAW_SAMPLE_LOG),
            maxBytes=MAX_RAW_LOG_BYTES,
            backupCount=1,
            encoding="utf-8",
        )
        handler.setFormatter(common.VNFormatter("[%(asctime)s] %(message)s"))
        raw_logger.addHandler(handler)
        try:
            os.chmod(RAW_SAMPLE_LOG, 0o600)
        except OSError:
            pass
    return raw_logger


def dong_raw_sample_logger():
    with _RAW_LOG_LOCK:
        raw_logger = logging.getLogger("hunre_bot.raw_samples")
        for h in list(raw_logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
            raw_logger.removeHandler(h)


def _log_raw_sample_once(tag, rows):
    if not rows:
        return
    with _RAW_LOG_LOCK:
        if tag in _LOGGED_RAW_SAMPLES:
            return
        _LOGGED_RAW_SAMPLES.add(tag)
        try:
            sample = json.dumps(rows[0], ensure_ascii=False)[:1000]
            logger.info("[CaiThien RAW:%s] %s", tag, sample)
        except Exception as e:
            logger.warning("[CaiThien RAW:%s] (lỗi serialize: %s)", tag, e)
            return
        try:
            _get_raw_sample_logger().info("[CaiThien RAW:%s] %s", tag, sample)
        except Exception:
            pass


def lay_ctdt_dkh(api, uid):
    candidates = (
        ("TS", "TS_DKH_CHUNG1_MH/DSA4BRICKTQuLyYVMygvKQPP", "PKG_DANGKYHOC_CHUNG1.LayDSChuongTrinh"),
        ("DKH", "DKH_Chung_MH/DSA4BRICKTQuLyYVMygvKQPP", "pkg_dangkyhoc_chung.LayDSChuongTrinh"),
    )
    for prefix, action, func in candidates:
        payload = {
            "action": action,
            "func": func,
            "iM": KEY_AD,
            "strChucNang_Id": CHUCNANG_IDS["DKH"],
            "strQLSV_NguoiHoc_Id": uid,
            "strNguoiThucHien_Id": uid,
        }
        try:
            res = api(action, payload, base_url=API_BASES[prefix])
            for r in _trich_ds_rows(res):
                val = _lay_str(r, ("DAOTAO_TOCHUCCHUONGTRINH_ID", "DAOTAO_CHUONGTRINH_ID", "ID"))
                if val:
                    return val
        except Exception as e:
            logger.warning("[CaiThien] lay_ctdt_dkh (%s) lỗi: %s", prefix, e)
    return ""


def lay_ds_kehoach_dkh(api, uid, ct_id):
    action = "NS_DKH_CHUNG2_MH/DSA4BRIKJAkuICIpBSAvJgo4CS4i"
    payload = {
        "action": action,
        "func": "pkg_dangkyhoc_chung2.LayDSKeHoachDangKyHoc",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["DKH"],
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["NS"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("kehoach_dkh", rows)
    return rows


def lay_ds_hocphan_dang_to_chuc(api, uid, ct_id, kh_id):
    action = "XLHV_DKH_CHUNG3_MH/DSA4BRIJLiIRKSAvBSAvJhUuAik0IgPP"
    payload = {
        "action": action,
        "func": "pkg_dangkyhoc_chung3.LayDSHocPhanDangToChuc",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["DKH"],
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strDangKy_KeHoachDangKy_Id": kh_id,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["XLHV"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("hocphan_to_chuc", rows)
    return rows


def lay_ds_kehoach_nguyenvong(api, uid, ct_id):
    action = "DKH_NguyenVong_MH/DSA4BRIKJAkuICIpBSAvJgo4DyY0OCQvFy4vJgPP"
    payload = {
        "action": action,
        "func": "pkg_dangky_nguyenvong.LayDSKeHoachDangKyNguyenVong",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["NV"],
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("kehoach_nguyenvong", rows)
    return rows


def lay_ds_kieu_dang_ky_nv(api, uid, ct_id, kh_nv_id):
    action = "DKH_NguyenVong_MH/DSA4BRIKKCQ0BSAvJgo4FSkkLgokCS4gIikP"
    payload = {
        "action": action,
        "func": "pkg_dangky_nguyenvong.LayDSKieuDangKyTheoKeHoach",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["NV"],
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strKeHoachNguyenVong_Id": kh_nv_id,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("kieu_dk_nv", rows)
    return rows


lay_ds_kieu_nguyenvong = lay_ds_kieu_dang_ky_nv


def lay_ds_hocphan_chua_dang_ky(api, uid, ct_id, kh_nv_id, kieu_id=""):
    action = "DKH_NguyenVong_MH/DSA4BRIJLiIRKSAvAik0IAUgLyYKOAPP"
    payload = {
        "action": action,
        "func": "pkg_dangky_nguyenvong.LayDSHocPhanChuaDangKy",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["NV"],
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strKeHoachNguyenVong_Id": kh_nv_id,
        "strKieuHoc_Id": str(kieu_id or ""),
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("hp_chua_dk_nv", rows)
    return rows


lay_ds_hp_chua_dk_nguyenvong = lay_ds_hocphan_chua_dang_ky


def lay_tinh_trang_taichinh_dkh(api, uid, ct_id="", kh_id=""):
    ct_id = str(ct_id or "").strip()
    kh_id = str(kh_id or "").strip()
    if not ct_id or not kh_id:
        return None
    action = "TC_ThongTin_MH/DSA4BRIVKC8pFTMgLyYVICgCKSgvKQUKCQPP"
    payload = {
        "action": action,
        "func": "pkg_taichinh_thongtin.LayDSTinhTrangTaiChinhDKH",
        "iM": KEY_AD,
        "iChinh": 1,
        "strChucNang_Id": CHUCNANG_IDS["DKH"],
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strDangKy_KeHoachDangKy_Id": kh_id,
        "strQLSV_NguoiHoc_Id": uid,
        "strNguoiThucHien_Id": uid,
        "strNguonDuLieu_Id": "",
    }
    return api(action, payload, base_url=API_BASES["TC"])


def parse_tinh_trang_taichinh_dkh(data):
    """Parse 3 khóa thực tế của LayDSTinhTrangTaiChinhDKH."""
    if not isinstance(data, dict):
        return {
            "con_phai_nop_dot_dk": [],
            "con_du_hien_tai": [],
            "con_phai_nop_hien_tai": [],
        }

    def _rows(key):
        val = data.get(key)
        return [x for x in val if isinstance(x, dict)] if isinstance(val, list) else []

    return {
        "con_phai_nop_dot_dk": _rows("rsConPhaiNopTrongDotDK"),
        "con_du_hien_tai": _rows("rsConDuHienTai"),
        "con_phai_nop_hien_tai": _rows("rsConPhaiNopHienTai"),
    }


def lay_phi_du_kien_hoc_phan(api, uid, ct_id, kh_id, thoigian_id, hp_id, kieu_id=""):
    ct_id = str(ct_id or "").strip()
    kh_id = str(kh_id or "").strip()
    thoigian_id = str(thoigian_id or "").strip()
    hp_id = str(hp_id or "").strip()
    kieu_id = str(kieu_id or "").strip()
    if not (ct_id and kh_id and thoigian_id and hp_id and kieu_id):
        return None
    action = "TC_TinhTien_MH/DSA4BRIRKSgVKSQuCS4iESkgLwPP"
    payload = {
        "action": action,
        "func": "pkg_taichinh_tinhtien.LayDSPhiTheoHocPhan",
        "iM": KEY_AD,
        "iDuKien": 1,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strDangKy_KeHoachDangKy_Id": kh_id,
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ThoiGianDaoTao_Id": thoigian_id,
        "strDaoTao_HocPhan_Id": hp_id,
        "strDangKy_SV_LopHocPhan_Id": "",
        "strKieuHoc_Id": kieu_id,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["TC"])
    rows = []
    if isinstance(res, list):
        if len(res) >= 2 and isinstance(res[1], list):
            rows = [x for x in res[1] if isinstance(x, dict)]
        elif res and isinstance(res[0], dict):
            rows = [x for x in res if isinstance(x, dict)]
    elif isinstance(res, dict):
        if isinstance(res.get("Array"), list) and len(res["Array"]) >= 2 and isinstance(res["Array"][1], list):
            rows = [x for x in res["Array"][1] if isinstance(x, dict)]
        else:
            rows = _trich_ds_rows(res)
    _log_raw_sample_once("phi_du_kien_hp", rows)
    if not rows:
        return None
    phi = _lay_so(rows[0], ("PHIPHAIDONG", "SOTIEN", "THANHTIEN", "PHAINOP"), 0.0)
    mien = _lay_so(rows[0], ("PHIDUOCMIEN", "TEMP_PHIDUOCMIEN"), 0.0)
    if phi <= 0:
        return None
    return {"phi": int(round(phi)), "mien": int(round(mien)), "kieu_id": kieu_id, "hp_id": hp_id}


def lay_thoi_gian_dang_ky_ca_nhan(api, uid):
    action = "DKH_ThongTin_MH/DSA4FSkuKAYoIC8FIC8mCjgCIA8pIC8P"
    payload = {
        "action": action,
        "func": "pkg_dangkyhoc_thongtin.LayThoiGianDangKyCaNhan",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["TRACUU"],
        "strDaoTao_ThoiGianDaoTao_Id": "",
        "strQLSV_NguoiHoc_Id": uid,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("thoigian_dk_cn", rows)
    return rows


def lay_ds_kehoach_dang_ky_ca_nhan(api, uid, thoigian_id):
    action = "DKH_ThongTin_MH/DSA4BRIKJAkuICIpBSAvJgo4AiAPKSAv"
    payload = {
        "action": action,
        "func": "pkg_dangkyhoc_thongtin.LayDSKeHoachDangKyCaNhan",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["TRACUU"],
        "strDaoTao_ThoiGianDaoTao_Id": str(thoigian_id or ""),
        "strQLSV_NguoiHoc_Id": uid,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("kehoach_dk_cn", rows)
    return rows


def lay_ket_qua_dang_ky_lhp(api, uid, ct_id, kh_id, thoigian_id):
    action = "DKH_Chung_MH/DSA4CiQ1EDQgBSAvJgo4DS4xCS4iESkgLwPP"
    payload = {
        "action": action,
        "func": "pkg_dangkyhoc_chung.LayKetQuaDangKyLopHocPhan",
        "iM": KEY_AD,
        "strChucNang_Id": CHUCNANG_IDS["TRACUU"],
        "strDaoTao_ChuongTrinh_Id": str(ct_id or ""),
        "strDangKy_KeHoachDangKy_Id": str(kh_id or ""),
        "strDaoTao_ThoiGianDaoTao_Id": str(thoigian_id or ""),
        "strDaoTao_HocPhan_Id": "",
        "strQLSV_NguoiHoc_Id": uid,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("kq_dk_lhp", rows)
    return rows


# ============================================================
# B. Canh đợt đăng ký qua API cổng sinh viên (theo từng user)
# ============================================================

def _chuan_hoa_hoc_phan_mo(r, loai_dot="dkh", default_kieu="", default_kieu_id=""):
    ma = _lay_str(r, ("MAHOCPHAN", "MA_HOCPHAN", "DAOTAO_HOCPHAN_MA", "HOCPHAN_MA", "MA")).upper()
    ten = _lay_str(r, (KEY_TEN_MON, "TENHOCPHAN", "TEN_HOCPHAN", "DAOTAO_HOCPHAN_TEN", "HOCPHAN_TEN", "TEN"))
    hp_id = _lay_str(r, ("DAOTAO_HOCPHAN_ID", "HOCPHAN_ID", "ID"))
    tc = _lay_so(r, ("HOCTRINH", "SOTINCHI", "DAOTAO_HOCPHAN_HOCTRINH", "TONGSOTINCHI", "SO_TC", "TC"), 0.0)
    kieu_ten = _lay_str(r, ("KIEUHOC_TEN", "DAOTAO_KIEUHOC_TEN", "HINHTHUCHOC_TEN", "TENKIEUHOC"), default_kieu)
    kieu_id = _lay_str(r, ("KIEUHOC_ID", "DAOTAO_KIEUHOC_ID", "DAOTAO_KIEUHOC_MA", "KIEUDANGKY_ID"), default_kieu_id)
    kt_n = _norm(kieu_ten)
    la_hl_ct = any(k in kt_n for k in ("hoc lai", "cai thien", "nang diem", "hoc bu"))
    return {
        "ma": ma,
        "ten": ten,
        "hp_id": hp_id,
        "tc": tc,
        "kieu_ten": kieu_ten,
        "kieu_id": kieu_id,
        "loai_dot": loai_dot,
        "la_hoc_lai_cai_thien": la_hl_ct,
    }


def _chuan_hoa_kehoach(r, loai="dkh"):
    pid = _lay_str(r, ("ID", "DANGKY_KEHOACHDANGKY_ID", "KEHOACHDANGKY_ID", "DANGKY_KEHOACHDANGKY_MA", "MA"))
    ten = _lay_str(
        r,
        ("TENKEHOACH", "DANGKY_KEHOACHDANGKY_TEN", "TENKEHOACHDANGKY", "TEN", "MOTA"),
        "Đợt đăng ký học" if loai == "dkh" else "Đợt đăng ký nguyện vọng",
    )
    bat_dau = _lay_str(r, ("NGAYBATDAU", "NGAYBATDAU_DK", "THOIGIANBATDAU", "NGAYBATDAUDANGKY", "TUNGAY"))
    ket_thuc = _lay_str(r, ("NGAYKETTHUC", "NGAYKETTHUC_DK", "THOIGIANKETTHUC", "NGAYKETTHUCDANGKY", "DENNGAY"))
    thoigian_id = _lay_str(r, ("DAOTAO_THOIGIANDAOTAO_ID", "THOIGIANDAOTAO_ID"))
    return {
        "key": f"{loai}:{pid}" if pid else f"{loai}:{_norm(ten)}",
        "loai": loai,
        "id": pid,
        "ten": ten,
        "bat_dau": bat_dau,
        "ket_thuc": ket_thuc,
        "thoigian_id": thoigian_id,
        "hoc_phan": [],
        "kieu_dk": [],
        "phi_hp": {},
    }


def lay_trang_thai_dot_api(api, uid, ct_id, match_hp_keys=None):
    """Đọc trạng thái hiện tại của cả #dangkyhoc và #nguyenvong (Read-Only)."""
    ct_id = str(ct_id or "").strip()
    if not ct_id:
        ct_id = lay_ctdt_dkh(api, uid)

    dot_list = []
    open_map = {}
    errors = {}

    if not ct_id:
        errors["ctdt"] = "Không xác định được mã chương trình đào tạo (CTĐT)"
        return {"ct_id": "", "dot_list": dot_list, "open_map": open_map, "phi_hp_map": {}, "errors": errors}

    phi_hp_map = {}
    match_set = {str(x).strip().upper() for x in (match_hp_keys or ()) if str(x).strip()}

    # 1. #dangkyhoc
    try:
        ds_dkh = lay_ds_kehoach_dkh(api, uid, ct_id)
        for raw_kh in ds_dkh:
            kh = _chuan_hoa_kehoach(raw_kh, "dkh")
            if kh["id"]:
                try:
                    raw_hps = lay_ds_hocphan_dang_to_chuc(api, uid, ct_id, kh["id"])
                    hp_by_key = {}
                    for rh in raw_hps:
                        hp = _chuan_hoa_hoc_phan_mo(rh, "dkh")
                        hp_key = (hp["ma"] or hp["hp_id"]).upper()
                        if hp_key:
                            prev = hp_by_key.get(hp_key)
                            if prev is None:
                                hp_by_key[hp_key] = hp
                                kh["hoc_phan"].append(hp)
                            else:
                                if not prev.get("tc") and hp.get("tc"):
                                    prev["tc"] = hp["tc"]
                                if not prev.get("hp_id") and hp.get("hp_id"):
                                    prev["hp_id"] = hp["hp_id"]
                                if hp.get("la_hoc_lai_cai_thien"):
                                    prev["la_hoc_lai_cai_thien"] = True
                        else:
                            kh["hoc_phan"].append(hp)
                        if hp["ma"]:
                            old = open_map.get(hp["ma"])
                            if not old or (hp["la_hoc_lai_cai_thien"] and not old.get("la_hoc_lai_cai_thien")):
                                open_map[hp["ma"]] = hp
                except Exception as e:
                    errors[f"dkh_hp:{kh['id']}"] = str(e)
            dot_list.append(kh)
    except Exception as e:
        errors["dkh"] = str(e)

    # 2. #nguyenvong
    try:
        ds_nv = lay_ds_kehoach_nguyenvong(api, uid, ct_id)
        for raw_kh in ds_nv:
            kh = _chuan_hoa_kehoach(raw_kh, "nv")
            if kh["id"]:
                kieu_list = []
                try:
                    kieu_list = lay_ds_kieu_dang_ky_nv(api, uid, ct_id, kh["id"])
                    kh["kieu_dk"] = kieu_list
                except Exception as e:
                    errors[f"nv_kieu:{kh['id']}"] = str(e)

                kieu_targets = []
                for k_row in kieu_list:
                    kid = _lay_str(k_row, ("ID", "KIEUHOC_ID", "DAOTAO_KIEUHOC_ID", "KIEUDANGKY_ID"))
                    kten = _lay_str(k_row, ("TEN", "KIEUHOC_TEN", "DAOTAO_KIEUHOC_TEN", "MOTA"))
                    kt_n = _norm(kten)
                    if kid and any(x in kt_n for x in ("hoc lai", "cai thien", "nang diem")):
                        kieu_targets.append((kid, kten))
                if not kieu_targets:
                    for k_row in kieu_list:
                        kid = _lay_str(k_row, ("ID", "KIEUHOC_ID", "DAOTAO_KIEUHOC_ID", "KIEUDANGKY_ID"))
                        kma = _lay_str(k_row, ("MA", "KIEUHOC_MA", "DAOTAO_KIEUHOC_MA")).upper()
                        kten = _lay_str(k_row, ("TEN", "KIEUHOC_TEN", "DAOTAO_KIEUHOC_TEN", "MOTA"))
                        if kid and kid != KIEUHOC_HOCDI_ID and kma != "HOCDI":
                            kieu_targets.append((kid, kten))
                if not kieu_targets:
                    if kieu_list:
                        first = kieu_list[0]
                        kieu_targets.append((
                            _lay_str(first, ("ID", "KIEUHOC_ID", "DAOTAO_KIEUHOC_ID", "KIEUDANGKY_ID")),
                            _lay_str(first, ("TEN", "KIEUHOC_TEN", "DAOTAO_KIEUHOC_TEN", "MOTA")),
                        ))
                    else:
                        kieu_targets.append(("", ""))

                fee_calls = 0
                fee_seen = set()
                hp_by_key = {}
                for kid, kten in kieu_targets:
                    try:
                        raw_hps = lay_ds_hocphan_chua_dang_ky(api, uid, ct_id, kh["id"], kid)
                        for rh in raw_hps:
                            hp = _chuan_hoa_hoc_phan_mo(rh, "nv", default_kieu=kten, default_kieu_id=kid)
                            hp_key = (hp["ma"] or hp["hp_id"]).upper()
                            if hp_key:
                                prev = hp_by_key.get(hp_key)
                                if prev is None:
                                    hp_by_key[hp_key] = hp
                                    kh["hoc_phan"].append(hp)
                                else:
                                    if not prev.get("tc") and hp.get("tc"):
                                        prev["tc"] = hp["tc"]
                                    if not prev.get("hp_id") and hp.get("hp_id"):
                                        prev["hp_id"] = hp["hp_id"]
                                    if hp.get("la_hoc_lai_cai_thien"):
                                        prev["la_hoc_lai_cai_thien"] = True
                            else:
                                kh["hoc_phan"].append(hp)
                            if hp["ma"]:
                                old = open_map.get(hp["ma"])
                                if not old or (hp["la_hoc_lai_cai_thien"] and not old.get("la_hoc_lai_cai_thien")):
                                    open_map[hp["ma"]] = hp
                            if (
                                match_set
                                and kh["thoigian_id"]
                                and kid
                                and hp["hp_id"]
                                and fee_calls < 12
                                and hp_key
                                and hp_key not in fee_seen
                                and (
                                    (hp["ma"] and hp["ma"].upper() in match_set)
                                    or hp["hp_id"].upper() in match_set
                                )
                            ):
                                fee_seen.add(hp_key)
                                fee_calls += 1
                                try:
                                    fee_info = lay_phi_du_kien_hoc_phan(
                                        api, uid, ct_id, kh["id"], kh["thoigian_id"], hp["hp_id"], kid
                                    )
                                    if fee_info:
                                        entry = {
                                            "phi": fee_info["phi"],
                                            "mien": fee_info["mien"],
                                            "don_gia": 0,
                                            "tc": hp["tc"],
                                            "kieu_ten": kten,
                                        }
                                        if hp["ma"]:
                                            kh["phi_hp"][hp["ma"]] = entry
                                            phi_hp_map[hp["ma"]] = entry
                                        kh["phi_hp"][hp["hp_id"]] = entry
                                        phi_hp_map[hp["hp_id"]] = entry
                                except Exception:
                                    pass
                    except Exception as e:
                        errors[f"nv_hp:{kh['id']}:{kid}"] = str(e)
            dot_list.append(kh)
    except Exception as e:
        errors["nv"] = str(e)

    return {
        "ct_id": ct_id,
        "dot_list": dot_list,
        "open_map": open_map,
        "phi_hp_map": phi_hp_map,
        "errors": errors,
    }


def _luu_dot_api_summary(dot_list, keep_prefixes=None, old_map=None):
    data = {}
    if keep_prefixes and isinstance(old_map, dict):
        for k, v in old_map.items():
            if any(k.startswith(p) for p in keep_prefixes):
                data[k] = v
    for kh in dot_list:
        data[kh["key"]] = {
            "loai": kh["loai"],
            "id": kh["id"],
            "ten": kh["ten"],
            "bat_dau": kh["bat_dau"],
            "ket_thuc": kh["ket_thuc"],
            "so_hp": len(kh.get("hoc_phan") or []),
            "ma_hp": [h["ma"] for h in (kh.get("hoc_phan") or []) if h.get("ma")][:200],
            "seen_at": time.time(),
        }
    return data


def luu_moc_dot_api(map_moi, base_dir=None):
    _ghi_json_an_toan(_path(FILE_DOT_API, base_dir), map_moi)


def kiem_tra_dot_api_user(api, uid, ct_id, trong_gio_yen_tinh_fn=None, persist_on_new=True, base_dir=None):
    """So sánh đợt mở API hiện tại với dot_dkh_api_cu.json trong thư mục user."""
    state = lay_trang_thai_dot_api(api, uid, ct_id)
    errors = state["errors"]
    dot_list = state["dot_list"]

    dot_path = _path(FILE_DOT_API, base_dir)
    lan_dau = not dot_path.exists()
    map_cu = {} if lan_dau else _doc_json_an_toan(dot_path, {})

    keep_prefixes = []
    if "dkh" in errors or "ctdt" in errors:
        keep_prefixes.append("dkh:")
    if "nv" in errors or "ctdt" in errors:
        keep_prefixes.append("nv:")

    moi = [kh for kh in dot_list if kh["key"] not in map_cu]
    yen_tinh = bool(trong_gio_yen_tinh_fn and trong_gio_yen_tinh_fn())

    if lan_dau and not dot_list and not ("dkh" in errors and "nv" in errors) and "ctdt" not in errors:
        luu_moc_dot_api({}, base_dir=base_dir)
        return {"moi": [], "hien_tai": [], "open_map": {}, "phi_hp_map": {}, "errors": errors, "ct_id": state["ct_id"]}

    if moi and yen_tinh:
        return {
            "moi": [],
            "hien_tai": dot_list,
            "open_map": state["open_map"],
            "phi_hp_map": state["phi_hp_map"],
            "errors": errors,
            "ct_id": state["ct_id"],
            "tri_hoan": True,
        }

    pending_map = None
    if not ("dkh" in errors and "nv" in errors) and "ctdt" not in errors:
        map_moi = _luu_dot_api_summary(dot_list, keep_prefixes=keep_prefixes, old_map=map_cu)
        if moi:
            pending_map = map_moi
            if persist_on_new:
                luu_moc_dot_api(map_moi, base_dir=base_dir)
        elif map_moi != map_cu or lan_dau:
            luu_moc_dot_api(map_moi, base_dir=base_dir)

    out = {
        "moi": moi,
        "hien_tai": dot_list,
        "open_map": state["open_map"],
        "phi_hp_map": state["phi_hp_map"],
        "errors": errors,
        "ct_id": state["ct_id"],
    }
    if pending_map is not None:
        out["pending_map"] = pending_map
    return out


# ============================================================
# D. Phân tích bảng điểm, lọc môn không tính GPA, giả lập GPA & học phí 1,5x
# ============================================================

def la_mon_khong_tinh_gpa(row, ten_mon=""):
    if isinstance(row, dict):
        if _la_co_dung(row.get("KHONGTINHTRUNGBINH")):
            return True
        if _la_co_dung(row.get("NGOAICHUONGTRINH")):
            return True
        if _la_co_sai_ro_rang(row.get("TINHDIEMTRUNGBINH")):
            return True
        if _la_co_sai_ro_rang(row.get("TINHDIEM")):
            return True
        if not ten_mon:
            ten_mon = _lay_str(row, (KEY_TEN_MON, "DAOTAO_HOCPHAN_TEN", "TENHOCPHAN", "HOCPHAN_TEN", "TENMON", "TEN"))
    tn = _norm(ten_mon)
    return any(kw in tn for kw in TU_KHOA_KHONG_TINH_GPA)


def _trich_gpa_tich_luy_tu_rs(data):
    parsed = common.phan_tich_rs_dtb(data)
    return parsed["gpa_4"], parsed["tc_tl"], parsed["tc_theo_ky"]


def tinh_delta_gpa(tc, diem_cu, diem_moi, tc_tich_luy, la_mon_f=False, gpa_hien_tai=0.0):
    tc = float(tc or 0)
    tc_tl = float(tc_tich_luy or 0)
    if tc <= 0:
        return 0.0
    if la_mon_f:
        if tc_tl <= 0:
            return float(diem_moi)
        return (tc * (float(diem_moi) - float(gpa_hien_tai))) / (tc_tl + tc)
    if tc_tl <= 0 or float(diem_moi) <= float(diem_cu):
        return 0.0
    return (tc * (float(diem_moi) - float(diem_cu))) / tc_tl


def _hop_nhat_ban_ghi_mon(cu, moi):
    if cu["_rank"] <= moi["_rank"]:
        winner, loser = dict(moi), cu
    else:
        winner, loser = dict(cu), moi
    if winner["tc"] <= 0 and loser["tc"] > 0:
        winner["tc"] = loser["tc"]
    if not winner["ma"] and loser["ma"]:
        winner["ma"] = loser["ma"]
    if not winner["hp_id"] and loser["hp_id"]:
        winner["hp_id"] = loser["hp_id"]
    return winner


def phan_tich_bang_diem(data):
    """Phân tích bảng điểm KetQuaHocTapCaNhan, lọc môn không tính GPA & tính ΔGPA B/B+/A."""
    if not isinstance(data, dict):
        return {
            "gpa_hien_tai": 0.0,
            "tc_tich_luy": 0,
            "tc_theo_ky": {},
            "mon_f_gpa": [],
            "mon_f_khong_gpa": [],
            "mon_cai_thien": [],
            "mon_khong_gpa_bo_qua": [],
            "tat_ca_mon": [],
        }

    gpa_rs, tc_rs, tc_theo_ky = _trich_gpa_tich_luy_tu_rs(data)

    # Gom bản ghi tốt nhất theo từng học phần (hỗ trợ gộp khác key MA/ID/tên và giữ lại tc > 0)
    by_ma = {}
    id_to_key = {}
    name_to_key = {}
    for rs_name, rows in data.items():
        if rs_name in ("rsDiemThanhPhan", "rsDiemTrungBinhChung") or not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            chu = _lay_str(r, ("DIEMCHU", "DIEM_CHU", "DIEMQUYDOI_TEN", "DIEMCHU_TEN")).upper()
            if chu not in THANG_DIEM_CHU:
                continue
            ma = _lay_str(r, ("DAOTAO_HOCPHAN_MA", "MAHOCPHAN")).upper()
            hp_id = _lay_str(r, ("DAOTAO_HOCPHAN_ID", "HOCPHAN_ID"))
            ten = _lay_str(r, (KEY_TEN_MON, "DAOTAO_HOCPHAN_TEN", "TENHOCPHAN", "HOCPHAN_TEN", "TENMON", "TEN"), ma or hp_id or "Môn học")
            ten_norm = _norm(ten)
            if not (ma or hp_id or ten_norm):
                continue
            tc = _lay_so(r, ("HOCTRINH", "SOTINCHI", "DAOTAO_HOCPHAN_HOCTRINH", "TONGSOTINCHI", "SO_TC", "TC"), 0.0)
            diem_tk = _lay_str(r, ("DIEM", "DIEMTONGKET", "DIEMTK", "DIEMSO", "DIEM_HP"))
            diem_4 = THANG_DIEM_CHU[chu]
            nam = common.parse_nam_hoc(r.get("NAMHOC") or r.get("DAOTAO_THOIGIANDAOTAO_NAMHOC"))
            ky = _to_int(r.get("HOCKY") or r.get("DAOTAO_THOIGIANDAOTAO_KY"))
            lan = _to_int(r.get("LANHOC"), 1)
            khong_gpa = la_mon_khong_tinh_gpa(r, ten)
            rank = (diem_4, nam, ky, lan)
            item = {
                "ma": ma,
                "hp_id": hp_id,
                "ten": ten,
                "tc": int(tc) if float(tc).is_integer() else tc,
                "diem_chu": chu,
                "diem_4": diem_4,
                "diem_tk": diem_tk,
                "nam": nam,
                "ky": ky,
                "lan": lan,
                "tinh_gpa": not khong_gpa,
                "la_mon_f": chu == "F",
                "_rank": rank,
            }

            matched_keys = []
            if ma and ma in by_ma:
                matched_keys.append(ma)
            if hp_id:
                k_id = id_to_key.get(hp_id, "")
                if k_id and k_id in by_ma and k_id not in matched_keys:
                    old_ma = by_ma[k_id].get("ma", "")
                    if not ma or not old_ma or old_ma == ma:
                        matched_keys.append(k_id)
            if ten_norm:
                k_nm = name_to_key.get(ten_norm, "")
                if k_nm and k_nm in by_ma and k_nm not in matched_keys:
                    old_ma = by_ma[k_nm].get("ma", "")
                    old_id = by_ma[k_nm].get("hp_id", "")
                    if (not ma or not old_ma) and (not hp_id or not old_id or old_id == hp_id):
                        matched_keys.append(k_nm)

            canonical_key = ma or (matched_keys[0] if matched_keys else (hp_id or ten_norm))
            existing = None
            for mk in matched_keys:
                prev = by_ma.pop(mk) if mk != canonical_key else by_ma.get(mk)
                if prev is None:
                    continue
                existing = prev if existing is None else _hop_nhat_ban_ghi_mon(existing, prev)

            final = item if existing is None else _hop_nhat_ban_ghi_mon(existing, item)
            by_ma[canonical_key] = final

            for mk in matched_keys:
                if mk != canonical_key:
                    for dmap in (id_to_key, name_to_key):
                        for k_ref, v_ref in list(dmap.items()):
                            if v_ref == mk:
                                dmap[k_ref] = canonical_key
            if final["hp_id"]:
                id_to_key[final["hp_id"]] = canonical_key
            if hp_id:
                id_to_key[hp_id] = canonical_key
            if ten_norm:
                name_to_key[ten_norm] = canonical_key
            final_tn = _norm(final.get("ten", ""))
            if final_tn:
                name_to_key[final_tn] = canonical_key

    tat_ca_mon = list(by_ma.values())

    # Fallback GPA / TC tích lũy nếu rsDiemTrungBinhChung thiếu
    tc_dat_tu_mon = sum(m["tc"] for m in tat_ca_mon if m["tinh_gpa"] and m["diem_chu"] != "F" and m["tc"] > 0)
    tong_diem_tu_mon = sum(m["tc"] * m["diem_4"] for m in tat_ca_mon if m["tinh_gpa"] and m["diem_chu"] != "F" and m["tc"] > 0)
    tc_tich_luy = tc_rs if tc_rs > 0 else tc_dat_tu_mon
    if gpa_rs is not None and gpa_rs > 0:
        gpa_hien_tai = gpa_rs
    elif tc_dat_tu_mon > 0:
        gpa_hien_tai = tong_diem_tu_mon / tc_dat_tu_mon
    else:
        gpa_hien_tai = 0.0

    mon_f_gpa = []
    mon_f_khong_gpa = []
    mon_cai_thien = []
    mon_khong_gpa_bo_qua = []

    for m in tat_ca_mon:
        m["delta_b"] = tinh_delta_gpa(m["tc"], m["diem_4"], 3.0, tc_tich_luy, la_mon_f=m["la_mon_f"], gpa_hien_tai=gpa_hien_tai) if m["tinh_gpa"] else 0.0
        m["delta_b_plus"] = tinh_delta_gpa(m["tc"], m["diem_4"], 3.5, tc_tich_luy, la_mon_f=m["la_mon_f"], gpa_hien_tai=gpa_hien_tai) if m["tinh_gpa"] else 0.0
        m["delta_a"] = tinh_delta_gpa(m["tc"], m["diem_4"], 4.0, tc_tich_luy, la_mon_f=m["la_mon_f"], gpa_hien_tai=gpa_hien_tai) if m["tinh_gpa"] else 0.0
        if m["la_mon_f"]:
            if m["tinh_gpa"]:
                mon_f_gpa.append(m)
            else:
                mon_f_khong_gpa.append(m)
        elif m["diem_chu"] in ("D", "D+", "C", "C+") and m["tc"] > 0:
            if m["tinh_gpa"]:
                mon_cai_thien.append(m)
            else:
                mon_khong_gpa_bo_qua.append(m)

    mon_f_gpa.sort(key=lambda x: (-x["delta_a"], -x["tc"], x["ten"].lower()))
    mon_f_khong_gpa.sort(key=lambda x: (-x["tc"], x["ten"].lower()))
    mon_cai_thien.sort(key=lambda x: (-x["delta_a"], -x["delta_b_plus"], x["diem_4"], -x["tc"], x["ten"].lower()))

    return {
        "gpa_hien_tai": gpa_hien_tai,
        "tc_tich_luy": tc_tich_luy,
        "tc_theo_ky": tc_theo_ky,
        "mon_f_gpa": mon_f_gpa,
        "mon_f_khong_gpa": mon_f_khong_gpa,
        "mon_cai_thien": mon_cai_thien,
        "mon_khong_gpa_bo_qua": mon_khong_gpa_bo_qua,
        "tat_ca_mon": tat_ca_mon,
    }


def _dp_chon_it_tc(items, target_pts, diem_gia_lap):
    """Quy hoạch động 0/1 Knapsack tìm tập môn ít tín chỉ nhất đạt tối thiểu target_pts điểm quy đổi."""
    if not items or target_pts <= 1e-9:
        return []
    dp = {0: (0.0, 0, 0, ())}
    for idx, m in enumerate(items):
        w_i = max(1, int(round(float(m["tc"]) * 10)))
        v_i = float(m["tc"]) * (float(diem_gia_lap) - float(m["diem_4"]))
        cp_i = w_i if m.get("diem_chu") == "C+" else 0
        next_dp = dict(dp)
        for w, (gain, neg_cp, neg_cnt, idxs) in dp.items():
            nw = w + w_i
            cand = (gain + v_i, neg_cp - cp_i, neg_cnt - 1, idxs + (idx,))
            prev = next_dp.get(nw)
            if prev is None or cand[:3] > prev[:3]:
                next_dp[nw] = cand
        dp = next_dp

    best_key = None
    best_idxs = ()
    for w, (gain, neg_cp, neg_cnt, idxs) in dp.items():
        if gain >= target_pts - 1e-9:
            rank_key = (w, -neg_cp, -neg_cnt, -gain)
            if best_key is None or rank_key < best_key:
                best_key = rank_key
                best_idxs = idxs
    return [items[i] for i in best_idxs]


def chon_combo_muc_tieu(phan_tich, gpa_muc_tieu, diem_gia_lap=4.0, don_gia_tc=0):
    """Gom môn F bắt buộc trước, sau đó dùng Quy hoạch động chọn combo ít tín chỉ/chi phí nhất đạt GPA mục tiêu."""
    gpa_cur = float(phan_tich.get("gpa_hien_tai") or 0.0)
    tc_cur = float(phan_tich.get("tc_tich_luy") or 0.0)
    muc_tieu = float(gpa_muc_tieu)
    d_moi = float(diem_gia_lap)

    if gpa_cur >= muc_tieu:
        return {
            "muc_tieu": muc_tieu,
            "diem_gia_lap": d_moi,
            "ds_chon": [],
            "gpa_sau": gpa_cur,
            "tong_delta": 0.0,
            "tong_tc": 0,
            "hoc_phi": 0,
            "dat_duoc": True,
            "da_dat_san": True,
            "mo_rong_c_plus": False,
        }

    nhom_f = [m for m in phan_tich.get("mon_f_gpa", []) if m.get("tc", 0) > 0]
    nhom_ddc = [
        m for m in phan_tich.get("mon_cai_thien", [])
        if m.get("diem_chu") in ("D", "D+", "C") and m.get("tc", 0) > 0 and d_moi > float(m.get("diem_4", 0.0))
    ]
    nhom_cp = [
        m for m in phan_tich.get("mon_cai_thien", [])
        if m.get("diem_chu") == "C+" and m.get("tc", 0) > 0 and d_moi > float(m.get("diem_4", 0.0))
    ]

    nhom_f.sort(
        key=lambda m: (
            -tinh_delta_gpa(m["tc"], 0.0, d_moi, tc_cur, la_mon_f=True, gpa_hien_tai=gpa_cur),
            -m["tc"],
            m["ten"].lower(),
        )
    )

    ds_chon = []
    cur_tc = tc_cur
    cur_points = gpa_cur * tc_cur
    cur_gpa = gpa_cur
    mo_rong_c_plus = False

    # Bước 1: Luôn gom toàn bộ môn F bắt buộc học lại để ra trường
    for m in nhom_f:
        tc_m = float(m["tc"])
        new_tc = cur_tc + tc_m
        new_points = cur_points + tc_m * d_moi
        new_gpa = max(0.0, min(4.0, new_points / new_tc)) if new_tc > 0 else d_moi
        delta = new_gpa - cur_gpa
        cur_tc = new_tc
        cur_points = new_points
        cur_gpa = new_gpa
        entry = dict(m)
        entry["delta_chon"] = delta
        entry["hoc_phi"] = tinh_hoc_phi_du_tinh(m["tc"], don_gia_tc)
        ds_chon.append(entry)

    # Bước 2: Dùng Quy hoạch động chọn ít tín chỉ nhất trong D/D+/C (mở rộng C+ nếu chưa đủ)
    if cur_gpa < muc_tieu - 1e-9 and cur_tc > 0:
        needed_pts = max(0.0, muc_tieu * cur_tc - cur_points)
        max_ddc = sum(float(m["tc"]) * (d_moi - float(m["diem_4"])) for m in nhom_ddc)
        if max_ddc >= needed_pts - 1e-9:
            chosen_imp = _dp_chon_it_tc(nhom_ddc, needed_pts, d_moi)
        else:
            pool_all = nhom_ddc + nhom_cp
            max_all = sum(float(m["tc"]) * (d_moi - float(m["diem_4"])) for m in pool_all)
            if max_all >= needed_pts - 1e-9:
                chosen_imp = _dp_chon_it_tc(pool_all, needed_pts, d_moi)
            else:
                chosen_imp = list(pool_all)

        chosen_imp.sort(
            key=lambda m: (
                -(float(m["tc"]) * (d_moi - float(m["diem_4"]))),
                m["diem_4"],
                -m["tc"],
                m["ten"].lower(),
            )
        )
        mo_rong_c_plus = any(m.get("diem_chu") == "C+" for m in chosen_imp)
        for m in chosen_imp:
            tc_m = float(m["tc"])
            gain_pts = tc_m * (d_moi - float(m["diem_4"]))
            cur_points += gain_pts
            new_gpa = max(0.0, min(4.0, cur_points / cur_tc))
            delta = new_gpa - cur_gpa
            cur_gpa = new_gpa
            entry = dict(m)
            entry["delta_chon"] = delta
            entry["hoc_phi"] = tinh_hoc_phi_du_tinh(m["tc"], don_gia_tc)
            ds_chon.append(entry)

    tong_tc = sum(m["tc"] for m in ds_chon)
    return {
        "muc_tieu": muc_tieu,
        "diem_gia_lap": d_moi,
        "ds_chon": ds_chon,
        "gpa_sau": cur_gpa,
        "tong_delta": cur_gpa - gpa_cur,
        "tong_tc": tong_tc,
        "hoc_phi": tinh_hoc_phi_du_tinh(tong_tc, don_gia_tc),
        "dat_duoc": cur_gpa >= muc_tieu - 1e-6,
        "da_dat_san": False,
        "mo_rong_c_plus": mo_rong_c_plus,
    }


# ============================================================
# E. Cấu hình đơn giá & tính học phí 1,5x
# ============================================================

def tinh_hoc_phi_du_tinh(so_tc, don_gia_tc, he_so=HE_SO_HOC_LAI):
    tc = _to_float(so_tc, 0.0)
    dg = _to_float(don_gia_tc, 0.0)
    if tc <= 0 or dg <= 0:
        return 0
    return int(round(tc * dg * float(he_so)))


def doc_cfg_caithien(base_dir=None):
    return _doc_json_an_toan(_path(FILE_CFG, base_dir), {})


def luu_cfg_caithien(cfg, base_dir=None):
    data = cfg if isinstance(cfg, dict) else {}
    _ghi_json_an_toan(_path(FILE_CFG, base_dir), data)
    return data


def luu_ctdt_cache(ct_id, base_dir=None):
    ct_id = str(ct_id or "").strip()
    if not ct_id or ct_id == "__CHUONGTRINH_ID__":
        return doc_cfg_caithien(base_dir=base_dir)
    cfg = doc_cfg_caithien(base_dir=base_dir)
    cfg["chuongtrinh_id"] = ct_id
    return luu_cfg_caithien(cfg, base_dir=base_dir)


def luu_don_gia_thu_cong(don_gia_tc, base_dir=None):
    cfg = doc_cfg_caithien(base_dir=base_dir)
    if don_gia_tc is None or int(round(float(don_gia_tc))) <= 0:
        cfg.pop("don_gia_tc", None)
    else:
        cfg["don_gia_tc"] = int(round(float(don_gia_tc)))
    return luu_cfg_caithien(cfg, base_dir=base_dir)


def doc_don_gia_auto_cache(cfg=None, now_ts=None, base_dir=None):
    cfg = doc_cfg_caithien(base_dir=base_dir) if cfg is None else cfg
    if not isinstance(cfg, dict):
        return None
    dg = _to_int(cfg.get("don_gia_auto_tc"), 0)
    ts = _to_float(cfg.get("don_gia_auto_ts"), 0.0)
    if dg <= 0 or ts <= 0:
        return None
    now = time.time() if now_ts is None else float(now_ts)
    if (now - ts) > TRACUU_CACHE_TTL_SEC:
        return None
    if not (TRACUU_MIN_DON_GIA <= dg <= TRACUU_MAX_DON_GIA):
        return None
    ky_label = str(cfg.get("don_gia_auto_ky") or "").strip()
    mo_ta = f"Tự suy từ lịch sử ĐK ({ky_label})" if ky_label else "Tự suy từ lịch sử ĐK"
    return {
        "don_gia_tc": dg,
        "nguon": "tracuu_cache",
        "ky_label": ky_label,
        "mo_ta": mo_ta,
    }


def luu_don_gia_auto_cache(don_gia, ky_label="", base_dir=None):
    dg = _to_int(don_gia, 0)
    if dg <= 0:
        return doc_cfg_caithien(base_dir=base_dir)
    cfg = doc_cfg_caithien(base_dir=base_dir)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg["don_gia_auto_tc"] = dg
    cfg["don_gia_auto_ts"] = int(time.time())
    cfg["don_gia_auto_ky"] = str(ky_label or "").strip()
    return luu_cfg_caithien(cfg, base_dir=base_dir)


def xoa_don_gia_auto_cache(base_dir=None):
    cfg = doc_cfg_caithien(base_dir=base_dir)
    if not isinstance(cfg, dict):
        return {}
    cfg.pop("don_gia_auto_tc", None)
    cfg.pop("don_gia_auto_ts", None)
    cfg.pop("don_gia_auto_ky", None)
    return luu_cfg_caithien(cfg, base_dir=base_dir)


def doc_bat_canh_dk(cfg=None, base_dir=None):
    cfg = doc_cfg_caithien(base_dir=base_dir) if cfg is None else cfg
    return bool(isinstance(cfg, dict) and cfg.get("canh_dk") is True)


def luu_bat_canh_dk(bat, base_dir=None):
    cfg = doc_cfg_caithien(base_dir=base_dir)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg["canh_dk"] = bool(bat)
    return luu_cfg_caithien(cfg, base_dir=base_dir)


def _thoigian_sort_key(row):
    tg_id = _lay_str(row, ("ID", "DAOTAO_THOIGIANDAOTAO_ID", "THOIGIANDAOTAO_ID"))
    label = _lay_str(row, ("THOIGIAN", "TEN", "DAOTAO_THOIGIANDAOTAO_TEN", "THOIGIANDAOTAO_TEN", "MOTA"))
    norm_lbl = _norm(label)
    nam_raw = _lay_str(row, ("NAMHOC", "DAOTAO_THOIGIANDAOTAO_NAMHOC"))
    m_nam = re.search(r"(20\d{2})", nam_raw) or re.search(r"(20\d{2})", norm_lbl)
    nam_i = int(m_nam.group(1)) if m_nam else 0

    ky_i = _to_int(row.get("HOCKY") or row.get("DAOTAO_THOIGIANDAOTAO_KY"), 0)
    if ky_i <= 0:
        m_ky = (
            re.search(r"(?:hk|hoc\s*ky|ki|ky)\s*([123])", norm_lbl)
            or re.search(r"20\d{2}\s*[-–/_]\s*20\d{2}\s*[-–/_]\s*([123])", norm_lbl)
        )
        ky_i = int(m_ky.group(1)) if m_ky else 0
    return (nam_i, ky_i, label, tg_id)


def _build_tc_maps_from_gpa(gpa_data):
    tc_by_ma = {}
    tc_by_id = {}
    if not isinstance(gpa_data, dict):
        return tc_by_ma, tc_by_id
    for rs_name, rows in gpa_data.items():
        if rs_name in ("rsDiemThanhPhan", "rsDiemTrungBinhChung") or not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            tc = _lay_so(r, ("HOCTRINH", "SOTINCHI", "DAOTAO_HOCPHAN_HOCTRINH", "TONGSOTINCHI", "SO_TC", "TC"), 0.0)
            if tc <= 0:
                continue
            ma = _lay_str(r, ("DAOTAO_HOCPHAN_MA", "MAHOCPHAN")).upper()
            hp_id = _lay_str(r, ("DAOTAO_HOCPHAN_ID", "HOCPHAN_ID")).upper()
            if ma:
                tc_by_ma[ma] = tc
            if hp_id:
                tc_by_id[hp_id] = tc
    return tc_by_ma, tc_by_id


def suy_don_gia_tu_tracuu(api, uid, ct_id, gpa_data=None, force_refresh=False, cfg=None, base_dir=None):
    """Tự suy đơn giá 1 TC thường từ lịch sử đăng ký #tracuu (cache 7 ngày theo từng user)."""
    if not force_refresh:
        cached = doc_don_gia_auto_cache(cfg=cfg, base_dir=base_dir)
        if cached:
            return cached
    if not uid:
        return None

    tc_by_ma, tc_by_id = _build_tc_maps_from_gpa(gpa_data)
    try:
        tg_rows = lay_thoi_gian_dang_ky_ca_nhan(api, uid)
    except Exception as e:
        logger.warning("[CaiThien #tracuu] Lỗi lay_thoi_gian_dang_ky_ca_nhan: %s", e)
        return None

    tg_items = []
    seen_tg = set()
    for r in tg_rows or []:
        if not isinstance(r, dict):
            continue
        key = _thoigian_sort_key(r)
        tg_id = key[3]
        if not tg_id or tg_id in seen_tg:
            continue
        seen_tg.add(tg_id)
        tg_items.append(key)
    tg_items.sort(reverse=True)

    had_error = False
    so_hocdi = 0
    so_thieu_tc = 0
    so_ngoai_nguong = 0
    ky_duyet = tg_items[:3]
    for _nam_i, _ky_i, tg_label, tg_id in ky_duyet:
        try:
            kh_rows = lay_ds_kehoach_dang_ky_ca_nhan(api, uid, tg_id)
        except Exception as e:
            had_error = True
            logger.warning("[CaiThien #tracuu] Lỗi lay_ds_kehoach_dang_ky_ca_nhan (%s): %s", tg_id, e)
            continue

        unit_prices = []
        for kh_row in kh_rows or []:
            if not isinstance(kh_row, dict):
                continue
            kh_id = _lay_str(kh_row, ("ID", "DANGKY_KEHOACHDANGKY_ID", "KEHOACHDANGKY_ID"))
            if not kh_id:
                continue
            kh_ct_id = _lay_str(kh_row, ("DAOTAO_CHUONGTRINH_ID", "CHUONGTRINH_ID")) or str(ct_id or "").strip()
            try:
                lhp_rows = lay_ket_qua_dang_ky_lhp(api, uid, kh_ct_id, kh_id, tg_id)
            except Exception as e:
                had_error = True
                logger.warning("[CaiThien #tracuu] Lỗi lay_ket_qua_dang_ky_lhp (%s/%s): %s", tg_id, kh_id, e)
                continue

            for r in lhp_rows or []:
                if not isinstance(r, dict):
                    continue
                kieu_ma = _lay_str(r, ("KIEUHOC_MA", "DAOTAO_KIEUHOC_MA")).upper()
                kieu_id = _lay_str(r, ("KIEUHOC_ID", "DAOTAO_KIEUHOC_ID"))
                if kieu_ma != "HOCDI" and kieu_id != KIEUHOC_HOCDI_ID:
                    continue

                phi_temp = _lay_so(r, ("TEMP_PHIPHAIDONG", "PHIPHAIDONG", "PHIBANDAU", "PHIGOC", "HOCPHIGOC"), 0.0)
                phi_sau = _lay_so(r, ("PHISAUKHITRUMIEN", "SOTIEN", "PHAINOP", "HOCPHI", "THANHTIEN"), 0.0)
                mien = _lay_so(r, ("TEMP_PHIDUOCMIEN", "PHIDUOCMIEN"), 0.0)
                if phi_temp > 0:
                    if mien > 0 and phi_sau > 0 and abs(phi_temp - phi_sau) < 1:
                        phi_co_so = phi_temp + mien
                    else:
                        phi_co_so = phi_temp
                elif phi_sau > 0:
                    phi_co_so = phi_sau + max(0.0, mien)
                else:
                    phi_co_so = 0.0
                if phi_co_so <= 0:
                    continue

                so_hocdi += 1
                tc = _lay_so(r, ("HOCTRINH", "SOTINCHI", "DAOTAO_HOCPHAN_HOCTRINH", "TONGSOTINCHI", "SO_TC", "TC"), 0.0)
                if tc <= 0:
                    ma = _lay_str(r, ("DAOTAO_HOCPHAN_MA", "MAHOCPHAN", "MA_HOCPHAN", "HOCPHAN_MA")).upper()
                    hp_id = _lay_str(r, ("DAOTAO_HOCPHAN_ID", "HOCPHAN_ID")).upper()
                    tc = tc_by_ma.get(ma, 0.0) or tc_by_id.get(hp_id, 0.0)
                if tc <= 0:
                    so_thieu_tc += 1
                    continue

                unit = int(round((phi_co_so / tc) / 1000.0)) * 1000
                if TRACUU_MIN_DON_GIA <= unit <= TRACUU_MAX_DON_GIA:
                    unit_prices.append(unit)
                else:
                    so_ngoai_nguong += 1

        if unit_prices:
            counts = Counter(unit_prices)
            max_cnt = max(counts.values())
            modes = [val for val, cnt in counts.items() if cnt == max_cnt]
            don_gia = int(modes[0]) if len(modes) == 1 else _median(modes)
            luu_don_gia_auto_cache(don_gia, tg_label, base_dir=base_dir)
            mo_ta = f"Tự suy từ lịch sử ĐK ({tg_label})" if tg_label else "Tự suy từ lịch sử ĐK"
            return {
                "don_gia_tc": don_gia,
                "nguon": "tracuu_auto",
                "ky_label": tg_label,
                "mo_ta": mo_ta,
            }

    logger.info(
        "[CaiThien #tracuu] Không suy được giá (kỳ=%s, HOCDI_có_phí=%s, thiếu_TC=%s, ngoài_ngưỡng=%s)",
        len(ky_duyet), so_hocdi, so_thieu_tc, so_ngoai_nguong,
    )
    if force_refresh and not had_error:
        xoa_don_gia_auto_cache(base_dir=base_dir)
    return None


def parse_don_gia(text):
    """Parse '/dongia' argument: trả về ('show', None) | ('auto', None) | ('value', int) | ('error', str)."""
    raw = str(text or "").strip()
    if not raw:
        return ("show", None)
    n = _norm(raw).replace(" ", "")
    if n in ("auto", "tudong", "reset", "xoa", "macdinh"):
        return ("auto", None)

    s = n
    suffixes = ("/tc", "tc", "vnd", "dong", "d")
    changed = True
    while changed:
        changed = False
        for suf in suffixes:
            if s.endswith(suf):
                s = s[:-len(suf)].strip()
                changed = True
                break

    mult = 1
    if s.endswith("k"):
        mult = 1000
        s = s[:-1]
    elif s.endswith("tr"):
        mult = 1_000_000
        s = s[:-2]

    if not s:
        return ("error", "Định dạng số tiền không hợp lệ.")

    if mult > 1:
        # 450k, 450.5k, 1,2tr
        s_num = s.replace(",", ".")
        if not re.fullmatch(r"\d+(\.\d+)?", s_num):
            return ("error", "Định dạng số tiền không hợp lệ.")
        val = int(round(float(s_num) * mult))
    else:
        # 450.000, 450,000, 450000
        s_num = re.sub(r"[.,_\s]", "", s)
        if not s_num.isdigit():
            return ("error", "Định dạng số tiền không hợp lệ.")
        val = int(s_num)

    if val <= 0:
        return ("error", "Đơn giá tín chỉ phải lớn hơn 0.")
    if val < MIN_DON_GIA_TC:
        return (
            "error",
            f"Đơn giá quá thấp (tối thiểu {_fmt_tien(MIN_DON_GIA_TC)}/TC). "
            "Nếu muốn cài 450.000đ, hãy gõ /dongia 450k.",
        )
    if val > MAX_DON_GIA_TC:
        return ("error", f"Đơn giá vượt ngưỡng hợp lý (tối đa {_fmt_tien(MAX_DON_GIA_TC)}/TC).")
    return ("value", val)


def _la_khoan_hoc_phi_thuong(row):
    text = " ".join(
        _lay_str(row, (k,))
        for k in (
            "NOIDUNG",
            "TAICHINH_CACKHOANTHU_TEN",
            "TENKHOANTHU",
            "KHOANTHU",
            "LOAIKHOAN",
            "KIEUHOC_TEN",
            "GHICHU",
            "DIENGIAI",
        )
    )
    tn = _norm(text)
    if any(kw in tn for kw in TU_KHOA_LOAI_TRU_HOC_PHI):
        return False
    # Chấp nhận dòng chi tiết học phần có sẵn đơn giá hoặc đủ (số tín chỉ + số tiền)
    co_don_gia = _lay_so(row, ("DONGIA", "DONGIA_TINCHI", "MUCDONG", "DONGIA_TC", "HOCPHI_1TC", "GIA_TINCHI"), 0.0) > 0
    co_tc = _lay_so(row, ("SOTINCHI", "TONGSOTINCHI", "HOCTRINH", "SO_TC", "TC"), 0.0) > 0
    co_tien = _lay_so(row, ("SOTIEN", "PHAINOP", "HOCPHI", "THANHTIEN", "TONGTIEN", "MUCTHU"), 0.0) > 0
    if co_don_gia or (co_tc and co_tien):
        return True
    # Nếu là dòng tổng hợp không có DONGIA/SOTINCHI mà không phải học phí/tín chỉ thì bỏ qua
    if tn and ("hoc phi" not in tn and "tin chi" not in tn and "hk" not in tn and "hoc ky" not in tn):
        return False
    return True


def _trich_nam_ky_tu_row(row):
    nam_r = _lay_str(row, ("NAMHOC", "DAOTAO_THOIGIANDAOTAO_NAMHOC"))
    ky_r = _to_int(row.get("HOCKY") or row.get("DAOTAO_THOIGIANDAOTAO_KY"), 0)
    if nam_r and ky_r > 0:
        return (nam_r, ky_r)
    text = _norm(
        " ".join(
            _lay_str(row, (k,))
            for k in ("NOIDUNG", "TAICHINH_CACKHOANTHU_TEN", "TENKHOANTHU", "GHICHU")
        )
    )
    m_nam = re.search(r"(20\d{2})\s*[-–/]\s*(20\d{2})", text)
    if not m_nam:
        m_nam = re.search(r"(20\d{2})", text)
    nam_str = m_nam.group(1) if m_nam else ""
    m_ky = re.search(r"(?:hk|hoc\s*ky|ki|ky)\s*([123])", text)
    ky_i = int(m_ky.group(1)) if m_ky else 0
    if nam_str and ky_i > 0:
        return (nam_str, ky_i)
    return ("", 0)


def _median(vals):
    if not vals:
        return 0
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return int(round(s[mid]))
    return int(round((s[mid - 1] + s[mid]) / 2.0))


def _gom_dong_taichinh(data):
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        rows = []
        for k, v in data.items():
            if k == "rsConDuHienTai":
                continue
            if isinstance(v, list):
                rows.extend(x for x in v if isinstance(x, dict))
        return rows
    return []


def uoc_luong_don_gia_tc(
    taichinh_data=None,
    taichinh_dkh_data=None,
    tc_theo_ky=None,
    phi_hp_map=None,
    cfg=None,
    tracuu_info=None,
    allow_tracuu_cache=True,
    base_dir=None,
):
    """Suy đơn giá 1 tín chỉ thường theo chuỗi ưu tiên: manual -> #tracuu -> API phí HP -> taichinhapi -> fallback kỳ."""
    cfg = doc_cfg_caithien(base_dir=base_dir) if cfg is None else cfg
    if isinstance(cfg, dict):
        dg_tay = _to_int(cfg.get("don_gia_tc"), 0)
        if dg_tay > 0:
            return {"don_gia_tc": dg_tay, "nguon": "manual", "mo_ta": "Đơn giá tự cài (/dongia)"}

    # Ưu tiên 2: Tự suy từ lịch sử đăng ký #tracuu (hoặc cache 7 ngày nếu được phép)
    if isinstance(tracuu_info, dict) and _to_int(tracuu_info.get("don_gia_tc"), 0) > 0:
        return tracuu_info
    if allow_tracuu_cache:
        cached = doc_don_gia_auto_cache(cfg=cfg, base_dir=base_dir)
        if cached:
            return cached

    # Ưu tiên 3: Học phí trực tiếp từ API nguyện vọng (nếu có)
    if isinstance(phi_hp_map, dict) and phi_hp_map:
        dg_api = []
        for info in phi_hp_map.values():
            if not isinstance(info, dict):
                continue
            dg = _to_float(info.get("don_gia"), 0.0)
            if MIN_DON_GIA_TC <= dg <= MAX_DON_GIA_TC:
                dg_api.append(dg)
                continue
            phi = _to_float(info.get("phi"), 0.0)
            tc = _to_float(info.get("tc"), 0.0)
            if phi > 0 and tc > 0:
                kten = _norm(info.get("kieu_ten", ""))
                divisor = tc * HE_SO_HOC_LAI if any(k in kten for k in ("hoc lai", "cai thien", "nang diem")) else tc
                ratio = phi / divisor
                if MIN_DON_GIA_TC <= ratio <= MAX_DON_GIA_TC:
                    dg_api.append(ratio)
        if dg_api:
            return {"don_gia_tc": _median(dg_api), "nguon": "api_phi_hp", "mo_ta": "Suy từ API phí học phần"}

    # Ưu tiên 4: Tự động suy từ taichinhapi (lay_thong_tin_hoc_phi + LayDSTinhTrangTaiChinhDKH)
    all_rows = _gom_dong_taichinh(taichinh_data) + _gom_dong_taichinh(taichinh_dkh_data)
    dg_truc_tiep = []
    dg_tu_tc = []
    dg_tu_ky = []
    tc_theo_ky = tc_theo_ky or {}

    for r in all_rows:
        if not _la_khoan_hoc_phi_thuong(r):
            continue
        dg = _lay_so(r, ("DONGIA", "DONGIA_TINCHI", "MUCDONG", "DONGIA_TC", "HOCPHI_1TC", "GIA_TINCHI"), 0.0)
        if MIN_DON_GIA_TC <= dg <= MAX_DON_GIA_TC:
            dg_truc_tiep.append(dg)
            continue
        tien = _lay_so(r, ("SOTIEN", "PHAINOP", "HOCPHI", "THANHTIEN", "TONGTIEN", "MUCTHU"), 0.0)
        tc = _lay_so(r, ("SOTINCHI", "TONGSOTINCHI", "HOCTRINH", "SO_TC", "TC"), 0.0)
        if tien > 0 and tc > 0:
            ratio = tien / tc
            if MIN_DON_GIA_TC <= ratio <= MAX_DON_GIA_TC:
                dg_tu_tc.append(ratio)
                continue
        if tien > 0 and tc_theo_ky:
            nam_r, ky_r = _trich_nam_ky_tu_row(r)
            if nam_r and ky_r > 0:
                nam_r_i = common.parse_nam_hoc(nam_r, 0)
                matched_tc = 0
                for (n_k, k_k), v_tc in tc_theo_ky.items():
                    if k_k != ky_r:
                        continue
                    n_k_i = common.parse_nam_hoc(n_k, 0)
                    if (nam_r_i > 0 and n_k_i > 0 and nam_r_i == n_k_i) or (
                        (nam_r_i == 0 or n_k_i == 0) and str(n_k).strip() == str(nam_r).strip()
                    ):
                        matched_tc = v_tc
                        break
                if matched_tc > 0:
                    ratio = tien / float(matched_tc)
                    if MIN_DON_GIA_TC <= ratio <= MAX_DON_GIA_TC:
                        dg_tu_ky.append(ratio)

    if dg_truc_tiep:
        return {"don_gia_tc": _median(dg_truc_tiep), "nguon": "api_dongia", "mo_ta": "Tự suy từ đơn giá cổng tài chính"}
    if dg_tu_tc:
        return {"don_gia_tc": _median(dg_tu_tc), "nguon": "api_ratio", "mo_ta": "Tự suy từ học phí/tín chỉ"}
    if dg_tu_ky:
        return {"don_gia_tc": _median(dg_tu_ky), "nguon": "api_ky_fallback", "mo_ta": "Tự suy từ học phí kỳ & tổng TC"}

    return {"don_gia_tc": 0, "nguon": "unknown", "mo_ta": "Chưa suy được tự động"}


# ============================================================
# F. Định dạng báo cáo & thông báo cá nhân hóa (plain text gọn)
# ============================================================

def _fmt_tc(tc):
    val = _to_float(tc, 0.0)
    return f"{int(val)}TC" if float(val).is_integer() else f"{val:g}TC"


def _tim_phi_tham_khao(mon, phi_hp_map):
    if not isinstance(phi_hp_map, dict):
        return 0
    for key in (mon.get("ma"), mon.get("hp_id")):
        if key and key in phi_hp_map:
            phi = _to_float(phi_hp_map[key].get("phi"), 0.0)
            if phi > 0:
                return int(round(phi))
    return 0


def _lay_phi_hien_thi(mon, don_gia_tc, phi_hp_map=None):
    phi_api = _tim_phi_tham_khao(mon, phi_hp_map)
    if phi_api > 0:
        return phi_api
    if don_gia_tc > 0 and mon.get("tc", 0) > 0:
        return tinh_hoc_phi_du_tinh(mon["tc"], don_gia_tc)
    return 0


def _fmt_dong_mon_de_xuat(mon, don_gia_tc, open_map=None, phi_hp_map=None, show_rank=None):
    prefix = f"{show_rank}. " if show_rank is not None else "• "
    ten = mon.get("ten") or mon.get("ma") or "Môn học"
    ma = mon.get("ma") or ""
    badge_mo = " 🟢" if (open_map and ma and ma in open_map) else ""
    tc_txt = _fmt_tc(mon.get("tc", 0))
    phi = _lay_phi_hien_thi(mon, don_gia_tc, phi_hp_map)
    phi_txt = f" · ~{_fmt_tien(phi)}" if phi > 0 else ""

    if not mon.get("tinh_gpa", True):
        info = f"   {tc_txt} · {mon['diem_chu']} · không tính GPA{phi_txt}"
    else:
        info = f"   {tc_txt} · {mon['diem_chu']} → B {mon.get('delta_b', 0.0):+.3f} | B+ {mon['delta_b_plus']:+.3f} | A {mon['delta_a']:+.3f}{phi_txt}"
    return f"{prefix}{ten}{badge_mo}\n{info}"


def _fmt_danh_sach_cai_thien_gon(top_n, don_gia_tc, open_map=None, phi_hp_map=None):
    """Hiển thị Ưu tiên cao (D, D+) đánh số và gom nhóm các môn C/C+ trùng thông số."""
    lines = []
    uu_tien = [m for m in top_n if m.get("diem_chu") in ("D", "D+")]
    con_lai = [m for m in top_n if m.get("diem_chu") not in ("D", "D+")]

    rank = 1
    if uu_tien:
        lines.append("Ưu tiên cao (D, D+)")
        for m in uu_tien:
            lines.append(_fmt_dong_mon_de_xuat(m, don_gia_tc, open_map=open_map, phi_hp_map=phi_hp_map, show_rank=rank))
            rank += 1

    if con_lai:
        groups = []
        group_map = {}
        for m in con_lai:
            phi = _lay_phi_hien_thi(m, don_gia_tc, phi_hp_map)
            key = (
                m.get("diem_chu", ""),
                m.get("tc", 0),
                round(float(m.get("delta_b", 0.0)), 3),
                round(float(m.get("delta_b_plus", 0.0)), 3),
                round(float(m.get("delta_a", 0.0)), 3),
                phi,
            )
            if key not in group_map:
                group_map[key] = []
                groups.append((key, group_map[key]))
            group_map[key].append(m)

        single_header_shown = bool(uu_tien)
        for (chu, tc, db0, db, da, phi), members in groups:
            if len(members) >= 2:
                if lines:
                    lines.append("")
                phi_suf = f" · ~{_fmt_tien(phi)}/môn" if phi > 0 else ""
                lines.append(f"Nhóm {chu} ({_fmt_tc(tc)} · B {db0:+.3f} | B+ {db:+.3f} | A {da:+.3f}{phi_suf})")
                for m in members:
                    badge_mo = " 🟢" if (open_map and m.get("ma") and m["ma"] in open_map) else ""
                    lines.append(f"• {m.get('ten') or 'Môn học'}{badge_mo}")
            else:
                if not single_header_shown:
                    if lines:
                        lines.append("")
                    lines.append("Gợi ý cải thiện")
                    single_header_shown = True
                lines.append(
                    _fmt_dong_mon_de_xuat(members[0], don_gia_tc, open_map=open_map, phi_hp_map=phi_hp_map, show_rank=rank)
                )
                rank += 1
    return lines


def tao_bao_cao_cai_thien(
    gpa_data,
    taichinh_data=None,
    taichinh_dkh_data=None,
    dot_state=None,
    gpa_muc_tieu=None,
    cfg=None,
    tracuu_info=None,
    phan_tich=None,
    base_dir=None,
):
    """Tạo báo cáo gọn /caithien [gpa] gồm lọc GDTC/GDQP, gom nhóm môn C, giả lập B/B+/A & học phí 1,5x."""
    pt = phan_tich if isinstance(phan_tich, dict) else phan_tich_bang_diem(gpa_data)
    open_map = (dot_state or {}).get("open_map") or {}
    phi_hp_map = (dot_state or {}).get("phi_hp_map") or {}
    dot_list = (dot_state or {}).get("dot_list") or []

    dg_info = uoc_luong_don_gia_tc(
        taichinh_data=taichinh_data,
        taichinh_dkh_data=taichinh_dkh_data,
        tc_theo_ky=pt["tc_theo_ky"],
        phi_hp_map=phi_hp_map,
        cfg=cfg,
        tracuu_info=tracuu_info,
        base_dir=base_dir,
    )
    don_gia_tc = dg_info["don_gia_tc"]

    f_all = pt["mon_f_gpa"] + pt["mon_f_khong_gpa"]
    lines = [f"🎯 Học cải thiện (GPA {pt['gpa_hien_tai']:.2f} · {pt['tc_tich_luy']} TC)"]
    if not f_all:
        lines.append("✅ Không nợ môn (F)")
    if don_gia_tc > 0:
        lines.append(
            f"💸 Học lại/cải thiện (1,5x): {_fmt_tien(don_gia_tc * HE_SO_HOC_LAI)}/TC (gốc {_fmt_tien(don_gia_tc)})"
        )
    else:
        lines.append("💸 Đơn giá: chưa có — /dongia 450k")
    if dot_list:
        lines.append(f"🟢 Đang mở {len(dot_list)} đợt ĐK — /dotdk")

    # Chế độ GPA mục tiêu
    if gpa_muc_tieu is not None:
        lines.append("")
        lines.append(f"Mục tiêu GPA {gpa_muc_tieu:.2f}")
        for nhan, d_moi in (
            ("Kịch bản đạt B (3.0)", 3.0),
            ("Kịch bản đạt B+ (3.5)", 3.5),
            ("Kịch bản đạt A (4.0)", 4.0),
        ):
            combo = chon_combo_muc_tieu(pt, gpa_muc_tieu, diem_gia_lap=d_moi, don_gia_tc=don_gia_tc)
            lines.append("")
            lines.append(nhan)
            if combo.get("da_dat_san"):
                lines.append(f"✅ GPA hiện tại ({pt['gpa_hien_tai']:.2f}) đã đạt {gpa_muc_tieu:.2f}")
                continue
            if not combo["ds_chon"]:
                lines.append("⚠️ Không có môn phù hợp để giả lập tăng GPA")
                continue
            for i, m in enumerate(combo["ds_chon"], 1):
                badge_mo = " 🟢" if (m.get("ma") and m["ma"] in open_map) else ""
                hp_txt = f" · ~{_fmt_tien(m['hoc_phi'])}" if m.get("hoc_phi", 0) > 0 else ""
                lines.append(
                    f"{i}. {m['ten']} ({m['diem_chu']} · {_fmt_tc(m['tc'])}){badge_mo} → {m['delta_chon']:+.3f}{hp_txt}"
                )
            tong_hp_txt = f" · ~{_fmt_tien(combo['hoc_phi'])}" if combo["hoc_phi"] > 0 else ""
            lines.append(
                f"Tổng: {len(combo['ds_chon'])} môn · {combo['tong_tc']} TC → "
                f"GPA {combo['gpa_sau']:.2f} ({combo['tong_delta']:+.3f}){tong_hp_txt}"
            )
            if combo.get("mo_rong_c_plus"):
                lines.append("ℹ️ Đã mở rộng sang môn C+")
            if not combo["dat_duoc"]:
                lines.append(f"⚠️ Chưa chạm đủ {gpa_muc_tieu:.2f} dù cải thiện hết môn hiện có")

    # Môn F bắt buộc
    if f_all:
        tong_tc_f = sum(m["tc"] for m in f_all)
        hp_f_txt = f" · ~{_fmt_tien(tinh_hoc_phi_du_tinh(tong_tc_f, don_gia_tc))}" if (don_gia_tc > 0 and tong_tc_f > 0) else ""
        lines.append("")
        lines.append(f"Bắt buộc học lại (F) · {len(f_all)} môn · {tong_tc_f} TC{hp_f_txt}")
        for m in f_all:
            lines.append(_fmt_dong_mon_de_xuat(m, don_gia_tc, open_map=open_map, phi_hp_map=phi_hp_map))

    # Top môn cải thiện (gom nhóm môn C trùng thông số)
    ds_ct = pt["mon_cai_thien"]
    top_n = ds_ct[:10]
    lines.append("")
    if top_n:
        lines.extend(_fmt_danh_sach_cai_thien_gon(top_n, don_gia_tc, open_map=open_map, phi_hp_map=phi_hp_map))
    else:
        lines.append("🎉 Không còn môn D/D+/C/C+ nào cần cải thiện")

    # Dòng chân gọn
    so_con_lai = len(ds_ct) - len(top_n)
    so_bo_qua = len(pt["mon_khong_gpa_bo_qua"])
    footer = []
    if so_con_lai > 0 and so_bo_qua > 0:
        footer.append(f"… +{so_con_lai} môn thấp hơn (bỏ qua {so_bo_qua} môn không tính GPA)")
    elif so_con_lai > 0:
        footer.append(f"… +{so_con_lai} môn thấp hơn")
    elif so_bo_qua > 0:
        footer.append(f"ℹ️ Bỏ qua {so_bo_qua} môn không tính GPA")
    footer.append("💡 Combo mục tiêu: /caithien 3.2")
    lines.append("")
    lines.extend(footer)
    return "\n".join(lines)


def tao_tom_tat_dot_moi(
    dot_moi=None,
    gpa_data=None,
    taichinh_data=None,
    taichinh_dkh_data=None,
    phi_hp_map=None,
    cfg=None,
    tracuu_info=None,
    phan_tich=None,
    base_dir=None,
):
    """Tạo thông báo gọn cá nhân hóa khi phát hiện đợt mở API mới."""
    lines = []
    open_map = {}

    if dot_moi:
        for kh in dot_moi:
            loai_tag = "#dangkyhoc" if kh["loai"] == "dkh" else "#nguyenvong"
            tg = f" ({kh.get('bat_dau') or '?'} → {kh.get('ket_thuc') or '?'})" if (kh.get("bat_dau") or kh.get("ket_thuc")) else ""
            hps = kh.get("hoc_phan") or []
            hp_txt = f" · {len(hps)} HP" if hps else ""
            lines.append(f"• {loai_tag}: {kh['ten']}{tg}{hp_txt}")
            for hp in hps:
                if hp.get("ma"):
                    open_map[hp["ma"]] = hp
        lines.append("")

    if gpa_data is not None or isinstance(phan_tich, dict):
        pt = phan_tich if isinstance(phan_tich, dict) else phan_tich_bang_diem(gpa_data)
        dg_info = uoc_luong_don_gia_tc(
            taichinh_data=taichinh_data,
            taichinh_dkh_data=taichinh_dkh_data,
            tc_theo_ky=pt["tc_theo_ky"],
            phi_hp_map=phi_hp_map,
            cfg=cfg,
            tracuu_info=tracuu_info,
            base_dir=base_dir,
        )
        don_gia_tc = dg_info["don_gia_tc"]

        f_all = pt["mon_f_gpa"] + pt["mon_f_khong_gpa"]
        ung_vien = f_all + pt["mon_cai_thien"]
        khop = [m for m in ung_vien if m.get("ma") and m["ma"] in open_map]
        if khop:
            lines.append(f"Khớp bảng điểm ({len(khop)} môn):")
            for m in khop[:8]:
                phi = _lay_phi_hien_thi(m, don_gia_tc, phi_hp_map)
                hp_txt = f" · ~{_fmt_tien(phi)}" if phi > 0 else ""
                lines.append(f"– {m['ten']} ({m['diem_chu']} · {_fmt_tc(m['tc'])}{hp_txt})")
            if len(khop) > 8:
                lines.append(f"… +{len(khop) - 8} môn khác")
            lines.append("")

        if f_all:
            tong_tc_f = sum(m["tc"] for m in f_all)
            hp_f = f" · ~{_fmt_tien(tinh_hoc_phi_du_tinh(tong_tc_f, don_gia_tc))}" if (don_gia_tc > 0 and tong_tc_f > 0) else ""
            lines.append(f"Bắt buộc học lại (F) · {len(f_all)} môn · {tong_tc_f} TC{hp_f}")
            for m in f_all[:5]:
                note = " · không tính GPA" if not m.get("tinh_gpa", True) else ""
                lines.append(f"• {m['ten']} ({_fmt_tc(m['tc'])}{note})")
            lines.append("")

        top_ct = pt["mon_cai_thien"][:5]
        if top_ct:
            lines.append(f"Gợi ý cải thiện (GPA {pt['gpa_hien_tai']:.2f}):")
            for m in top_ct:
                phi = _lay_phi_hien_thi(m, don_gia_tc, phi_hp_map)
                hp_txt = f" · ~{_fmt_tien(phi)}" if phi > 0 else ""
                lines.append(
                    f"• {m['ten']} ({m['diem_chu']} · {_fmt_tc(m['tc'])}) → A {m['delta_a']:+.3f}{hp_txt}"
                )
            lines.append("")

        if don_gia_tc > 0:
            lines.append(f"💸 Học lại/cải thiện (1,5x): {_fmt_tien(don_gia_tc * HE_SO_HOC_LAI)}/TC (gốc {_fmt_tien(don_gia_tc)})")
        else:
            lines.append("💸 Đơn giá: chưa có — /dongia 450k")
    else:
        lines.append("💡 Xem gợi ý môn & học phí: /caithien")

    return "\n".join(lines).strip()


def format_bao_cao_dot_dk(dot_state, gpa_data=None, bat_canh_dk=None, base_dir=None):
    """Định dạng gọn lệnh /dotdk (chỉ 2 cổng API #dangkyhoc & #nguyenvong)."""
    dot_list = (dot_state or {}).get("dot_list") or []
    errors = (dot_state or {}).get("errors") or {}
    if bat_canh_dk is None:
        bat_canh_dk = doc_bat_canh_dk(base_dir=base_dir)
    ung_vien = []
    if gpa_data is not None and dot_list:
        pt = phan_tich_bang_diem(gpa_data)
        ung_vien = pt["mon_f_gpa"] + pt["mon_f_khong_gpa"] + pt["mon_cai_thien"]

    lines = ["📡 Trạng thái đăng ký học", ""]
    for loai, nhan in (("dkh", "#dangkyhoc"), ("nv", "#nguyenvong")):
        plans = [kh for kh in dot_list if kh.get("loai") == loai]
        if plans:
            lines.append(f"• {nhan}: 🟢 Đang mở ({len(plans)} đợt)")
            for kh in plans:
                tg = f" ({kh['bat_dau'] or '?'} → {kh['ket_thuc'] or '?'})" if (kh.get("bat_dau") or kh.get("ket_thuc")) else ""
                hps = kh.get("hoc_phan") or []
                hp_txt = f" · {len(hps)} HP" if hps else ""
                lines.append(f"  {kh['ten']}{tg}{hp_txt}")
                if ung_vien and hps:
                    ma_set = {hp["ma"] for hp in hps if hp.get("ma")}
                    khop = [m for m in ung_vien if m.get("ma") and m["ma"] in ma_set]
                    if khop:
                        lines.append(f"  Khớp bảng điểm ({len(khop)} môn):")
                        for m in khop[:8]:
                            lines.append(f"  – {m['ten']} ({m['diem_chu']} · {_fmt_tc(m['tc'])})")
                        if len(khop) > 8:
                            lines.append(f"  … +{len(khop) - 8} môn khác")
        elif loai in errors or "ctdt" in errors:
            lines.append(f"• {nhan}: ⚠️ Lỗi ({errors.get(loai) or errors.get('ctdt')})")
        else:
            lines.append(f"• {nhan}: ⚪ Đang đóng")

    lines.append("")
    if bat_canh_dk:
        lines.append("🔔 Tự canh cổng SV mỗi 15 phút: ĐANG BẬT (im lặng 23h–06h)")
    else:
        lines.append("🔕 Tự canh cổng SV: ĐANG TẮT · Bấm nút hoặc /canhdk để bật")
    return "\n".join(lines)
