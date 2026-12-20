# -*- coding: utf-8 -*-
"""自检脚本。

    python selftest.py           # 只跑纯逻辑测试（不开窗口，几秒钟）
    python selftest.py --e2e     # 另外自动答完一组实验，检查生成的 CSV
"""

from __future__ import annotations

import csv
import json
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

    print("\n[1b] 词表顺序固定 ABCD，与条件顺序解耦")
    for n in (1, 9, 17, 25, 32):
        lists = [lst for _, lst in design.pairings(f"S{n:02d}")]
        check(f"S{n:02d} 四次词表顺序都是 A-B-C-D",
              lists == ["A", "B", "C", "D"], str(lists))
    # 4×4 配对：32 人 × 4 次 = 128 次，16 种「条件×词表」配对各 8 次
    from collections import Counter
    pairs = Counter()
    for n in range(1, 33):
        for cond, lst in design.pairings(f"S{n:02d}"):
            pairs[(cond, lst)] += 1
    check("16 种条件×词表配对全都出现", len(pairs) == 16, str(len(pairs)))
    check("每种配对正好 8 次（32 人平衡）",
          all(v == 8 for v in pairs.values()), str(sorted(pairs.values())))
    check("同一被试四次用的词表互不重复",
          all(len({lst for _, lst in design.pairings(f"S{n:02d}")}) == 4
              for n in range(1, 33)))
    check("S01 的配对是 (A,A)(B,B)(C,C)(D,D)",
          design.pairings("S01") == [("A", "A"), ("B", "B"), ("C", "C"), ("D", "D")])
    check("S09 的配对是 (B,A)(C,B)(D,C)(A,D)",
          design.pairings("S09") == [("B", "A"), ("C", "B"), ("D", "C"), ("A", "D")])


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
    check("编码顺序不等于词表原顺序（已打乱）",
          [t["word"] for t in enc] != g["targets"])
    # 随机种子只跟词表走：手动按 encode-<词表> 打乱，结果应与程序一致
    manual = list(g["targets"])
    design.rng_for("S01", "encode-A").shuffle(manual)
    check("编码顺序=按词表种子打乱（与条件无关）",
          [t["word"] for t in enc] == manual)

    rec = design.build_recognition_trials(g["targets"], g["distractors"], "S01", "A")
    check("再认 40 试次", len(rec) == 40)
    check("再认含 20 目标 + 20 混淆",
          sum(t["is_target"] for t in rec) == 20
          and sum(not t["is_target"] for t in rec) == 20)
    check("再认不重复出词", len(set(t["word"] for t in rec)) == 40)
    positions = [i for i, t in enumerate(rec) if t["is_target"]]
    check("再认是混合随机而非前后分块",
          max(positions) - min(positions) > 20, str(positions))


def test_audio_lookup():
    print("\n[6] 音频按“词”查找（与呈现顺序无关）")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "B").mkdir()
        for w in ("篮子", "椅子"):
            (root / "B" / f"{w}.wav").write_bytes(b"fake")
        (root / "手机.wav").write_bytes(b"fake")  # 平铺在 words/ 下也能找到

        check("按组别子目录找到音频",
              stimuli.find_word_audio(root, "B", "篮子") == root / "B" / "篮子.wav")
        check("不带组别子目录也能找到",
              stimuli.find_word_audio(root, "B", "手机") == root / "手机.wav")
        check("还没录的词返回 None", stimuli.find_word_audio(root, "B", "秒表") is None)

        # 模拟打乱后的编码序列：每个词拿到的仍是自己那条音频
        shuffled = ["椅子", "秒表", "篮子", "手机"]
        mapping = {w: stimuli.find_word_audio(root, "B", w) for w in shuffled}
        check("打乱顺序后每个词仍配上自己的音频",
              mapping["篮子"].name == "篮子.wav"
              and mapping["椅子"].name == "椅子.wav"
              and mapping["手机"].name == "手机.wav"
              and mapping["秒表"] is None)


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
            ["subject", "order_index", "order", "block_index", "condition",
             "word_list", "phase",
             "trial_index", "word", "is_target", "response", "correct", "rt_ms",
             "t_rel_s", "t_abs", "note"]))
        check("反应时保留", rows[-1]["rt_ms"] == "512.3")
        with s.events_path.open(encoding="utf-8-sig") as f:
            ev = list(csv.DictReader(f))
        check("events 行数 1", len(ev) == 1)
        check("meta 写入", s.meta_path.exists())
        check("文件名不带组别时保持原格式",
              s.stem.startswith("S00_") and "None" not in s.stem)

        s2 = Session(Path(td), "S01", {}, tag="C")
        check("传组别时文件名含组别",
              s2.stem.startswith("S01_C_"), s2.stem)
        s2.close()


