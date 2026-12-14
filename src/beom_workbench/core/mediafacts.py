"""만들어진 파일의 사실 — 있는지, 언제 만들어졌는지, 크기, (영상·소리면) 길이·트랙·소리 크기.

만들어 내는 프로그램(영상·소리·문서·이미지)은 '함수가 불렸다'로는 결과를 알 수 없다 — 실험: 모의 객체로만 시험하고 넘긴 영상 프로그램이
이 PC 에서는 영상을 하나도 만들지 못했다 (ffmpeg 없음·모델 계정 단계). 케이스의 expect.files 로 툴킷이 실제 결과 파일을 잰다.
ffprobe·ffmpeg 가 있으면 그것으로, 없으면 WAV 만 파이썬으로 잰다 — 재지 못한 칸은 비운다 (짐작하지 않는다).
"""
from __future__ import annotations

import array
import json
import math
import operator
import re
import shutil
import subprocess
import wave
from pathlib import Path

SILENT_DB = -60.0  # 평균 소리 크기가 이보다 작으면 사실상 무음 (디지털 무음은 -91dB 안팎)


def _run(cmd: list[str]) -> str:
    """ffprobe/ffmpeg with no clock — measuring a long file takes long; ended only when nothing moves (the person's idle rule)."""
    from beom_workbench.core import procjob
    try:
        p = procjob.run_live_text(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return (p.stdout or "") + (p.stderr or "")


def _wav(path: Path) -> dict:
    out: dict = {}
    try:
        with wave.open(str(path), "rb") as w:
            rate, n, width, ch = w.getframerate(), w.getnframes(), w.getsampwidth(), w.getnchannels()
            out.update(seconds=round(n / rate, 2) if rate else None, audio=True, video=False)
            if width == 2:  # the whole file, read in blocks — the middle 10 seconds alone passed a file silent elsewhere
                total, count, peak = 0, 0, 0
                while True:  # bound: ends at the end of the file
                    data = array.array("h", w.readframes(max(rate, 1) * 10))
                    if not data:
                        break
                    total += sum(map(operator.mul, data, data))
                    count += len(data)
                    peak = max(peak, max(data), -min(data))
                if count:
                    rms = math.sqrt(total / count) / 32768
                    out["mean_db"] = round(20 * math.log10(rms), 1) if rms > 0 else -120.0
                    out["max_db"] = round(20 * math.log10(peak / 32768), 1) if peak > 0 else -120.0  # 가장 큰 소리 (클리핑 확인용)
    except (OSError, wave.Error, EOFError):
        pass
    return out


def facts(path: str | Path) -> dict:
    p = Path(path)
    if not p.is_file():
        return {"exists": False}
    st = p.stat()
    # 이번에 만든 파일인가 — 수정 시각을 그대로 옮긴 복사본(copy2·캐시)도 있어 만든(바뀐) 시각과 함께 본다
    out: dict = {"exists": True, "bytes": st.st_size, "mtime": max(st.st_mtime, st.st_ctime)}
    probe = shutil.which("ffprobe")
    if probe:
        txt = _run([probe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate", "-of", "json",
                    str(p)])
        try:
            j = json.loads(txt or "{}")
        except ValueError:
            j = {}
        kinds = {s.get("codec_type") for s in j.get("streams") or []}
        if j:
            dur = (j.get("format") or {}).get("duration")
            out.update(seconds=round(float(dur), 2) if dur not in (None, "N/A") else None, audio="audio" in kinds, video="video" in kinds)
            v = next((x for x in j.get("streams") or [] if x.get("codec_type") == "video"), None)
            if v and v.get("width"):
                out.update(width=int(v["width"]), height=int(v.get("height") or 0))
                try:
                    num, den = str(v.get("avg_frame_rate") or "0/1").split("/")
                    out["fps"] = round(int(num) / int(den), 2) if int(den) else None
                except ValueError:
                    pass
        ff = shutil.which("ffmpeg")
        if ff and out.get("audio"):  # the whole file — the first 3 minutes alone passed a result that went silent later
            _last = _run([ff, "-hide_banner", "-i", str(p), "-vn", "-af", "volumedetect", "-f", "null", "-"])
            m = re.search(r"mean_volume:\s*(-?[\d.]+|-inf) dB", _last)
            if m:
                out["mean_db"] = -120.0 if m.group(1) == "-inf" else float(m.group(1))
            mx = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", _last)
            if mx:
                out["max_db"] = -120.0 if mx.group(1) == "-inf" else float(mx.group(1))
        if j:
            return out
    if p.suffix.lower() == ".wav":
        out.update(_wav(p))
    return out


def check(want: dict, got: dict, started: float) -> list[str]:
    """expect.files 한 항목 — {"path", "min_bytes"?, "seconds": [최소, 최대]?, "audio"?, "video"?, "not_silent"?, "min_width"?,
    "min_height"?, "min_fps"?, "max_peak_db"?}."""
    name = str(want.get("path") or "")
    if not got.get("exists"):
        return [f"{name}: 파일이 만들어지지 않음"]
    diffs = []
    if got.get("mtime", 0) + 2 < started:
        diffs.append(f"{name}: 이번 케이스에서 만든 파일이 아님 (전부터 있던 파일 — 케이스가 새로 만들게 한다)")
    if got.get("bytes", 0) < int(want.get("min_bytes") or 1):
        diffs.append(f"{name}: 크기 {got.get('bytes', 0)}바이트 < 기대 {int(want.get('min_bytes') or 1)}")
    need_media = any(k in want for k in ("seconds", "audio", "video", "not_silent"))
    if need_media and got.get("seconds") is None and "audio" not in got:
        return diffs + [f"{name}: 영상·소리 사실을 재지 못함 — ffprobe 가 없다 (프로그램이 ffmpeg 를 쓰면 툴킷이 설치를 묻는다) · WAV 는 툴킷이 직접 잰다"]
    sec = want.get("seconds")
    if isinstance(sec, (list, tuple)) and len(sec) == 2 and got.get("seconds") is not None:
        lo, hi = float(sec[0]), float(sec[1])
        if not lo <= got["seconds"] <= hi:
            diffs.append(f"{name}: 길이 {got['seconds']}초가 기대 {lo:g}~{hi:g}초 밖")
    for k, label in (("audio", "소리 트랙"), ("video", "영상 트랙")):
        if k in want and bool(want[k]) != bool(got.get(k)):
            diffs.append(f"{name}: {label} {'없음' if want[k] else '있음'} (기대와 다름)")
    for k, label in (("min_width", "가로"), ("min_height", "세로"), ("min_fps", "초당 프레임")):
        key = {"min_width": "width", "min_height": "height", "min_fps": "fps"}[k]
        if k in want:
            if got.get(key) is None:
                diffs.append(f"{name}: {label}를 재지 못함 — ffprobe 가 없다")
            elif float(got[key]) < float(want[k]):
                diffs.append(f"{name}: {label} {got[key]} < 기대 {want[k]}")
    if "max_peak_db" in want:  # 가장 큰 소리 — 0dB 에 닿으면 소리가 찢어진다 (클리핑)
        if got.get("max_db") is None:
            diffs.append(f"{name}: 가장 큰 소리를 재지 못함 — ffmpeg 가 없다")
        elif got["max_db"] > float(want["max_peak_db"]):
            diffs.append(f"{name}: 가장 큰 소리 {got['max_db']}dB > 기대 {want['max_peak_db']}dB (소리가 찢어질 수 있다)")
    if want.get("not_silent"):
        if got.get("mean_db") is None:
            diffs.append(f"{name}: 소리 크기를 재지 못함 — ffmpeg 가 없다")
        elif got["mean_db"] < SILENT_DB:
            diffs.append(f"{name}: 소리가 거의 없음 (평균 {got['mean_db']}dB)")
    return diffs


def frames(path: str | Path, out_dir: str | Path, n: int = 3) -> list[str]:
    """영상의 장면 몇 장을 그림으로 (처음·가운데·끝 쪽) — 에이전트가 열어 보고 사용자가 카드에서 본다. ffmpeg 가 없으면 빈 목록."""
    ff = shutil.which("ffmpeg")
    got = facts(path)
    if not ff or not got.get("video"):
        return []
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    total = float(got.get("seconds") or 0)
    marks = [total * k / (n + 1) for k in range(1, n + 1)] if total > 1 else [0.0]
    import hashlib
    stem = Path(path).stem[:40] + "-" + hashlib.sha1(str(Path(path).resolve()).encode("utf-8")).hexdigest()[:6]  # 같은 이름의 다른 파일과 겹치지 않게
    shots = []
    for i, t in enumerate(marks, 1):
        dest = out / f"{stem}-{i}.png"
        _run([ff, "-hide_banner", "-y", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=640:-2", str(dest)])
        if dest.is_file():
            shots.append(str(dest))
    return shots


def summary(got: dict) -> str:
    """카드에 보일 사실 한 줄 — 잰 칸만."""
    bits = []
    if got.get("seconds") is not None:
        s = float(got["seconds"])
        bits.append(f"{int(s // 60)}분 {s % 60:.0f}초" if s >= 60 else f"{s:.1f}초")
    if got.get("width"):
        bits.append(f"{got['width']}×{got.get('height')}" + (f" · {got['fps']:g}fps" if got.get("fps") else ""))
    if got.get("audio"):
        bits.append("소리 " + (f"평균 {got['mean_db']}dB" if got.get("mean_db") is not None else "있음")
                    + (f" · 최고 {got['max_db']}dB" if got.get("max_db") is not None else ""))
    if got.get("bytes"):
        bits.append(f"{got['bytes'] / 1024 / 1024:.1f}MB")
    return " · ".join(bits)
