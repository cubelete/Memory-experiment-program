# -*- coding: utf-8 -*-
"""数据落盘：逐试次写 CSV，写到一半中断也不会丢已记录的数据。"""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path

# phase="retention_task" 的保持期分心任务也写入本表：
#   word = 算式文本（如 "6 + 7 = 13"），is_target = 算式本身是否正确（1/0），
#   response = f/j/none，correct = 作答是否判对，rt_ms = 反应时。
TRIAL_FIELDS = [
    "subject", "order_index", "order", "block_index", "condition", "word_list",
    "phase", "trial_index", "word", "is_target", "response", "correct",
    "rt_ms", "t_rel_s", "t_abs", "note",
]

EVENT_FIELDS = ["subject", "block_index", "condition", "event", "t_rel_s", "t_abs"]


class Session:
    """一名被试的一次运行（一组），产出 3 个文件：trials / events / meta。

    tag 会插在文件名里（例如传组别 "C" → S01_C_20261212_191500_trials.csv），
    这样同一被试跑四组时，四个批次的文件一眼能区分开。
    """

    def __init__(self, data_dir: Path, subject: str, meta: dict, tag: str = ""):
        self.subject = subject
        self.dir = Path(data_dir) / subject
        self.dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime('%Y%m%d_%H%M%S')
        self.stem = f"{self.subject}_{tag}_{stamp}" if tag else f"{self.subject}_{stamp}"
        self.trials_path = self.dir / f"{self.stem}_trials.csv"
        self.events_path = self.dir / f"{self.stem}_events.csv"
        self.meta_path = self.dir / f"{self.stem}_meta.json"
        self._t0 = time.perf_counter()
        self._t0_wall = time.time()

        self._trials_f = self.trials_path.open("w", encoding="utf-8-sig", newline="")
        self._trials_w = csv.DictWriter(self._trials_f, fieldnames=TRIAL_FIELDS)
        self._trials_w.writeheader()
        self._trials_f.flush()

        self._events_f = self.events_path.open("w", encoding="utf-8-sig", newline="")
        self._events_w = csv.DictWriter(self._events_f, fieldnames=EVENT_FIELDS)
        self._events_w.writeheader()
        self._events_f.flush()

        meta = dict(meta)
        meta["subject"] = subject
        meta["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._t0_wall))
        self.meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self.meta = meta

    # ---- 时间戳：同时给相对实验开始的秒数和绝对 unix 时间，方便以后和脑电对齐 ----
    def now(self) -> tuple[float, float]:
        return (time.perf_counter() - self._t0, time.time())

    def log_event(self, block_index: int, condition: str, event: str) -> None:
        t_rel, t_abs = self.now()
        self._events_w.writerow({
            "subject": self.subject, "block_index": block_index, "condition": condition,
            "event": event, "t_rel_s": f"{t_rel:.4f}", "t_abs": f"{t_abs:.4f}",
        })
        self._events_f.flush()

    def log_trial(self, **kw) -> None:
        t_rel, t_abs = self.now()
        row = {k: "" for k in TRIAL_FIELDS}
        row.update(kw)
        row["subject"] = self.subject
        row.setdefault("t_rel_s", f"{t_rel:.4f}")
        row.setdefault("t_abs", f"{t_abs:.4f}")
        if row.get("t_rel_s") == "":
            row["t_rel_s"] = f"{t_rel:.4f}"
        if row.get("t_abs") == "":
            row["t_abs"] = f"{t_abs:.4f}"
        self._trials_w.writerow(row)
        self._trials_f.flush()

    def log_retention_trial(self, *, block_index, order_index, order, condition,
                            word_list, trial_index, equation, is_correct,
                            response, correct, rt_ms):
        """记录一条保持期数学判断试次（phase=retention_task）。"""
        self.log_trial(
            order_index=order_index, order=order,
            block_index=block_index, condition=condition,
            word_list=word_list, phase="retention_task",
            trial_index=trial_index, word=equation,
            is_target=int(bool(is_correct)),
            response=response if response else "none",
            correct="" if correct is None else int(bool(correct)),
            rt_ms=rt_ms,
            note="timeout" if not response else "",
        )

    def close(self) -> None:
        for f in (self._trials_f, self._events_f):
            try:
                f.flush()
                f.close()
            except Exception:
                pass