def test_cli():
    print("\n[7] 命令行参数")
    import main as M
    a = M.parse_args(["--subject", "S01", "--list", "B", "--condition", "C"])
    check("条件解析为 C", a.condition == "C")
    check("词表解析为 B", a.word_list == "B")
    check("词表与条件互不绑定（可以 B 条件配 B 词表）",
          M.parse_args(["-s", "S01", "-l", "A", "-c", "D"]).word_list == "A")
    check("没给练习参数时留空（启动时会问）", a.practice is None)
    check("--practice 为 True",
          M.parse_args(["-s", "S01", "-c", "A", "--practice"]).practice is True)
    check("--no-practice 为 False",
          M.parse_args(["-s", "S01", "-c", "A", "--no-practice"]).practice is False)
    check("默认启用 EEG 自检", M.parse_args(["-s", "S01", "-c", "A"]).no_eeg is False)
    check("--no-eeg 可跳过 EEG 自检",
          M.parse_args(["-s", "S01", "-c", "A", "--no-eeg"]).no_eeg is True)
    check("EEG 端口可覆盖",
          M.parse_args(["-s", "S01", "-c", "A", "--eeg-http-port", "8799",
                        "--eeg-udp-port", "9099"]).eeg_udp_port == 9099)
    try:
        M.parse_args(["--condition", "E"])
        check("非法条件应报错", False)
    except SystemExit:
        check("非法条件应报错", True)
    try:
        M.parse_args(["--list", "Z"])
        check("非法词表应报错", False)
    except SystemExit:
        check("非法词表应报错", True)

    check("--mode four 可解析",
          M.parse_args(["-s", "S01", "--mode", "four"]).mode == "four")
    check("--order 可解析",
          M.parse_args(["-s", "S01", "--mode", "four", "--order", "BADC"]).order
          == "BADC")
    check("默认未指定模式时为 None（启动时问）",
          M.parse_args(["-s", "S01", "-c", "A"]).mode is None)

    print("\n[8] 连续四组的分组规划（操作者输入 Latin Square 顺序）")
    check("normalize_order 规整大小写与分隔符",
          M.normalize_order(" b a d c ") == "BADC"
          and M.normalize_order("b→a→d→c") == "BADC"
          and M.normalize_order("abcd") == "ABCD")
    check("normalize_order 拒绝非法顺序",
          M.normalize_order("ABCC") is None and M.normalize_order("ABC") is None
          and M.normalize_order("") is None and M.normalize_order(None) is None)
    four = M.plan_blocks("S01", "four", order="BADC")
    check("连续四组共 4 个 block", len(four) == 4)
    check("输入 BADC：条件按 B→A→D→C、词表仍固定 A→B→C→D",
          [(b["condition"], b["word_list"]) for b in four]
          == [("B", "A"), ("A", "B"), ("D", "C"), ("C", "D")])
    check("连续四组 block_index / run_index 为 1..4",
          [b["block_index"] for b in four] == [1, 2, 3, 4]
          and [b["run_index"] for b in four] == [1, 2, 3, 4])
    try:
        M.plan_blocks("S01", "four")
        check("缺条件顺序时连续四组报错", False)
    except ValueError:
        check("缺条件顺序时连续四组报错", True)
    for sid in ("S01", "S09", "S17", "S25"):
        check(f"{sid} 输入自己的 Latin Square 行时与 design.pairings 一致",
              [(b["condition"], b["word_list"]) for b in
               M.plan_blocks(sid, "four",
                             order="".join(design.condition_order(sid)))]
              == design.pairings(sid))
    single = M.plan_blocks("S01", "single", "C", "B")
    check("单组只规划 1 组、run_index 由词表决定",
          single == [{"block_index": 1, "condition": "C", "word_list": "B",
                      "run_index": 2}])


