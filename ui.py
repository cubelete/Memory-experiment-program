# -*- coding: utf-8 -*-
"""实验呈现流程：指导语、练习、编码、保持、再认、组间休息。

所有和 PsychoPy 打交道的代码都在这个文件里。
"""

from __future__ import annotations

import random
from pathlib import Path

from psychopy import prefs

from config import CONFIG

BASE_DIR = Path(__file__).resolve().parent

# 虚拟声卡黑名单：声音进得去、出不来（Background Music / 会议软件 / 内录工具）
_VIRTUAL_AUDIO = ("background music", "classin", "wemeet", "soundflower", "blackhole",
                  "loopback", "virtual", "aggregate", "teams", "zoom", "obs", "vb-audio")


def resolve_audio_device(requested: str = "auto") -> str | None:
    """决定用哪个音频输出设备（返回设备名，None 表示沿用 PsychoPy 默认）。

    config 里写 "auto" 时自动避开虚拟声卡、优先内置扬声器——因为 PTB 后端在
    没指定设备时会拿“第一个”设备，而装了 Background Music 之类虚拟声卡后，
    第一个往往就是它，结果是声音播进了虚拟通道、现场听不到。
    """
    if requested and requested.lower() != "auto":
        return requested
    try:
        from psychtoolbox import audio as _pa
        devices = _pa.get_devices()
    except Exception:
        return None

    def has_out(d):
        return float(d.get("NrOutputChannels") or 0) > 0

    def is_virtual(name):
        low = name.lower()
        return any(v in low for v in _VIRTUAL_AUDIO)

    named = [(d.get("DeviceName") or "", d) for d in devices]
    # 1) 内置/外接扬声器
    for name, d in named:
        if has_out(d) and not is_virtual(name) and \
                ("扬声器" in name or "speaker" in name.lower() or "耳机" in name):
            return name
    # 2) 任意可用的非虚拟输出设备
    for name, d in named:
        if has_out(d) and not is_virtual(name):
            return name
    return None


# 必须在 import psychopy.sound 之前设置：PTB 后端在导入时读取该偏好
_DEVICE = resolve_audio_device(CONFIG["audio"].get("device", "auto"))
if _DEVICE:
    prefs.hardware["audioDevice"] = _DEVICE

from psychopy import core, event, sound, visual  # noqa: E402

import design  # noqa: E402
import stimuli  # noqa: E402


def asset(relative: str) -> Path:
    """config 里的素材路径是相对程序目录的，这里统一接成绝对路径。

    这样无论从哪个目录启动（双击 .command、终端、别的地方 import），都能找到素材。
    """
    p = Path(relative)
    return p if p.is_absolute() else BASE_DIR / p


class AbortExperiment(RuntimeError):
    """被试或主试按了 Esc。"""


