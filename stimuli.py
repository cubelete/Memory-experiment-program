# -*- coding: utf-8 -*-
"""词表与音频素材的读取。不依赖 PsychoPy。"""

from __future__ import annotations

import csv
from pathlib import Path

AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a")


class StimulusError(RuntimeError):
    pass


def _read_csv(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_group(lists_dir: Path, condition: str) -> dict:
    """读取某组词表，返回 {'targets': [...], 'distractors': [...]}。"""
    path = Path(lists_dir) / f"{condition}.csv"
    if not path.exists():
        raise StimulusError(f"找不到词表：{path}")
    rows = _read_csv(path)
    targets, distractors = [], []
    for r in rows:
        word = (r.get("word") or "").strip()
        kind = (r.get("type") or "").strip().lower()
        if not word:
            raise StimulusError(f"{path} 有空词条")
        if kind in ("target", "记忆词"):
            targets.append(word)
        elif kind in ("distractor", "混淆词"):
            distractors.append(word)
        else:
            raise StimulusError(f"{path} 的 type 只能是 target/distractor，实际为 {kind!r}")
    _check_group(path, targets, distractors)
    return {"targets": targets, "distractors": distractors}


def _check_group(path: Path, targets: list[str], distractors: list[str]) -> None:
    if len(targets) != 20 or len(distractors) != 20:
        raise StimulusError(
            f"{path.name} 应为记忆词 20 + 混淆词 20，实际 {len(targets)} + {len(distractors)}")
    both = targets + distractors
    if len(set(both)) != len(both):
        dup = [w for w in set(both) if both.count(w) > 1]
        raise StimulusError(f"{path.name} 有重复词：{dup}")


def load_practice(path: Path) -> dict:
    """读取练习词表，返回 {'targets': [...], 'distractors': [...]}。"""
    path = Path(path)
    if not path.exists():
        raise StimulusError(f"找不到练习词表：{path}")
    targets, distractors = [], []
    for r in _read_csv(path):
        w = (r.get("word") or "").strip()
        kind = (r.get("type") or "").strip().lower()
        if not w:
            continue
        if kind in ("target", "记忆词"):
            targets.append(w)
        elif kind in ("distractor", "混淆词"):
            distractors.append(w)
        else:
            raise StimulusError(f"{path} 的 type 只能是 target/distractor，实际为 {kind!r}")
    if not targets or not distractors:
        raise StimulusError(f"{path} 要同时有记忆词和混淆词，实际 {len(targets)}+{len(distractors)}")
    both = targets + distractors
    if len(set(both)) != len(both):
        raise StimulusError(f"{path} 有重复词")
    return {"targets": targets, "distractors": distractors}


def check_no_overlap(practice: dict, groups: dict) -> None:
    """练习词不能出现在任何一组的记忆词或混淆词里。"""
    used = {w for g in groups.values() for w in g["targets"] + g["distractors"]}
    words = practice["targets"] + practice["distractors"]
    bad = [w for w in words if w in used]
    if bad:
        raise StimulusError(f"练习词与正式词表重复：{bad}")


def find_word_audio(audio_root: Path, word_list: str, word: str) -> Path | None:
    """找某个词对应的音频。

    词表与条件已经解耦（B 条件可能配到任何一组词表），所以音频按“词表”归档：
    支持 audio/words/B/篮子.wav（B = 词表），也支持全部平铺在 audio/words/ 下。
    """
    root = Path(audio_root)
    for folder in (root / word_list, root):
        if not folder.exists():
            continue
        for ext in AUDIO_EXTS:
            p = folder / f"{word}{ext}"
            if p.exists():
                return p
    return None


def find_music(music_dir: Path, explicit: str = "") -> Path | None:
    music_dir = Path(music_dir)
    if explicit:
        p = music_dir / explicit
        return p if p.exists() else None
    if not music_dir.exists():
        return None
    for p in sorted(music_dir.iterdir()):
        if p.suffix.lower() in AUDIO_EXTS and not p.name.startswith("."):
            return p
    return None
