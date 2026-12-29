import os
import stat
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

import common


class TestCommon(unittest.TestCase):
    def test_ae_ad_roundtrip_unicode(self):
        orig = '{"ten":"Toán cao cấp","diem":9.5,"msv":"22110011"}'
        enc = common.ae(orig, common.KEY_AD)
        self.assertEqual(common.ad(enc, common.KEY_AD), orig)

    def test_parse_nam_hoc_variants(self):
        self.assertEqual(common.parse_nam_hoc("2024-2025"), 2024)
        self.assertEqual(common.parse_nam_hoc("2025"), 2025)
        self.assertEqual(common.parse_nam_hoc(2023), 2023)
        self.assertEqual(common.parse_nam_hoc("HK1 2026-2027"), 2026)
        self.assertEqual(common.parse_nam_hoc(""), 0)
        self.assertEqual(common.parse_nam_hoc(None), 0)

    def test_trong_gio_yen_tinh(self):
        self.assertTrue(common.trong_gio_yen_tinh(datetime(2026, 5, 1, 23, 0, tzinfo=common.VN_TZ)))
        self.assertTrue(common.trong_gio_yen_tinh(datetime(2026, 5, 1, 5, 59, tzinfo=common.VN_TZ)))
        self.assertFalse(common.trong_gio_yen_tinh(datetime(2026, 5, 1, 6, 0, tzinfo=common.VN_TZ)))
        self.assertFalse(common.trong_gio_yen_tinh(datetime(2026, 5, 1, 22, 59, tzinfo=common.VN_TZ)))

    def test_atomic_io_permissions_and_concurrency(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "secret.json"
            errors = []

            def worker(i):
                try:
                    for j in range(15):
                        common.ghi_json_an_toan(target, {"worker": i, "step": j}, mode=0o600)
                        data = common.doc_json_an_toan(target, {})
                        self.assertIsInstance(data, dict)
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            mode = stat.S_IMODE(os.stat(target).st_mode)
            self.assertEqual(mode, 0o600)
            leftovers = [p for p in Path(td).iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

    def test_phan_tich_rs_dtb_numeric_year_and_hocky_fallback(self):
        data = {
            "rsDiemTrungBinhChung": [
                {
                    "THUOCTINHLANTINH": 0,
                    "PHAMVITONGHOPDIEM_TEN": "HOCKY",
                    "LOAIDIEMTRUNGBINH_MA": "CHUNG",
                    "NAMHOC": "2024-2025",
                    "HOCKY": 2,
                    "THANGDIEM_MA": "4",
                    "DIEMTRUNGBINH": 3.25,
                    "TONGSOTINCHI": 18,
                },
                {
                    "THUOCTINHLANTINH": 0,
                    "PHAMVITONGHOPDIEM_TEN": "TOANKHOA",
                    "LOAIDIEMTRUNGBINH_MA": "TICHLUY",
                    "DAOTAO_THOIGIANDAOTAO_NAMHOC": "2024-2025",
                    "DAOTAO_THOIGIANDAOTAO_KY": 2,
                    "THANGDIEM_MA": "4",
                    "DIEMTRUNGBINH": 3.12,
                    "SOTCTINHTB": 85,
                    "SOTCDAT": 85,
                    "TONGSOTINCHICTDT": 130,
                },
            ]
        }
        parsed = common.phan_tich_rs_dtb(data)
        self.assertEqual(parsed["gpa_4"], 3.12)
        self.assertEqual(parsed["tc_tl"], 85)
        self.assertEqual(parsed["ky_nay"][0], ("2024-2025", 2))
        self.assertEqual(parsed["ky_nay"][1]["4"], 3.25)
        self.assertEqual(parsed["tc_theo_ky"][("2024-2025", 2)], 18)


if __name__ == "__main__":
    unittest.main()
