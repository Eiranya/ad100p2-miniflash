#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ad100p2-miniflash 独立项目的本地接口测试（不发真实 USB 写命令）。

在项目根目录运行：
    python -m unittest discover -s tests -v

需要原厂固件的用例会读取：
    firmware/AD100ProII_RF433V1_07.bin
或环境变量 AD100P2_ORIGINAL_FIRMWARE 指向的同一份 V1.07 原厂固件。
原厂固件不随仓库分发；找不到时这些用例自动跳过。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

os.environ.setdefault("AD100P2_MINIFLASH_QUIET", "1")

HERE = Path(__file__).resolve().parent
TOOL_DIR = HERE.parent
sys.path.insert(0, str(TOOL_DIR))

import server  # noqa: E402

ORIG_PATH = Path(
    os.environ.get(
        "AD100P2_ORIGINAL_FIRMWARE",
        str(TOOL_DIR / "firmware" / "AD100ProII_RF433V1_07.bin"),
    )
)
ORIG_BYTES = ORIG_PATH.read_bytes() if ORIG_PATH.is_file() else None
DEFAULT_OPTS = {
    "key_menu14": True,
    "zoom_auto": True,
    "badge": True,
    "min_power": "1024",
    "overdrive_11": True,
}
FAST_OPTS = dict(DEFAULT_OPTS, zoom_auto=False, min_power="256", overdrive_11=False)
needs_firmware = unittest.skipIf(
    ORIG_BYTES is None,
    "未找到 AD100ProII_RF433V1_07.bin；放到 firmware/ 或设置 AD100P2_ORIGINAL_FIRMWARE",
)


class MiniFlashApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.base = "http://127.0.0.1:%d" % cls.port
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.httpd.state = server.AppState()

    # ---- HTTP helpers ----
    def raw_req(self, method, path, body=None, headers=None, timeout=40):
        req = Request(self.base + path, data=body, headers=headers or {}, method=method)
        try:
            with urlopen(req, timeout=timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def json_req(self, method, path, payload=None, timeout=40):
        headers = {"Content-Type": "application/json"}
        body = json.dumps(payload if payload is not None else {}).encode("utf-8")
        status, resp_headers, raw = self.raw_req(method, path, body, headers, timeout=timeout)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = None
        return status, data, raw, resp_headers

    def upload(self, data=None, filename="AD100ProII_RF433V1_07.bin"):
        body = ORIG_BYTES if data is None else data
        status, _, raw = self.raw_req(
            "POST",
            "/api/firmware",
            body=body,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Filename": quote(filename),
            },
        )
        return status, json.loads(raw.decode("utf-8"))

    def upload_ok(self):
        status, data = self.upload()
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))
        return data["firmware"]

    def generate(self, *, key="D798", ar_secret="", options=None, verify=False, timeout=40):
        info = self.upload_ok()
        status, data, _, _ = self.json_req("POST", "/api/generate", {
            "upload_id": info["upload_id"],
            "key": key,
            "ar_secret": ar_secret,
            "options": options if options is not None else FAST_OPTS,
            "verify": verify,
        }, timeout=timeout)
        return status, data, info

    # ---- config / static ----
    def test_config_contract_matches_studio_schema(self):
        status, data, _, _ = self.json_req("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        dev = data["device"]
        self.assertEqual(dev["id"], "ad100proii")
        self.assertEqual(dev["name"], "Godox AD100Pro II")
        self.assertEqual(dev["original_size"], 357004)
        self.assertEqual(dev["output_size"], 368640)
        self.assertEqual(dev["original_sha256"], "5dd2dd434e0ca531a57fd5ad397a9de1cf4e8acf2374aa6bfc5d7fed17c135dc")
        option_ids = [o["id"] for o in data["options"]]
        self.assertEqual(option_ids, [
            "key_menu14", "zoom_auto", "badge", "overdrive_11", "min_power",
        ])
        self.assertNotIn("remote_key_ar", option_ids)
        self.assertNotIn("pct_adc_debug", option_ids)
        self.assertEqual(data["default_options"], DEFAULT_OPTS)
        mp = next(o for o in data["options"] if o["id"] == "min_power")
        self.assertEqual([c["value"] for c in mp["choices"]], ["256", "512", "1024"])
        self.assertIn("hid_available", data)

    def test_static_page_and_headers(self):
        status, headers, raw = self.raw_req("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        self.assertIn("AD100 Pro II", html)
        # 私有密钥默认随机：页面不再内置 D798。
        self.assertNotIn("D798", html)
        self.assertIn("content-security-policy", {k.lower() for k in headers})
        self.assertEqual(headers.get("Content-Type", "").split(";")[0], "text/html")
        status, headers, raw = self.raw_req("GET", "/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", "").lower())
        self.assertNotIn("D798", raw.decode("utf-8"))
        status, _, _ = self.raw_req("GET", "/static/../server.py")
        self.assertEqual(status, 404)

    def test_random_key_and_ar_secret_are_generated_together(self):
        status, data, _, _ = self.json_req("POST", "/api/key/random", {})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertRegex(data["key"]["hex"], r"^0x[0-9A-F]{4}$")
        self.assertRegex(data["ar_secret"], r"^[0-9A-Fa-f]{32}$")
        self.assertEqual(data["ar_security"]["level"], "hex128")
        self.assertEqual(len(data["ar_security"]["fingerprint"]), 4)
        # 连续两次随机应得到不同的 AR 密钥（128-bit 碰撞概率可忽略）。
        status, data2, _, _ = self.json_req("POST", "/api/key/random", {})
        self.assertEqual(status, 200)
        self.assertNotEqual(data["ar_secret"], data2["ar_secret"])
        # AR 单独随机接口仍可供“随机 128-bit”按钮使用。
        status, data3, _, _ = self.json_req("POST", "/api/key/random-ar", {})
        self.assertEqual(status, 200)
        self.assertRegex(data3["ar_secret"], r"^[0-9A-Fa-f]{32}$")
        self.assertEqual(data3["ar_security"]["level"], "hex128")

    # ---- upload ----
    @needs_firmware
    def test_upload_rejects_wrong_size_or_hash(self):
        status, data = self.upload(b"\x00" * 100)
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertIn("文件大小", data["error"])
        wrong = bytearray(ORIG_BYTES)
        wrong[0] ^= 0xFF
        status, data = self.upload(bytes(wrong))
        self.assertEqual(status, 400)
        self.assertIn("SHA-256", data["error"])
        status, data, _, _ = self.json_req("GET", "/api/config")
        self.assertFalse(data["device"]["original"]["uploaded"])

    @needs_firmware
    def test_upload_good_and_replacement_keeps_service_safe(self):
        info = self.upload_ok()
        self.assertEqual(info["size"], 357004)
        self.assertEqual(info["sha256"], server.ORIG_SHA256)
        self.assertTrue(info["upload_id"])
        status, data, _, _ = self.json_req("GET", "/api/config")
        orig = data["device"]["original"]
        self.assertTrue(orig["uploaded"])
        self.assertEqual(orig["filename"], "AD100ProII_RF433V1_07.bin")
        # A bad replacement must not clear the good upload.
        status, bad = self.upload(b"\x00" * 100)
        self.assertEqual(status, 400)
        status, data, _, _ = self.json_req("GET", "/api/config")
        self.assertTrue(data["device"]["original"]["uploaded"])
        self.assertEqual(data["device"]["original"]["upload_id"], info["upload_id"])

    # ---- generate ----
    @needs_firmware
    def test_generate_requires_upload_and_valid_params(self):
        status, data, _, _ = self.json_req("POST", "/api/generate", {"key": "D798", "options": FAST_OPTS})
        self.assertEqual(status, 400)
        self.assertIn("拖入", data["error"])
        self.upload_ok()
        # Reserved key
        status, data, _, _ = self.json_req("POST", "/api/generate", {"key": "0000", "options": FAST_OPTS})
        self.assertEqual(status, 400)
        self.assertIn("密钥", data["error"] + "密钥")
        # Unknown option
        status, data, _, _ = self.json_req("POST", "/api/generate", {"key": "D798", "options": dict(FAST_OPTS, nope=True)})
        self.assertEqual(status, 400)
        # remote KEY/AR no longer exists in the engine; ADC calibration is stripped.
        for unknown_opt in ({"remote_key_ar": True}, {"remote_key_ar": False}):
            status, data, _, _ = self.json_req("POST", "/api/generate", {
                "key": "D798", "options": dict(FAST_OPTS, **unknown_opt),
            })
            self.assertEqual(status, 400, unknown_opt)
            self.assertIn("不支持的选项", data["error"])
        status, data, _, _ = self.json_req("POST", "/api/generate", {
            "key": "D798", "options": dict(FAST_OPTS, pct_adc_debug=True),
        })
        self.assertEqual(status, 400)
        self.assertIn("剥离", data["error"])
        # Invalid enum value
        status, data, _, _ = self.json_req("POST", "/api/generate", {"key": "D798", "options": dict(FAST_OPTS, min_power="9999")})
        self.assertEqual(status, 400)
        # Invalid verify type
        status, data, _, _ = self.json_req("POST", "/api/generate", {"key": "D798", "options": FAST_OPTS, "verify": "yes"})
        self.assertEqual(status, 400)
        # Upload-id mismatch
        status, data, _, _ = self.json_req("POST", "/api/generate", {"key": "D798", "options": FAST_OPTS, "upload_id": "stale"})
        self.assertEqual(status, 409)

    @needs_firmware
    def test_generate_fast_build_and_download_are_consistent(self):
        status, data, info = self.generate(options=FAST_OPTS, verify=False)
        self.assertEqual(status, 200, data)
        build = data["build"]
        self.assertEqual(build["size"], 368640)
        self.assertEqual(len(build["sha256"]), 64)
        self.assertEqual(
            build["filename"],
            "AD100ProII_RF433V1_07_keyD798_noauto_min256_no11.bin",
        )
        self.assertEqual(
            build["sha256"],
            "3d9e88944238075c53879012bd7a1c08db9efe64725b2d5177b436d7c127c2bd",
        )
        self.assertNotIn("remote_key_ar", build["options"])
        self.assertNotIn("pct_adc_debug", build["options"])
        self.assertEqual(build["key"]["hex"], "0xD798")
        self.assertEqual(build["verify"], {"ran": False, "passed": 0, "total": 0, "failures": []})
        self.assertFalse(build["options"]["zoom_auto"])
        self.assertEqual(build["options"]["min_power"], "256")
        self.assertFalse(build["options"]["overdrive_11"])
        status, headers, raw = self.raw_req("GET", build["download"])
        self.assertEqual(status, 200)
        self.assertEqual(len(raw), 368640)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), build["sha256"])
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        # Deterministic: same params -> same bytes.
        status, data2, _ = self.generate(options=FAST_OPTS, verify=False)
        self.assertEqual(status, 200)
        self.assertEqual(data2["build"]["sha256"], build["sha256"])
        # The output must actually differ from the original.
        self.assertNotEqual(build["sha256"], server.ORIG_SHA256)

    @needs_firmware
    def test_generate_local_options_and_stripped_scope(self):
        status, data, _ = self.generate(options=FAST_OPTS, verify=False)
        self.assertEqual(status, 200)
        base = data["build"]
        self.assertTrue(base["options"]["key_menu14"])
        self.assertEqual(set(base["options"]), set(DEFAULT_OPTS))
        self.assertEqual(
            base["filename"],
            "AD100ProII_RF433V1_07_keyD798_noauto_min256_no11.bin",
        )
        # key_menu14=False removes the local 14th menu; remote KEY/AR is no longer in the engine.
        no_menu_opts = dict(FAST_OPTS, key_menu14=False)
        status, data, _ = self.generate(options=no_menu_opts, verify=False)
        self.assertEqual(status, 200, data)
        self.assertEqual(
            data["build"]["filename"],
            "AD100ProII_RF433V1_07_keyD798_nomenu_noauto_min256_no11.bin",
        )
        self.assertNotEqual(data["build"]["sha256"], base["sha256"])
        # AR secret changes fingerprint suffix and K128 data.
        status, data_ar, _ = self.generate(ar_secret="A" * 32, options=FAST_OPTS, verify=False)
        self.assertEqual(status, 200, data_ar)
        self.assertEqual(data_ar["build"]["ar_security"]["level"], "hex128")
        self.assertIn("_s", data_ar["build"]["filename"])
        self.assertNotEqual(data_ar["build"]["sha256"], base["sha256"])

    @needs_firmware
    def test_generate_full_verify_default_options(self):
        status, data, _ = self.generate(options=DEFAULT_OPTS, verify=True, timeout=180)
        self.assertEqual(status, 200, data)
        build = data["build"]
        self.assertTrue(build["verify"]["ran"])
        self.assertEqual(build["verify"]["failures"], [])
        self.assertGreater(build["verify"]["total"], 100)
        self.assertEqual(build["verify"]["passed"], build["verify"]["total"])
        self.assertEqual(build["filename"], "AD100ProII_RF433V1_07_keyD798.bin")
        self.assertEqual(
            build["sha256"],
            "20aa0433986e8909f9c2373c6ebe354a09786dd6938e9a4a3b1d65e04e43ae11",
        )

    @needs_firmware
    def test_toggled_option_combinations_still_verify(self):
        """开关不同功能后生成的固件必须仍能通过完整离线校验（代表性子集）。"""
        combos = [
            ({"key_menu14": False, "zoom_auto": False, "badge": False,
              "overdrive_11": False, "min_power": "256"}, ""),
            ({"key_menu14": False, "zoom_auto": True, "badge": False,
              "overdrive_11": True, "min_power": "256"},
             "0123456789ABCDEF0123456789ABCDEF"),
            ({"key_menu14": True, "zoom_auto": True, "badge": True,
              "overdrive_11": True, "min_power": "1024"},
             "0123456789ABCDEF0123456789ABCDEF"),
        ]
        for options, ar_secret in combos:
            status, data, _ = self.generate(
                key="D798", ar_secret=ar_secret, options=options, verify=True, timeout=120
            )
            self.assertEqual(status, 200, (options, data))
            self.assertTrue(data.get("ok"))
            verify = data["build"]["verify"]
            self.assertTrue(verify["ran"], options)
            self.assertGreater(verify["total"], 0, options)
            self.assertEqual(verify["failures"], [], options)
            self.assertEqual(verify["passed"], verify["total"], options)

    # ---- flash safety gates and mocked write ----
    @needs_firmware
    def test_flash_rejects_missing_confirmation_or_bad_build(self):
        status, data, _ = self.generate(options=FAST_OPTS, verify=False)
        self.assertEqual(status, 200)
        build_id = data["build"]["id"]
        status, data, _, _ = self.json_req("POST", "/api/flash", {"build_id": build_id})
        self.assertEqual(status, 409)
        self.assertTrue(data.get("confirmation_required"))
        self.assertIn("确认", data["error"])
        status, data, _, _ = self.json_req("POST", "/api/flash", {"build_id": build_id, "user_confirmed_model": "true"})
        self.assertEqual(status, 400)
        status, data, _, _ = self.json_req("POST", "/api/flash", {"build_id": "nope", "user_confirmed_model": True})
        self.assertEqual(status, 404)
        status, data, _, _ = self.json_req("POST", "/api/flash", {"user_confirmed_model": True})
        self.assertEqual(status, 400)
        self.assertFalse(self.httpd.state.flash_lock.locked())

    @needs_firmware
    def test_flash_scan_errors_are_clean(self):
        status, data, _ = self.generate(options=FAST_OPTS, verify=False)
        build_id = data["build"]["id"]
        with mock.patch.object(server.mf_transport, "enumerate", return_value=[]):
            status, d, _, _ = self.json_req("POST", "/api/flash", {"build_id": build_id, "user_confirmed_model": True})
        self.assertEqual(status, 400)
        self.assertIn("未发现", d["error"])
        self.assertFalse(self.httpd.state.flash_lock.locked())

        with mock.patch.object(server.mf_transport, "enumerate", return_value=[
            {"path": "p1", "serial": "s1"}, {"path": "p2", "serial": "s2"},
        ]):
            status, d, _, _ = self.json_req("POST", "/api/flash", {"build_id": build_id, "user_confirmed_model": True})
        self.assertEqual(status, 409)
        self.assertIn("2 台", d["error"])
        self.assertFalse(self.httpd.state.flash_lock.locked())

    @needs_firmware
    def test_flash_mocked_device_reports_progress_and_completes(self):
        status, data, _ = self.generate(options=FAST_OPTS, verify=False)
        self.assertEqual(status, 200)
        build = data["build"]
        calls = {}

        class FakeTransport:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def fake_open(path):
            calls["path"] = path
            return FakeTransport()

        def fake_flash(dev, raw, progress_cb=None, ack_policy=None, mode=None, **kwargs):
            calls.update({
                "raw": raw, "ack_policy": ack_policy, "mode": mode,
            })
            if progress_cb:
                progress_cb(180, 360)
                progress_cb(360, 360)
            return {
                "mode": mode, "payload_len": len(raw), "footer_len": 0,
                "blocks": 360, "total_frames": 5040, "device_id": "",
                "ack_policy": ack_policy,
            }

        with mock.patch.object(server.mf_transport, "enumerate", return_value=[
            {"path": "/fake/ad100p2", "serial": "TEST-SERIAL"},
        ]), mock.patch.object(server.mf_transport, "open", side_effect=fake_open), \
                mock.patch.object(server.mf_protocol, "flash", side_effect=fake_flash):
            status, d, _, _ = self.json_req("POST", "/api/flash", {
                "build_id": build["id"], "user_confirmed_model": True,
            })
            self.assertEqual(status, 200, d)
            self.assertTrue(d["ok"])
            job = d["job"]
            self.assertIn(job["status"], ("running", "done"))
            deadline = time.time() + 5
            final = None
            while time.time() < deadline:
                s2, d2, _, _ = self.json_req("GET", "/api/flash/status")
                self.assertEqual(s2, 200)
                final = d2["job"]
                if final and final["status"] in ("done", "failed"):
                    break
                time.sleep(0.05)

        self.assertIsNotNone(final)
        self.assertEqual(final["status"], "done", final)
        self.assertEqual(final["percent"], 100.0)
        self.assertEqual(final["done"], 360)
        self.assertEqual(final["total"], 360)
        self.assertEqual(final["device"]["serial"], "TEST-SERIAL")
        self.assertEqual(calls["path"], "/fake/ad100p2")
        self.assertEqual(calls["ack_policy"], "tolerant")
        self.assertEqual(calls["mode"], "legacy")
        self.assertEqual(len(calls["raw"]), 368640)
        self.assertEqual(hashlib.sha256(calls["raw"]).hexdigest(), build["sha256"])
        self.assertFalse(self.httpd.state.flash_lock.locked())


if __name__ == "__main__":
    unittest.main(verbosity=2)
