"""Module canh đợt đăng ký học lại / cải thiện, dự tính học phí 1,5x & đề xuất môn cải thiện."""

import json
import os
import re
import time
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

KEY_AD = "AzzSystem"
HE_SO_HOC_LAI = 1.5
URL_WEB_DAO_TAO = "https://hunre.edu.vn/Dao-tao-dai-hoc"
UA_WEB = (
    "Mozilla/5.0 (Linux; Android 12; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)

API_BASES = {
    "DKH": "https://student.hunre.edu.vn/dangkyhocapi/api/",
    "TS": "https://student.hunre.edu.vn/quanlytuyensinhapi/api/",
    "NS": "https://student.hunre.edu.vn/nhansuapi/api/",
    "XLHV": "https://student.hunre.edu.vn/xulyhocvuapi/api/",
    "TN": "https://student.hunre.edu.vn/totnghiepapi/api/",
    "TC": "https://student.hunre.edu.vn/taichinhapi/api/",
    "SV": "https://student.hunre.edu.vn/sinhvienapi/api/",
    "CMS": "https://student.hunre.edu.vn/cmsapi/api/",
}

FILE_CFG = "caithien_cfg.json"
FILE_DOT_API = "dot_dkh_api_cu.json"
FILE_DOT_WEB = "dot_dangky_web_cu.json"

KEY_TEN_MON = "P.DAOTAO_HOCPHAN_TEN||CASEWHENCT.DAOTAO_HOCPHAN_IDISNULLTHEN'(NGOAICHUONGTRINH)'ELSE''END"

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


def bo_dau_vn(s):
    s = str(s or "").replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _norm(s):
    return " ".join(bo_dau_vn(s).lower().split())


def _to_int(v, default=0):
    try:
        return int(float(v))
    except (ValueError, TypeError):
        return default


def _to_float(v, default=0.0):
    try:
        if isinstance(v, str):
            v = v.strip().replace(",", ".")
        return float(v)
    except (ValueError, TypeError):
        return default


def _fmt_tien(v):
    try:
        return f"{int(round(float(v or 0))):,}".replace(",", ".") + "đ"
    except Exception:
        return str(v or 0)


def _doc_json_an_toan(path, default=None):
    fallback = {} if default is None else default
    if not os.path.exists(path):
        return fallback
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(fallback)) else fallback
    except Exception as e:
        print(f"[CaiThien JSON] Lỗi đọc {path}: {e}")
        return fallback


def _ghi_json_an_toan(path, data, mode=0o600):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
    os.replace(tmp, path)
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _trich_ds_rows(res):
    if isinstance(res, list):
        return [x for x in res if isinstance(x, dict)]
    if isinstance(res, dict):
        for v in res.values():
            if isinstance(v, list):
                rows = [x for x in v if isinstance(x, dict)]
                if rows:
                    return rows
        return []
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


def _log_raw_sample_once(tag, rows):
    if not rows or tag in _LOGGED_RAW_SAMPLES:
        return
    _LOGGED_RAW_SAMPLES.add(tag)
    try:
        print(f"[CaiThien RAW:{tag}] {json.dumps(rows[0], ensure_ascii=False)[:1000]}", flush=True)
    except Exception as e:
        print(f"[CaiThien RAW:{tag}] (lỗi serialize: {e})", flush=True)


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
            print(f"[CaiThien] lay_ctdt_dkh ({prefix}) lỗi: {e}")
    return ""


