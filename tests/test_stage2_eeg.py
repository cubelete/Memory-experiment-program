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


def start_stub(status_payload: dict, info_response=None, captured=None):
    """最小假采集台：GET /api/status + POST /api/session_info。"""
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/api/status":
                self.send_response(404)
                self.end_headers()
                return
            self._send(200, status_payload)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length).decode("utf-8") if length else "{}"
            payload = json.loads(body) if body else {}
            if captured is not None:
                captured.append((self.path, payload))
            if self.path != "/api/session_info":
                self._send(404, {"ok": False, "error": "未知接口"})
                return
            if info_response is not None:
                status, data = info_response
                self._send(status, data)
                return
            sid = f"{payload.get('subject_id')}_cond{payload.get('condition')}_list{payload.get('word_list')}"
            self._send(200, {
                "ok": True, "session_id": sid, "dir": f"/tmp/fake/{sid}",
                "meta": {
                    "session_id": sid,
                    "subject_id": payload.get("subject_id", ""),
                    "condition": payload.get("condition", ""),
                    "condition_name": "看+听",
                    "word_list": payload.get("word_list", ""),
                    "run_index": payload.get("run_index"),
                    "info_bound": True,
                    "force_start": False,
                    "started_iso": "2026-12-20T10:00:00.000+08:00",
                },
            })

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
            "session_id": "pending_20261220_100000",
            "subject_id": "", "condition": "",
            "condition_name": "", "word_list": "", "run_index": None,
            "info_bound": False, "force_start": False,
            "dir": "/tmp/fake/pending", "eeg_rows": 0, "events": 0,
        }
        session.update(session_overrides)
        return {
            "ok": True, "http_port": 0, "udp_port": 0,
            "recording": True, "session": session,
            "queued_marks": 0, "last_event_id": 0,
        }

    def test_preflight_binds_info_with_program_input(self):
        captured = []
        srv, port = start_stub(self._payload(), captured=captured)
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            s = c.preflight(" S01 ", "b", " a ", 2)
            self.assertEqual(s["session_id"], "S01_condB_listA")
            self.assertEqual(s["subject_id"], "S01")
            self.assertEqual(s["run_index"], 2)
            self.assertTrue(s["info_bound"])
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0][0], "/api/session_info")
            self.assertEqual(captured[0][1], {
                "subject_id": "S01", "condition": "B", "word_list": "A", "run_index": 2,
            })
            # 不显式给 run_index 时由词表顺序推断（A→1）
            s2 = c.preflight("S02", "C", "D")
            self.assertEqual(s2["run_index"], 4)
            self.assertEqual(captured[-1][1]["run_index"], 4)
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_not_recording(self):
        captured = []
        srv, port = start_stub({"ok": True, "recording": False, "session": None}, captured=captured)
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            with self.assertRaises(muse_mark.RecorderError) as cm:
                c.preflight("S01", "B", "A")
            self.assertIn("还没有开始采集", str(cm.exception))
            self.assertEqual(captured, [], "未开始采集时不应 POST session_info")
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_server_rejects_conflict(self):
        conflict = (409, {"ok": False, "error": "当前采集会话已绑定为 S01_condB_listA，且已有 3 条实验标记"})
        srv, port = start_stub(self._payload(), info_response=conflict)
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            with self.assertRaises(muse_mark.RecorderError) as cm:
                c.preflight("S01", "C", "A", 1)
            msg = str(cm.exception)
            self.assertIn("409", msg)
            self.assertIn("已绑定为 S01_condB_listA", msg)
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_missing_session_id(self):
        bad = (200, {"ok": True, "meta": {"subject_id": "S01"}})
        srv, port = start_stub(self._payload(), info_response=bad)
        try:
            c = muse_mark.RecorderClient(http_port=port, udp_port=1)
            with self.assertRaises(muse_mark.RecorderError) as cm:
                c.preflight("S01", "B", "A", 1)
            self.assertIn("session_id", str(cm.exception))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_preflight_offline(self):
        port = free_tcp_port()
        c = muse_mark.RecorderClient(http_port=port, udp_port=1, timeout=0.3)
        with self.assertRaises(muse_mark.RecorderError) as cm:
            c.preflight("S01", "B", "A", 1)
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
        # 1) 采集页开始采集：创建 pending 会话（无需实验信息）
        res = self._post("/api/session", {})
        self.assertTrue(res["ok"])
        pending_id = res["session_id"]
        self.assertTrue(pending_id.startswith("pending_"))
        data_dir = Path(self.tmp.name) / "data"
        self.assertTrue((data_dir / pending_id).is_dir())

        # 2) 实验程序启动：写入本次输入，会话改名
        session = self.client.preflight("S01", "B", "A", 2)
        session_id = session["session_id"]
        self.assertEqual(session_id, "S01_condB_listA")
        self.assertEqual(session["run_index"], 2)
        self.assertTrue(session["info_bound"])
        self.assertTrue((data_dir / session_id).is_dir())
        self.assertFalse((data_dir / pending_id).exists())

        # 重复相同信息是幂等的
        same = self.client.preflight("S01", "B", "A", 2)
        self.assertEqual(same["session_id"], session_id)

        # 按实际实验流程顺序发送 8 个阶段标记（UDP）；先发一条再测冲突拒绝
        order = ["REST_START", "REST_END", "ENC_START", "ENC_END",
                 "RET_START", "RET_END", "TEST_START", "TEST_END"]
        self.assertTrue(self.client.send(order[0]))
        deadline = time.time() + 3
        while time.time() < deadline:
            ev_path = data_dir / session_id / "events.csv"
            if ev_path.exists() and ev_path.read_text(encoding="utf-8-sig").count("\n") >= 2:
                break
            time.sleep(0.05)
        # 已有标记后不允许改绑为不同实验信息
        with self.assertRaises(muse_mark.RecorderError) as cm:
            self.client.preflight("S01", "C", "A", 2)
        self.assertIn("已绑定", str(cm.exception))
        for label in order[1:]:
            self.assertTrue(self.client.send(label), label)

        events_path = data_dir / session_id / "events.csv"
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
        ext = data_dir / "external_marks.jsonl"
        self.assertTrue(ext.exists())
        with ext.open(encoding="utf-8") as f:
            self.assertEqual(sum(1 for _ in f), len(order))

        end = self._post("/api/end", {})
        self.assertTrue(end["ok"])
        meta = json.loads((data_dir / session_id / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["rows"]["events"], 8)
        self.assertEqual(meta["subject_id"], "S01")
        self.assertEqual(meta["condition"], "B")
        self.assertEqual(meta["word_list"], "A")
        self.assertEqual(meta["run_index"], 2)
        self.assertTrue(meta["info_bound"])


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
            # 练习结束后先做静息基线，再进入第 1 组指导语与编码
            calls = seen["calls"]
            self.assertEqual(calls[:5], ["welcome", "key_help", "practice",
                                         "rest_baseline", "block_intro"])
            self.assertLess(calls.index("practice"), calls.index("rest_baseline"))
            self.assertLess(calls.index("rest_baseline"), calls.index("block_intro"))
            metas = list(Path(td).rglob("*_meta.json"))
            self.assertEqual(len(metas), 1)
            meta = json.loads(metas[0].read_text(encoding="utf-8"))
            self.assertIs(meta["eeg_enabled"], False)
            self.assertEqual(meta["eeg_session_id"], "")


class TestContinuousMode(unittest.TestCase):
    """启动时可选“连续四组”：按 Latin Square 一次做完四组，组间按空格继续。"""

    def tearDown(self):
        import main
        if hasattr(self, "_orig_data"):
            main.CONFIG["paths"]["data"] = self._orig_data

    def setUp(self):
        import main
        self._orig_data = main.CONFIG["paths"]["data"]

    def test_ask_mode_defaults_single_and_accepts_four(self):
        import main
        with mock.patch("builtins.input", side_effect=["x", ""]):
            self.assertEqual(main.ask_mode(), "single")
        with mock.patch("builtins.input", return_value="1"):
            self.assertEqual(main.ask_mode(), "single")
        with mock.patch("builtins.input", return_value="2"):
            self.assertEqual(main.ask_mode(), "four")

    def test_interactive_four_asks_subject_and_order(self):
        import main
        args = main.parse_args(["--mode", "four"])
        with mock.patch("builtins.input", side_effect=["S07", "xyz", "b a d c"]) as fake_input:
            args = main.ask_interactive(args)
        self.assertEqual(fake_input.call_count, 3)
        self.assertEqual(args.subject, "S07")
        self.assertEqual(args.order, "BADC")
        self.assertIsNone(args.word_list)
        self.assertIsNone(args.condition)

    def test_four_mode_noninteractive_requires_order(self):
        import main
        with tempfile.TemporaryDirectory() as td:
            main.CONFIG["paths"]["data"] = td
            with mock.patch.object(sys, "stdin", io.StringIO("")), \
                 redirect_stdout(io.StringIO()) as out:
                code = main.main(["--subject", "S99", "--mode", "four",
                                  "--no-practice", "--no-eeg"])
            self.assertEqual(code, 1)
            self.assertIn("--order", out.getvalue())
            self.assertEqual(list(Path(td).iterdir()), [])

    def _fake_ui(self, seen):
        class AbortExperiment(Exception):
            pass

        class FakeExp:
            def __init__(self, subject, session, **kw):
                self.font, self.font_ok = "Fake", True
                self.win = types.SimpleNamespace(size=(1024, 768))
                self.word_list = kw.get("word_list")
                seen["word_list_at_init"] = kw.get("word_list")
                seen["order_at_init"] = kw.get("order")

            def __getattr__(self, name):
                if name in ("welcome", "key_help", "practice", "block_intro",
                            "rest", "rest_baseline", "encode", "retention",
                            "finish", "close"):
                    def call(*a, _n=name, **k):
                        seen["calls"].append((_n, a, self.word_list))
                    return call
                raise AttributeError(name)

            def recognition(self, *a, **k):
                seen["calls"].append(("recognition", a, self.word_list))
                return [{"is_target": True, "response": "f"},
                        {"is_target": False, "response": "j"}]

        fake_ui = types.ModuleType("ui")
        fake_ui.Experiment = FakeExp
        fake_ui.AbortExperiment = AbortExperiment
        return fake_ui

    def test_four_mode_runs_all_blocks_with_rest(self):
        import main
        seen = {"calls": []}
        fake_ui = self._fake_ui(seen)
        with tempfile.TemporaryDirectory() as td:
            main.CONFIG["paths"]["data"] = td
            args = main.parse_args([
                "--subject", "S99", "--mode", "four", "--order", "ABCD",
                "--no-practice", "--no-eeg", "--windowed", "--speed", "0.2"])
            with mock.patch.dict(sys.modules, {"ui": fake_ui}), \
                 redirect_stdout(io.StringIO()) as out:
                code = main.run(args)

            self.assertEqual(code, 0, out.getvalue())
            names = [n for n, _, _ in seen["calls"]]
            self.assertEqual(names[:2], ["welcome", "key_help"])
            self.assertEqual(names.count("block_intro"), 4)
            self.assertEqual(names.count("rest"), 3)
            self.assertEqual(names.count("rest_baseline"), 1)  # 整个四组只采一次基线
            intro_positions = [i for i, n in enumerate(names) if n == "block_intro"]
            # 不做练习时：按键说明之后、第 1 组指导语之前做基线
            self.assertEqual(names[:3], ["welcome", "key_help", "rest_baseline"])
            self.assertEqual(names.index("rest_baseline"), intro_positions[0] - 1)
            self.assertEqual(names.count("encode"), 4)
            self.assertEqual(names.count("retention"), 4)
            self.assertEqual(names.count("recognition"), 4)
            self.assertEqual(names[-2:], ["finish", "close"])
            # 每组的 encode/retention/recognition 用的都是该组自己的词表
            seq = [(n, wl) for n, _, wl in seen["calls"]
                   if n in ("encode", "retention", "recognition")]
            self.assertEqual([wl for _, wl in seq],
                             ["A"] * 3 + ["B"] * 3 + ["C"] * 3 + ["D"] * 3)
            self.assertEqual(seen["word_list_at_init"], "A")
            # 3 次休息都夹在相邻两组之间（rest 后紧跟下一组 block_intro）
            for i, (n, _a, _wl) in enumerate(seen["calls"]):
                if n == "rest":
                    self.assertEqual(seen["calls"][i + 1][0], "block_intro")
            rest_args = [a for n, a, _ in seen["calls"] if n == "rest"]
            self.assertEqual(rest_args, [(1, 4), (2, 4), (3, 4)])

            # 汇总 4 行，配对 A×A / B×B / C×C / D×D
            summaries = list(Path(td).rglob("*_summary.csv"))
            self.assertEqual(len(summaries), 1)
            with summaries[0].open(encoding="utf-8-sig") as f:
                srows = list(csv.DictReader(f))
            self.assertEqual([(r["condition"], r["word_list"]) for r in srows],
                             [("A", "A"), ("B", "B"), ("C", "C"), ("D", "D")])
            # meta 记连续模式与四组计划
            metas = list(Path(td).rglob("*_meta.json"))
            self.assertEqual(len(metas), 1)
            meta = json.loads(metas[0].read_text(encoding="utf-8"))
            self.assertEqual(meta["mode"], "continuous")
            self.assertEqual(len(meta["blocks"]), 4)
            self.assertEqual([(b["condition"], b["word_list"]) for b in meta["blocks"]],
                             [("A", "A"), ("B", "B"), ("C", "C"), ("D", "D")])
            self.assertIs(meta["eeg_enabled"], False)
            self.assertIn("连续四组", out.getvalue())
            self.assertIn("four_ABCD", metas[0].name)

    def test_four_mode_with_operator_order_badc(self):
        import main
        seen = {"calls": []}
        fake_ui = self._fake_ui(seen)
        with tempfile.TemporaryDirectory() as td:
            main.CONFIG["paths"]["data"] = td
            args = main.parse_args([
                "--subject", "S99", "--mode", "four", "--order", "BADC",
                "--no-practice", "--no-eeg", "--windowed", "--speed", "0.2"])
            with mock.patch.dict(sys.modules, {"ui": fake_ui}), \
                 redirect_stdout(io.StringIO()):
                code = main.run(args)
            self.assertEqual(code, 0)
            self.assertEqual(seen["order_at_init"], ["B", "A", "D", "C"])
            calls = [n for n, _, _ in seen["calls"]]
            self.assertEqual(calls.count("rest_baseline"), 1)
            self.assertEqual(calls.index("rest_baseline"),
                             calls.index("block_intro") - 1)
            metas = list(Path(td).rglob("*_meta.json"))
            meta = json.loads(metas[0].read_text(encoding="utf-8"))
            self.assertEqual(meta["latin_order"], "BADC")
            self.assertEqual(meta["order_index"], -1)
            self.assertEqual([(b["condition"], b["word_list"]) for b in meta["blocks"]],
                             [("B", "A"), ("A", "B"), ("D", "C"), ("C", "D")])
            self.assertIn("four_BADC", metas[0].name)
            seq = [(n, wl) for n, _, wl in seen["calls"]
                   if n in ("encode", "retention", "recognition")]
            self.assertEqual([wl for _, wl in seq],
                             ["A"] * 3 + ["B"] * 3 + ["C"] * 3 + ["D"] * 3)

    def test_four_mode_binds_first_block_only(self):
        import main
        seen = {"calls": []}
        fake_ui = self._fake_ui(seen)
        captured = []
        status = {
            "ok": True, "recording": True, "queued_marks": 0, "last_event_id": 0,
            "session": {
                "session_id": "pending_20261220_100000", "subject_id": "",
                "condition": "", "condition_name": "", "word_list": "",
                "run_index": None, "info_bound": False, "force_start": False,
                "dir": "/tmp/fake/pending", "eeg_rows": 0, "events": 0,
            },
        }
        srv, port = start_stub(status, captured=captured)
        try:
            with tempfile.TemporaryDirectory() as td:
                main.CONFIG["paths"]["data"] = td
                args = main.parse_args([
                    "--subject", "S99", "--mode", "four", "--order", "ABCD",
                    "--no-practice", "--windowed", "--eeg-http-port", str(port),
                    "--eeg-udp-port", "1"])
                with mock.patch.dict(sys.modules, {"ui": fake_ui}), \
                     redirect_stdout(io.StringIO()) as out:
                    code = main.run(args)
                self.assertEqual(code, 0, out.getvalue())
                # 采集台只绑定一次：按第 1 组（条件 A · 词表 A · 第 1 轮）
                self.assertEqual(len(captured), 1)
                self.assertEqual(captured[0][0], "/api/session_info")
                self.assertEqual(captured[0][1], {
                    "subject_id": "S99", "condition": "A",
                    "word_list": "A", "run_index": 1,
                })
                self.assertIn("连续四组模式四组共用这一次采集会话", out.getvalue())
                metas = list(Path(td).rglob("*_meta.json"))
                meta = json.loads(metas[0].read_text(encoding="utf-8"))
                self.assertIs(meta["eeg_enabled"], True)
                self.assertEqual(meta["eeg_session_id"], "S99_condA_listA")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
