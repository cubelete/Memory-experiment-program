# -*- coding: utf-8 -*-
"""多感官编码短期记忆实验 —— 程序入口。

用法示例（在 psychopy_task 目录下）：

    python main.py                      # 交互式：问你被试编号和模式
    python main.py --subject S01        # 完整跑 4 组（按 Latin Square 定顺序）
    python main.py --subject S01 --mode block --block C   # 只跑某一组（调试用）
    python main.py --subject S99 --mode demo              # 演示：全流程加速
    python main.py --selftest                             # 不打断任何人：自检 + 跑一遍完整流程
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import design  # noqa: E402
import stimuli  # noqa: E402
from config import CONFIG  # noqa: E402
from recorder import Session  # noqa: E402

SUMMARY_FIELDS = ["condition", "name", "hits", "n_target", "false_alarms",
                  "n_distractor", "no_response", "hit_rate", "fa_rate", "dprime"]


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="多感官编码记忆实验（PsychoPy）")
    p.add_argument("--subject", "-s", default=None, help="被试编号，如 S01")
    p.add_argument("--mode", default=None,
                   choices=["full", "block", "demo"], help="运行模式")
    p.add_argument("--block", default=None, choices=list("ABCD"),
                   help="block 模式下只跑哪一组")
    p.add_argument("--windowed", action="store_true", help="窗口模式（不全屏，调试用）")
    p.add_argument("--speed", type=float, default=None,
                   help="时长缩放系数，1.0 为正常；0.1 表示全部压缩到 1/10")
    p.add_argument("--autopilot", action="store_true",
                   help="自动作答（自检用，不需要人操作）")
    p.add_argument("--no-audio", action="store_true", help="关闭音频（B/D 组按无声跑）")
    p.add_argument("--selftest", action="store_true", help="跑内置自检后退出")
    p.add_argument("--e2e", action="store_true",
                   help="自检时连端到端也一起跑（会自动作答一整轮）")
    return p.parse_args(argv)


def ask_interactive(args):
    """没给参数时，用问答方式确定被试号和模式。"""
    if args.mode is None:
        print("\n请选择运行模式：")
        print("  1  完整实验（4 组，按 Latin Square 顺序）")
        print("  2  单组调试（只跑某一组，看条件效果）")
        print("  3  演示模式（时长压缩，快速走一遍流程）")
        choice = input("输入 1/2/3 [回车=1]：").strip() or "1"
        args.mode = {"1": "full", "2": "block", "3": "demo"}[choice
                                                             if choice in "123" else "1"]
        if args.mode == "block" and not args.block:
            args.block = (input("跑哪一组 A/B/C/D [回车=A]：").strip().upper() or "A")
    if args.subject is None:
        args.subject = input("被试编号（如 S01）：").strip() or "S01"
    return args


def load_lists(conditions):
    root = BASE / CONFIG["paths"]["word_lists"]
    return {c: stimuli.load_group(root, c) for c in conditions}


def run(args):
    subject = args.subject.strip().upper()
    mode = args.mode or "full"
    speed = args.speed if args.speed is not None else (
        CONFIG["demo"]["speed"] if mode == "demo" else 1.0)
    conditions = design.condition_order(subject)
    blocks = conditions if mode in ("full", "demo") else [args.block or "A"]

    groups = load_lists(conditions)

    practice_sets = {"targets": [], "distractors": []}
    if CONFIG["practice"]["enabled"]:
        practice_sets = stimuli.load_practice(BASE / CONFIG["practice"]["list_file"])
        stimuli.check_no_overlap(practice_sets, groups)

    meta = {
        "mode": mode,
        "blocks": blocks,
        "latin_order": "".join(conditions),
        "order_index": design.order_index_for(subject),
        "speed": speed,
        "practice_words": practice_sets,
        "audio_enabled": (not args.no_audio) and CONFIG["audio"]["enabled"],
        "config": CONFIG,
    }
    session = Session(BASE / CONFIG["paths"]["data"], subject, meta)

    print(f"\n被试 {subject}｜顺序 {''.join(conditions)}（第 {design.order_index_for(subject) + 1} 种）"
          f"｜模式 {mode}｜时长系数 {speed}")
    print(f"数据目录：{session.dir}")

    import ui

    exp = None
    summary = []
    aborted = False
    try:
        exp = ui.Experiment(subject, session,
                            fullscreen=not args.windowed,
                            speed=speed,
                            autopilot=args.autopilot,
                            audio=not args.no_audio)
        print(f"字体：{exp.font}（{'已找到' if exp.font_ok else '未精确匹配，已回退'}）"
              f"｜窗口 {exp.win.size[0]}x{exp.win.size[1]}")

        first = (mode != "block")
        if first:
            exp.welcome()
            exp.key_help()
        exp.practice()

        total = len(blocks)
        for i, cond in enumerate(blocks, start=1):
            if i > 1:
                exp.rest()
            exp.block_intro(cond, i, total)

            g = groups[cond]
            enc = design.build_encode_trials(g["targets"], subject, cond)
            rec = design.build_recognition_trials(
                g["targets"], g["distractors"], subject, cond)

            exp.encode(cond, enc, i)
            exp.retention(cond, i)
            rows = exp.recognition(cond, rec, i)

            s = design.score_recognition(rows)
            s["condition"] = cond
            s["name"] = design.condition_name(cond)
            summary.append(s)
            print(f"  [{cond} {s['name']}] 击中 {s['hits']}/{s['n_target']}"
                  f"  虚报 {s['false_alarms']}/{s['n_distractor']}"
                  f"  未反应 {s['no_response']}  d'={s['dprime']:.2f}")

        exp.finish()
    except ui.AbortExperiment:
        aborted = True
        print("\n已按 Esc 中止。已记录的数据已经写入磁盘。")
    finally:
        if exp is not None:
            exp.close()
        session.close()

    write_summary(session, summary)
    print_summary(summary)
    if aborted:
        print("（本次运行被中止，只包含已完成的组）")
    print(f"\n结果文件：{session.trials_path}")
    print(f"事件文件：{session.events_path}")
    return 0 if not aborted else 2


def write_summary(session, summary):
    if not summary:
        return
    path = session.dir / f"{session.stem}_summary.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        w.writeheader()
        for s in summary:
            w.writerow({
                "condition": s["condition"], "name": s["name"],
                "hits": s["hits"], "n_target": s["n_target"],
                "false_alarms": s["false_alarms"], "n_distractor": s["n_distractor"],
                "no_response": s["no_response"],
                "hit_rate": f"{s['hit_rate']:.3f}",
                "fa_rate": f"{s['fa_rate']:.3f}",
                "dprime": f"{s['dprime']:.3f}",
            })
    session.summary_path = path


def print_summary(summary):
    if not summary:
        return
    print("\n" + "=" * 62)
    print(f"{'条件':<6}{'击中率':>8}{'虚报率':>8}{'未反应':>7}{'d′':>8}")
    print("-" * 62)
    for s in summary:
        print(f"{s['condition']} {s['name']:<4}{s['hit_rate']:>8.3f}"
              f"{s['fa_rate']:>8.3f}{s['no_response']:>7}{s['dprime']:>8.2f}")
    print("=" * 62)
    print("d′ = z(H) − z(F)，两端做了 log-linear 校正（+0.5/+1）。")


def main(argv=None):
    args = parse_args(argv)
    if args.selftest:
        import selftest
        return selftest.main(e2e=args.e2e)
    if args.subject is None or args.mode is None:
        args = ask_interactive(args)
    try:
        return run(args)
    except stimuli.StimulusError as e:
        print(f"材料有问题：{e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
