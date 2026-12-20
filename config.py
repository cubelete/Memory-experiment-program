# -*- coding: utf-8 -*-
"""多感官编码对短期记忆的影响 —— PsychoPy 实验程序配置。

改实验参数只需要改这个文件，不用动代码。
时长的单位统一为秒（s），字号单位沿用 Word 的磅（pt）。
"""

CONFIG = {
    # ---------- 设计与被试 ----------
    "design": {
        # 4x4 Latin Square：每组顺序由 8 名被试完成
        "subjects_per_order": 8,
        "orders": ["ABCD", "BCDA", "CDAB", "DABC"],
        "conditions": ["A", "B", "C", "D"],
        # 编码词呈现顺序是否随机（每位被试不同）。False = 按词表序号固定顺序
        # 随机只打乱呈现次序，音频按“词”查找，所以不会配错音
        "shuffle_encode": True,
    },

    # ---------- 屏幕与字体 ----------
    "display": {
        "fullscreen": True,
        "screen_index": 0,
        "bg_color": "white",
        "text_color": "black",
        # 思源黑体优先，找不到时依次回退，最后的 PingFang 是 macOS 自带
        "font_candidates": [
            "Source Han Sans SC",
            "思源黑体",
            "Source Han Sans",
            "Hiragino Sans GB",
            "PingFang SC",
        ],
        "word_pt": 200,       # 记忆词 / 再认词字号
        "instruction_pt": 32, # 指导语字号
        "hint_pt": 26,        # 屏幕下方小提示
        # 1 磅约等于 1 个逻辑像素（Retina 屏由程序自动换算），一般不用改；
        # 觉得字偏大/偏小就调这个系数，1.15 表示整体放大 15%
        "pt_to_px": 1.0,
    },

    # ---------- 时序 ----------
    "timing": {
        "word_show_s": 2.0,        # 每个记忆词呈现 2000 ms
        "word_gap_s": 1.0,         # 词间空屏 1000 ms（20 词共 60 s）
        "word_audio_delay_s": 0.5, # 音频在词出现后多少秒开始播（仅 B 条件有音频）
        "rest_s": 60.0,            # 静息基线（睁眼注视 +）60 s，放在练习结束后、第 1 组指导语之前
        "retention_s": 20.0,       # 保持期 20 s（数学等式判断分心任务，应等于题数 × 每题时长）
        "recognition_timeout_s": 5.0,  # 再认单试次上限 5 s，超时记为未反应
        "practice_feedback_s": 0.6,    # 练习阶段的对错反馈时长
    },

    # ---------- 保持期分心任务（数学等式判断，四组相同）----------
    # 防止被试在保持期默念词语；每题固定时长，提前作答也等满时间再换题。
    "retention_task": {
        "count": 10,           # 题数（10 题 × 2 s = 20 s，与 timing.retention_s 对应）
        "trial_s": 2.0,        # 每题固定呈现时长（秒）
        "result_max": 20,      # 算式结果允许范围 0–result_max
        "correct_ratio": 0.5,  # 正确等式占比（0.5 = 对错各半）
        "lead_in_s": 2.0,      # 任务前的说明屏时长（不计入 RET 打标区间）
    },

    # ---------- 脑电采集台（muse-eeg-app/assets/muse-lab）----------
    "eeg": {
        "enabled": True,       # True：启动时自检采集台并打阶段标记；--no-eeg 可临时关闭
        "host": "127.0.0.1",   # 采集台与 PsychoPy 在同一台 Mac 上
        "http_port": 8787,     # 采集页/服务端 HTTP 端口
        "udp_port": 9001,      # 阶段标记 UDP 端口（与 server.py 一致）
        "timeout_s": 1.0,      # 启动自检请求超时
    },

    # ---------- 按键 ----------
    "keys": {
        "yes": "f",        # F = 认为该词是刚才出现过的记忆词
        "no": "j",         # J = 认为该词没有出现过
        "continue": "space",
        "quit": "escape",
    },

    # ---------- 练习 ----------
    "practice": {
        "enabled": True,
        "count": 6,        # 3 记忆词 + 3 混淆词，与正式实验同样分编码、再认两段
        "list_file": "stimuli/词表/practice.csv",
        "feedback": True,
    },

    # ---------- 音频（素材尚未生成时自动跳过）----------
    "audio": {
        "enabled": True,
        # 程序内不再额外衰减音量：直接按音频文件自身电平播放（词音频统一峰值 -6 dBFS）
        "device": "auto",              # 输出设备："auto" 自动避开虚拟声卡、优先扬声器；
                                       # 也可写设备名，如 "MacBook Pro扬声器"
        "word_dir": "stimuli/audio/words",   # 按词表分组：A/篮子.wav，或全部平铺
        "music_dir": "stimuli/audio/music",  # 第一个音频文件循环播放
        "music_file": "",              # 指定文件名则忽略目录扫描
    },

    # ---------- 路径 ----------
    "paths": {
        "word_lists": "stimuli/词表",
        "data": "data",
    },

    # ---------- 演示模式 ----------
    "demo": {
        "speed": 0.15,   # 所有时长乘以该系数，0.15 即压缩到约 1/7
        "min_timeout_s": 1.0,
    },
}

# 四个条件的开关与指导语：程序只有一套流程，差别全在这张表里
# 指导语用手动换行控制排版（每行不超过约 20 个汉字），避免自动折行把句子切碎
CONDITION_SPEC = {
    "A": {
        "name": "只看",
        "play_word_audio": False,
        "require_speaking": False,
        "play_music": False,
        "instruction": (
            "屏幕上会一个一个出现两字词语，\n"
            "每个停留 2 秒，中间空屏 1 秒。\n"
            "请认真看，尽量把它们记住。\n\n"
            "这一组不需要出声。"
        ),
    },
    "B": {
        "name": "看+听",
        "play_word_audio": True,
        "require_speaking": False,
        "play_music": False,
        "instruction": (
            "请先戴好耳机。\n"
            "每个词出现约半秒后，你会听到它被读出来。\n"
            "请一边看一边听，尽量记住。\n\n"
            "不要跟着念出声。"
        ),
    },
    "C": {
        "name": "看+朗读",
        "play_word_audio": False,
        "require_speaking": True,
        "play_music": False,
        "instruction": (
            "每个词出现后，请立刻用正常的\n"
            "音量和语速把它朗读一遍。\n"
            "读完就看着屏幕等下一个词，\n"
            "尽量把它们记住。\n\n"
            "一定要出声，正常说话音量即可。"
        ),
    },
    "D": {
        "name": "看+听无关音乐",
        "play_word_audio": False,
        "require_speaking": False,
        "play_music": True,
        "instruction": (
            "每个词出现的同时，耳机里会播放\n"
            "一段背景音乐（无人声）。\n"
            "请在音乐声中看词，尽量记住。\n\n"
            "不要跟着音乐哼唱，也不要出声。"
        ),
    },
}
