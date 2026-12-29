import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import auth_mod
import canh_diem
import common


class _FakeHttpResp:
    def __init__(self, status_code=200, json_data=None, text="", url="https://student.hunre.edu.vn/api"):
        self.status_code = status_code
        self._json_data = json_data
        self.text = text
        self.url = url
        self.ok = 200 <= status_code < 300

    def json(self):
        if isinstance(self._json_data, Exception):
            raise self._json_data
        return self._json_data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestCanhDiem(unittest.TestCase):
    def _make_ctx(self, root, cid="1001", uid="U1", ct="CT1", is_admin=False):
        udir = Path(root) / cid
        udir.mkdir(parents=True, exist_ok=True)
        (udir / "cookie.txt").write_text(".Auth=ok", encoding="utf-8")
        (udir / "jwt.txt").write_text("jwt_ok", encoding="utf-8")
        canh_diem._xoa_creds_cache(udir)
        return common.UserContext(chat_id=cid, user_id=uid, chuongtrinh_id=ct, user_dir=udir, is_admin=is_admin)

    def test_load_config_precedence(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "config.json"
            cfg_p.write_text(
                json.dumps({
                    "TELE_TOKEN": "111:file_tok",
                    "ADMIN_CHAT_ID": "999",
                    "BG_WORKERS": 2,
                }),
                encoding="utf-8",
            )
            cfg = canh_diem._load_config(cfg_path=cfg_p, env={"TELE_TOKEN": "222:env_tok"})
            self.assertEqual(cfg["TELE_TOKEN"], "222:env_tok")
            self.assertEqual(cfg["ADMIN_CHAT_ID"], "999")
            self.assertEqual(cfg["BG_WORKERS"], 2)

    def test_goi_api_no_relogin_on_503_or_ora_but_relogin_on_401(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_ctx(td)

            # 1. HTTP 503 -> PortalUnavailableError, KHÔNG gọi dang_nhap_lai
            with patch.object(canh_diem._HUNRE_SESSION, "post", return_value=_FakeHttpResp(503)), \
                 patch.object(auth_mod, "dang_nhap_lai") as mock_login:
                with self.assertRaises(auth_mod.PortalUnavailableError):
                    canh_diem.goi_api(ctx, "SV/Test", {})
                mock_login.assert_not_called()

            # 2. ORA- error -> ApiNghiepVuError, KHÔNG gọi dang_nhap_lai
            ora_resp = _FakeHttpResp(200, {"Success": False, "Message": "ORA-01403: no data found"})
            with patch.object(canh_diem._HUNRE_SESSION, "post", return_value=ora_resp), \
                 patch.object(auth_mod, "dang_nhap_lai") as mock_login:
                with self.assertRaises(canh_diem.ApiNghiepVuError):
                    canh_diem.goi_api(ctx, "SV/Test", {})
                mock_login.assert_not_called()

            # 3. HTTP 401 -> gọi dang_nhap_lai đúng 1 lần rồi thành công
            ok_resp = _FakeHttpResp(200, {"Success": True, "Data": {"ok": 1}})
            with patch.object(canh_diem._HUNRE_SESSION, "post", side_effect=[_FakeHttpResp(401), ok_resp]), \
                 patch.object(auth_mod, "dang_nhap_lai", return_value=(".Auth=new", "jwt_new")) as mock_login:
                res = canh_diem.goi_api(ctx, "SV/Test", {})
                self.assertEqual(res, {"ok": 1})
                mock_login.assert_called_once_with(base_dir=ctx.user_dir)

    def test_kiem_tra_diem_skips_none_and_alerts_real_score(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_ctx(td)
            alerts = []
            base_row = {
                "ID": "D1",
                "DAOTAO_HOCPHAN_MA": "IT101",
                canh_diem.KEY_TEN_MON: "Lập trình C",
                "DIEM_THANHPHANDIEM_MA": "THI",
                "DIEM_THANHPHANDIEM_TEN": "Thi kết thúc",
                "NAMHOC": "2025-2026",
                "HOCKY": 1,
                "DIEM": None,
            }
            with patch.object(canh_diem, "thong_bao", side_effect=lambda cid, t, b, **kw: alerts.append((t, b)) or True):
                # Mốc đầu rỗng
                with patch.object(canh_diem, "goi_api", return_value={"rsDiemThanhPhan": []}):
                    canh_diem.kiem_tra_diem(ctx)
                # Xuất hiện dòng điểm DIEM=None -> bỏ qua, không báo
                with patch.object(canh_diem, "goi_api", return_value={"rsDiemThanhPhan": [base_row]}):
                    canh_diem.kiem_tra_diem(ctx)
                self.assertEqual(alerts, [])
                # Có điểm thật 8.5 -> báo mới 🆕
                scored_row = dict(base_row, DIEM=8.5)
                with patch.object(canh_diem, "goi_api", return_value={"rsDiemThanhPhan": [scored_row]}):
                    canh_diem.kiem_tra_diem(ctx)
                self.assertEqual(len(alerts), 1)
                self.assertIn("🆕 Thi KTHP: 8.5", alerts[0][1])

    def test_kiem_tra_lichthi_minute_change_past_filter_and_none_date(self):
        fixed_now = datetime(2026, 5, 10, 10, 0, tzinfo=common.VN_TZ)
        future_day = (fixed_now + timedelta(days=2)).strftime("%d/%m/%Y")
        past_day = (fixed_now - timedelta(days=2)).strftime("%d/%m/%Y")
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_ctx(td)
            alerts = []
            exam_future = {
                "MAHOCPHAN": "IT301",
                "TENHOCPHAN": "Trí tuệ nhân tạo",
                "NGAYHOC": future_day,
                "CATHI": "Ca 1",
                "LANTHI": 1,
                "GIOBATDAU": 7,
                "PHUTBATDAU": 0,
                "PHONGHOC_TEN": "A202",
                "SOBAODANH": "12",
            }
            exam_past = dict(exam_future, MAHOCPHAN="OLD1", NGAYHOC=past_day)

            with patch.object(canh_diem, "now_vn", return_value=fixed_now), \
                 patch.object(canh_diem, "thong_bao", side_effect=lambda cid, t, b, **kw: alerts.append(b) or True):
                # Mốc ban đầu
                with patch.object(canh_diem, "goi_api", return_value={"rsLichThiCaNhan": [exam_future]}):
                    canh_diem.kiem_tra_lichthi(ctx)
                # Thêm môn quá khứ -> bỏ qua, không spam
                with patch.object(canh_diem, "goi_api", return_value={"rsLichThiCaNhan": [exam_future, exam_past]}):
                    canh_diem.kiem_tra_lichthi(ctx)
                self.assertEqual(alerts, [])
                # Đổi phút 07:00 -> 07:30 -> phát hiện đổi lịch
                exam_shifted = dict(exam_future, PHUTBATDAU=30)
                with patch.object(canh_diem, "goi_api", return_value={"rsLichThiCaNhan": [exam_shifted]}):
                    canh_diem.kiem_tra_lichthi(ctx)
                self.assertEqual(len(alerts), 1)
                self.assertIn("07:30", alerts[0])

            # Kiểm tra kiem_tra_nhac_thi không crash khi NGAYHOC=None
            (ctx.path(canh_diem.FILE_LICHTHI)).write_text(
                json.dumps({"BAD": {"MAHOCPHAN": "X", "NGAYHOC": None}}),
                encoding="utf-8",
            )
            with patch.object(canh_diem, "now_vn", return_value=fixed_now):
                canh_diem.kiem_tra_nhac_thi(ctx)  # Không được ném TypeError

    def test_kiem_tra_hoc_phi_simultaneous_pay_and_new_fee(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_ctx(td)
            alerts = []
            with patch.object(canh_diem, "thong_bao", side_effect=lambda cid, t, b, **kw: alerts.append((t, b)) or True):
                # Mốc ban đầu: khoản A 1.000.000đ
                with patch.object(
                    canh_diem, "lay_thong_tin_hoc_phi",
                    return_value={"rsPhaiNopTongHopChung": [{"ID": "A", "NOIDUNG": "Học phí HK1", "SOTIEN": 1_000_000}]},
                ):
                    canh_diem.kiem_tra_hoc_phi(ctx)
                # Đóng xong A và phát sinh B cũng 1.000.000đ (tổng không đổi = 1.000.000đ) -> phải báo ĐỦ cả 2
                with patch.object(
                    canh_diem, "lay_thong_tin_hoc_phi",
                    return_value={"rsPhaiNopTongHopChung": [{"ID": "B", "NOIDUNG": "Học lại CNTT", "SOTIEN": 1_000_000}]},
                ):
                    canh_diem.kiem_tra_hoc_phi(ctx)
                titles = [t for t, _ in alerts]
                self.assertIn("💳 PHÁT SINH HỌC PHÍ MỚI!", titles)
                self.assertIn("✅ THANH TOÁN HỌC PHÍ THÀNH CÔNG!", titles)

    def test_parallel_users_no_cross_blocking_and_auth_early_abort(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            u1_dir = root / "users" / "2001"
            u2_dir = root / "users" / "2002"
            u1_dir.mkdir(parents=True)
            u2_dir.mkdir(parents=True)
            (u1_dir / "acc.json").write_text('{"username":"sv1","password":"ok"}', encoding="utf-8")
            (u2_dir / "acc.json").write_text('{"username":"sv2","password":"bad"}', encoding="utf-8")
            users_map = {
                "2001": {"user_id": "UID1", "chuongtrinh_id": "CT1", "dir": u1_dir},
                "2002": {"user_id": "UID2", "chuongtrinh_id": "CT2", "dir": u2_dir},
            }

            # 1. Kiểm tra song song: User 1 và User 2 chạy đồng thời (không bị 1 lock toàn cục chặn)
            u1_entered = threading.Event()
            u2_entered = threading.Event()
            both_parallel = []

            def fake_kiem_tra_diem(ctx):
                if ctx.chat_id == "2001":
                    u1_entered.set()
                    if u2_entered.wait(timeout=1.0):
                        both_parallel.append("2001")
                    return "Điểm: 1"
                else:
                    u2_entered.set()
                    if u1_entered.wait(timeout=1.0):
                        both_parallel.append("2002")
                    raise auth_mod.AuthError("Dang nhap that bai")

            lichthi_calls = []

            def fake_kiem_tra_lichthi(ctx):
                lichthi_calls.append(ctx.chat_id)
                return "Lịch thi: 0"

            with patch.object(canh_diem, "_tat_ca_users", return_value=users_map), \
                 patch.object(canh_diem, "kiem_tra_diem", side_effect=fake_kiem_tra_diem), \
                 patch.object(canh_diem, "kiem_tra_lichthi", side_effect=fake_kiem_tra_lichthi), \
                 patch.object(canh_diem.tkb_mod, "kiem_tra_tkb", return_value="TKB: 0"), \
                 patch.object(canh_diem, "kiem_tra_hoc_phi", return_value="Học phí nợ: 0"), \
                 patch.object(canh_diem, "_kiem_tra_dot_dk_user", return_value="ĐK Học: tắt"), \
                 patch.object(canh_diem, "_gui_tele_rieng", return_value=True):
                results = {}
                t1 = threading.Thread(target=lambda: results.setdefault("2001", canh_diem._kiem_tra_mot_user("2001", True, time.time())))
                t2 = threading.Thread(target=lambda: results.setdefault("2002", canh_diem._kiem_tra_mot_user("2002", True, time.time())))
                t1.start()
                t2.start()
                t1.join(timeout=3)
                t2.join(timeout=3)

            # Cả 2 user phải thực sự chạy song song cùng lúc
            self.assertEqual(set(both_parallel), {"2001", "2002"})
            # User 2002 bị AuthError ở bước Điểm -> PHẢI dừng sớm, KHÔNG chạy tiếp Lịch thi
            self.assertEqual(lichthi_calls, ["2001"])
            # User 2001 OK, User 2002 lỗi mật khẩu (loi_khong_phai_mk=False)
            self.assertEqual(results["2001"], (True, False, False))
            self.assertEqual(results["2002"], (False, True, False))

    def test_empty_api_response_does_not_wipe_diem_or_lichthi_cache(self):
        fixed_now = datetime(2026, 5, 10, 10, 0, tzinfo=common.VN_TZ)
        future_day = (fixed_now + timedelta(days=3)).strftime("%d/%m/%Y")
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_ctx(td)
            row_diem = {
                "ID": "D1",
                "DAOTAO_HOCPHAN_MA": "IT101",
                canh_diem.KEY_TEN_MON: "Lập trình C",
                "DIEM": 8.0,
            }
            exam_future = {
                "MAHOCPHAN": "IT301",
                "NGAYHOC": future_day,
                "CATHI": "Ca 1",
                "LANTHI": 1,
                "GIOBATDAU": 8,
                "PHUTBATDAU": 0,
            }
            with patch.object(canh_diem, "now_vn", return_value=fixed_now):
                with patch.object(canh_diem, "goi_api", return_value={"rsDiemThanhPhan": [row_diem]}):
                    canh_diem.kiem_tra_diem(ctx)
                with patch.object(canh_diem, "goi_api", return_value={"rsDiemThanhPhan": []}):
                    canh_diem.kiem_tra_diem(ctx)
                saved_diem = json.loads(ctx.path(canh_diem.FILE_DIEM).read_text(encoding="utf-8"))
                self.assertIn("D1", saved_diem)

                with patch.object(canh_diem, "goi_api", return_value={"rsLichThiCaNhan": [exam_future]}):
                    canh_diem.kiem_tra_lichthi(ctx)
                with patch.object(canh_diem, "goi_api", return_value={"rsLichThiCaNhan": []}):
                    canh_diem.kiem_tra_lichthi(ctx)
                saved_lt = json.loads(ctx.path(canh_diem.FILE_LICHTHI).read_text(encoding="utf-8"))
                self.assertEqual(len(saved_lt), 1)

    def test_giai_quyet_don_gia_skips_extra_financial_apis_when_manual_set(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_ctx(td)
            canh_diem.caithien_mod.luu_don_gia_thu_cong(480_000, base_dir=ctx.user_dir)
            with patch.object(canh_diem, "_lay_du_lieu_phu_caithien") as mock_phu, \
                 patch.object(canh_diem.caithien_mod, "suy_don_gia_tu_tracuu") as mock_tc:
                info, _, tc_data, tc_dkh, _ = canh_diem._giai_quyet_don_gia(ctx)
                self.assertEqual(info["don_gia_tc"], 480_000)
                self.assertIsNone(tc_data)
                self.assertIsNone(tc_dkh)
                mock_phu.assert_not_called()
                mock_tc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
