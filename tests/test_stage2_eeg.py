# -*- coding: utf-8 -*-
"""阶段 2 测试：muse_mark 启动自检、UDP 打标，以及与真实采集台 server.py 的联调。

运行：
    python3 tests/test_stage2_eeg.py -v
"""

from __future__ import annotations

import csv
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

import muse_mark  # noqa: E402


def free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_stub(status_payload: dict):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/api/status":
                self.send_response(404)
                self.end_headers()
                return
            body = json.dumps(status_payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


class TestMuseMarkUnit(unittest.TestCase):
    def test_marks_table(self):
        expected = {
            "REST_START": 101, "REST_END": 102,
            "ENC_START": 111, "ENC_END": 112,
            "RET_START": 121, "RET_END": 122,
            "TEST_START": 131, "TEST_END": 132,
        }
        self.assertEqual(muse_mark.MARKS, expected)
        self.assertEqual(len(set(expected.values())), 8)

    def _payload(self, **session_overrides):
        session = {
            "session_id": "S01_condB_listA",
            "subject_id": "S01", "condition": "B", "condition_name": "看+听",
            "word_list": "A", "run_index": 1,
            "dir": "/tmp/fake/S01_condB_listA", "eeg_rows": 0, "events": 0,
        }
        session.update(session_overrides)
        return {
            "ok": True, "http_port": 0, "udp_port": 0,
            "recording": True, "session": session,
            "queued_marks": 0, "last_event_id": 0,
        }

    def test_preflight_ok_and_normalized(self):
        srv, port = start_stub(self._payload())
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            s = c.preflight("S01", "B", "A")
            self.assertEqual(s["session_id"], "S01_condB_listA")
            # 大小写与空白不应误报
            s2 = c.preflight(" s01 ", "b", " a ")
            self.assertEqual(s2["subject_id"], "S01")
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_not_recording(self):
        srv, port = start_stub({"ok": True, "recording": False, "session": None})
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            with self.assertRaises(muse_mark.RecorderError) as cm:
                c.preflight("S01", "B", "A")
            self.assertIn("还没有开始采集", str(cm.exception))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_mismatch_lists_fields(self):
        srv, port = start_stub(self._payload())
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            with self.assertRaises(muse_mark.RecorderError) as cm:
                c.preflight("S01", "C", "D")
            msg = str(cm.exception)
            self.assertIn("不一致", msg)
            self.assertIn("条件：采集页为 B，本次程序为 C", msg)
            self.assertIn("词表：采集页为 A，本次程序为 D", msg)
            self.assertNotIn("被试编号：", msg)
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_subject_mismatch(self):
        srv, port = start_stub(self._payload())
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            with self.assertRaises(muse_mark.RecorderError) as cm:
                c.preflight("S02", "B", "A")
            self.assertIn("被试编号：采集页为 S01，本次程序为 S02", str(cm.exception))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_missing_session_id(self):
        payload = self._payload()
        del payload["session"]["session_id"]
        srv, port = start_stub(payload)
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            with self.assertRaises(muse_mark.RecorderError) as cm:
                c.preflight("S01", "B", "A")
            self.assertIn("session_id", str(cm.exception))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_offline(self):
        port = free_tcp_port()
        c = muse_mark.RecorderClient(http_port=port, udp_port=1, timeout=0.3)
        with self.assertRaises(muse_mark.RecorderError) as cm:
            c.preflight("S01", "B", "A")
        self.assertIn("未响应", str(cm.exception))
        c.close()

    def test_send_udp_format_and_unknown_label(self):
        recv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        recv.bind(("127.0.0.1", 0))
        recv.settimeout(2.0)
        udp_port = recv.getsockname()[1]
        c = muse_mark.RecorderClient(http_port=1, udp_port=udp_port)
        try:
            self.assertTrue(c.send("REST_START"))
            data, _ = recv.recvfrom(1024)
            self.assertEqual(data.decode("utf-8"), "101,REST_START")
            self.assertTrue(c.mark("ENC_END"))
            data, _ = recv.recvfrom(1024)
            self.assertEqual(data.decode("utf-8"), "112,ENC_END")
            self.assertEqual(c.sent_count, 2)
            with self.assertRaises(ValueError):
                c.send("NOT_A_MARK")
        finally:
            c.close()
            recv.close()


class TestRealRecorderIntegration(unittest.TestCase):
    """若同级目录存在 muse-eeg-app，则用真实 server.py 联调（不改项目 data/）。"""

    def setUp(self):
        self.server_py = (BASE.parent / "muse-eeg-app" / "assets" / "muse-lab" / "server.py")
        if not self.server_py.is_file():
            self.skipTest("未找到同级 muse-eeg-app/assets/muse-lab/server.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.http_port = free_tcp_port()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            self.udp_port = s.getsockname()[1]
        env = os.environ.copy()
        env["MUSE_RECORDER_PORT"] = str(self.http_port)
        env["MUSE_MARK_UDP_PORT"] = str(self.udp_port)
        env["MUSE_RECORDER_DATA_DIR"] = str(Path(self.tmp.name) / "data")
        env["PYTHONUNBUFFERED"] = "1"
        self.proc = subprocess.Popen(
            [sys.executable, str(self.server_py)], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.client = muse_mark.RecorderClient(
            http_port=self.http_port, udp_port=self.udp_port, timeout=0.5)
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                self.client.get_status()
                break
            except muse_mark.RecorderError:
                if self.proc.poll() is not None:
                    raise RuntimeError("server.py 提前退出：" + (self.proc.stdout.read() or ""))
                time.sleep(0.1)
        else:
            raise RuntimeError("server.py 启动超时")

    def tearDown(self):
        try:
            self.client.close()
        finally:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            if self.proc.stdout:
                self.proc.stdout.close()
            self.tmp.cleanup()

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.http_port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=2) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_preflight_before_start_fails(self):
        with self.assertRaises(muse_mark.RecorderError) as cm:
            self.client.preflight("S01", "B", "A")
        self.assertIn("还没有开始采集", str(cm.exception))

    def test_full_mark_flow_with_real_server(self):
        res = self._post("/api/session", {
            "subject_id": "S01", "condition": "B", "word_list": "A", "run_index": 1,
        })
        self.assertTrue(res["ok"])
        session_id = res["session_id"]
        self.assertEqual(session_id, "S01_condB_listA")

        session = self.client.preflight("S01", "B", "A")
        self.assertEqual(session["session_id"], session_id)

        # 字段不一致必须拒绝
        with self.assertRaises(muse_mark.RecorderError):
            self.client.preflight("S01", "C", "A")

        # 按实际实验流程顺序发送 8 个阶段标记（UDP）
        order = ["REST_START", "REST_END", "ENC_START", "ENC_END",
                 "RET_START", "RET_END", "TEST_START", "TEST_END"]
        for label in order:
            self.assertTrue(self.client.send(label), label)

        events_path = Path(self.tmp.name) / "data" / session_id / "events.csv"
        deadline = time.time() + 3
        rows = []
        while time.time() < deadline:
            if events_path.exists():
                with events_path.open(encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.DictReader(f))
                if len(rows) >= len(order):
                    break
            time.sleep(0.05)
        self.assertEqual([r["label"] for r in rows], order)
        self.assertEqual([int(r["code"]) for r in rows], [muse_mark.MARKS[x] for x in order])
        self.assertTrue(all(r["source"] == "psychopy" for r in rows))
        # 没有浏览器轮询回填时 sample_index 留空，等待页面回填
        self.assertTrue(all(r["sample_index"] == "" for r in rows))

        # 外部保底记录同样存在
        ext = Path(self.tmp.name) / "data" / "external_marks.jsonl"
        self.assertTrue(ext.exists())
        with ext.open(encoding="utf-8") as f:
            self.assertEqual(sum(1 for _ in f), len(order))

        end = self._post("/api/end", {})
        self.assertTrue(end["ok"])
        meta = json.loads(
            (Path(self.tmp.name) / "data" / session_id / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["rows"]["events"], 8)
        self.assertEqual(meta["subject_id"], "S01")
        self.assertEqual(meta["condition"], "B")
        self.assertEqual(meta["word_list"], "A")


class TestBypassOption(unittest.TestCase):
    """采集台自检未通过时，主试可以在终端输入 y 绕过采集直接开始实验。"""

    def tearDown(self):
        import main
        main.CONFIG["paths"]["data"] = self._orig_data

    def setUp(self):
        import main
        self._orig_data = main.CONFIG["paths"]["data"]

    def test_non_interactive_never_bypasses(self):
        import main
        with mock.patch.object(main.sys.stdin, "isatty", return_value=False), \
             mock.patch("builtins.input") as fake_input:
            self.assertFalse(main.ask_bypass_eeg())
            fake_input.assert_not_called()

    def test_prompt_defaults_to_exit_and_accepts_y(self):
        import main
        with mock.patch.object(main.sys.stdin, "isatty", return_value=True), \
             mock.patch("builtins.input", side_effect=["x", ""]) as fake_input:
            # x 不是有效答案要重问；空回车 = 不绕过
            self.assertFalse(main.ask_bypass_eeg())
            self.assertEqual(fake_input.call_count, 2)
        for answer in ("y", "Y", "yes", "是"):
            with mock.patch.object(main.sys.stdin, "isatty", return_value=True), \
                 mock.patch("builtins.input", return_value=answer):
                self.assertTrue(main.ask_bypass_eeg(), answer)

    def test_declined_exits_without_creating_data(self):
        import main
        with tempfile.TemporaryDirectory() as td:
            main.CONFIG["paths"]["data"] = td
            args = main.parse_args([
                "--subject", "S99", "--list", "A", "--condition", "B", "--practice",
                "--eeg-http-port", str(free_tcp_port())])
            with mock.patch.object(main.sys.stdin, "isatty", return_value=False), \
                 redirect_stdout(io.StringIO()) as out:
                code = main.run(args)
            self.assertEqual(code, 1)
            text = out.getvalue()
            self.assertIn("脑电采集台自检未通过", text)
            self.assertIn("已退出", text)
            self.assertEqual(list(Path(td).iterdir()), [])

    def test_bypassed_run_continues_and_records_no_eeg(self):
        import main
        seen = {}

        class AbortExperiment(Exception):
            pass

        class FakeExp:
            def __init__(self, subject, session, **kw):
                self.font, self.font_ok = "Fake", True
                self.win = types.SimpleNamespace(size=(1024, 768))
                seen["marks"] = kw.get("marks")
                seen["calls"] = []

            def __getattr__(self, name):
                if name in ("welcome", "key_help", "practice", "block_intro",
                            "rest_baseline", "encode", "retention", "finish", "close"):
                    return lambda *a, **k: seen["calls"].append(name)
                raise AttributeError(name)

            def recognition(self, *a, **k):
                seen["calls"].append("recognition")
                return [{"is_target": True, "response": "f"},
                        {"is_target": False, "response": "j"}]

        fake_ui = types.ModuleType("ui")
        fake_ui.Experiment = FakeExp
        fake_ui.AbortExperiment = AbortExperiment

        with tempfile.TemporaryDirectory() as td:
            main.CONFIG["paths"]["data"] = td
            args = main.parse_args([
                "--subject", "S99", "--list", "A", "--condition", "B", "--practice",
                "--eeg-http-port", str(free_tcp_port())])
            with mock.patch.dict(sys.modules, {"ui": fake_ui}), \
                 mock.patch.object(main.sys.stdin, "isatty", return_value=True), \
                 mock.patch.object(main, "ask_bypass_eeg", return_value=True), \
                 redirect_stdout(io.StringIO()) as out:
                code = main.run(args)
            self.assertEqual(code, 0)
            self.assertIn("已选择绕过采集", out.getvalue())
            self.assertIsNone(seen["marks"])          # 不向采集台发任何标记
            self.assertIn("rest_baseline", seen["calls"])  # 流程照常：静息→编码→保持→再认
            metas = list(Path(td).rglob("*_meta.json"))
            self.assertEqual(len(metas), 1)
            meta = json.loads(metas[0].read_text(encoding="utf-8"))
            self.assertIs(meta["eeg_enabled"], False)
            self.assertEqual(meta["eeg_session_id"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