def run_logic():
    print("=" * 60)
    print("多感官编码实验程序 · 逻辑自检")
    print("=" * 60)
    test_subject_and_order()
    test_word_lists()
    test_trials()
    test_audio_lookup()
    test_scoring()
    test_recorder()
    test_cli()
    print("\n" + "-" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  失败：", f)
    return 0 if not FAIL else 1


def run_e2e(speed=0.02, condition="B", word_list="A"):
    """自动答完一组，检查端到端产出的数据。"""
    print("\n" + "=" * 60)
    print(f"端到端测试：自动作答跑完一组（词表 {word_list} × 条件 {condition}），"
          f"约 15 秒，会弹出一个窗口")
    print("=" * 60)
    # 清掉上一次的测试数据（只动 S99 这个测试编号的目录）
    data_dir = BASE / CONFIG["paths"]["data"] / "S99"
    if data_dir.name == "S99" and data_dir.exists():
        import shutil
        shutil.rmtree(data_dir)

    import main as M
    args = M.parse_args(["--subject", "S99", "--list", word_list,
                         "--condition", condition,
                         "--windowed", "--autopilot", "--practice",
                         "--no-eeg", "--speed", str(speed)])
    code = M.run(args)
    check("进程正常结束", code == 0, f"退出码 {code}")

    trials = sorted(data_dir.glob("*_trials.csv"))
    check("生成了 trials 文件", len(trials) == 1, str(trials))
    if not trials:
        return 1
    check("文件名带条件与词表",
          f"S99_cond{condition}_list{word_list}_" in trials[-1].name, trials[-1].name)
    with trials[-1].open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    enc = [r for r in rows if r["phase"] == "encode"]
    rec = [r for r in rows if r["phase"] == "recognition"]
    check("编码试次 20（一组）", len(enc) == 20, str(len(enc)))
    check("再认试次 40（一组）", len(rec) == 40, str(len(rec)))
    check("整份数据只有一个条件",
          {r["condition"] for r in rows} == {condition})
    check("整份数据只有一个词表",
          {r["word_list"] for r in rows} == {word_list})
    check("再认都有按键", all(r["response"] in ("f", "j") for r in rec))
    check("再认都有反应时", all(r["rt_ms"] for r in rec))
    check("编码不写按键", all(r["response"] == "" for r in enc))
    ratios = [float(r["rt_ms"]) for r in rec]
    check("反应时为正数", min(ratios) > 0, str(min(ratios)))

    events = sorted(data_dir.glob("*_events.csv"))
    with events[-1].open(encoding="utf-8-sig") as f:
        ev = list(csv.DictReader(f))
    marks = [e["event"] for e in ev]
    check("一组 28 条事件标记（8 阶段 + 20 词）", len(ev) == 28, str(len(ev)))
    check("阶段标记齐全",
          all(m in marks for m in ["REST_start", "REST_end",
                                   "ENC_start", "ENC_end", "RET_start",
                                   "RET_end", "TEST_start", "TEST_end"]))
    t_by_event = {}
    for e in ev:
        t_by_event.setdefault(e["event"], float(e["t_rel_s"]))
    if all(k in t_by_event for k in ("REST_start", "REST_end",
                                     "ENC_start", "ENC_end")):
        rest_dur = t_by_event["REST_end"] - t_by_event["REST_start"]
        rest_expect = CONFIG["timing"]["rest_s"] * speed
        check("静息基线时长 ≈ rest_s × speed",
              abs(rest_dur - rest_expect) <= 0.25 * rest_expect + 0.15,
              f"{rest_dur:.3f}s vs 期望 {rest_expect:.3f}s")
        enc_dur = t_by_event["ENC_end"] - t_by_event["ENC_start"]
        enc_expect = 20 * (CONFIG["timing"]["word_show_s"]
                           + CONFIG["timing"]["word_gap_s"]) * speed
        check("ENC_start→ENC_end 时长 ≈ 60 s × speed（不含预备空屏）",
              abs(enc_dur - enc_expect) <= 0.25 * enc_expect + 0.15,
              f"{enc_dur:.3f}s vs 期望 {enc_expect:.3f}s")
        check("REST 在 ENC 之前，且 ENC 在 RET 之前",
              t_by_event["REST_start"] < t_by_event["REST_end"]
              < t_by_event["ENC_start"] < t_by_event["ENC_end"]
              < t_by_event["RET_start"] < t_by_event["RET_end"])

    meta_paths = sorted(data_dir.glob("*_meta.json"))
    if meta_paths:
        meta = json.loads(meta_paths[-1].read_text(encoding="utf-8"))
        check("离线 e2e 的 meta 记录 eeg_enabled=False",
              meta.get("eeg_enabled") is False)
        check("离线 e2e 的 meta 里 eeg_session_id 为空字符串",
              meta.get("eeg_session_id") == "")

    summary = sorted(data_dir.glob("*_summary.csv"))
    check("生成了汇总文件", len(summary) == 1)
    if summary:
        with summary[-1].open(encoding="utf-8-sig") as f:
            srows = list(csv.DictReader(f))
        check("汇总 1 行（单组）", len(srows) == 1, str(len(srows)))
        check("d′ 是数字", all(abs(float(r["dprime"])) < 10 for r in srows))
        check("汇总里记了词表与条件",
              srows[0]["word_list"] == word_list
              and srows[0]["condition"] == condition, str(srows[0]))
        print("\n  汇总预览：")
        for r in srows:
            print(f"    词表 {r['word_list']} × 条件 {r['condition']} {r['name']}  "
                  f"H={r['hit_rate']}  F={r['fa_rate']}  d′={r['dprime']}")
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