def build_retention_equations(subject: str, condition: str, word_list: str,
                              count: int, *, result_max: int = 20,
                              correct_ratio: float = 0.5,
                              salt: str = "retention") -> list[dict]:
    """生成保持期分心任务：一位数加减法等式判断。

    对错各半（correct_ratio），加减法题数也各半；算式用 subject/condition/词表
    作随机种子，保证同一被试同一组可复现，四组题目互不相同。
    """
    rng = random.Random(f"{subject}|{condition}|{word_list}|{salt}")
    count = max(1, int(count))
    n_correct = max(0, min(count, int(round(count * float(correct_ratio)))))
    ops = ["+"] * (count - count // 2) + ["-"] * (count // 2)
    rng.shuffle(ops)
    flags = [True] * n_correct + [False] * (count - n_correct)
    rng.shuffle(flags)
    tasks, seen = [], set()
    for i in range(count):
        op = ops[i]
        for _ in range(200):
            a, b = rng.randint(1, 9), rng.randint(1, 9)
            if op == "-" and a <= b:   # 减法不进负数、也不出 0
                continue
            answer = a + b if op == "+" else a - b
            if not 0 <= answer <= result_max:
                continue
            shown = answer
            if not flags[i]:
                shown = answer + rng.choice((-2, -1, 1, 2))
                if shown == answer or not 0 <= shown <= result_max:
                    continue
            eq = f"{a} {op} {b} = {shown}"
            if eq in seen:
                continue
            seen.add(eq)
            tasks.append({"trial_index": i + 1, "equation": eq,
                          "is_correct": bool(flags[i])})
            break
        else:
            raise RuntimeError("无法生成足够的保持期数学等式，请检查 retention_task 配置")
    return tasks


def resolve_font(candidates: list[str]) -> tuple[str, bool]:
    """按顺序找第一个本机装了的字体，返回 (字体名, 是否精确命中)。"""
    try:
        import pyglet
        for name in candidates:
            try:
                if pyglet.font.have_font(name):
                    return name, True
            except Exception:
                continue
    except Exception:
        pass
    return candidates[0], False


class Experiment:
    def __init__(self, subject: str, session, *, word_list="A", fullscreen=True,
                 screen_index=0, speed=1.0, autopilot=False, audio=True,
                 window_size=(1024, 768), marks=None, order=None):
        self.subject = subject
        self.word_list = word_list
        self.session = session
        self.marks = marks
        self.speed = speed
        self.autopilot = autopilot
        self.use_audio = audio and CONFIG["audio"]["enabled"]
        if self.use_audio:
            print(f"  [音频] 输出设备：{prefs.hardware['audioDevice']}")
        # 四组条件顺序：连续四组模式由主试输入后传入；单组模式缺省仍按被试编号推导
        self.order = list(order) if order else design.condition_order(subject)
        try:
            self.order_index = [o.upper() for o in CONFIG["design"]["orders"]].index(
                "".join(self.order))
        except ValueError:
            self.order_index = -1  # 主试输入的顺序不在预设 4 行 Latin Square 内
        self._ap_rng = random.Random(f"{subject}|autopilot")

        disp = CONFIG["display"]
        self.font, self.font_ok = resolve_font(disp["font_candidates"])

        self.win = visual.Window(
            size=window_size,
            fullscr=fullscreen,
            screen=screen_index,
            color=disp["bg_color"],
            units="height",
            allowGUI=False,
            checkTiming=False,
        )
        self.win_h = self.win.size[1]
        # Retina 屏上 win.size 返回物理像素，而 1 磅字约占 1 个逻辑像素，
        # 所以要先拿到窗口的“逻辑高度”，字号才不会缩成一半。
        self.logical_h = self._logical_height(screen_index, fullscreen, window_size[1])
        self.logical_w = self.logical_h * self.win.size[0] / self.win.size[1]
        self.clock = core.Clock()

        self.text_color = disp["text_color"]
        self.word_h = self._px(disp["word_pt"])
        self.instr_h = self._px(disp["instruction_pt"])
        self.hint_h = self._px(disp["hint_pt"])

        self._audio_cache: dict[str, object] = {}
        self._music = None
        self._music_missing_warned = False
        self._frame_dur = 1.0 / 60.0  # 屏幕刷新间隔，运行中按实测更新

    # ------------------------------------------------------------------ 基础
    def _logical_height(self, screen_index: int, fullscreen: bool,
                        requested_h: int) -> float:
        """窗口的逻辑高度（1 磅字约等于 1 个逻辑像素，Retina 屏要换算）。

        全屏时取屏幕的逻辑高度；窗口模式直接用创建时指定的高度。
        """
        if fullscreen:
            try:
                import pyglet
                screens = pyglet.canvas.get_display().get_screens()
                if screen_index < len(screens) and screens[screen_index].height:
                    return float(screens[screen_index].height)
            except Exception:
                pass
        return float(requested_h)

    def _px(self, pt: float) -> float:
        """磅 -> 以窗口高度为 1 的相对单位。"""
        return (pt * CONFIG["display"]["pt_to_px"]) / self.logical_h

    def _text(self, text: str, height: float, *, wrap=None, pos=(0, 0), color=None):
        """wrapWidth 的单位是窗口高度，所以按窗口宽高比换算，取可用宽度的 92%。"""
        if wrap is None:
            wrap = 0.92 * self.logical_w / self.logical_h
        return visual.TextStim(
            self.win, text=text, font=self.font, height=height, pos=pos,
            color=color or self.text_color, wrapWidth=wrap, alignText="center",
            units="height",
        )

    def _check_abort(self):
        if event.getKeys(keyList=[CONFIG["keys"]["quit"]]):
            raise AbortExperiment()

    def _send_mark(self, label: str):
        """向 Muse 采集台发送阶段标记；未接入采集台时（--no-eeg）静默跳过。"""
        if self.marks is not None:
            self.marks.send(label)

    def _hold(self, stim, dur: float, hook_at=None, on_start=None):
        """呈现 stim 共 dur 秒（按屏幕刷新对齐）。stim=None 表示空屏。

        屏幕只能在刷新时切换，所以按“提前半帧停手”来对齐目标时长，
        实测每试次误差在 ±10 ms 内，不会逐试次累积。

        hook_at=(秒, 函数)：呈现到第 N 秒的那一次刷新时执行该函数，
        用来让音频与屏幕画面精确对齐（例如 B 条件词后 0.5 s 起音频）。
        dur 内未到达该时刻时，会在结束时补执行一次。

        on_start：首帧翻屏时执行一次的函数，用来让阶段起点打标与画面同时发生。
        """
        dur = max(0.0, dur)
        if stim is not None:
            stim.draw()
        t_prev = self.clock.getTime()
        if on_start is not None:
            self.win.callOnFlip(on_start)
        self.win.flip()
        t0 = t_prev
        stop_at = dur - 0.5 * self._frame_dur
        pending = hook_at
        while self.clock.getTime() - t0 < stop_at:
            self._check_abort()
            if stim is not None:
                stim.draw()
            if pending is not None and self.clock.getTime() - t0 >= pending[0]:
                self.win.callOnFlip(pending[1])   # 与这一帧同时起音
                pending = None
            self.win.flip()
            now = self.clock.getTime()
            dt = now - t_prev
            if 0.002 < dt < 0.1:  # 用实测刷新间隔更新帧长估计
                self._frame_dur = 0.85 * self._frame_dur + 0.15 * dt
            t_prev = now
        if pending is not None:   # 延迟超过呈现时长（配置有误）时兜底，避免整段漏播
            pending[1]()

    def wait_continue(self, text: str, hint: str = "按 空格 继续"):
        self._text(text, self.instr_h).draw()
        self._text(hint, self.hint_h, pos=(0, -0.40), color="gray").draw()
        self.win.flip()
        if self.autopilot:
            core.wait(0.03)
            event.clearEvents()
            return
        event.clearEvents()
        keys = event.waitKeys(
            keyList=[CONFIG["keys"]["continue"], CONFIG["keys"]["quit"]])
        if keys and CONFIG["keys"]["quit"] in keys:
            raise AbortExperiment()

    # ------------------------------------------------------------------ 音频
    def _load_word_audio(self, word_list: str, words: list[str]) -> dict:
        """按“词”加载朗读音频；音频目录也按词表分组，与实验条件无关。"""
        root = asset(CONFIG["audio"]["word_dir"])
        found, missing = {}, []
        for w in words:
            path = stimuli.find_word_audio(root, word_list, w)
            if path is None:
                missing.append(w)
                continue
            key = str(path)
            if key not in self._audio_cache:
                self._audio_cache[key] = sound.Sound(key)
            found[w] = self._audio_cache[key]
        if missing:
            print(f"  [音频] 词表 {word_list} 缺少 {len(missing)}/{len(words)} 条朗读音频，"
                  f"本组按无声处理（例：{missing[:3]}）")
        return found

    def _music_start(self):
        if not self.use_audio:
            return
        if self._music is None:
            path = stimuli.find_music(
                asset(CONFIG["audio"]["music_dir"]), CONFIG["audio"]["music_file"])
            if path is None:
                if not self._music_missing_warned:
                    print("  [音频] 没找到背景音乐文件，D 组按无声处理")
                    self._music_missing_warned = True
                self._music = False
                return
            self._music = sound.Sound(str(path))
        if self._music is False:
            return
        try:
            self._music.play(loops=-1)
        except TypeError:
            self._music.play()

    def _music_stop(self):
        if self._music not in (None, False):
            try:
                self._music.stop()
            except Exception:
                pass

    # ------------------------------------------------------------------ 各阶段
    def welcome(self, total_blocks: int = 1):
        if total_blocks > 1:
            self.wait_continue(
                "欢迎参加本次记忆实验\n\n"
                f"本次会连续完成 {total_blocks} 组任务，\n"
                "每组之间可以按空格休息，全程约 20 分钟。\n"
                "请把手放在键盘上，尽量保持放松、少动。\n\n"
                "任何时候想退出，按 Esc 即可。",
                "按 空格 开始",
            )
            return
        self.wait_continue(
            "欢迎参加本次记忆实验\n\n"
            "本次只完成一组任务，大约 6 分钟。\n"
            "请把手放在键盘上，尽量保持放松、少动。\n\n"
            "任何时候想退出，按 Esc 即可。",
            "按 空格 开始",
        )

    def key_help(self):
        yes, no = CONFIG["keys"]["yes"].upper(), CONFIG["keys"]["no"].upper()
        self.wait_continue(
            "这一组分三步：\n\n"
            "① 看词：屏幕上一个一个出现两字词，请尽量记住。\n"
            "② 算术：屏幕依次出现算式，请判断等式是否正确。\n"
            f"　　{yes} = 正确      {no} = 错误\n"
            "③ 判断：屏幕依次出现 40 个词，\n"
            "　　请判断它刚才是否出现过。\n\n"
            f"出现过 → 按 {yes}\n"
            f"没出现过 → 按 {no}\n\n"
            "判断完不用等，会自动跳到下一个词。",
            "按 空格 继续",
        )

    def practice(self):
        """练习：3 个记忆词 + 3 个混淆词，流程与正式实验一致，另加对错反馈。"""
        cfg = CONFIG["practice"]
        if not cfg["enabled"]:
            return
        sets = stimuli.load_practice(asset(cfg["list_file"]))
        targets, distractors = sets["targets"], sets["distractors"]
        n_total = len(targets) + len(distractors)

        self.wait_continue(
            f"先做一次练习，共 {n_total} 个词，不计入结果。\n\n"
            f"和正式实验一样分两段：先看 {len(targets)} 个词，\n"
            f"再从 {n_total} 个词里判断每个词刚才是否出现过。\n\n"
            "练习时每答完一题会告诉你对错。",
            "按 空格 开始练习",
        )

        show_s = CONFIG["timing"]["word_show_s"] * self.speed
        gap_s = CONFIG["timing"]["word_gap_s"] * self.speed
        self._hold(None, 0.5 * self.speed)
        for w in targets:
            self._hold(self._text(w, self.word_h), show_s)
            self._hold(None, gap_s)

        yes, no = CONFIG["keys"]["yes"].upper(), CONFIG["keys"]["no"].upper()
        self.wait_continue(
            f"接下来判断：屏幕会依次出现 {n_total} 个词。\n\n"
            f"出现过 → 按 {yes}\n"
            f"没出现过 → 按 {no}",
            "按 空格 开始判断",
        )

        timeout = max(CONFIG["timing"]["recognition_timeout_s"] * self.speed,
                      CONFIG["demo"]["min_timeout_s"])
        trials = design.build_recognition_trials(
            targets, distractors, self.subject, "practice")
        n_correct = 0
        for t in trials:
            ok, resp, rt = self._one_recognition_trial(
                t["word"], bool(t["is_target"]), timeout, feedback=cfg["feedback"])
            if ok:
                n_correct += 1
        self.wait_continue(
            f"练习结束：{n_correct} / {n_total} 判断正确。\n\n"
            "刚才的练习词不会计入正式结果。",
            "按 空格 进入正式实验",
        )

    def block_intro(self, condition: str, block_index: int = 1, total_blocks: int = 1):
        spec = design.condition_spec(condition)
        if total_blocks > 1:
            head = f"第 {block_index} / {total_blocks} 组：{spec['name']}"
        else:
            head = f"本组任务：{spec['name']}"
        self.wait_continue(
            f"{head}\n\n{spec['instruction']}",
            "准备好了按 空格 开始",
        )

    def rest_baseline(self, condition: str, block_index: int = 1):
        """静息基线：睁眼注视“+” rest_s 秒（默认 60 s），放在练习结束后、第 1 组指导语之前。

        每次实验只采集一次基线：练习结束页之后先做基线（指导语 + 注视采集），
        再进入第 1 组指导语与编码；连续四组模式后 3 组不再重复基线（由 main.py 控制）。

        起点在翻屏时发 REST_START，结束后发 REST_END；与编码的 ENC 窗同流程。
        """
        rest_s = float(CONFIG["timing"].get("rest_s", 60.0))
        dur = rest_s * self.speed
        if dur <= 0:
            return
        seconds = max(1, int(round(dur)))
        self.wait_continue(
            f"接下来是 {seconds} 秒安静注视\n\n"
            "请睁开眼睛，注视屏幕中央的 +，\n"
            "身体放松、少动，自然眨眼，不要出声或睡着。\n\n"
            "主试确认头环正在采集后，按 空格 开始。",
            "按 空格 开始",
        )
        fix = self._text("+", self.word_h)

        def on_start():
            self.session.log_event(block_index, condition, "REST_start")
            self._send_mark("REST_START")

        self._hold(fix, dur, on_start=on_start)
        self.session.log_event(block_index, condition, "REST_end")
        self._send_mark("REST_END")

    def encode(self, condition: str, trials: list[dict], block_index: int):
        cfg = CONFIG["timing"]
        spec = design.condition_spec(condition)
        show_s = cfg["word_show_s"] * self.speed
        gap_s = cfg["word_gap_s"] * self.speed
        audio_delay = cfg.get("word_audio_delay_s", 0.0)

        audio_map = {}
        if self.use_audio and spec["play_word_audio"]:
            audio_map = self._load_word_audio(
                self.word_list, [t["word"] for t in trials])
            if audio_map and audio_delay >= show_s:
                print(f"[警告] 音频延迟 {audio_delay}s ≥ 词呈现 {show_s}s，"
                      f"音频将落在词消失前最后一帧，建议改小 config.py 的 word_audio_delay_s")
        if spec["play_music"]:
            self._music_start()

        self._hold(None, 1.0 * self.speed)
        first_trial = True
        for t in trials:
            stim = self._text(t["word"], self.word_h)
            snd = audio_map.get(t["word"])
            # 词先单独呈现 audio_delay 秒，再起音频（音画同步到同一帧）
            hook = (audio_delay, snd.play) if snd is not None else None
            idx = t["trial_index"]

            def on_onset(idx=idx, is_first=first_trial):
                # ENC_START 对齐到首词真正出现的那一次翻屏（不是前面的空屏）
                if is_first:
                    self.session.log_event(block_index, condition, "ENC_start")
                    self._send_mark("ENC_START")
                self.session.log_event(block_index, condition, f"word_{idx}")

            first_trial = False
            self.session.log_trial(
                order_index=self.order_index, order="".join(self.order),
                block_index=block_index, condition=condition,
                word_list=self.word_list, phase="encode",
                trial_index=idx, word=t["word"], is_target=1,
                response="", correct="", rt_ms="", note="",
            )
            self._hold(stim, show_s, hook_at=hook, on_start=on_onset)
            self._hold(None, gap_s)

        self._music_stop()
        self.session.log_event(block_index, condition, "ENC_end")
        self._send_mark("ENC_END")

    def retention(self, condition: str, block_index: int):
        """保持期：数学等式判断分心任务（默认 10 题 × 2 s = 20 s）。

        用法说明屏不计入 RET 区间；RET_START 与首题同帧发出，RET_END 在末题结束。
        被试每题按 F=正确 / J=错误，提前作答也等满每题时长再换题（固定节奏）。
        """
        total_s = float(CONFIG["timing"].get("retention_s", 0.0))
        if total_s <= 0:
            return
        cfg = CONFIG.get("retention_task") or {}
        trial_s = float(cfg.get("trial_s", 2.0))
        count = int(cfg.get("count", max(1, round(total_s / trial_s))))
        task_total = count * trial_s
        if abs(task_total - total_s) > 1e-6:
            print(f"[警告] timing.retention_s={total_s:g}s 与 retention_task "
                  f"{count} 题 × {trial_s:g}s={task_total:g}s 不一致，"
                  f"保持期按 {task_total:g}s 执行")
        eqs = build_retention_equations(
            self.subject, condition, self.word_list, count,
            result_max=int(cfg.get("result_max", 20)),
            correct_ratio=float(cfg.get("correct_ratio", 0.5)))

        yes, no = CONFIG["keys"]["yes"].upper(), CONFIG["keys"]["no"].upper()
        lead_in = float(cfg.get("lead_in_s", 2.0))
        if lead_in > 0:
            self._hold(self._text(
                f"接下来请判断算式是否正确\n\n"
                f"{yes} = 正确        {no} = 错误\n\n"
                f"共 {count} 题，每题 {trial_s:g} 秒。\n"
                "请又快又准，不要默念刚才的词语。", self.instr_h),
                lead_in * self.speed)

        eq_h = self._px(min(96.0, CONFIG["display"]["word_pt"] * 0.45))
        dur = trial_s * self.speed

        def on_first():
            self.session.log_event(block_index, condition, "RET_start")
            self._send_mark("RET_START")

        for i, eq in enumerate(eqs):
            stim = self._text(eq["equation"], eq_h)
            resp, ok, rt = self._retention_trial(
                stim, dur, eq["is_correct"],
                on_start=on_first if i == 0 else None)
            self.session.log_retention_trial(
                order_index=self.order_index, order="".join(self.order),
                block_index=block_index, condition=condition,
                word_list=self.word_list, trial_index=eq["trial_index"],
                equation=eq["equation"], is_correct=eq["is_correct"],
                response=resp, correct=ok,
                rt_ms="" if rt is None else f"{rt:.1f}",
            )
        self.session.log_event(block_index, condition, "RET_end")
        self._send_mark("RET_END")

    def _retention_trial(self, stim, dur: float, is_correct: bool, on_start=None):
        """呈现一个数学等式，返回 (按键或 None, 判断对错或 None, 反应时 ms 或 None)。"""
        yes, no = CONFIG["keys"]["yes"], CONFIG["keys"]["no"]
        stim.draw()
        if on_start is not None:
            self.win.callOnFlip(on_start)
        self.win.flip()
        t0 = self.clock.getTime()
        event.clearEvents()

        if self.autopilot:
            wait = min(dur * 0.35, 0.05 * max(self.speed, 0.2))
            if wait > 0:
                core.wait(wait)
            right = self._ap_rng.random() < 0.9
            resp = ((yes if is_correct else no) if right
                    else (no if is_correct else yes))
            rt = self.clock.getTime() - t0
        else:
            resp, rt = None, None
            keys = event.waitKeys(
                maxWait=dur, keyList=[yes, no, CONFIG["keys"]["quit"]],
                timeStamped=self.clock)
            if keys:
                key, stamp = keys[0]
                if key == CONFIG["keys"]["quit"]:
                    raise AbortExperiment()
                resp, rt = key, stamp - t0

        ok = None
        if resp is not None:
            ok = (resp == yes) == bool(is_correct)

        remain = dur - (self.clock.getTime() - t0)
        if remain > 0.005:
            self._hold(stim, remain)   # 提前作答也等满本题时长，保持固定节奏
        return resp, ok, (None if rt is None else rt * 1000.0)

    def recognition(self, condition: str, trials: list[dict], block_index: int):
        timeout = CONFIG["timing"]["recognition_timeout_s"] * self.speed
        if self.speed < 1.0:
            timeout = max(timeout, CONFIG["demo"]["min_timeout_s"])
        rows = []
        first_trial = True
        for t in trials:
            on_start = None
            if first_trial:
                def on_start():
                    self.session.log_event(block_index, condition, "TEST_start")
                    self._send_mark("TEST_START")
            ok, resp, rt = self._one_recognition_trial(
                t["word"], bool(t["is_target"]), timeout, feedback=False,
                on_start=on_start)
            first_trial = False
            rows.append({"trial_index": t["trial_index"], "word": t["word"],
                         "is_target": bool(t["is_target"]), "response": resp,
                         "correct": ok, "rt_ms": rt})
            self.session.log_trial(
                order_index=self.order_index, order="".join(self.order),
                block_index=block_index, condition=condition,
                word_list=self.word_list, phase="recognition",
                trial_index=t["trial_index"], word=t["word"],
                is_target=int(bool(t["is_target"])),
                response=resp if resp else "none",
                correct="" if ok is None else int(bool(ok)),
                rt_ms="" if rt is None else f"{rt:.1f}",
                note="timeout" if resp is None else "",
            )
        self.session.log_event(block_index, condition, "TEST_end")
        self._send_mark("TEST_END")
        return rows

    def _one_recognition_trial(self, word: str, is_target: bool, timeout: float,
                               feedback: bool = False, on_start=None):
        """呈现一个再认词，返回 (是否正确, 按键或 None, 反应时 ms 或 None)。"""
        yes = CONFIG["keys"]["yes"]
        no = CONFIG["keys"]["no"]
        self._text(word, self.word_h).draw()
        self._text(f"{yes.upper()} = 出现过        {no.upper()} = 没出现过",
                   self.hint_h, pos=(0, -0.40), color="gray").draw()
        if on_start is not None:
            self.win.callOnFlip(on_start)
        self.win.flip()
        t0 = self.clock.getTime()
        event.clearEvents()

        if self.autopilot:
            core.wait(0.05 * max(self.speed, 0.2))
            right = self._ap_rng.random() < 0.8
            resp = (yes if is_target else no) if right else (no if is_target else yes)
            rt = self.clock.getTime() - t0
        else:
            resp, rt = None, None
            keys = event.waitKeys(
                maxWait=timeout, keyList=[yes, no, CONFIG["keys"]["quit"]],
                timeStamped=self.clock)
            if keys:
                key, stamp = keys[0]
                if key == CONFIG["keys"]["quit"]:
                    raise AbortExperiment()
                resp, rt = key, stamp - t0

        correct = None
        if resp is not None:
            correct = (resp == yes) == is_target

        if feedback:
            if resp is None:
                msg, col = "没来得及作答", "gray"
            else:
                msg, col = ("正确", "green") if correct else ("不对", "red")
            self._hold(self._text(msg, self.instr_h, color=col),
                       CONFIG["timing"]["practice_feedback_s"] * self.speed)
            self._hold(None, 0.25 * self.speed)
        return correct, resp, (None if rt is None else rt * 1000.0)

    def rest(self, finished: int, total_blocks: int):
        """连续四组模式：两组之间的休息屏。不设固定时长，按空格即进入下一组。"""
        self.wait_continue(
            f"第 {finished} 组已完成（共 {total_blocks} 组）。\n\n"
            "请稍作休息，放松眼睛和手，\n"
            "头环不用摘下，尽量少动。\n\n"
            "休息好后按 空格 继续下一组。",
            f"按 空格 开始第 {finished + 1} 组",
        )

    def finish(self, total_blocks: int = 1):
        if total_blocks > 1:
            head = f"{total_blocks} 组实验全部结束，感谢你的参与！\n\n请举手示意主试。"
        else:
            head = "这一组结束了，感谢你的参与！\n\n请举手示意主试。"
        if self.marks is not None:
            self._text(head, self.instr_h, pos=(0, 0.04)).draw()
            self._text("主试：请回到采集页点击「停止并保存」",
                       self.hint_h, pos=(0, -0.24), color="gray").draw()
        else:
            self._text(head, self.instr_h).draw()
        self.win.flip()
        core.wait(0.2 if self.autopilot else 2.0)

    def close(self):
        self._music_stop()
        try:
            self.win.close()
        except Exception:
            pass
