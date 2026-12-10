# -*- coding: utf-8 -*-
"""自检脚本。

    python selftest.py           # 只跑纯逻辑测试（不开窗口，几秒钟）
    python selftest.py --e2e     # 另外自动答完一整轮实验，检查生成的 CSV
"""

from __future__ import annotations

import csv
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import design  # noqa: E402
import stimuli  # noqa: E402
from config import CONFIG  # noqa: E402
from recorder import Session  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  ok   {name}")
    else:
        FAIL.append(f"{name} {detail}")
        print(f"  FAIL {name} {detail}")


def test_subject_and_order():
    print("\n[1] 被试编号与 Latin Square 顺序")
    check("S01 -> 1", design.subject_number("S01") == 1)
    check("s17 -> 17", design.subject_number("s17") == 17)
    check("纯数字 32 -> 32", design.subject_number("32") == 32)
    try:
        design.subject_number("abc")
        check("非法编号应报错", False)
    except ValueError:
        check("非法编号应报错", True)

    expected = {1: "ABCD", 8: "ABCD", 9: "BCDA", 16: "BCDA",
                17: "CDAB", 24: "CDAB", 25: "DABC", 32: "DABC"}
    for n, order in expected.items():
        got = "".join(design.condition_order(f"S{n:02d}"))
        check(f"S{n:02d} -> {order}", got == order, f"实际 {got}")
    # 每种顺序正好 8 人
    counts = {}
    for n in range(1, 33):
        o = "".join(design.condition_order(f"S{n:02d}"))
        counts[o] = counts.get(o, 0) + 1
    check("32 人时四种顺序各 8 人", all(v == 8 for v in counts.values()), str(counts))


def test_word_lists():
    print("\n[2] 词表完整性")
    root = BASE / CONFIG["paths"]["word_lists"]
    groups = {c: stimuli.load_group(root, c) for c in "ABCD"}
    for c, g in groups.items():
        check(f"{c} 组 20 记忆 + 20 混淆",
              len(g["targets"]) == 20 and len(g["distractors"]) == 20)
        allw = g["targets"] + g["distractors"]
        check(f"{c} 组 40 词互不重复", len(set(allw)) == 40)
        check(f"{c} 组都是双字词", all(len(w) == 2 for w in allw))
    flat = [w for g in groups.values() for w in g["targets"] + g["distractors"]]
    check("四组之间没有重复词（共 160）", len(set(flat)) == len(flat) == 160)

    practice = stimuli.load_practice(BASE / CONFIG["practice"]["list_file"])
    p_all = practice["targets"] + practice["distractors"]
    check("练习 3 记忆词 + 3 混淆词",
          len(practice["targets"]) == 3 and len(practice["distractors"]) == 3,
          str(practice))
    check("练习词共 6 个且不重复", len(p_all) == 6 == len(set(p_all)))
    check("练习词不落在任何正式词表里", all(w not in flat for w in p_all))
    check("练习词都是双字", all(len(w) == 2 for w in p_all))
    stimuli.check_no_overlap(practice, groups)


def test_trials():
    print("\n[3] 试次构建")
    root = BASE / CONFIG["paths"]["word_lists"]
    g = stimuli.load_group(root, "A")
    enc = design.build_encode_trials(g["targets"], "S01", "A")
    check("编码 20 试次", len(enc) == 20)
    check("编码词均来自记忆词", set(t["word"] for t in enc) == set(g["targets"]))
    gap = CONFIG["timing"]["word_show_s"] + CONFIG["timing"]["word_gap_s"]
    check("编码总时长 = 20 × 3s = 60s",
          abs(enc[-1]["onset_s"] + gap - 60.0) < 1e-6)
    same = [t["word"] for t in design.build_encode_trials(g["targets"], "S01", "A")]
    check("同一被试重跑编码顺序可复现", same == [t["word"] for t in enc])
    other = [t["word"] for t in design.build_encode_trials(g["targets"], "S02", "A")]
    check("不同被试编码顺序不同", other != [t["word"] for t in enc])

    rec = design.build_recognition_trials(g["targets"], g["distractors"], "S01", "A")
    check("再认 40 试次", len(rec) == 40)
    check("再认含 20 目标 + 20 混淆",
          sum(t["is_target"] for t in rec) == 20
          and sum(not t["is_target"] for t in rec) == 20)
    check("再认不重复出词", len(set(t["word"] for t in rec)) == 40)
    positions = [i for i, t in enumerate(rec) if t["is_target"]]
    check("再认是混合随机而非前后分块",
          max(positions) - min(positions) > 20, str(positions))


def test_scoring():
    print("\n[4] 再认计分与 d′")
    yes, no = CONFIG["keys"]["yes"], CONFIG["keys"]["no"]
    rows = ([{"is_target": True, "response": yes} for _ in range(15)]
            + [{"is_target": True, "response": no} for _ in range(5)]
            + [{"is_target": False, "response": yes} for _ in range(4)]
            + [{"is_target": False, "response": no} for _ in range(16)])
    s = design.score_recognition(rows)
    check("击中 15", s["hits"] == 15)
    check("虚报 4", s["false_alarms"] == 4)
    check("击中率 0.75", abs(s["hit_rate"] - 0.75) < 1e-9)
    check("虚报率 0.20", abs(s["fa_rate"] - 0.20) < 1e-9)
    # 用 log-linear 校正：(15+0.5)/(20+1)=0.7381，(4+0.5)/21=0.2143
    # d′ = z(0.7381) − z(0.2143) = 0.6375 + 0.7921 = 1.4296
    check("d′ 按 log-linear 校正后 ≈ 1.43",
          abs(s["dprime"] - 1.4296) < 0.01, f"实际 {s['dprime']:.4f}")

    perfect = design.score_recognition(
        [{"is_target": True, "response": yes} for _ in range(20)]
        + [{"is_target": False, "response": no} for _ in range(20)])
    check("全对时 d′ 是有限值", abs(perfect["dprime"]) < 10, f"{perfect['dprime']:.2f}")

    timed_out = design.score_recognition(
        [{"is_target": True, "response": None} for _ in range(4)]
        + [{"is_target": True, "response": yes} for _ in range(16)]
        + [{"is_target": False, "response": no} for _ in range(20)])
    check("超时记为未反应并从比率中剔除",
          timed_out["no_response"] == 4 and abs(timed_out["hit_rate"] - 1.0) < 1e-9)


