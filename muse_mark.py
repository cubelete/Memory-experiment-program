# -*- coding: utf-8 -*-
"""实验程序 <-> Muse 采集台（muse-eeg-app/assets/muse-lab）接入层（仅标准库）。

两件事：
1. 启动绑定：读取 /api/status 确认采集台在线并正在采集，然后把本次实验程序里
   输入的被试编号 / 条件 / 词表 / 轮次 POST 到 /api/session_info，由采集台写入
   当前会话（以实验程序输入为准，会话目录改为标准名）。失败抛 RecorderError。
2. 阶段打标：UDP 9001 发送 ``code,label``，采集台写入 events.csv 并回填
   raw_eeg.csv 的 MARK 列。只有 8 个阶段级标记，不做词级 mark。

使用：
    client = RecorderClient(host="127.0.0.1", http_port=8787, udp_port=9001)
    session = client.preflight("S01", "A", "A", 4)   # 失败抛 RecorderError
    client.send("REST_START")                         # 101,REST_START
    ...
    client.close()

请先在采集页点击「开始采集」（无需在采集页填写实验信息），再启动实验程序。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

DEFAULT_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 8787
DEFAULT_UDP_PORT = 9001

# 固定的阶段级 mark：code 唯一，label 大写；分析页按 label 识别窗口
MARKS = {
    "REST_START": 101,
    "REST_END": 102,
    "ENC_START": 111,
    "ENC_END": 112,
    "RET_START": 121,
    "RET_END": 122,
    "TEST_START": 131,
    "TEST_END": 132,
}

WORD_LIST_ORDER = "ABCD"


class RecorderError(RuntimeError):
    """采集台不可用、未开始采集，或拒绝写入实验信息。"""


class RecorderClient:
    """采集台状态查询 + 实验信息绑定 + UDP 打标。"""

    def __init__(self, host: str = DEFAULT_HOST, http_port: int = DEFAULT_HTTP_PORT,
                 udp_port: int = DEFAULT_UDP_PORT, timeout: float = 1.0):
        self.host = host
        self.http_port = int(http_port)
        self.udp_port = int(udp_port)
        self.timeout = float(timeout)
        self._sock = None
        self._warned = False
        self.sent_count = 0
        self.failed_count = 0
        # 不走系统代理，避免 localhost 请求被代理软件截走
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.http_port}"

    @property
    def status_url(self) -> str:
        return f"{self.base_url}/api/status"

    def get_status(self) -> dict:
        """读取 /api/status；采集台未启动或返回异常时抛 RecorderError。"""
        req = urllib.request.Request(self.status_url,
                                     headers={"Cache-Control": "no-cache"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RecorderError(
                f"采集台未响应（{self.status_url}）。\n"
                "请先双击 muse-eeg-app/assets/muse-lab/start_recorder.command 启动采集台，"
                "并在 Chrome 采集页点击「开始采集」后再运行实验程序。"
                f"\n（连接失败：{exc}）"
            ) from exc
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise RecorderError(
                f"采集台返回的不是合法 JSON（{self.status_url}），请确认 8787 端口上运行的是 muse-lab。"
            ) from exc
        if not isinstance(data, dict) or not data.get("ok"):
            raise RecorderError(f"采集台状态异常：{raw[:200]}")
        return data

    def post_json(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(body).get("error") or body
            except ValueError:
                detail = body
            raise RecorderError(f"采集台拒绝请求（{path}，HTTP {exc.code}）：{detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RecorderError(
                f"无法连接采集台（{self.base_url}{path}）：{exc}\n"
                "请确认采集台服务仍在运行。"
            ) from exc
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise RecorderError(f"采集台返回的不是合法 JSON（{path}）：{raw[:200]}") from exc
        if not isinstance(data, dict) or not data.get("ok"):
            detail = data.get("error") if isinstance(data, dict) else raw[:200]
            raise RecorderError(f"采集台操作失败（{path}）：{detail}")
        return data

    def preflight(self, subject: str, condition: str, word_list: str,
                  run_index=None) -> dict:
        """启动自检 + 把本次实验信息写入当前采集会话（以本程序输入为准）。

        1. GET /api/status，要求采集台在线、recording=true、存在会话；
        2. POST /api/session_info 写入 subject_id / condition / word_list / run_index；
           采集台会把 pending 会话目录改为标准会话名并返回最终信息。

        返回采集台会话信息（含 session_id / subject_id / condition / word_list /
        run_index / info_bound / force_start / started_iso）。任何问题抛 RecorderError。
        """
        status = self.get_status()
        session = status.get("session")
        if not status.get("recording") or not isinstance(session, dict) or not session:
            raise RecorderError(
                "采集台还没有开始采集。\n"
                "请先在采集页连接头环、调好佩戴（5 格全亮）并点击「开始采集」，"
                "等页面显示「记录中」后再运行本程序。"
            )
        if run_index is None:
            wl = str(word_list).strip().upper()
            if wl in WORD_LIST_ORDER:
                run_index = WORD_LIST_ORDER.index(wl) + 1
            else:
                raise RecorderError(f"无法由词表 {word_list!r} 推断轮次，请传入 run_index（1–4）。")
        payload = {
            "subject_id": str(subject).strip(),
            "condition": str(condition).strip().upper(),
            "word_list": str(word_list).strip().upper(),
            "run_index": int(run_index),
        }
        data = self.post_json("/api/session_info", payload)
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        sid = data.get("session_id") or meta.get("session_id")
        if not sid:
            raise RecorderError("采集台返回的实验信息缺少 session_id，无法关联脑电数据。")
        meta = dict(meta)
        meta.setdefault("session_id", sid)
        meta.setdefault("subject_id", payload["subject_id"])
        meta.setdefault("condition", payload["condition"])
        meta.setdefault("word_list", payload["word_list"])
        meta.setdefault("run_index", payload["run_index"])
        return meta

    def send(self, label: str, code: int | None = None) -> bool:
        """发送一个阶段标记；发送失败只告警不中断实验（该窗后续会被质控剔除）。"""
        if code is None:
            if label not in MARKS:
                raise ValueError(f"未知的 EEG 标记：{label!r}（可选 {list(MARKS)}）")
            code = MARKS[label]
        message = f"{code},{label}".encode("utf-8")
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._sock.sendto(message, (self.host, self.udp_port))
            self.sent_count += 1
            return True
        except OSError as exc:
            self.failed_count += 1
            if not self._warned:
                self._warned = True
                print(f"  [EEG] 标记 {label} 发送失败（{exc}）；"
                      "请检查采集台是否仍在运行，本组可能缺少该标记。")
            return False

    # 与采集台模板 MarkSender 保持同名别名
    mark = send

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
