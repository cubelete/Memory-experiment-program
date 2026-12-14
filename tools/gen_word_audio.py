#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量生成某组记忆词的定长音频（默认：上扬男播音，0.65 s）。

用法：
    # 生成 A 组记忆词 -> stimuli/audio/words/A/
    python3 tools/gen_word_audio.py --list A

    # 生成 B 组，覆盖已有文件
    python3 tools/gen_word_audio.py --list B --force

    # 指定词表 csv 与输出目录（自定义路径）
    python3 tools/gen_word_audio.py --csv stimuli/词表/C.csv --outdir /tmp/out

音色固定在 VOICE_ID（阿里云百炼「音色设计」产出，绑 qwen-audio-3.1-tts-plus）。
换音色：重新做一次音色设计，把新的 voice_id 填到 VOICE_ID，并把描述记进
stimuli/audio/README_音色与音频生成.md。
"""
import argparse, csv, os, subprocess, sys, tempfile, urllib.error, urllib.request
import array, wave

# ---------------------------------------------------------------- 固定配置
VOICE_ID = "qwen-audio-3.1-tts-plus-vd-expup-4300c6c7e6124f0b9c3deca5e01cea70"
TARGET_MODEL = "qwen-audio-3.1-tts-plus"   # 音色绑定的模型，不可跨模型使用
VOICE_PROMPT = ("男播音音色，音色明亮通透、高频清晰不沉闷，声音再上扬一点，"
                "不带任何感情色彩，语气中性，两个字长度一致。")

TARGET_S = 0.65      # 每条音频总长（秒）
TAIL_MS = 20         # 尾部静音（毫秒）
SR = 44100
PEAK_DB = -6.0       # 峰值归一目标

# 两字词在 rate=1.0 下的正常原生时长区间；超出且稳定复现 = 该音色发音异常
NORMAL_LO, NORMAL_HI = 0.20, 0.60
NEAR_TARGET_HI = 0.75  # 略超正常区间、但已接近目标时长的样本可直接微调使用
READY_TOL = 0.08       # 探测样本与目标时长相差在此范围内：直接采用，不再重新合成
PROBE_MAX = 4          # 探测次数上限（rate=1.00 试音）
OUTLIER_MAX = 0.90   # 收敛阶段，超过这个时长视为又拖长了，不采用

KEY_PATH = os.path.expanduser("~/.dashscope_key")
TTS_URL = "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MONO_S = TARGET_S - TAIL_MS / 1000.0   # 去尾静音后的目标语音长度


# ---------------------------------------------------------------- 接口
def _key():
    return open(KEY_PATH, encoding="utf-8-sig").read().strip()


def synth(text, rate, voice=VOICE_ID):
    """调 TTS 合成一条，返回 wav 字节。"""
    payload = {"model": TARGET_MODEL, "input": {
        "text": text, "voice": voice, "format": "wav",
        "sample_rate": SR, "rate": round(rate, 2)}}
    req = urllib.request.Request(
        TTS_URL, data=__import__("json").dumps(payload, ensure_ascii=False).encode(),
        method="POST", headers={"Authorization": "Bearer " + _key(),
                                "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            d = __import__("json").loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError("HTTP %s %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))
    url = d["output"]["audio"]["url"]
    with urllib.request.urlopen(url, timeout=90) as r:
        return r.read()


# ---------------------------------------------------------------- 音频处理
def trim(raw, mid):
    """剪掉首尾静音，重采样到 44.1k 单声道。"""
    af = ("silenceremove=start_periods=1:start_duration=0.03:start_threshold=-45dB:detection=peak,"
          "areverse,"
          "silenceremove=start_periods=1:start_duration=0.03:start_threshold=-45dB:detection=peak,"
          "areverse")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-af", af,
                    "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", mid], check=True)


def load(path):
    with wave.open(path, "rb") as w:
        return array.array("h", w.readframes(w.getnframes()))


def atempo(src, dst, factor):
    """变速率不变调。ffmpeg 单个 atempo 只接受 [0.5, 2.0]，超出时串联多级。"""
    parts = []
    if factor < 0.5:
        parts = [factor * 2.0, 0.5]
    elif factor > 2.0:
        parts = [factor / 2.0, 2.0]
    else:
        parts = [factor]
    af = ",".join("atempo=%.6f" % p for p in parts)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-af", af,
                    "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", dst], check=True)


def finalize(samples, out):
    """强制对齐到 TARGET_S、加淡入淡出与尾静音、峰值归一到 PEAK_DB。"""
    n = int(round(TARGET_S * SR))
    samples = samples[:n]
    if len(samples) < n:
        samples.extend([0] * (n - len(samples)))
    fi, fo = int(SR * 0.005), int(SR * 0.02)
    end = n - 1 - int(SR * TAIL_MS / 1000)
    for i in range(fi):
        samples[i] = int(samples[i] * i / fi)
    for i in range(fo):
        j = end - i
        if 0 <= j < n:
            samples[j] = int(samples[j] * i / fo)
    for j in range(end + 1, n):
        samples[j] = 0
    pk = max(1, max(abs(x) for x in samples))
    g = (10 ** (PEAK_DB / 20.0) * 32767) / pk
    samples = array.array("h", [max(-32768, min(32767, int(x * g))) for x in samples])
    with wave.open(out, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(samples.tobytes())
    return len(samples) / SR


def _gen(word, rate, td, tag):
    """合成一条并按静音边界剪好，返回 (中间文件路径, 时长秒)。"""
    raw = os.path.join(td, "raw_%s.wav" % tag)
    with open(raw, "wb") as f:
        f.write(synth(word, rate))
    mid = os.path.join(td, "mid_%s.wav" % tag)
    trim(raw, mid)
    return mid, len(load(mid)) / SR


def build(word, outpath, pin_rate=None):
    """探测正常读音 → 反推 rate → 迭代收敛 → atempo 微调 → 强制对齐。

    有些音色会把个别词稳定读长（两字词读出 1 秒以上），那不是语速问题，
    靠 rate 硬压只会又尖又急。所以先丢弃拖长样本，用正常读音的原生时长反推 rate。
    pin_rate 不为 None 时跳过探测，直接按指定语速取音（个别词发音不稳的兜底手段）。
    """
    if pin_rate is not None:
        with tempfile.TemporaryDirectory() as td:
            best = None
            for k in range(8):
                mid, d = _gen(word, pin_rate, td, "f%d" % k)
                print("    固定 rate=%.2f -> %.3fs%s"
                      % (pin_rate, d, "" if d < OUTLIER_MAX else "   ← 拖长，丢弃"))
                if d < OUTLIER_MAX and (best is None or abs(d - MONO_S) < abs(best[1] - MONO_S)):
                    best = (mid, d, pin_rate)
                if best is not None and abs(best[1] - MONO_S) <= 0.02:
                    break
            if best is None:
                raise RuntimeError("固定语速下三次全部拖长")
            f = best[1] / MONO_S
            adj = os.path.join(td, "adj.wav")
            if abs(f - 1.0) > 0.005:
                atempo(best[0], adj, f)
            else:
                adj = best[0]
            dur = finalize(load(adj), outpath)
        return dur, pin_rate, f, k + 1
    with tempfile.TemporaryDirectory() as td:
        normals, near, ready = [], [], None
        for k in range(PROBE_MAX):
            mid, d = _gen(word, 1.0, td, "p%d" % k)
            ok = NORMAL_LO <= d <= NORMAL_HI
            # 略长于正常区间但已接近目标时长（如 0.65s）的样本，微调一下就能用
            usable = (not ok) and MONO_S <= d <= NEAR_TARGET_HI
            hit = abs(d - MONO_S) <= READY_TOL
            label = "" if ok else ("   ← 略长，可微调" if usable else "   ← 拖长，丢弃")
            if hit:
                label = "   ← 已在目标时长附近，直接用"
            print("    探测 rate=1.00 -> %.3fs%s" % (d, label))
            if hit and (ready is None or abs(d - MONO_S) < abs(ready[1] - MONO_S)):
                ready = (mid, d, 1.0)
            if ok:
                normals.append(d)
            elif usable:
                near.append(d)
            if ready is not None:
                break
        if ready is None:
            if normals:
                normals.sort()
                d0 = normals[len(normals) // 2]
            elif near:
                near.sort()
                d0 = near[len(near) // 2]
            else:
                raise RuntimeError("%d 次探测全部拖长：该音色对这个词的发音异常" % PROBE_MAX)
            rate = min(2.0, max(0.5, round(d0 / MONO_S, 2)))
            print("    正常原生 %.3fs -> rate=%.2f" % (d0, rate))

        # 探测阶段若已撞上目标时长附近的样本，直接用它（只需极小 atempo），
        # 避免为了把偏长的读音压回去而把 rate 拉高、听起来又尖又急。
        best, calls = ready, len(normals) + len(near)
        if best is not None:
            print("    采用探测样本 %.3fs（rate=1.00，仅 atempo=%.3f）"
                  % (best[1], best[1] / MONO_S))
        for rnd in range(0 if best is not None else 3):
            mid, d = _gen(word, rate, td, "t%d" % rnd)
            calls += 1
            print("    rate=%.2f -> %.3fs" % (rate, d))
            if d < OUTLIER_MAX and (best is None or abs(d - MONO_S) < abs(best[1] - MONO_S)):
                best = (mid, d, rate)
            if abs(d - MONO_S) <= 0.01:
                break
            rate = min(2.0, max(0.5, round(rate * d / MONO_S, 2)))
        if best is None:
            raise RuntimeError("收敛阶段全部拖长，需换音色")

        src, d, rate_used = best
        f = d / MONO_S
        adj = os.path.join(td, "adj.wav")
        if abs(f - 1.0) > 0.005:
            atempo(src, adj, f)
        else:
            adj = src
        dur = finalize(load(adj), outpath)
    return dur, rate_used, f, calls


# ---------------------------------------------------------------- 主流程
def read_targets(csv_path):
    """只取 type == target 的行（混淆词只在再认阶段出现，不需要音频）。"""
    with open(csv_path, encoding="utf-8-sig") as f:
        return [r["word"].strip() for r in csv.DictReader(f)
                if r.get("type", "").strip() == "target"]


def main():
    global TARGET_S, MONO_S
    ap = argparse.ArgumentParser(description="按词表生成记忆词定长音频")
    ap.add_argument("--list", dest="lst", help="词表号 A/B/C/D，自动定位 csv 与输出目录")
    ap.add_argument("--csv", help="词表 csv 路径（与 --list 二选一）")
    ap.add_argument("--outdir", help="输出目录（默认 stimuli/audio/words/<词表号>）")
    ap.add_argument("--target", type=float, default=TARGET_S, help="目标时长秒，默认 %.2f" % TARGET_S)
    ap.add_argument("--force", action="store_true", help="覆盖已存在文件")
    ap.add_argument("--rate", type=float, help="固定 TTS 语速（个别词自动收敛失效时的兜底，如 --rate 0.80）")
    a = ap.parse_args()

    if abs(a.target - TARGET_S) > 1e-9:
        TARGET_S = a.target
        MONO_S = TARGET_S - TAIL_MS / 1000.0

    if a.lst:
        csv_path = os.path.join(ROOT, "stimuli", "词表", a.lst.upper() + ".csv")
        outdir = a.outdir or os.path.join(ROOT, "stimuli", "audio", "words", a.lst.upper())
    else:
        if not a.csv:
            ap.error("需要 --list 或 --csv")
        csv_path = a.csv
        outdir = a.outdir or os.path.join(os.path.dirname(csv_path), "words")

    if not os.path.exists(csv_path):
        sys.exit("找不到词表：%s" % csv_path)

    words = read_targets(csv_path)
    os.makedirs(outdir, exist_ok=True)
    print("词表 %s：%d 个记忆词 | 目标 %.3fs | 音色 %s"
          % (os.path.basename(csv_path), len(words), TARGET_S,
             VOICE_ID.split("-vd-")[-1].split("-")[0]))
    print("输出 %s" % outdir)

    rows, fails = [], []
    for i, w in enumerate(words, 1):
        out = os.path.join(outdir, w + ".wav")
        if os.path.exists(out) and not a.force:
            print("[%2d/%2d] %-4s 跳过（已存在，加 --force 覆盖）" % (i, len(words), w))
            continue
        try:
            dur, r, f, c = build(w, out, pin_rate=a.rate)
            flag = " [!rate边界]" if (r in (0.5, 2.0) or abs(f - 1) > 0.15) else ""
            rows.append((w, dur, r, f, c))
            print("[%2d/%2d] %-4s ok  %.4fs  rate=%.2f  atempo=%.3f  调用%d次%s"
                  % (i, len(words), w, dur, r, f, c, flag))
        except Exception as e:
            fails.append((w, repr(e)[:150]))
            print("[%2d/%2d] %-4s 失败 %s" % (i, len(words), w, repr(e)[:150]))

    print("\n成功 %d / 失败 %d" % (len(rows), len(fails)))
    if rows:
        ds = [r[1] for r in rows]; rs = [r[2] for r in rows]
        print("时长 %.4f–%.4f s | rate %.2f–%.2f | 总调用 %d 次"
              % (min(ds), max(ds), min(rs), max(rs), sum(r[4] for r in rows)))
    for w, e in fails:
        print("待重试：%s %s" % (w, e))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
