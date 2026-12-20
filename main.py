# -*- coding: utf-8 -*-
"""多感官编码短期记忆实验 —— 程序入口。

两种运行模式（启动时先选）：
  - 单组：本次只做一组，由主试分别指定「词表」和「条件」；
  - 连续四组：按操作者输入的 Latin Square 条件顺序一次做完四组
    （词表固定 A→B→C→D 配到第 1–4 组），组间按空格继续，不设固定休息计时。

用法示例（在“实验程序”目录下）：

    python main.py                                       # 交互式：选模式、练习、编号、词表、条件
    python main.py --subject S01 --list B --condition C   # 单组：词表 B × 条件 C
    python main.py --subject S01 --mode four --order BADC # 连续四组（主试指定条件顺序）
    python main.py --subject S01 --mode four --speed 0.2  # 连续四组排练（启动时输入顺序）
    python main.py --selftest --e2e                       # 自检 + 自动跑完一组
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import design  # noqa: E402
import muse_mark  # noqa: E402
import stimuli  # noqa: E402
from config import CONFIG  # noqa: E402
from recorder import Session  # noqa: E402

SUMMARY_FIELDS = ["condition", "name", "word_list", "hits", "n_target",
                  "false_alarms", "n_distractor", "no_response",
                  "hit_rate", "fa_rate", "dprime"]


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="多感官编码记忆实验（PsychoPy）")
    p.add_argument("--subject", "-s", default=None, help="被试编号，如 S01")
    p.add_argument("--mode", choices=["single", "four"], default=None,
                   help="single 单组（需 --list 与 --condition）；"
                        "four 连续四组（按 --order 指定的 Latin Square 顺序一次做完，"
                        "忽略 --list/--condition）")
    p.add_argument("--order", default=None,
                   help="连续四组模式：四组条件的 Latin Square 顺序（A/B/C/D 的一个排列，"
                        "如 BADC）；不提供时启动会询问")
    p.add_argument("--list", "-l", dest="word_list", default=None, choices=list("ABCD"),
                   help="单组模式：本次用哪组词表 A / B / C / D")
    p.add_argument("--condition", "-c", default=None, choices=list("ABCD"),
                   help="单组模式：本次做哪组实验：A 只看 / B 看+听 / C 看+朗读 / D 看+听音乐")
    p.add_argument("--windowed", action="store_true", help="窗口模式（不全屏，调试用）")
    p.add_argument("--speed", type=float, default=None,
                   help="时长缩放系数，1.0 为正常；0.2 表示全部压缩到 1/5（排练用）")
    p.add_argument("--autopilot", action="store_true",
                   help="自动作答（自检用，不需要人操作）")
    p.add_argument("--no-audio", action="store_true", help="关闭音频（B/D 组按无声跑）")
    p.add_argument("--no-eeg", action="store_true",
                   help="跳过采集台自检与阶段打标（仅无头环排练/自检用，正式实验不要加）")
    p.add_argument("--eeg-http-port", type=int, default=None,
                   help="采集台 HTTP 端口（默认取 config.eeg.http_port，即 8787）")
    p.add_argument("--eeg-udp-port", type=int, default=None,
                   help="采集台 UDP 标记端口（默认取 config.eeg.udp_port，即 9001）")
    p.add_argument("--practice", dest="practice", action="store_true", default=None,
                   help="本次先做练习（不给这个参数也不给 --no-practice 时会问）")
    p.add_argument("--no-practice", dest="practice", action="store_false",
                   help="跳过练习（该被试已经做过练习时用）")
    p.add_argument("--selftest", action="store_true", help="跑内置自检后退出")
    p.add_argument("--e2e", action="store_true",
                   help="自检时连端到端也一起跑（会自动作答一组）")
    return p.parse_args(argv)


def ask_mode() -> str:
    """启动时先选运行模式：单组 / 连续四组。"""
    print("\n请选择本次运行模式：")
    print("  1  单组：本次只做一组（再选择词表和条件）")
    print("  2  连续四组：按主试输入的 Latin Square 顺序一次做完四组，组间按空格继续")
    while True:
        ans = input("输入 1 或 2 [回车=1]：").strip() or "1"
        if ans == "1":
            return "single"
        if ans == "2":
            return "four"
        print("  请输入 1 或 2。")


def normalize_order(text) -> str | None:
    """把操作者输入的条件顺序规整成 4 个字母（如 'b a d c' → 'BADC'）。

    必须是 A/B/C/D 各出现一次的一个排列，否则返回 None。
    """
    if text is None:
        return None
    if isinstance(text, (list, tuple)):
        text = "".join(text)
    s = str(text).strip().upper()
    for sep in (" ", "\t", "\u3000", ",", "，", "→", "＞", ">", "-", "_", "/"):
        s = s.replace(sep, "")
    if len(s) != 4 or sorted(s) != ["A", "B", "C", "D"]:
        return None
    return s


def ask_order() -> str:
    """连续四组模式下由主试输入四组条件的 Latin Square 顺序。"""
    print("\n连续四组：请输入本次四组实验的条件顺序（A/B/C/D 的一个排列）。")
    print("  · 按分组表填写条件顺序，词表固定按 A→B→C→D 配到第 1–4 组；")
    print("  · 标准 Latin Square 行为 ABCD / BCDA / CDAB / DABC，也可填其它不重复排列。")
    while True:
        ans = normalize_order(input("四组条件顺序（4 个字母，如 BADC）："))
        if ans is not None:
            return ans
        print("  请输入 A、B、C、D 各一次，共 4 个字母（例如 BADC）。")


def ask_practice() -> bool:
    """启动时问一句要不要练习。"""
    while True:
        ans = input("\n本次是否先做练习（6 个词，约 1 分钟）？[Y/n]：").strip().lower()
        if ans in ("", "y", "yes", "是"):
            return True
        if ans in ("n", "no", "否"):
            return False
        print("  请输入 y 或 n。")


def ask_bypass_eeg() -> bool:
    """采集台自检失败后问一句：是否绕过脑电采集直接开始实验。

    默认不绕过：直接回车（或 n）= 退出，不会创建数据文件；
    只有明确输入 y 才继续，此时本次运行没有脑电数据、也不发阶段标记。
    非交互环境（没有终端可输入，如被测脚本调用）一律按“不绕过”处理。
    """
    if not sys.stdin.isatty():
        return False
    while True:
        ans = input(
            "\n是否绕过脑电采集，直接开始实验？\n"
            "本次将没有脑电数据和阶段标记，只做行为实验。\n"
            "输入 y 绕过并继续 / 直接回车或 n 退出 [y/N]："
        ).strip().lower()
        if ans in ("", "n", "no", "否", "不"):
            return False
        if ans in ("y", "yes", "是"):
            return True
        print("  请输入 y 或 n。")


def ask_interactive(args):
    """没给参数时，用问答方式确定本次是否练习、被试编号、词表与条件。

    连续四组模式不需要词表与条件：配对由 Latin Square 自动决定。
    """
    mode = args.mode or "single"
    if args.subject is None:
        args.subject = input("被试编号（如 S01）：").strip() or "S01"

    if mode == "four":
        if normalize_order(args.order) is None:
            args.order = ask_order()
        return args

    if args.word_list is None:
        while True:
            w = input("本次用哪组词表 A/B/C/D：").strip().upper()
            if w in ("A", "B", "C", "D"):
                args.word_list = w
                break
            print("  请输入 A/B/C/D 中的一个。")

    if args.condition is None:
        while True:
            c = input("本次做哪组实验 A/B/C/D"
                      "（A 只看 / B 看+听 / C 看+朗读 / D 看+听音乐）：").strip().upper()
            if c in ("A", "B", "C", "D"):
                args.condition = c
                break
            print("  请输入 A/B/C/D 中的一个。")
    return args


def plan_blocks(subject: str, mode: str, condition: str | None = None,
                word_list: str | None = None, order=None) -> list[dict]:
    """本次要跑的组（含词表、条件、轮次）。

    单组：1 组，词表与条件由主试指定；
    连续四组：条件顺序（Latin Square）由操作者输入（如 BADC），词表固定
    A→B→C→D 与第 1–4 组一一配对，第 1–4 组即第 1–4 轮。
    """
    if mode == "four":
        seq = normalize_order(order)
        if seq is None:
            raise ValueError("连续四组必须给出 A/B/C/D 的排列作为条件顺序（如 BADC）")
        return [
            {"block_index": i + 1, "condition": cond, "word_list": wl,
             "run_index": i + 1}
            for i, (cond, wl) in enumerate(zip(seq, design.word_list_order()))
        ]
    return [{
        "block_index": 1,
        "condition": condition,
        "word_list": word_list,
        "run_index": design.word_list_order().index(word_list) + 1,
    }]


def load_lists(conditions):
    root = BASE / CONFIG["paths"]["word_lists"]
    return {c: stimuli.load_group(root, c) for c in conditions}


def run(args):
    subject = args.subject.strip().upper()
    mode = args.mode or "single"
    if mode not in ("single", "four"):
        print("运行模式必须是 single 或 four。")
        return 1
    speed = args.speed if args.speed is not None else 1.0

    if mode == "four":
        if args.word_list or args.condition:
            print("[提示] 连续四组模式按主试输入的 Latin Square 顺序排列条件，"
                  "词表固定按 A→B→C→D 配对，已忽略 --list / --condition。")
        order_str = normalize_order(getattr(args, "order", None))
        if order_str is None:
            print("连续四组模式必须指定四组条件的 Latin Square 顺序："
                  "交互启动时会询问，命令行请用 --order（如 --order BADC）。")
            return 1
        order = list(order_str)
        blocks = plan_blocks(subject, "four", order=order)
    else:
        order = design.condition_order(subject)
        condition = (args.condition or "").strip().upper()
        word_list = (args.word_list or "").strip().upper()
        if condition not in ("A", "B", "C", "D"):
            print("实验条件必须是 A/B/C/D 之一。")
            return 1
        if word_list not in ("A", "B", "C", "D"):
            print("词表必须是 A/B/C/D 之一。")
            return 1
        blocks = plan_blocks(subject, "single", condition, word_list)

    first = blocks[0]
    first_condition = first["condition"]
    first_list = first["word_list"]
    multi = len(blocks) > 1

    # ---------- 脑电采集台启动自检与实验信息绑定（必须在创建 Session 之前）----------
    eeg_cfg = CONFIG.get("eeg", {})
    eeg_enabled = bool(eeg_cfg.get("enabled", True)) and not args.no_eeg
    eeg_client = None
    eeg_session = None
    if eeg_enabled:
        http_port = (args.eeg_http_port if args.eeg_http_port is not None
                     else int(eeg_cfg.get("http_port", 8787)))
        udp_port = (args.eeg_udp_port if args.eeg_udp_port is not None
                    else int(eeg_cfg.get("udp_port", 9001)))
        client = muse_mark.RecorderClient(
            host=eeg_cfg.get("host", muse_mark.DEFAULT_HOST),
            http_port=http_port, udp_port=udp_port,
            timeout=float(eeg_cfg.get("timeout_s", 1.0)),
        )
        try:
            # 连续四组共用一次采集会话：按第 1 组（条件/词表/第 1 轮）绑定。
            eeg_session = client.preflight(
                subject, first_condition, first_list, first["run_index"])
        except muse_mark.RecorderError as exc:
            client.close()
            print("\n" + "=" * 62)
            print("脑电采集台自检未通过：")
            print(str(exc))
            print("=" * 62)
            if not ask_bypass_eeg():
                print("已退出：实验未开始，未创建数据文件。")
                return 1
            eeg_enabled = False
            print("[脑电] 已选择绕过采集：本次只做行为实验，"
                  "没有脑电数据、不发阶段标记（meta 里 eeg_enabled=false）。"
                  "若采集台仍在记录，本次行为数据不会关联该脑电会话。")
        else:
            eeg_client = client
            print(f"[脑电] 实验信息已写入采集台：{eeg_session.get('session_id')}"
                  f"（被试 {eeg_session.get('subject_id')} · 条件 {eeg_session.get('condition')}"
                  f" · 词表 {eeg_session.get('word_list')} · 第 {first['run_index']} 轮）")
            if eeg_session.get("force_start"):
                print("  [提示] 本次采集为「强制开始（调试）」，meta 已标记 force_start，"
                      "正式实验数据不应包含。")
            if multi:
                print(f"  [注意] 连续四组模式四组共用这一次采集会话：会话信息只登记了第 1 组"
                      f"（条件 {first_condition} · 词表 {first_list}），后 {len(blocks) - 1} 组的"
                      "阶段标记也写进同一个会话。组间不要停止采集，"
                      "四组全部结束后再回采集页点击「停止并保存」。")
    else:
        print("[脑电] 已跳过采集台自检与打标（--no-eeg）；正式实验请勿加该参数。")

    # 四组词表都读一遍只为核对练习词不撞任何正式词
    all_groups = load_lists(list("ABCD"))

    practice_sets = {"targets": [], "distractors": []}
    do_practice = bool(args.practice) and CONFIG["practice"]["enabled"]
    if CONFIG["practice"]["enabled"]:
        practice_sets = stimuli.load_practice(BASE / CONFIG["practice"]["list_file"])
        stimuli.check_no_overlap(practice_sets, all_groups)

    try:
        order_index = [o.upper() for o in CONFIG["design"]["orders"]].index("".join(order))
    except ValueError:
        order_index = -1  # 操作者输入的顺序不在预设 4 行 Latin Square 内

    meta = {
        "mode": "continuous" if multi else "single-group",
        "condition": first_condition,
        "condition_name": design.condition_name(first_condition),
        "word_list": first_list,
        "run_index": first["run_index"],
        "blocks": blocks,
        "latin_order": "".join(order),
        "list_order": "".join(design.word_list_order()),
        "order_index": order_index,
        "speed": speed,
        "practice_done": do_practice,
        "practice_words": practice_sets,
        "audio_enabled": (not args.no_audio) and CONFIG["audio"]["enabled"],
        "eeg_enabled": bool(eeg_enabled),
        "eeg_session_id": (eeg_session or {}).get("session_id", ""),
        "config": CONFIG,
    }
    tag = (f"four_{''.join(b['condition'] for b in blocks)}" if multi
           else f"cond{first_condition}_list{first_list}")
    session = Session(BASE / CONFIG["paths"]["data"], subject, meta, tag=tag)

    if multi:
        plan_txt = " → ".join(
            f"第 {b['block_index']} 组 {b['condition']}×{b['word_list']}"
            for b in blocks)
        print(f"\n本次：连续四组｜{plan_txt}"
              f"｜时长系数 {speed}｜练习 {'做' if do_practice else '不做'}")
    else:
        print(f"\n本次：词表 {first_list}｜条件 {first_condition}"
              f"（{design.condition_name(first_condition)}）"
              f"｜时长系数 {speed}｜练习 {'做' if do_practice else '不做'}")
    print(f"数据目录：{session.dir}")

    import ui

    exp = None
    summary = []
    aborted = False
    try:
        exp = ui.Experiment(subject, session, word_list=first_list,
                            fullscreen=not args.windowed,
                            speed=speed,
                            autopilot=args.autopilot,
                            audio=not args.no_audio,
                            marks=eeg_client,
                            order=order)
        print(f"字体：{exp.font}（{'已找到' if exp.font_ok else '未精确匹配，已回退'}）"
              f"｜窗口 {exp.win.size[0]}x{exp.win.size[1]}")

        exp.welcome(len(blocks))
        exp.key_help()
        if do_practice:
            exp.practice()

        # 静息基线每次实验只采集一次：放在练习结束后、第 1 组指导语之前
        exp.rest_baseline(blocks[0]["condition"], blocks[0]["block_index"])

        for blk in blocks:
            i = blk["block_index"]
            cond = blk["condition"]
            wl = blk["word_list"]
            if i > 1:
                exp.rest(i - 1, len(blocks))
            exp.word_list = wl
            group = all_groups[wl]
            exp.block_intro(cond, i, len(blocks))

            enc = design.build_encode_trials(group["targets"], subject, wl)
            rec = design.build_recognition_trials(
                group["targets"], group["distractors"], subject, wl)

            exp.encode(cond, enc, i)
            exp.retention(cond, i)
            rows = exp.recognition(cond, rec, i)

            s = design.score_recognition(rows)
            s["condition"] = cond
            s["name"] = design.condition_name(cond)
            s["word_list"] = wl
            summary.append(s)
            print(f"  [词表 {wl} × 条件 {cond} {s['name']}]"
                  f" 击中 {s['hits']}/{s['n_target']}"
                  f"  虚报 {s['false_alarms']}/{s['n_distractor']}"
                  f"  未反应 {s['no_response']}  d'={s['dprime']:.2f}")

        exp.finish(len(blocks))
    except ui.AbortExperiment:
        aborted = True
        print("\n已按 Esc 中止。已记录的数据已经写入磁盘。")
    finally:
        if exp is not None:
            exp.close()
        session.close()
        if eeg_client is not None:
            eeg_client.close()

    if eeg_enabled:
        sid = (eeg_session or {}).get("session_id", "")
        done = "本次实验已结束" if multi else "本组已结束"
        print(f"\n[脑电] {done}（采集会话 {sid}）。请回到 Chrome 采集页点击「停止并保存」，"
              "确认页面提示保存完成后再关闭采集台。")

    write_summary(session, summary)
    print_summary(summary)
    if aborted:
        print("（本次运行被中止，只包含已完成的试次）")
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
                "word_list": s["word_list"],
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
    print("词表 条件   击中率  虚报率  未反应   d′   条件名称")
    print("-" * 62)
    for s in summary:
        print(f"{s['word_list']:>2}   {s['condition']:>2}    "
              f"{s['hit_rate']:>6.3f}  {s['fa_rate']:>6.3f}  "
              f"{s['no_response']:>3}   {s['dprime']:>6.2f}   {s['name']}")
    print("=" * 62)
    print("d′ = z(H) − z(F)，两端做了 log-linear 校正（+0.5/+1）。")


def main(argv=None):
    args = parse_args(argv)
    if args.selftest:
        import selftest
        return selftest.main(e2e=args.e2e)
    # 启动时先选运行模式：单组 / 连续四组
    if args.mode is None:
        args.mode = ask_mode() if sys.stdin.isatty() else "single"
    # 每次启动都问一次要不要练习；命令行显式给了 --practice / --no-practice 就不再问
    if args.practice is None:
        if sys.stdin.isatty():
            args.practice = ask_practice()
        else:
            args.practice = bool(CONFIG["practice"]["enabled"])
    need_order = args.mode == "four" and normalize_order(args.order) is None
    if need_order and not sys.stdin.isatty():
        print("连续四组模式必须指定四组条件的 Latin Square 顺序，例如：--order BADC")
        return 1
    if args.subject is None or need_order or (args.mode == "single"
                                              and (args.word_list is None
                                                   or args.condition is None)):
        args = ask_interactive(args)
    try:
        return run(args)
    except stimuli.StimulusError as e:
        print(f"材料有问题：{e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