def test_recorder():
    print("\n[5] 数据落盘")
    with tempfile.TemporaryDirectory() as td:
        s = Session(Path(td), "S00", {"mode": "test"})
        s.log_event(1, "A", "ENC_start")
        for i in range(1, 4):
            s.log_trial(block_index=1, condition="A", phase="encode",
                        trial_index=i, word="测试", is_target=1)
        s.log_trial(block_index=1, condition="A", phase="recognition",
                    trial_index=1, word="测试", is_target=1,
                    response="f", correct=1, rt_ms="512.3")
        s.close()
        with s.trials_path.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        check("trials 行数 4", len(rows) == 4, str(len(rows)))
        check("列名完整", set(rows[0]) == set(
            ["subject", "order_index", "order", "block_index", "condition", "phase",
             "trial_index", "word", "is_target", "response", "correct", "rt_ms",
             "t_rel_s", "t_abs", "note"]))
        check("反应时保留", rows[-1]["rt_ms"] == "512.3")
        with s.events_path.open(encoding="utf-8-sig") as f:
            ev = list(csv.DictReader(f))
        check("events 行数 1", len(ev) == 1)
        check("meta 写入", s.meta_path.exists())


def run_logic():
    print("=" * 60)
    print("多感官编码实验程序 · 逻辑自检")
    print("=" * 60)
    test_subject_and_order()
    test_word_lists()
    test_trials()
    test_scoring()
    test_recorder()
    print("\n" + "-" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  失败：", f)
    return 0 if not FAIL else 1


def run_e2e(speed=0.02):
    """自动答完一整轮，检查端到端产出的数据。"""
    print("\n" + "=" * 60)
    print("端到端测试：自动作答跑完 4 组（约 30 秒，会弹出一个窗口）")
    print("=" * 60)
    # 清掉上一次的测试数据（只动 S99 这个测试编号的目录）
    data_dir = BASE / CONFIG["paths"]["data"] / "S99"
    if data_dir.name == "S99" and data_dir.exists():
        import shutil
        shutil.rmtree(data_dir)

    import main as M
    args = M.parse_args(["--subject", "S99", "--mode", "demo",
                         "--windowed", "--autopilot", "--no-audio",
                         "--speed", str(speed)])
    code = M.run(args)
    check("进程正常结束", code == 0, f"退出码 {code}")

    trials = sorted(data_dir.glob("*_trials.csv"))
    check("生成了 trials 文件", len(trials) == 1, str(trials))
    if not trials:
        return 1
    with trials[-1].open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    enc = [r for r in rows if r["phase"] == "encode"]
    rec = [r for r in rows if r["phase"] == "recognition"]
    check("编码试次 80（4 组 × 20）", len(enc) == 80, str(len(enc)))
    check("再认试次 160（4 组 × 40）", len(rec) == 160, str(len(rec)))
    check("四个条件都跑到了",
          {r["condition"] for r in rows} == {"A", "B", "C", "D"})
    check("再认都有按键", all(r["response"] in ("f", "j") for r in rec))
    check("再认都有反应时", all(r["rt_ms"] for r in rec))
    check("编码不写按键", all(r["response"] == "" for r in enc))
    ratios = [float(r["rt_ms"]) for r in rec]
    check("反应时为正数", min(ratios) > 0, str(min(ratios)))

    events = sorted(data_dir.glob("*_events.csv"))
    with events[-1].open(encoding="utf-8-sig") as f:
        ev = list(csv.DictReader(f))
    marks = [e["event"] for e in ev]
    check("每组 26 条事件标记（4 组共 104）", len(ev) == 104, str(len(ev)))
    check("阶段标记齐全",
          all(m in marks for m in ["ENC_start", "ENC_end", "RET_start",
                                   "RET_end", "TEST_start", "TEST_end"]))

    summary = sorted(data_dir.glob("*_summary.csv"))
    check("生成了汇总文件", len(summary) == 1)
    if summary:
        with summary[-1].open(encoding="utf-8-sig") as f:
            srows = list(csv.DictReader(f))
        check("汇总 4 行", len(srows) == 4, str(len(srows)))
        check("d′ 都是数字", all(abs(float(r["dprime"])) < 10 for r in srows))
        print("\n  汇总预览：")
        for r in srows:
            print(f"    {r['condition']} {r['name']}  H={r['hit_rate']}  "
                  f"F={r['fa_rate']}  d′={r['dprime']}")
    print(f"\n  数据在：{data_dir}")
    print(f"\n通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  失败：", f)
    return 0 if not FAIL else 1


def main(e2e=False):
    code = run_logic()
    if e2e:
        code = max(code, run_e2e())
    return code


if __name__ == "__main__":
    try:
        import psychopy  # noqa: F401
    except ImportError:
        print("提示：当前 python 没装 PsychoPy，只能跑逻辑测试（--e2e 不可用）。")
    raise SystemExit(main(e2e="--e2e" in sys.argv))
