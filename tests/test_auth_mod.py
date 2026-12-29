import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import auth_mod
import common


class _FakeResp:
    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise auth_mod.requests.HTTPError(f"HTTP {self.status_code}")


class _FakeCookie:
    def __init__(self, name, value):
        self.name = name
        self.value = value


class TestAuthMod(unittest.TestCase):
    def test_lay_input_single_double_multiline(self):
        html_doc = """
        <form>
            <input type="hidden" name="__VIEWSTATE" value="abc&amp;123" />
            <input
                value='gen_val'
                name='__VIEWSTATEGENERATOR'
            >
            <input type="hidden" name="__EVENTVALIDATION" value="">
        </form>
        """
        self.assertEqual(auth_mod._lay_input(html_doc, "__VIEWSTATE"), "abc&123")
        self.assertEqual(auth_mod._lay_input(html_doc, "__VIEWSTATEGENERATOR"), "gen_val")
        self.assertEqual(auth_mod._lay_input(html_doc, "__EVENTVALIDATION"), "")
        self.assertEqual(auth_mod._lay_input(html_doc, "MISSING"), "")

    def test_dang_nhap_lai_success_isolated_base_dir(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "acc.json").write_text(
                json.dumps({"username": "22110011", "password": "secret"}),
                encoding="utf-8",
            )
            encoded = common.ae(json.dumps({"tokenJWT": "jwt_xyz", "userId": "U12345"}), "AzzS")
            login_html = '<form><input name="username"><input name="__VIEWSTATE" value="vs1"></form>'
            index_html = f'<script>const AXYZCLRVN = () => "{encoded}";</script>'

            fake_sess = MagicMock()
            fake_sess.__enter__.return_value = fake_sess
            fake_sess.get.return_value = _FakeResp(login_html, 200)
            fake_sess.post.return_value = _FakeResp(index_html, 200)
            fake_sess.cookies = [_FakeCookie(".Auth", "authval"), _FakeCookie("ASP.NET_SessionId", "s1")]

            with patch.object(auth_mod.requests, "Session", return_value=fake_sess):
                ck, jwt = auth_mod.dang_nhap_lai(base_dir=base)

            self.assertIn(".Auth=authval", ck)
            self.assertEqual(jwt, "jwt_xyz")
            self.assertEqual((base / "userid.txt").read_text(encoding="utf-8"), "U12345")
            self.assertEqual(stat.S_IMODE(os.stat(base / "cookie.txt").st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(base / "jwt.txt").st_mode), 0o600)

    def test_dang_nhap_lai_wrong_password_raises_auth_error(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "acc.json").write_text(
                json.dumps({"username": "22110011", "password": "wrong"}),
                encoding="utf-8",
            )
            login_html = '<form><input name="username"><input type="password"></form>'
            fake_sess = MagicMock()
            fake_sess.__enter__.return_value = fake_sess
            fake_sess.get.return_value = _FakeResp(login_html, 200)
            fake_sess.post.return_value = _FakeResp(login_html, 200)
            fake_sess.cookies = []

            with patch.object(auth_mod.requests, "Session", return_value=fake_sess):
                with self.assertRaises(auth_mod.AuthError):
                    auth_mod.dang_nhap_lai(base_dir=base)

    def test_dang_nhap_lai_503_raises_portal_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "acc.json").write_text(
                json.dumps({"username": "22110011", "password": "pw"}),
                encoding="utf-8",
            )
            fake_sess = MagicMock()
            fake_sess.__enter__.return_value = fake_sess
            fake_sess.get.return_value = _FakeResp("Service Unavailable", 503)

            with patch.object(auth_mod.requests, "Session", return_value=fake_sess):
                with self.assertRaises(auth_mod.PortalUnavailableError):
                    auth_mod.dang_nhap_lai(base_dir=base)


if __name__ == "__main__":
    unittest.main()
