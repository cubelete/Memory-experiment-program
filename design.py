# -*- coding: utf-8 -*-
"""实验设计逻辑：条件顺序、试次构建、再认计分。

这个模块不依赖 PsychoPy，可以单独测试（python selftest.py）。
"""

from __future__ import annotations

import random
from statistics import NormalDist

from config import CONFIG, CONDITION_SPEC


def order_index_for(subject_id: str, subjects_per_order: int = None) -> int:
    """被试编号 -> Latin Square 序号。

    S01..S08 用第一种顺序，S09..S16 第二种，依此类推，循环使用。
    """
    per = subjects_per_order or CONFIG["design"]["subjects_per_order"]
    num = subject_number(subject_id)
    return ((num - 1) // per) % len(CONFIG["design"]["orders"])


def subject_number(subject_id: str) -> int:
    """从 S01 / s1 / 1 之类的编号里取出正整数。"""
    digits = "".join(ch for ch in str(subject_id) if ch.isdigit())
    if not digits:
        raise ValueError(f"被试编号里没有数字：{subject_id!r}（建议写成 S01 这种形式）")
    num = int(digits)
    if num < 1:
        raise ValueError(f"被试编号必须从 1 开始：{subject_id!r}")
    return num


def condition_order(subject_id: str) -> list[str]:
    """返回该被试的四组条件顺序，例如 ['B','C','D','A']。"""
    idx = order_index_for(subject_id)
    return list(CONFIG["design"]["orders"][idx])


def rng_for(subject_id: str, salt: str = "") -> random.Random:
    """按被试编号固定随机种子，保证同一被试重跑时顺序一致、可复现。"""
    seed = f"{subject_number(subject_id)}|{salt}"
    return random.Random(seed)


def build_encode_trials(targets: list[str], subject_id: str, condition: str,
                        shuffle: bool = None) -> list[dict]:
    """编码阶段试次：每个记忆词一次，附上预定呈现时间。"""
    if shuffle is None:
        shuffle = CONFIG["design"]["shuffle_encode"]
    words = list(targets)
    if shuffle:
        rng_for(subject_id, f"encode-{condition}").shuffle(words)
    cfg = CONFIG["timing"]
    trials = []
    for i, w in enumerate(words):
        trials.append({
            "trial_index": i + 1,
            "word": w,
            "is_target": True,
            "onset_s": i * (cfg["word_show_s"] + cfg["word_gap_s"]),
        })
    return trials


def build_recognition_trials(targets: list[str], distractors: list[str],
                             subject_id: str, condition: str) -> list[dict]:
    """再认阶段：记忆词与混淆词混合后整体随机，不另外挑词。"""
    pool = [(w, True) for w in targets] + [(w, False) for w in distractors]
    rng_for(subject_id, f"test-{condition}").shuffle(pool)
    return [
        {"trial_index": i + 1, "word": w, "is_target": is_t}
        for i, (w, is_t) in enumerate(pool)
    ]


def condition_spec(condition: str) -> dict:
    if condition not in CONDITION_SPEC:
        raise KeyError(f"未知条件：{condition}（可选 {list(CONDITION_SPEC)}）")
    return CONDITION_SPEC[condition]


def condition_name(condition: str) -> str:
    return CONDITION_SPEC[condition]["name"]


def dprime(hits: int, n_target: int, false_alarms: int, n_distractor: int) -> float:
    """辨别力指数 d' = z(H) - z(F)。

    两端用 log-linear 校正（+0.5 / +1），避免命中率 100% 或虚报率 0% 时无穷大。
    """
    if n_target <= 0 or n_distractor <= 0:
        return float("nan")
    h = (hits + 0.5) / (n_target + 1)
    f = (false_alarms + 0.5) / (n_distractor + 1)
    return NormalDist().inv_cdf(h) - NormalDist().inv_cdf(f)


def score_recognition(rows: list[dict]) -> dict:
    """根据再认试次记录算 H、F、d'。

    rows 元素需含 is_target(bool) / response('f'|'j'|None)。
    超时未反应不计入击中与虚报，单独统计 no_response。
    """
    yes_key = CONFIG["keys"]["yes"]
    hits = misses = false_alarms = correct_rej = no_resp = 0
    n_target = n_distractor = 0
    for r in rows:
        is_t = bool(r["is_target"])
        if is_t:
            n_target += 1
        else:
            n_distractor += 1
        resp = r.get("response")
        if resp is None:
            no_resp += 1
            continue
        said_yes = (resp == yes_key)
        if is_t and said_yes:
            hits += 1
        elif is_t and not said_yes:
            misses += 1
        elif (not is_t) and said_yes:
            false_alarms += 1
        else:
            correct_rej += 1

    answered_target = n_target - sum(1 for r in rows if r["is_target"] and r.get("response") is None)
    answered_dist = n_distractor - sum(1 for r in rows if not r["is_target"] and r.get("response") is None)
    hit_rate = hits / answered_target if answered_target else float("nan")
    fa_rate = false_alarms / answered_dist if answered_dist else float("nan")
    return {
        "n_target": n_target,
        "n_distractor": n_distractor,
        "hits": hits,
        "misses": misses,
        "false_alarms": false_alarms,
        "correct_rejections": correct_rej,
        "no_response": no_resp,
        "hit_rate": hit_rate,
        "fa_rate": fa_rate,
        "dprime": dprime(hits, answered_target, false_alarms, answered_dist),
    }