def lay_ds_kehoach_dkh(api, uid, ct_id):
    action = "NS_DKH_CHUNG2_MH/DSA4BRIKJAkuICIpBSAvJgo4CS4i"
    payload = {
        "action": action,
        "func": "pkg_dangkyhoc_chung2.LayDSKeHoachDangKyHoc",
        "iM": KEY_AD,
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
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    rows = _trich_ds_rows(res)
    _log_raw_sample_once("kehoach_nguyenvong", rows)
    return rows


def lay_ds_kieu_nguyenvong(api, uid, ct_id, kh_id):
    action = "DKH_NguyenVong_MH/DSA4BRIKKCQ0BSAvJgo4FSkkLgokCS4gIikP"
    payload = {
        "action": action,
        "func": "pkg_dangky_nguyenvong.LayDSKieuDangKyTheoKeHoach",
        "iM": KEY_AD,
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strDangKy_KeHoachDangKy_Id": kh_id,
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    return _trich_ds_rows(res)


def lay_ds_hp_chua_dk_nguyenvong(api, uid, ct_id, kh_id, kieu_id=""):
    action = "DKH_NguyenVong_MH/DSA4BRIJLiIRKSAvAik0IAUgLyYKOAPP"
    payload = {
        "action": action,
        "func": "pkg_dangky_nguyenvong.LayDSHocPhanChuaDangKy",
        "iM": KEY_AD,
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strDangKy_KeHoachDangKy_Id": kh_id,
        "strKieuHoc_Id": str(kieu_id or ""),
        "strNguoiThucHien_Id": uid,
    }
    res = api(action, payload, base_url=API_BASES["DKH"])
    return _trich_ds_rows(res)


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
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strDangKy_KeHoachDangKy_Id": kh_id,
        "strQLSV_NguoiHoc_Id": uid,
        "strNguoiThucHien_Id": uid,
        "strNguonDuLieu_Id": "",
    }
    return api(action, payload, base_url=API_BASES["TC"])


def lay_phi_theo_hocphan(api, uid, ct_id, kh_id, kieu_id="", ds_hp_id=""):
    if isinstance(ds_hp_id, (list, tuple, set)):
        ds_hp_id = ",".join(str(x).strip() for x in ds_hp_id if str(x).strip())
    action = "TC_TinhTien_MH/DSA4BRIRKSgVKSQuCS4iESkgLwPP"
    payload = {
        "action": action,
        "func": "pkg_taichinh_tinhtien.LayDSPhiTheoHocPhan",
        "iM": KEY_AD,
        "strQLSV_NguoiHoc_Id": uid,
        "strDaoTao_ChuongTrinh_Id": ct_id,
        "strDangKy_KeHoachDangKy_Id": kh_id,
        "strKieuHoc_Id": str(kieu_id or ""),
        "strDaoTao_HocPhan_Ids": str(ds_hp_id or ""),
        "strNguoiThucHien_Id": uid,
    }
    return api(action, payload, base_url=API_BASES["TC"])


# ============================================================
# B. Theo dõi website hunre.edu.vn/Dao-tao-dai-hoc
# ============================================================

_DATE_RE = re.compile(r"\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})\b")
_DK_TIME_RE = re.compile(
    r"(th[oờ]i\s*gian\s*[dđ][aă]ng\s*k[yý](?:[^\n.]|\.(?=\d)){0,180}|"
    r"[dđ][aă]ng\s*k[yý]\s*t[uừ](?:[^\n.]|\.(?=\d)){0,180}|"
    r"t[uừ]\s*\d{1,2}[:h]\d{0,2}\s*ng[aà]y(?:[^\n.]|\.(?=\d)){0,140}|"
    r"t[uừ]\s*ng[aà]y\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\s*[dđ][eế]n(?:[^\n.]|\.(?=\d)){0,100})",
    re.I,
)


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() in ("script", "style", "noscript"):
            self._skip += 1
        elif tag.lower() in ("p", "br", "li", "tr", "div", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag.lower() in ("script", "style", "noscript") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data):
        if self._skip == 0:
            self.parts.append(data)

    def get_text(self):
        raw = "".join(self.parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)


class _ArticleLinkParser(HTMLParser):
    """Trích danh sách (title, href, context_text) từ trang danh sách thông báo HUNRE."""

    def __init__(self):
        super().__init__()
        self._skip = 0
        self._containers = []
        self._cur_a = None
        self.items = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip += 1
            return
        if self._skip > 0:
            return
        ad = dict(attrs)
        if t in ("article", "li", "tr", "div", "p"):
            self._containers.append({"tag": t, "text": []})
        if t == "a":
            href = (ad.get("href") or "").strip()
            title_attr = (ad.get("title") or "").strip()
            self._cur_a = {
                "href": href,
                "title_attr": title_attr,
                "text": [],
                "container": self._containers[-1] if self._containers else None,
            }

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            if self._skip > 0:
                self._skip -= 1
            return
        if self._skip > 0:
            return
        if t == "a" and self._cur_a is not None:
            a = self._cur_a
            self._cur_a = None
            text = " ".join("".join(a["text"]).split()).strip()
            title = text if len(text) >= len(a["title_attr"]) else a["title_attr"]
            self.items.append({"title": title, "href": a["href"], "context": "", "_container": a["container"]})
        if t in ("article", "li", "tr", "div", "p") and self._containers:
            for idx in range(len(self._containers) - 1, -1, -1):
                if self._containers[idx]["tag"] == t:
                    popped = self._containers.pop(idx)
                    txt = " ".join(" ".join(popped["text"]).split()).strip()
                    if txt and self._containers:
                        self._containers[-1]["text"].append(" " + txt)
                    break

    def handle_data(self, data):
        if self._skip > 0:
            return
        if self._cur_a is not None:
            self._cur_a["text"].append(data)
        if self._containers:
            self._containers[-1]["text"].append(data)

    def get_items(self):
        for it in self.items:
            c = it.pop("_container", None)
            if c is not None:
                it["context"] = " ".join(" ".join(c["text"]).split()).strip()
        return self.items


def _la_bai_dang_ky_hoc_lai(title):
    t = _norm(title)
    if len(t) < 12:
        return False
    co_chinh = any(k in t for k in ("hoc lai", "cai thien", "ky phu", "ki phu"))
    co_ngu_canh = any(k in t for k in ("dang ky", "mo lop", "ke hoach", "thong bao"))
    if not (co_chinh and co_ngu_canh):
        return False
    # Loại trừ bài chỉ là lịch thi hoặc thời khóa biểu
    if ("lich thi" in t or "thoi khoa bieu" in t) and not any(k in t for k in ("dang ky", "mo lop")):
        return False
    return True


def parse_danh_sach_web_dao_tao(html_text, base_url=URL_WEB_DAO_TAO):
    parser = _ArticleLinkParser()
    parser.feed(html_text or "")
    out = []
    seen = set()
    for it in parser.get_items():
        title = (it.get("title") or "").strip()
        href = (it.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        if not _la_bai_dang_ky_hoc_lai(title):
            continue
        full_url = urljoin(base_url, href)
        if full_url in seen:
            continue
        seen.add(full_url)
        ctx = it.get("context") or ""
        m_date = _DATE_RE.search(title) or _DATE_RE.search(ctx)
        ngay = m_date.group(1) if m_date else ""
        out.append({"title": title, "url": full_url, "date": ngay, "thoi_gian_dk": ""})
    return out


def trich_xuat_thoi_gian_dang_ky(html_text):
    parser = _TextExtractor()
    parser.feed(html_text or "")
    text = parser.get_text()
    m = _DK_TIME_RE.search(text)
    if m:
        snippet = " ".join(m.group(1).split()).strip(" .,:;-")
        return snippet[:220]
    return ""


def lay_thong_bao_dang_ky_web(url=URL_WEB_DAO_TAO, timeout=20, fetch_details=False):
    r = requests.get(url, headers={"User-Agent": UA_WEB}, timeout=timeout)
    r.raise_for_status()
    r.encoding = r.encoding or "utf-8"
    ds = parse_danh_sach_web_dao_tao(r.text, base_url=url)
    if fetch_details:
        for item in ds[:5]:
            try:
                rd = requests.get(item["url"], headers={"User-Agent": UA_WEB}, timeout=15)
                rd.raise_for_status()
                rd.encoding = rd.encoding or "utf-8"
                tg = trich_xuat_thoi_gian_dang_ky(rd.text)
                if tg:
                    item["thoi_gian_dk"] = tg
                if not item.get("date"):
                    m = _DATE_RE.search(rd.text)
                    if m:
                        item["date"] = m.group(1)
            except Exception:
                pass
    return ds


def kiem_tra_dot_web_moi(root_dir, trong_gio_yen_tinh_fn=None, url=URL_WEB_DAO_TAO):
    path = os.path.join(root_dir, FILE_DOT_WEB)
    ds = lay_thong_bao_dang_ky_web(url=url, fetch_details=False)
    map_moi = {it["url"]: it for it in ds if it.get("url")}
    if not os.path.exists(path):
        _ghi_json_an_toan(path, map_moi)
        return []
    map_cu = _doc_json_an_toan(path, {})
    moi = [v for k, v in map_moi.items() if k not in map_cu]
    if not moi:
        return []
    if trong_gio_yen_tinh_fn and trong_gio_yen_tinh_fn():
        return []
    for item in moi:
        try:
            rd = requests.get(item["url"], headers={"User-Agent": UA_WEB}, timeout=15)
            rd.raise_for_status()
            rd.encoding = rd.encoding or "utf-8"
            tg = trich_xuat_thoi_gian_dang_ky(rd.text)
            if tg:
                item["thoi_gian_dk"] = tg
        except Exception:
            pass
    merged = dict(map_cu)
    merged.update(map_moi)
    if len(merged) > 200:
        keys = list(merged.keys())[-200:]
        merged = {k: merged[k] for k in keys}
    _ghi_json_an_toan(path, merged)
    return moi


# ============================================================
# C. Canh đợt đăng ký qua API cổng sinh viên (theo từng user)
# ============================================================

def _chuan_hoa_hoc_phan_mo(r, loai_dot="dkh", default_kieu=""):
    ma = _lay_str(r, ("MAHOCPHAN", "MA_HOCPHAN", "DAOTAO_HOCPHAN_MA", "HOCPHAN_MA", "MA")).upper()
    ten = _lay_str(r, (KEY_TEN_MON, "TENHOCPHAN", "TEN_HOCPHAN", "DAOTAO_HOCPHAN_TEN", "HOCPHAN_TEN", "TEN"))
    hp_id = _lay_str(r, ("DAOTAO_HOCPHAN_ID", "HOCPHAN_ID", "ID"))
    tc = _lay_so(r, ("HOCTRINH", "SOTINCHI", "DAOTAO_HOCPHAN_HOCTRINH", "TONGSOTINCHI", "SO_TC", "TC"), 0.0)
    kieu_ten = _lay_str(r, ("KIEUHOC_TEN", "DAOTAO_KIEUHOC_TEN", "HINHTHUCHOC_TEN", "TENKIEUHOC"), default_kieu)
    kieu_id = _lay_str(r, ("KIEUHOC_ID", "DAOTAO_KIEUHOC_ID", "DAOTAO_KIEUHOC_MA", "KIEUDANGKY_ID"))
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
    return {
        "key": f"{loai}:{pid}" if pid else f"{loai}:{_norm(ten)}",
        "loai": loai,
        "id": pid,
        "ten": ten,
        "bat_dau": bat_dau,
        "ket_thuc": ket_thuc,
        "hoc_phan": [],
        "kieu_dk": [],
        "phi_hp": {},
    }


def _trich_phi_hp_map(res):
    """Chuyển kết quả LayDSPhiTheoHocPhan thành dict {ma_or_id: {phi, don_gia, tc, raw}}."""
    out = {}
    for r in _trich_ds_rows(res):
        ma = _lay_str(r, ("MAHOCPHAN", "DAOTAO_HOCPHAN_MA", "HOCPHAN_MA", "MA")).upper()
        hp_id = _lay_str(r, ("DAOTAO_HOCPHAN_ID", "HOCPHAN_ID"))
        phi = _lay_so(r, ("SOTIEN", "THANHTIEN", "PHAINOP", "HOCPHI", "MUCTHU", "TIEN"), 0.0)
        don_gia = _lay_so(r, ("DONGIA", "DONGIA_TINCHI", "MUCDONG", "DONGIA_TC"), 0.0)
        tc = _lay_so(r, ("HOCTRINH", "SOTINCHI", "TONGSOTINCHI", "SO_TC", "TC"), 0.0)
        if phi <= 0 and don_gia <= 0:
            continue
        info = {"phi": phi, "don_gia": don_gia, "tc": tc, "kieu_ten": _lay_str(r, ("KIEUHOC_TEN", "DAOTAO_KIEUHOC_TEN"))}
        if ma:
            out[ma] = info
        if hp_id:
            out[hp_id] = info
    return out


def lay_trang_thai_dot_api(api, uid, ct_id):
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

    # 1. #dangkyhoc
    try:
        ds_dkh = lay_ds_kehoach_dkh(api, uid, ct_id)
        for raw_kh in ds_dkh:
            kh = _chuan_hoa_kehoach(raw_kh, "dkh")
            if kh["id"]:
                try:
                    raw_hps = lay_ds_hocphan_dang_to_chuc(api, uid, ct_id, kh["id"])
                    for rh in raw_hps:
                        hp = _chuan_hoa_hoc_phan_mo(rh, "dkh")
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
                    kieu_list = lay_ds_kieu_nguyenvong(api, uid, ct_id, kh["id"])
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
                    if kieu_list:
                        first = kieu_list[0]
                        kieu_targets.append((
                            _lay_str(first, ("ID", "KIEUHOC_ID", "DAOTAO_KIEUHOC_ID", "KIEUDANGKY_ID")),
                            _lay_str(first, ("TEN", "KIEUHOC_TEN", "DAOTAO_KIEUHOC_TEN", "MOTA")),
                        ))
                    else:
                        kieu_targets.append(("", ""))

                for kid, kten in kieu_targets:
                    try:
                        raw_hps = lay_ds_hp_chua_dk_nguyenvong(api, uid, ct_id, kh["id"], kid)
                        hp_ids = []
                        for rh in raw_hps:
                            hp = _chuan_hoa_hoc_phan_mo(rh, "nv", default_kieu=kten)
                            kh["hoc_phan"].append(hp)
                            if hp["hp_id"]:
                                hp_ids.append(hp["hp_id"])
                            if hp["ma"]:
                                old = open_map.get(hp["ma"])
                                if not old or (hp["la_hoc_lai_cai_thien"] and not old.get("la_hoc_lai_cai_thien")):
                                    open_map[hp["ma"]] = hp
                        if hp_ids:
                            try:
                                res_phi = lay_phi_theo_hocphan(api, uid, ct_id, kh["id"], kid, hp_ids)
                                pmap = _trich_phi_hp_map(res_phi)
                                kh["phi_hp"].update(pmap)
                                phi_hp_map.update(pmap)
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


def kiem_tra_dot_api_user(api, uid, ct_id, trong_gio_yen_tinh_fn=None):
    """So sánh đợt mở API hiện tại với dot_dkh_api_cu.json trong cwd của user."""
    state = lay_trang_thai_dot_api(api, uid, ct_id)
    errors = state["errors"]
    dot_list = state["dot_list"]

    lan_dau = not os.path.exists(FILE_DOT_API)
    map_cu = {} if lan_dau else _doc_json_an_toan(FILE_DOT_API, {})

    keep_prefixes = []
    if "dkh" in errors or "ctdt" in errors:
        keep_prefixes.append("dkh:")
    if "nv" in errors or "ctdt" in errors:
        keep_prefixes.append("nv:")

    moi = [kh for kh in dot_list if kh["key"] not in map_cu]
    yen_tinh = bool(trong_gio_yen_tinh_fn and trong_gio_yen_tinh_fn())

    if lan_dau and not dot_list and not ("dkh" in errors and "nv" in errors) and "ctdt" not in errors:
        _ghi_json_an_toan(FILE_DOT_API, {})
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

    if not ("dkh" in errors and "nv" in errors) and "ctdt" not in errors:
        map_moi = _luu_dot_api_summary(dot_list, keep_prefixes=keep_prefixes, old_map=map_cu)
        if map_moi != map_cu or lan_dau:
            _ghi_json_an_toan(FILE_DOT_API, map_moi)

    return {
        "moi": moi,
        "hien_tai": dot_list,
        "open_map": state["open_map"],
        "phi_hp_map": state["phi_hp_map"],
        "errors": errors,
        "ct_id": state["ct_id"],
    }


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
    rows = (data.get("rsDiemTrungBinhChung") or []) if isinstance(data, dict) else []
    if not rows:
        return None, 0, {}

    def _lan(x):
        return _to_int(x.get("THUOCTINHLANTINH"))

    def _ky(x):
        return _to_int(x.get("DAOTAO_THOIGIANDAOTAO_KY") or x.get("HOCKY"))

    def _nam(x):
        return str(x.get("DAOTAO_THOIGIANDAOTAO_NAMHOC") or x.get("NAMHOC") or "").strip()

    def _loai(x):
        return str(x.get("LOAIDIEMTRUNGBINH_MA") or "").upper()

    def _pv(x):
        return str(x.get("PHAMVITONGHOPDIEM_TEN") or "").upper()

    def _thang(x):
        return str(x.get("THANGDIEM_MA") or "").strip()

    def _diem(x):
        return _to_float(x.get("DIEMTRUNGBINH"), 0.0)

    base = [x for x in rows if _lan(x) == 0] or rows

    # Tổng hợp số tín chỉ theo từng học kỳ (dùng làm fallback suy đơn giá học phí)
    tc_theo_ky = {}
    for x in base:
        if _pv(x) in ("HOCKY", "KY", "MOTKY"):
            nam_s = _nam(x)
            ky_i = _ky(x)
            tc = _to_int(x.get("TONGSOTINCHI"))
            if nam_s and ky_i > 0 and tc > 0:
                tc_theo_ky[(nam_s, ky_i)] = max(tc_theo_ky.get((nam_s, ky_i), 0), tc)

    tong_pool = [x for x in base if _pv(x) in ("TOANKHOA", "CAKHOA") and _diem(x) > 0]
    if not tong_pool:
        tong_pool = [x for x in base if _pv(x) == "NHIEUKY" and _diem(x) > 0]
    tl_pool = (
        [x for x in tong_pool if "TICHLUY" in _loai(x)]
        or [x for x in tong_pool if "CHUNG" in _loai(x)]
        or tong_pool
    )
    if not tl_pool:
        return None, 0, tc_theo_ky

    max_key = max(((_nam(x), _ky(x)) for x in tl_pool), default=("", 0))
    latest = [x for x in tl_pool if (_nam(x), _ky(x)) == max_key]

    gpa_4 = None
    for x in latest:
        if _thang(x) == "4":
            gpa_4 = _diem(x)
            break
    if gpa_4 is None:
        for x in latest:
            d = _diem(x)
            if 0 < d <= 4.0:
                gpa_4 = d
                break

    tc_tl = 0
    for key_tc in ("SOTCTINHTB", "TONGSOTINCHITICHLUY", "SOTCDAT", "TONGSOTINCHI"):
        tc_tl = max((_to_int(x.get(key_tc)) for x in latest), default=0)
        if tc_tl > 0:
            break
    if tc_tl == 0:
        for key_tc in ("SOTCTINHTB", "SOTCDAT", "TONGSOTINCHI"):
            tc_tl = max(
                (_to_int(x.get(key_tc)) for x in base if _pv(x) in ("TOANKHOA", "CAKHOA", "NHIEUKY")),
                default=0,
            )
            if tc_tl > 0:
                break

    return gpa_4, tc_tl, tc_theo_ky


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
    """Phân tích bảng điểm KetQuaHocTapCaNhan, lọc môn không tính GPA & tính ΔGPA B+/A."""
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
            nam = _to_int(r.get("NAMHOC") or r.get("DAOTAO_THOIGIANDAOTAO_NAMHOC"))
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


def chon_combo_muc_tieu(phan_tich, gpa_muc_tieu, diem_gia_lap=4.0, don_gia_tc=0):
    """Chọn tham lam combo môn ít tín chỉ/chi phí nhất để chạm GPA mục tiêu."""
    gpa_cur = float(phan_tich.get("gpa_hien_tai") or 0.0)
    tc_cur = float(phan_tich.get("tc_tich_luy") or 0.0)
    muc_tieu = float(gpa_muc_tieu)

    if gpa_cur >= muc_tieu:
        return {
            "muc_tieu": muc_tieu,
            "diem_gia_lap": diem_gia_lap,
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
    nhom_ddc = [m for m in phan_tich.get("mon_cai_thien", []) if m.get("diem_chu") in ("D", "D+", "C") and m.get("tc", 0) > 0]
    nhom_cp = [m for m in phan_tich.get("mon_cai_thien", []) if m.get("diem_chu") == "C+" and m.get("tc", 0) > 0]

    def _eff(m):
        d = tinh_delta_gpa(m["tc"], m["diem_4"], diem_gia_lap, tc_cur, la_mon_f=m["la_mon_f"], gpa_hien_tai=gpa_cur)
        return d / float(m["tc"]) if m["tc"] > 0 else 0.0

    # Ưu tiên F -> D/D+/C -> (tự mở rộng C+ nếu chưa đủ)
    nhom_f.sort(key=lambda m: (-_eff(m), -m["tc"], m["ten"].lower()))
    nhom_ddc.sort(key=lambda m: (-_eff(m), m["diem_4"], -m["tc"], m["ten"].lower()))
    nhom_cp.sort(key=lambda m: (-_eff(m), -m["tc"], m["ten"].lower()))

    ds_chon = []
    cur_gpa = gpa_cur
    cur_tc = tc_cur
    mo_rong_c_plus = False

    for pool_name, pool in (("f", nhom_f), ("ddc", nhom_ddc), ("cp", nhom_cp)):
        if cur_gpa >= muc_tieu - 1e-9:
            break
        for m in pool:
            if cur_gpa >= muc_tieu - 1e-9:
                break
            d = tinh_delta_gpa(m["tc"], m["diem_4"], diem_gia_lap, cur_tc, la_mon_f=m["la_mon_f"], gpa_hien_tai=cur_gpa)
            if not m["la_mon_f"] and d <= 0:
                continue
            if pool_name == "cp":
                mo_rong_c_plus = True
            if m["la_mon_f"]:
                cur_tc += float(m["tc"])
            cur_gpa = max(0.0, min(4.0, cur_gpa + d))
            entry = dict(m)
            entry["delta_chon"] = d
            entry["hoc_phi"] = tinh_hoc_phi_du_tinh(m["tc"], don_gia_tc)
            ds_chon.append(entry)

    tong_tc = sum(m["tc"] for m in ds_chon)
    return {
        "muc_tieu": muc_tieu,
        "diem_gia_lap": diem_gia_lap,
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


def doc_cfg_caithien():
    return _doc_json_an_toan(FILE_CFG, {})


def luu_ctdt_cache(ct_id):
    ct_id = str(ct_id or "").strip()
    if not ct_id or ct_id == "__CHUONGTRINH_ID__":
        return doc_cfg_caithien()
    cfg = doc_cfg_caithien()
    cfg["chuongtrinh_id"] = ct_id
    _ghi_json_an_toan(FILE_CFG, cfg)
    return cfg


def luu_don_gia_thu_cong(don_gia_tc):
    cfg = doc_cfg_caithien()
    if don_gia_tc is None or int(round(float(don_gia_tc))) <= 0:
        cfg.pop("don_gia_tc", None)
    else:
        cfg["don_gia_tc"] = int(round(float(don_gia_tc)))
    _ghi_json_an_toan(FILE_CFG, cfg)
    return cfg


def parse_don_gia(text):
    """Parse '/dongia' argument: trả về ('auto', None) | ('value', int) | ('error', str)."""
    raw = str(text or "").strip()
    if not raw:
        return ("show", None)
    n = _norm(raw).replace(" ", "")
    if n in ("auto", "tudong", "reset", "xoa", "mac dinh", "macdinh"):
        return ("auto", None)

    s = n
    for suf in ("vnd", "dong", "d", "/tc", "tc"):
        if s.endswith(suf):
            s = s[:-len(suf)]
    s = s.strip()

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
        for v in data.values():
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
):
    """Suy đơn giá 1 tín chỉ thường theo chuỗi ưu tiên: manual -> API phí HP -> taichinhapi -> fallback kỳ."""
    cfg = doc_cfg_caithien() if cfg is None else cfg
    if isinstance(cfg, dict):
        dg_tay = _to_int(cfg.get("don_gia_tc"), 0)
        if dg_tay > 0:
            return {"don_gia_tc": dg_tay, "nguon": "manual", "mo_ta": "Đơn giá tự cài (/dongia)"}

    # Ưu tiên 2: Học phí trực tiếp từ API nguyện vọng (nếu có)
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

    # Ưu tiên 3: Tự động suy từ taichinhapi (lay_thong_tin_hoc_phi + LayDSTinhTrangTaiChinhDKH)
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
                matched_tc = 0
                for (n_k, k_k), v_tc in tc_theo_ky.items():
                    if k_k == ky_r and (nam_r in str(n_k) or str(n_k) in nam_r):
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

    return {"don_gia_tc": 0, "nguon": "unknown", "mo_ta": "Chưa suy được đơn giá — dùng /dongia <số_tiền>"}


# ============================================================
# F. Định dạng báo cáo & thông báo cá nhân hóa
# ============================================================

def _tim_phi_tham_khao(mon, phi_hp_map):
    if not isinstance(phi_hp_map, dict):
        return 0
    for key in (mon.get("ma"), mon.get("hp_id")):
        if key and key in phi_hp_map:
            phi = _to_float(phi_hp_map[key].get("phi"), 0.0)
            if phi > 0:
                return int(round(phi))
    return 0


def _fmt_dong_mon_de_xuat(mon, don_gia_tc, open_map=None, phi_hp_map=None, show_rank=None):
    prefix = f"{show_rank}. " if show_rank is not None else "• "
    ten = mon.get("ten") or mon.get("ma") or "Môn học"
    ma = mon.get("ma") or ""
    head = f"{prefix}{ten}" + (f" ({ma})" if ma and ma not in ten else "")
    badges = []
    if open_map and ma and ma in open_map:
        kieu = open_map[ma].get("kieu_ten") or ""
        badges.append(f"🟢 Đang mở ĐK{f' [{kieu}]' if kieu else ''}")
    if badges:
        head += " — " + " ".join(badges)
    lines = [head]
    info = f"   {mon['tc']} TC | Hiện tại: {mon['diem_chu']} ({mon['diem_4']:.1f})"
    if not mon.get("tinh_gpa", True):
        info += " | Không tính GPA — cần qua môn"
        lines.append(info)
    else:
        info += f" | ΔGPA: B+ {mon['delta_b_plus']:+.3f} / A {mon['delta_a']:+.3f}"
        lines.append(info)
    phi_api = _tim_phi_tham_khao(mon, phi_hp_map)
    if phi_api > 0:
        lines.append(f"   💸 Phí API: {_fmt_tien(phi_api)}")
    elif don_gia_tc > 0 and mon.get("tc", 0) > 0:
        hp = tinh_hoc_phi_du_tinh(mon["tc"], don_gia_tc)
        lines.append(f"   💸 Dự tính (1,5x): {_fmt_tien(hp)}")
    return "\n".join(lines)


def tao_bao_cao_cai_thien(
    gpa_data,
    taichinh_data=None,
    taichinh_dkh_data=None,
    dot_state=None,
    gpa_muc_tieu=None,
    cfg=None,
):
    """Tạo báo cáo chi tiết /caithien [gpa] gồm lọc GDTC/GDQP, giả lập B+/A và học phí 1,5x."""
    pt = phan_tich_bang_diem(gpa_data)
    open_map = (dot_state or {}).get("open_map") or {}
    phi_hp_map = (dot_state or {}).get("phi_hp_map") or {}
    dot_list = (dot_state or {}).get("dot_list") or []

    dg_info = uoc_luong_don_gia_tc(
        taichinh_data=taichinh_data,
        taichinh_dkh_data=taichinh_dkh_data,
        tc_theo_ky=pt["tc_theo_ky"],
        phi_hp_map=phi_hp_map,
        cfg=cfg,
    )
    don_gia_tc = dg_info["don_gia_tc"]

    lines = ["🎯 ĐỀ XUẤT HỌC LẠI / CẢI THIỆN HUNRE", ""]
    lines.append(f"🎓 GPA hiện tại: {pt['gpa_hien_tai']:.2f} | TC tích lũy: {pt['tc_tich_luy']}")
    if don_gia_tc > 0:
        lines.append(
            f"💰 Đơn giá 1 TC thường: {_fmt_tien(don_gia_tc)} ({dg_info['mo_ta']})\n"
            f"   Hệ số học lại/cải thiện: 1,5x ({_fmt_tien(don_gia_tc * HE_SO_HOC_LAI)}/TC)"
        )
    else:
        lines.append(
            "💰 Đơn giá 1 TC: Chưa suy được tự động (nhập /dongia 450k để tính học phí 1,5x)."
        )

    if dot_list:
        lines.append("")
        lines.append(f"🟢 Hiện đang có {len(dot_list)} đợt ĐK mở trên cổng SV (gõ /dotdk xem chi tiết).")

    # Chế độ GPA mục tiêu
    if gpa_muc_tieu is not None:
        lines.append("")
        lines.append(f"─── MỤC TIÊU GPA {gpa_muc_tieu:.2f} ───")
        for nhan, d_moi in (("Nếu đạt B+ (3.5)", 3.5), ("Nếu đạt A (4.0)", 4.0)):
            combo = chon_combo_muc_tieu(pt, gpa_muc_tieu, diem_gia_lap=d_moi, don_gia_tc=don_gia_tc)
            lines.append("")
            lines.append(f"📌 Kịch bản {nhan}:")
            if combo.get("da_dat_san"):
                lines.append(f"   ✅ GPA hiện tại ({pt['gpa_hien_tai']:.2f}) đã đạt mục tiêu {gpa_muc_tieu:.2f}!")
                continue
            if not combo["ds_chon"]:
                lines.append("   ⚠️ Không có môn phù hợp để giả lập tăng GPA.")
                continue
            for i, m in enumerate(combo["ds_chon"], 1):
                tag_mo = " 🟢 Đang mở ĐK" if m.get("ma") and m["ma"] in open_map else ""
                hp_txt = f" | ~{_fmt_tien(m['hoc_phi'])}" if m.get("hoc_phi", 0) > 0 else ""
                lines.append(
                    f"   {i}. {m['ten']} ({m['diem_chu']}, {m['tc']} TC){tag_mo} → {m['delta_chon']:+.3f}{hp_txt}"
                )
            lines.append(
                f"   ⇒ Tổng: {len(combo['ds_chon'])} môn • {combo['tong_tc']} TC • "
                f"GPA dự kiến: {combo['gpa_sau']:.2f} ({combo['tong_delta']:+.3f})"
            )
            if combo["hoc_phi"] > 0:
                lines.append(f"   💸 Tổng học phí dự tính (1,5x): {_fmt_tien(combo['hoc_phi'])}")
            if combo.get("mo_rong_c_plus"):
                lines.append("   ℹ️ Đã tự mở rộng sang môn C+ do nhóm F/D/D+/C chưa đủ.")
            if not combo["dat_duoc"]:
                lines.append(f"   ⚠️ Chưa chạm đủ {gpa_muc_tieu:.2f} ngay cả khi cải thiện toàn bộ môn hiện có.")

    # Môn F bắt buộc
    f_all = pt["mon_f_gpa"] + pt["mon_f_khong_gpa"]
    lines.append("")
    if f_all:
        tong_tc_f = sum(m["tc"] for m in f_all)
        lines.append(f"─── 🚨 BẮT BUỘC HỌC LẠI (F): {len(f_all)} môn ({tong_tc_f} TC) ───")
        for m in f_all:
            lines.append(_fmt_dong_mon_de_xuat(m, don_gia_tc, open_map=open_map, phi_hp_map=phi_hp_map))
        if don_gia_tc > 0 and tong_tc_f > 0:
            lines.append(f"   👉 Tổng dự tính nhóm F (1,5x): {_fmt_tien(tinh_hoc_phi_du_tinh(tong_tc_f, don_gia_tc))}")
    else:
        lines.append("✅ Không có môn nợ (F) nào!")

    # Top môn cải thiện
    ds_ct = pt["mon_cai_thien"]
    lines.append("")
    if ds_ct:
        top_n = ds_ct[:10]
        lines.append(f"─── 📈 TOP MÔN NÊN CẢI THIỆN (tổng {len(ds_ct)} môn tính GPA) ───")
        for i, m in enumerate(top_n, 1):
            lines.append(_fmt_dong_mon_de_xuat(m, don_gia_tc, open_map=open_map, phi_hp_map=phi_hp_map, show_rank=i))
        if len(ds_ct) > len(top_n):
            lines.append(f"... và {len(ds_ct) - len(top_n)} môn khác có mức kéo GPA thấp hơn.")
    else:
        lines.append("🎉 Không còn môn D/D+/C/C+ nào cần cải thiện!")

    if pt["mon_khong_gpa_bo_qua"]:
        ten_bo = ", ".join(m["ten"] for m in pt["mon_khong_gpa_bo_qua"][:4])
        if len(pt["mon_khong_gpa_bo_qua"]) > 4:
            ten_bo += f", +{len(pt['mon_khong_gpa_bo_qua']) - 4} môn"
        lines.append("")
        lines.append(f"ℹ️ Đã bỏ qua {len(pt['mon_khong_gpa_bo_qua'])} môn không tính GPA (GDTC/GDQP/ngoài CTĐT): {ten_bo}")

    lines.append("")
    lines.append("💡 Dùng /caithien 3.2 để lập combo đạt GPA mục tiêu | /dongia <tiền|auto> | /dotdk")
    return "\n".join(lines)


def tao_tom_tat_dot_moi(
    dot_moi=None,
    bai_web_moi=None,
    gpa_data=None,
    taichinh_data=None,
    taichinh_dkh_data=None,
    phi_hp_map=None,
    cfg=None,
):
    """Tạo thông báo cá nhân hóa khi phát hiện đợt mở API hoặc bài web mới."""
    lines = []
    open_map = {}

    if dot_moi:
        for kh in dot_moi:
            loai_txt = "Đăng ký học (#dangkyhoc)" if kh["loai"] == "dkh" else "Đăng ký nguyện vọng (#nguyenvong)"
            lines.append(f"📢 {loai_txt}: {kh['ten']}")
            if kh.get("bat_dau") or kh.get("ket_thuc"):
                lines.append(f"   ⏰ Thời gian: {kh.get('bat_dau') or '?'} → {kh.get('ket_thuc') or '?'}")
            hps = kh.get("hoc_phan") or []
            if hps:
                lines.append(f"   📚 Đang mở: {len(hps)} học phần")
            for hp in hps:
                if hp.get("ma"):
                    open_map[hp["ma"]] = hp
            lines.append("")

    if bai_web_moi:
        for b in bai_web_moi:
            lines.append(f"🌐 Thông báo Website HUNRE: {b['title']}")
            if b.get("date"):
                lines.append(f"   🗓 Ngày đăng: {b['date']}")
            if b.get("thoi_gian_dk"):
                lines.append(f"   ⏰ {b['thoi_gian_dk']}")
            lines.append(f"   🔗 {b['url']}")
            lines.append("")

    if gpa_data is not None:
        pt = phan_tich_bang_diem(gpa_data)
        dg_info = uoc_luong_don_gia_tc(
            taichinh_data=taichinh_data,
            taichinh_dkh_data=taichinh_dkh_data,
            tc_theo_ky=pt["tc_theo_ky"],
            phi_hp_map=phi_hp_map,
            cfg=cfg,
        )
        don_gia_tc = dg_info["don_gia_tc"]

        # Đối chiếu môn đang mở khớp bảng điểm
        f_all = pt["mon_f_gpa"] + pt["mon_f_khong_gpa"]
        ung_vien = f_all + pt["mon_cai_thien"]
        khop = [m for m in ung_vien if m.get("ma") and m["ma"] in open_map]
        if khop:
            lines.append(f"🟢 Môn ĐANG MỞ khớp bảng điểm của bạn ({len(khop)} môn):")
            for m in khop[:8]:
                kieu = open_map[m["ma"]].get("kieu_ten") or ""
                hp_txt = f" | ~{_fmt_tien(tinh_hoc_phi_du_tinh(m['tc'], don_gia_tc))}" if don_gia_tc > 0 and m["tc"] > 0 else ""
                lines.append(f"• {m['ten']} ({m['diem_chu']}, {m['tc']} TC){f' [{kieu}]' if kieu else ''}{hp_txt}")
            lines.append("")

        if f_all:
            tong_tc_f = sum(m["tc"] for m in f_all)
            hp_f = f" (~{_fmt_tien(tinh_hoc_phi_du_tinh(tong_tc_f, don_gia_tc))})" if don_gia_tc > 0 and tong_tc_f > 0 else ""
            lines.append(f"🚨 Môn F bắt buộc học lại ({len(f_all)} môn • {tong_tc_f} TC){hp_f}:")
            for m in f_all[:5]:
                note = " [Không tính GPA]" if not m.get("tinh_gpa", True) else ""
                lines.append(f"• {m['ten']} ({m['tc']} TC){note}")
            lines.append("")

        top_ct = pt["mon_cai_thien"][:5]
        if top_ct:
            lines.append(f"📈 Top {len(top_ct)} môn nên học cải thiện (GPA hiện tại: {pt['gpa_hien_tai']:.2f}):")
            for m in top_ct:
                hp_txt = f" | ~{_fmt_tien(tinh_hoc_phi_du_tinh(m['tc'], don_gia_tc))}" if don_gia_tc > 0 and m["tc"] > 0 else ""
                lines.append(
                    f"• {m['ten']} ({m['diem_chu']}, {m['tc']} TC) → ΔA {m['delta_a']:+.3f}{hp_txt}"
                )
            lines.append("")

        if don_gia_tc > 0:
            lines.append(f"💰 Tạm tính theo đơn giá 1,5x: {_fmt_tien(don_gia_tc * HE_SO_HOC_LAI)}/TC ({dg_info['mo_ta']})")
        else:
            lines.append("💡 Dùng /dongia <số_tiền> để bot dự tính chính xác học phí 1,5x.")
    else:
        lines.append("💡 Gõ /caithien để xem gợi ý môn học lại/cải thiện & học phí dự tính 1,5x.")

    return "\n".join(lines).strip()


def format_bao_cao_dot_dk(dot_state, web_list=None, web_err=""):
    """Định dạng phản hồi lệnh /dotdk (kiểm tra ngay 3 nguồn)."""
    dot_list = (dot_state or {}).get("dot_list") or []
    errors = (dot_state or {}).get("errors") or {}
    lines = ["📡 KIỂM TRA ĐỢT ĐĂNG KÝ HỌC / NGUYỆN VỌNG", ""]

    dkh_list = [kh for kh in dot_list if kh["loai"] == "dkh"]
    nv_list = [kh for kh in dot_list if kh["loai"] == "nv"]

    # Nguồn 1: #dangkyhoc
    lines.append("─── 1. Cổng #dangkyhoc ───")
    if dkh_list:
        for kh in dkh_list:
            tg = f" ({kh['bat_dau'] or '?'} → {kh['ket_thuc'] or '?'})" if (kh.get("bat_dau") or kh.get("ket_thuc")) else ""
            lines.append(f"🟢 {kh['ten']}{tg} — {len(kh.get('hoc_phan') or [])} học phần đang mở")
    elif "dkh" in errors or "ctdt" in errors:
        lines.append(f"⚠️ Lỗi kiểm tra: {errors.get('dkh') or errors.get('ctdt')}")
    else:
        lines.append("⚪ Hiện đang đóng cổng (chưa có đợt mở).")

    # Nguồn 2: #nguyenvong
    lines.append("")
    lines.append("─── 2. Cổng #nguyenvong ───")
    if nv_list:
        for kh in nv_list:
            tg = f" ({kh['bat_dau'] or '?'} → {kh['ket_thuc'] or '?'})" if (kh.get("bat_dau") or kh.get("ket_thuc")) else ""
            lines.append(f"🟢 {kh['ten']}{tg} — {len(kh.get('hoc_phan') or [])} học phần")
    elif "nv" in errors or "ctdt" in errors:
        lines.append(f"⚠️ Lỗi kiểm tra: {errors.get('nv') or errors.get('ctdt')}")
    else:
        lines.append("⚪ Hiện đang đóng cổng (chưa có đợt mở).")

    # Nguồn 3: Website
    lines.append("")
    lines.append("─── 3. Website Đào tạo HUNRE ───")
    if web_err:
        lines.append(f"⚠️ Lỗi tải website: {web_err}")
    elif web_list:
        for b in web_list[:5]:
            ngay = f" [{b['date']}]" if b.get("date") else ""
            lines.append(f"• {b['title']}{ngay}")
            if b.get("thoi_gian_dk"):
                lines.append(f"  ⏰ {b['thoi_gian_dk']}")
            lines.append(f"  🔗 {b['url']}")
    else:
        lines.append("⚪ Chưa thấy thông báo học lại / cải thiện / kỳ phụ mới.")

    lines.append("")
    lines.append("💡 Bot tự canh API mỗi 15 phút, website mỗi 60 phút và sẽ báo ngay khi có đợt mới (ngoài 23h–06h).")
    return "\n".join(lines)
