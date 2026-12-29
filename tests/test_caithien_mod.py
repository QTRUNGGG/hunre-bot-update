import tempfile
import unittest
from pathlib import Path

import caithien_mod


class TestCaiThienMod(unittest.TestCase):
    def test_parse_don_gia_suffixes_and_bounds(self):
        self.assertEqual(caithien_mod.parse_don_gia(""), ("show", None))
        self.assertEqual(caithien_mod.parse_don_gia("auto"), ("auto", None))
        self.assertEqual(caithien_mod.parse_don_gia("mặc định"), ("auto", None))
        self.assertEqual(caithien_mod.parse_don_gia("450k"), ("value", 450_000))
        self.assertEqual(caithien_mod.parse_don_gia("450k/tc"), ("value", 450_000))
        self.assertEqual(caithien_mod.parse_don_gia("450.000đ/tc"), ("value", 450_000))
        self.assertEqual(caithien_mod.parse_don_gia("450.000 d/tc"), ("value", 450_000))
        self.assertEqual(caithien_mod.parse_don_gia("1,2tr"), ("value", 1_200_000))
        mode_low, msg_low = caithien_mod.parse_don_gia("450")
        self.assertEqual(mode_low, "error")
        self.assertIn("450k", msg_low)
        mode_hi, _ = caithien_mod.parse_don_gia("99tr")
        self.assertEqual(mode_hi, "error")

    def test_dp_combo_beats_greedy_on_credit_cost(self):
        # GPA 2.80, 100 TC, mục tiêu 2.85 (cần +5.0 điểm quy đổi ở mốc A = 4.0)
        # Môn 1: 4 TC, D (+12đ) ; Môn 2: 2 TC, D (+6đ)
        # Greedy cũ chọn 4 TC; DP chuẩn phải chọn 2 TC (tiết kiệm 50% học phí)
        pt = {
            "gpa_hien_tai": 2.80,
            "tc_tich_luy": 100,
            "mon_f_gpa": [],
            "mon_cai_thien": [
                {"ma": "M1", "ten": "Môn 4TC", "tc": 4, "diem_chu": "D", "diem_4": 1.0, "la_mon_f": False},
                {"ma": "M2", "ten": "Môn 2TC", "tc": 2, "diem_chu": "D", "diem_4": 1.0, "la_mon_f": False},
            ],
        }
        combo = caithien_mod.chon_combo_muc_tieu(pt, 2.85, diem_gia_lap=4.0, don_gia_tc=500_000)
        self.assertTrue(combo["dat_duoc"])
        self.assertEqual(combo["tong_tc"], 2)
        self.assertEqual([m["ma"] for m in combo["ds_chon"]], ["M2"])
        self.assertEqual(combo["hoc_phi"], 1_500_000)

    def test_dp_combo_mandatory_f_first_then_dp(self):
        # GPA 2.50, 40 TC (100đ). Có 1 môn F (3 TC) và 2 môn D (4 TC, 2 TC).
        # Đạt A (4.0) môn F -> TC = 43, điểm = 112 -> GPA = 2.6047.
        # Mục tiêu 2.70 cần 2.70 * 43 = 116.1đ (thiếu 4.1đ) -> DP chọn môn 2 TC (+6đ), không chọn 4 TC!
        pt = {
            "gpa_hien_tai": 2.50,
            "tc_tich_luy": 40,
            "mon_f_gpa": [
                {"ma": "MF", "ten": "Môn nợ F", "tc": 3, "diem_chu": "F", "diem_4": 0.0, "la_mon_f": True},
            ],
            "mon_cai_thien": [
                {"ma": "M4", "ten": "Môn D 4TC", "tc": 4, "diem_chu": "D", "diem_4": 1.0, "la_mon_f": False},
                {"ma": "M2", "ten": "Môn D 2TC", "tc": 2, "diem_chu": "D", "diem_4": 1.0, "la_mon_f": False},
            ],
        }
        combo = caithien_mod.chon_combo_muc_tieu(pt, 2.70, diem_gia_lap=4.0, don_gia_tc=400_000)
        self.assertTrue(combo["dat_duoc"])
        self.assertEqual([m["ma"] for m in combo["ds_chon"]], ["MF", "M2"])
        self.assertEqual(combo["tong_tc"], 5)

    def test_phan_tich_bang_diem_namhoc_string(self):
        data = {
            "rsDiem": [
                {
                    "DAOTAO_HOCPHAN_MA": "IT101",
                    "TENHOCPHAN": "Nhập môn CNTT",
                    "HOCTRINH": 3,
                    "DIEMCHU": "C",
                    "NAMHOC": "2024-2025",
                    "HOCKY": 1,
                }
            ]
        }
        pt = caithien_mod.phan_tich_bang_diem(data)
        self.assertEqual(len(pt["mon_cai_thien"]), 1)
        self.assertEqual(pt["mon_cai_thien"][0]["nam"], 2024)

    def test_uoc_luong_don_gia_exact_year_match(self):
        # Năm "2025" không được khớp nhầm với "2024-2025"
        tc_theo_ky = {("2024-2025", 1): 20, ("2025-2026", 1): 15}
        taichinh_data = [{"NOIDUNG": "Học phí HK1 năm học 2025-2026", "SOTIEN": 7_500_000}]
        with tempfile.TemporaryDirectory() as td:
            info = caithien_mod.uoc_luong_don_gia_tc(
                taichinh_data=taichinh_data,
                tc_theo_ky=tc_theo_ky,
                cfg={},
                allow_tracuu_cache=False,
                base_dir=Path(td),
            )
            self.assertEqual(info["don_gia_tc"], 500_000)

    def test_tao_tom_tat_dot_moi_uses_phi_hp_map(self):
        gpa_data = {
            "rsDiem": [
                {
                    "DAOTAO_HOCPHAN_MA": "IT202",
                    "TENHOCPHAN": "Cơ sở dữ liệu",
                    "HOCTRINH": 3,
                    "DIEMCHU": "D",
                    "NAMHOC": "2024-2025",
                    "HOCKY": 2,
                }
            ]
        }
        dot_moi = [
            {
                "loai": "nv",
                "ten": "Đợt NV Hè",
                "bat_dau": "01/06",
                "ket_thuc": "10/06",
                "hoc_phan": [{"ma": "IT202", "ten": "Cơ sở dữ liệu", "tc": 3}],
            }
        ]
        phi_hp_map = {"IT202": {"phi": 2_250_000, "tc": 3, "kieu_ten": "Học cải thiện"}}
        with tempfile.TemporaryDirectory() as td:
            txt = caithien_mod.tao_tom_tat_dot_moi(
                dot_moi=dot_moi,
                gpa_data=gpa_data,
                phi_hp_map=phi_hp_map,
                cfg={},
                base_dir=Path(td),
            )
            self.assertIn("2.250.000đ", txt)

    def test_dp_combo_expands_to_c_plus_only_when_needed(self):
        # GPA 2.80, 100 TC, mục tiêu 2.89 (cần +9đ ở mốc A = 4.0)
        # D (2 TC -> +6đ) một mình không đủ -> phải mở rộng sang C+ và chọn C+ 2 TC (+3đ) thay vì C+ 4 TC (+6đ)
        pt = {
            "gpa_hien_tai": 2.80,
            "tc_tich_luy": 100,
            "mon_f_gpa": [],
            "mon_cai_thien": [
                {"ma": "MD", "ten": "Môn D 2TC", "tc": 2, "diem_chu": "D", "diem_4": 1.0, "la_mon_f": False},
                {"ma": "CP4", "ten": "Môn C+ 4TC", "tc": 4, "diem_chu": "C+", "diem_4": 2.5, "la_mon_f": False},
                {"ma": "CP2", "ten": "Môn C+ 2TC", "tc": 2, "diem_chu": "C+", "diem_4": 2.5, "la_mon_f": False},
            ],
        }
        combo = caithien_mod.chon_combo_muc_tieu(pt, 2.89, diem_gia_lap=4.0, don_gia_tc=500_000)
        self.assertTrue(combo["dat_duoc"])
        self.assertTrue(combo["mo_rong_c_plus"])
        self.assertEqual(combo["tong_tc"], 4)
        self.assertEqual({m["ma"] for m in combo["ds_chon"]}, {"MD", "CP2"})


if __name__ == "__main__":
    unittest.main()
