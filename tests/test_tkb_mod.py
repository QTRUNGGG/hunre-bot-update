import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import common
import tkb_mod


class TestTkbMod(unittest.TestCase):
    def test_kiem_tra_tkb_anti_empty_false_alarm(self):
        fixed_now = datetime(2026, 5, 4, 10, 0, tzinfo=common.VN_TZ)  # Thứ 2, ngoài giờ yên tĩnh
        future_day = (fixed_now + timedelta(days=1)).strftime("%d/%m/%Y")
        item = {
            "IDLICHHOC": "L1",
            "TENHOCPHAN": "Cấu trúc dữ liệu",
            "NGAYHOC": future_day,
            "GIOBATDAU": 8,
            "PHUTBATDAU": 0,
            "PHONGHOC_TEN": "B201",
        }
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            alerts = []
            tb = lambda title, body: alerts.append((title, body)) or True

            with patch.object(tkb_mod, "now_vn", return_value=fixed_now):
                # Lần 1: lưu mốc ban đầu
                res1 = tkb_mod.kiem_tra_tkb(lambda a, p: [item], "U1", tb, base_dir=base)
                self.assertEqual(res1, "TKB: 1")
                self.assertEqual(alerts, [])

                # Lần 2: API trả rỗng 1 lần -> KHÔNG báo hủy giả, giữ nguyên tkb_cu.json
                res2 = tkb_mod.kiem_tra_tkb(lambda a, p: [], "U1", tb, base_dir=base)
                self.assertIn("1/2", res2)
                self.assertEqual(alerts, [])
                saved = json.loads((base / tkb_mod.FILE_TKB).read_text(encoding="utf-8"))
                self.assertIn("L1", saved)

                # Lần 3: API tiếp tục rỗng lần thứ 2 -> xác nhận hủy lịch
                tkb_mod.kiem_tra_tkb(lambda a, p: [], "U1", tb, base_dir=base)
                self.assertEqual(len(alerts), 1)
                self.assertIn("HỦY/RÚT LỊCH", alerts[0][1])

    def test_nhac_tkb_rescheduled_class_and_tomorrow_header(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # 1. Nhắc học trước 45 phút, sau đó đổi giờ cùng IDLICHHOC -> vẫn phải nhắc lại
            t_now1 = datetime(2026, 5, 4, 7, 30, tzinfo=common.VN_TZ)
            item_8h = {
                "IDLICHHOC": "L99",
                "TENHOCPHAN": "Mạng máy tính",
                "NGAYHOC": "04/05/2026",
                "GIOBATDAU": 8,
                "PHUTBATDAU": 0,
                "PHONGHOC_TEN": "A101",
            }
            (base / tkb_mod.FILE_TKB).write_text(json.dumps({"L99": item_8h}), encoding="utf-8")

            sent_tb = []
            sent_gui = []
            with patch.object(tkb_mod, "now_vn", return_value=t_now1):
                tkb_mod.kiem_tra_nhac_tkb(
                    lambda m: sent_gui.append(m) or True,
                    lambda td_, nd_: sent_tb.append((td_, nd_)) or True,
                    base_dir=base,
                )
            self.assertEqual(len(sent_tb), 1)

            # Đổi buổi L99 sang 13:00 cùng ngày -> lúc 12:30 phải nhắc lại lần nữa
            item_13h = dict(item_8h, GIOBATDAU=13, PHUTBATDAU=0)
            (base / tkb_mod.FILE_TKB).write_text(json.dumps({"L99": item_13h}), encoding="utf-8")
            t_now2 = datetime(2026, 5, 4, 12, 30, tzinfo=common.VN_TZ)
            with patch.object(tkb_mod, "now_vn", return_value=t_now2):
                tkb_mod.kiem_tra_nhac_tkb(
                    lambda m: sent_gui.append(m) or True,
                    lambda td_, nd_: sent_tb.append((td_, nd_)) or True,
                    base_dir=base,
                )
            self.assertEqual(len(sent_tb), 2)

            # 2. Báo lịch ngày mai lúc 21:00 -> không lặp dòng ngày
            item_mai = {
                "IDLICHHOC": "L100",
                "TENHOCPHAN": "Hệ điều hành",
                "NGAYHOC": "05/05/2026",
                "GIOBATDAU": 9,
                "PHUTBATDAU": 0,
                "PHONGHOC_TEN": "C302",
            }
            (base / tkb_mod.FILE_TKB).write_text(json.dumps({"L100": item_mai}), encoding="utf-8")
            t_21h = datetime(2026, 5, 4, 21, 5, tzinfo=common.VN_TZ)
            with patch.object(tkb_mod, "now_vn", return_value=t_21h):
                tkb_mod.kiem_tra_nhac_tkb(
                    lambda m: sent_gui.append(m) or True,
                    lambda td_, nd_: sent_tb.append((td_, nd_)) or True,
                    base_dir=base,
                )
            self.assertEqual(len(sent_gui), 1)
            self.assertEqual(sent_gui[0].count("05/05/2026"), 1)


if __name__ == "__main__":
    unittest.main()
