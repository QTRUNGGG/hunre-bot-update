import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    VN_TZ = timezone(timedelta(hours=7))


def now_vn():
    return datetime.now(VN_TZ)


logger = logging.getLogger("hunre_bot")
BASE_DIR = Path(__file__).resolve().parent


def _path(filename):
    return Path(BASE_DIR) / filename


KEY_AD = "AzzSystem"
CHUCNANG_TKB_ID = "B46109CD333D4E3DAC50D43E8607ED46"
GIO_BAO_LICH_MAI = 21
GIO_YEN_TINH_BAT_DAU = 23
GIO_YEN_TINH_KET_THUC = 6
PHUT_NHAC_HOC = 45
FILE_TKB = "tkb_cu.json"
FILE_NHAC_HOC = "nhac_hoc.json"
THU_VN = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật"]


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
        logger.warning("[TKB JSON] Lỗi đọc %s: %s", p, e)
        return fallback


def _ghi_json_an_toan(path, data):
    p = Path(path)
    tmp = Path(f"{p}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
    os.replace(tmp, p)


def trong_gio_yen_tinh(now=None):
    dt = now_vn() if now is None else (now.astimezone(VN_TZ) if now.tzinfo else now)
    gio = dt.hour
    if GIO_YEN_TINH_BAT_DAU > GIO_YEN_TINH_KET_THUC:
        return gio >= GIO_YEN_TINH_BAT_DAU or gio < GIO_YEN_TINH_KET_THUC
    return GIO_YEN_TINH_BAT_DAU <= gio < GIO_YEN_TINH_KET_THUC


def khoang_tuan(offset=0):
    hom_nay = now_vn().date()
    thu_hai = hom_nay - timedelta(days=hom_nay.weekday()) + timedelta(weeks=offset)
    return thu_hai, thu_hai + timedelta(days=6)


def parse_dt_lich(x):
    if not isinstance(x, dict):
        raise ValueError("Mục lịch không hợp lệ")
    ngay_str = str(x.get("NGAYHOC") or "").strip()
    if not ngay_str:
        raise ValueError("Thiếu NGAYHOC")
    ngay = datetime.strptime(ngay_str, "%d/%m/%Y")
    return ngay.replace(
        hour=max(0, min(23, _to_int(x.get("GIOBATDAU"), 0))),
        minute=max(0, min(59, _to_int(x.get("PHUTBATDAU"), 0))),
        tzinfo=VN_TZ,
    )


def _lay_phong(x):
    if not isinstance(x, dict):
        return ""
    return str(x.get("PHONGHOC_TEN") or x.get("TENPHONGHOC") or x.get("PHONGHOC_MA") or "").strip()


def _chu_ky_lich(x):
    return (
        _lay_phong(x),
        _to_int(x.get("GIOBATDAU"), -1),
        _to_int(x.get("PHUTBATDAU"), -1),
        _to_int(x.get("TIETBATDAU"), -1),
    )


def _fmt_gio_va_tiet(x):
    gb, gk = x.get("GIOBATDAU"), x.get("GIOKETTHUC")
    if gb is not None and str(gb).strip() != "":
        gio = f"{_to_int(gb):02d}:{_to_int(x.get('PHUTBATDAU')):02d}"
        if gk is not None and str(gk).strip() != "":
            gio += f"–{_to_int(gk):02d}:{_to_int(x.get('PHUTKETTHUC')):02d}"
    else:
        gio = "Chưa rõ giờ"
    phu = []
    tb, tk = x.get("TIETBATDAU"), x.get("TIETKETTHUC")
    if tb is not None and str(tb).strip() != "" and tk is not None and str(tk).strip() != "":
        phu.append(f"Tiết {_to_int(tb)}–{_to_int(tk)}")
    ca = str(x.get("CATHI") or "").strip()
    if ca:
        phu.append(ca)
    return f"{gio} • {' • '.join(phu)}" if phu else gio


def _dem_loai_buoi(ds):
    hoc, thi = 0, 0
    for x in ds or []:
        if not isinstance(x, dict):
            continue
        try:
            parse_dt_lich(x)
        except ValueError:
            continue
        if x.get("PHANLOAI") == "LICHTHI":
            thi += 1
        else:
            hoc += 1
    parts = []
    if hoc:
        parts.append(f"{hoc} học")
    if thi:
        parts.append(f"{thi} thi")
    return ", ".join(parts)


def lay_tkb_khoang(api, uid, dt_tu, dt_den):
    act = "SV_ThongTin_MH/DSA4BRINKCIpAiAPKSAv"
    payload = {
        "action": act,
        "func": "pkg_congthongtin_hssv_thongtin.LayDSLichCaNhan",
        "iM": KEY_AD,
        "strQLSV_NguoiHoc_Id": uid,
        "strNgayBatDau": dt_tu.strftime("%d/%m/%Y"),
        "strNgayKetThuc": dt_den.strftime("%d/%m/%Y"),
    }
    kq = api(act, payload)
    return [x for x in kq if isinstance(x, dict)] if isinstance(kq, list) else []


def lay_lop_online(api, uid, ngay_date):
    act = "SV_ThongTin_MH/DSA4FQoDDS4xCikuLyYCLg0oIikCKSgVKCQ1"
    payload = {
        "action": act,
        "func": "PKG_CONGTHONGTIN_HSSV_THONGTIN.LayTKBLopKhongCoLichChiTiet",
        "iM": KEY_AD,
        "strQLSV_NguoiHoc_Id": uid,
        "strNgay": ngay_date.strftime("%d/%m/%Y"),
        "strChucNang_Id": CHUCNANG_TKB_ID,
        "strNguoiThucHien_Id": uid,
    }
    kq = api(act, payload)
    return [x for x in kq if isinstance(x, dict)] if isinstance(kq, list) else []


def dinh_dang_tkb(x):
    la_thi = x.get("PHANLOAI") == "LICHTHI"
    nhan = "📝 [THI]" if la_thi else "📖"
    ten = str(x.get("TENHOCPHAN") or x.get("TENLOPHOCPHAN") or "Môn học").strip()
    gio_str = _fmt_gio_va_tiet(x)
    phong = _lay_phong(x) or "Chưa có"
    phu_cuoi = [f"🏫 Phòng {phong}"]
    if la_thi and x.get("DANGKY_LOPHOCPHAN_TEN"):
        phu_cuoi.append(f"ℹ️ {str(x['DANGKY_LOPHOCPHAN_TEN']).strip()}")
    elif not la_thi and x.get("GIANGVIEN"):
        phu_cuoi.append(f"👨‍🏫 {str(x['GIANGVIEN']).strip()}")
    return "\n".join([
        f"{nhan} {ten}",
        f"⏰ {gio_str}",
        " | ".join(phu_cuoi),
    ])


def _dinh_dang_muc_trong_ngay(x):
    la_thi = x.get("PHANLOAI") == "LICHTHI"
    nhan = "📝 [THI]" if la_thi else "📖"
    ten = str(x.get("TENHOCPHAN") or x.get("TENLOPHOCPHAN") or "Môn học").strip()
    gio_str = _fmt_gio_va_tiet(x)
    phong = _lay_phong(x) or "Chưa có"
    phu_cuoi = [f"🏫 {phong}"]
    if la_thi and x.get("DANGKY_LOPHOCPHAN_TEN"):
        phu_cuoi.append(f"ℹ️ {str(x['DANGKY_LOPHOCPHAN_TEN']).strip()}")
    elif not la_thi and x.get("GIANGVIEN"):
        phu_cuoi.append(f"👨‍🏫 {str(x['GIANGVIEN']).strip()}")
    return "\n".join([
        f"├ {gio_str}",
        f"│ {nhan} {ten}",
        f"│ {' | '.join(phu_cuoi)}",
    ])


def gom_nhom_tkb(ds):
    hop_le = []
    for x in ds or []:
        try:
            hop_le.append((parse_dt_lich(x), x))
        except ValueError:
            continue
    if not hop_le:
        return ""
    hop_le.sort(key=lambda t: (t[0], str(t[1].get("TENHOCPHAN") or "")))
    nhom = {}
    for dt, x in hop_le:
        nhom.setdefault(dt.date(), []).append(_dinh_dang_muc_trong_ngay(x))

    hom_nay = now_vn().date()
    ngay_mai = hom_nay + timedelta(days=1)
    blocks = []
    for nk in sorted(nhom):
        nhan_ngay = ""
        if nk == hom_nay:
            nhan_ngay = " (Hôm nay)"
        elif nk == ngay_mai:
            nhan_ngay = " (Ngày mai)"
        tieu_de = f"┌ {THU_VN[nk.weekday()]} • {nk.strftime('%d/%m/%Y')}{nhan_ngay}"
        than = "\n│\n".join(nhom[nk])
        blocks.append(f"{tieu_de}\n{than}\n└─────────────────")
    return "\n\n".join(blocks)


def dinh_dang_online(ds_onl):
    if not ds_onl:
        return ""
    lines = [f"💻 E-learning / Tự học ({len(ds_onl)})"]
    for x in ds_onl:
        ten = str(x.get("TENLOP") or x.get("MALOP") or "Lớp học").strip()
        nb = str(x.get("NGAYBATDAU") or "").strip()
        nk = str(x.get("NGAYKETTHUC") or "").strip()
        if nb or nk:
            lines.append(f"• {ten} ({nb or '?'} – {nk or '?'})")
        else:
            lines.append(f"• {ten}")
    return "\n".join(lines)


def key_tkb(x):
    return str(
        x.get("IDLICHHOC")
        or x.get("ID")
        or f"{x.get('TENHOCPHAN')}_{x.get('NGAYHOC')}_{x.get('GIOBATDAU')}_{x.get('PHUTBATDAU')}"
    )


def kiem_tra_tkb(api, uid, thong_bao):
    t0_dau, t0_cuoi = khoang_tuan(0)
    t1_dau, t1_cuoi = khoang_tuan(1)
    ds = lay_tkb_khoang(api, uid, t0_dau, t0_cuoi) + lay_tkb_khoang(api, uid, t1_dau, t1_cuoi)
    map_moi = {key_tkb(x): x for x in ds if isinstance(x, dict)}
    tkb_path = _path(FILE_TKB)
    if not tkb_path.exists():
        _ghi_json_an_toan(tkb_path, map_moi)
        return f"TKB: {len(map_moi)}"

    map_cu = _doc_json_an_toan(tkb_path, {})
    now = now_vn()
    thay_doi = []
    for k, item in map_moi.items():
        if item.get("PHANLOAI") == "LICHTHI":
            continue
        try:
            if parse_dt_lich(item) < now:
                continue
        except ValueError:
            continue
        if k not in map_cu:
            thay_doi.append(f"🆕 [BUỔI MỚI - {item.get('NGAYHOC', '?')}]\n{dinh_dang_tkb(item)}")
        elif _chu_ky_lich(map_cu[k]) != _chu_ky_lich(item):
            thay_doi.append(f"✏️ [ĐỔI LỊCH/PHÒNG - {item.get('NGAYHOC', '?')}]\n{dinh_dang_tkb(item)}")

    for k, cu in map_cu.items():
        if k in map_moi or not isinstance(cu, dict) or cu.get("PHANLOAI") == "LICHTHI":
            continue
        try:
            dt_cu = parse_dt_lich(cu)
        except ValueError:
            continue
        if dt_cu >= now and t0_dau <= dt_cu.date() <= t1_cuoi:
            thay_doi.append(f"🗑 [HỦY/RÚT LỊCH - {cu.get('NGAYHOC', '?')}]\n{dinh_dang_tkb(cu)}")

    if thay_doi:
        if trong_gio_yen_tinh(now):
            return f"TKB: {len(map_moi)} (chờ hết giờ yên tĩnh)"
        thong_bao("Cập nhật TKB HUNRE!", "\n\n".join(thay_doi))
        _ghi_json_an_toan(tkb_path, map_moi)
    elif map_moi != map_cu:
        _ghi_json_an_toan(tkb_path, map_moi)
    return f"TKB: {len(map_moi)}"


def kiem_tra_nhac_tkb(gui_tele, thong_bao):
    tkb_path = _path(FILE_TKB)
    nhac_path = _path(FILE_NHAC_HOC)
    if not tkb_path.exists():
        return
    now = now_vn()
    if trong_gio_yen_tinh(now):
        return

    map_tkb = _doc_json_an_toan(tkb_path, {})
    if not map_tkb:
        return
    nhac = _doc_json_an_toan(nhac_path, {"bao_mai": "", "da_nhac": {}})
    if not isinstance(nhac.get("da_nhac"), dict):
        nhac["da_nhac"] = {}

    co_sua = False
    da_nhac_sach = {k: v for k, v in nhac["da_nhac"].items() if k in map_tkb}
    if len(da_nhac_sach) != len(nhac["da_nhac"]):
        nhac["da_nhac"] = da_nhac_sach
        co_sua = True

    hom_nay_str = now.strftime("%d/%m/%Y")
    ngay_mai = (now + timedelta(days=1)).date()
    if GIO_BAO_LICH_MAI <= now.hour < GIO_YEN_TINH_BAT_DAU and nhac.get("bao_mai") != hom_nay_str:
        ds_mai = []
        for x in map_tkb.values():
            try:
                if parse_dt_lich(x).date() == ngay_mai:
                    ds_mai.append(x)
            except ValueError:
                pass
        if ds_mai:
            tom_tat = _dem_loai_buoi(ds_mai)
            sub = f" ({tom_tat})" if tom_tat else ""
            gui_tele(
                f"🌙 LỊCH NGÀY MAI{sub}\n"
                f"{THU_VN[ngay_mai.weekday()]} • {ngay_mai.strftime('%d/%m/%Y')}\n\n"
                + gom_nhom_tkb(ds_mai)
            )
        nhac["bao_mai"] = hom_nay_str
        co_sua = True

    da_nhac = nhac["da_nhac"]
    for k, x in map_tkb.items():
        if not isinstance(x, dict) or x.get("PHANLOAI") == "LICHTHI" or k in da_nhac:
            continue
        try:
            dt = parse_dt_lich(x)
        except ValueError:
            continue
        con_lai = (dt - now).total_seconds()
        if 0 < con_lai <= PHUT_NHAC_HOC * 60:
            phut = max(1, int(con_lai // 60))
            thong_bao("⏰ SẮP ĐẾN GIỜ HỌC!", f"{dinh_dang_tkb(x)}\n\n⏳ Còn khoảng {phut} phút nữa vào lớp!")
            da_nhac[k] = int(time.time())
            co_sua = True

    if co_sua:
        _ghi_json_an_toan(nhac_path, nhac)


def gui_tkb_tuan(api, uid, gui_tele, offset):
    t_dau, t_cuoi = khoang_tuan(offset)
    nhan = "tuần này" if offset == 0 else "tuần sau"
    try:
        ds = lay_tkb_khoang(api, uid, t_dau, t_cuoi)
    except Exception as e:
        gui_tele(f"❌ Lỗi lấy TKB {nhan}:\n{e}")
        return
    ds_onl = []
    try:
        ds_onl = lay_lop_online(api, uid, t_cuoi)
    except Exception as e:
        logger.warning("[TKB] Lỗi lấy lớp online %s: %s", nhan, e)

    tom_tat = _dem_loai_buoi(ds)
    dong_phu = f"{t_dau.strftime('%d/%m')} – {t_cuoi.strftime('%d/%m/%Y')}"
    if tom_tat:
        dong_phu += f" • {tom_tat}"

    noi_dung = gom_nhom_tkb(ds)
    parts = [f"📅 TKB {nhan.upper()}\n{dong_phu}"]
    parts.append(noi_dung if noi_dung else ("🎉 Trống lịch. Gõ /tkbsau để xem tuần sau." if offset == 0 else "🎉 Trống lịch."))
    onl_txt = dinh_dang_online(ds_onl)
    if onl_txt:
        parts.append(onl_txt)
    gui_tele("\n\n".join(parts))


def gui_tkb_ngay(api, uid, gui_tele):
    hom_nay = now_vn().date()
    ngay_mai = hom_nay + timedelta(days=1)
    try:
        ds = lay_tkb_khoang(api, uid, hom_nay, ngay_mai)
    except Exception as e:
        gui_tele(f"❌ Lỗi lấy TKB:\n{e}")
        return
    ds_onl = []
    try:
        ds_onl = lay_lop_online(api, uid, hom_nay)
    except Exception as e:
        logger.warning("[TKB] Lỗi lấy lớp online hôm nay: %s", e)

    tom_tat = _dem_loai_buoi(ds)
    dong_phu = f"{hom_nay.strftime('%d/%m')} – {ngay_mai.strftime('%d/%m/%Y')}"
    if tom_tat:
        dong_phu += f" • {tom_tat}"

    noi_dung = gom_nhom_tkb(ds)
    parts = [f"📅 TKB HÔM NAY & NGÀY MAI\n{dong_phu}"]
    parts.append(noi_dung if noi_dung else "🎉 Hôm nay & ngày mai không có lịch học/thi.")
    onl_txt = dinh_dang_online(ds_onl)
    if onl_txt:
        parts.append(onl_txt)
    gui_tele("\n\n".join(parts))
