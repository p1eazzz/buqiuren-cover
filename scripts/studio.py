"""Local-only tools for character projects. No model calls."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def tag(s):
    check(isinstance(s, str) and re.fullmatch(r"[\w-]{1,64}", s), f"编号无效 {s}")
    return s


def write(path, data):
    with path.open("x", encoding="utf-8") as f:
        f.write(data)


def pretty(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def workdir(base, prefix):
    return Path(tempfile.mkdtemp(prefix=prefix + "-", dir=base))


def run(tool, *args):
    cmd = [os.environ.get(tool.upper()) or tool, "-v", "error", "-protocol_whitelist", "file,pipe"]
    if tool == "ffmpeg":
        cmd += ["-nostdin", "-n", "-xerror"]
    p = subprocess.run([*cmd, *map(str, args)], capture_output=True)
    check(p.returncode == 0, p.stderr.decode(errors="replace")[-1000:] or "媒体处理失败")
    return p.stdout


def probe(path):
    check(path.is_file(), f"缺文件 {path}")
    data = json.loads(run("ffprobe", "-count_frames", "-show_entries",
        "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,nb_read_frames,"
        "duration,sample_rate,channels,sample_aspect_ratio,color_space,color_range:"
        "stream_side_data=rotation:format=duration", "-of", "json", path.resolve()))
    return {t: next((s for s in data["streams"] if s["codec_type"] == t), None)
            for t in ("video", "audio")} | {"duration": data.get("format", {}).get("duration")}


def init(a):
    base = a.project
    ep = base / "episodes" / tag(a.episode)
    ep.mkdir(parents=True, exist_ok=True)
    (base / "voices").mkdir(exist_ok=True)
    blank = {"fps": 24, "width": 540, "height": 960, "dry": "", "mix": "", "shots": []}
    files = {
        base / "character.md": "# 人物\n\n代号与一句话人设\n\n关系、习惯与续集\n\n定脸图与辨识点\n\n声音与语言\n\n使用范围\n\n否决项\n",
        ep / "brief.md": "# 本集\n\n最后确认\n\n下一步\n\n曲目与选段\n\n情绪和表演\n\n镜头与提示词\n\n报价与许可\n\n成果和验收\n",
        ep / "plan.json": pretty(blank),
        ep / "lyrics.tsv": "start\tend\toriginal\ttranslation\n"}
    for path, data in files.items():
        if not path.exists():
            write(path, data)
    return str(ep)


def status(a):
    check((a.project / "character.md").is_file(), "先确认角色目录")
    info = {}
    for file in sorted((a.project / "episodes").glob("*/plan.json")):
        shots = json.loads(file.read_text(encoding="utf-8-sig"))["shots"]
        info[file.parent.name] = {"进度卡": str(file.parent / "brief.md"),
            "镜头数": len(shots), "待验收": [s["id"] for s in shots if s.get("approved") is not True]}
    return {"角色卡": str(a.project / "character.md"), "音色索引": (a.project / "voices/index.jsonl").is_file(), "集": info}


def voice(a):
    root = a.project / "voices"
    check(root.is_dir(), "请先建项目")
    src = a.file.resolve()
    check(src.suffix.lower() in (".wav", ".flac", ".mp3", ".aac", ".m4a", ".opus", ".ogg", ".aif", ".aiff"), "需要独立音频文件")
    meta = probe(src)
    check(meta["audio"], "找不到音轨")
    key = digest(src)
    dest = root / key
    if not dest.exists():
        temp = workdir(root, "pending")
        orig = temp / ("source" + src.suffix.lower())
        shutil.copyfile(src, orig)
        check(digest(orig) == key, "原文件发生变化")
        run("ffmpeg", "-i", orig.resolve(), "-map", "0:a:0", "-t", "15", "-c:a", "pcm_s16le", temp.resolve() / "sample.wav")
        temp.rename(dest)
    saved = next(dest.glob("source.*"), None)
    check(saved and digest(saved) == key and (dest / "sample.wav").is_file(), "归档不完整，请检查")
    entry = {"role": a.role, "language": a.language, "purpose": a.purpose, "scope": a.scope,
             "note": a.note, "sha256": key, "source": saved.relative_to(a.project).as_posix(),
             "sample": f"voices/{key}/sample.wav", "duration": meta["duration"]}
    with (root / "index.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def number(v, positive=False):
    n = Decimal(str(v))
    check(n.is_finite() and n >= 0 and (not positive or n > 0), f"数字无效 {v}")
    return n


def integer(n, low=1, high=10000000):
    check(type(n) is int and low <= n <= high, f"整数超范围 {n}")
    return n


def local(root, name):
    check(isinstance(name, str) and name and ":" not in name and not PureWindowsPath(name).anchor
          and ".." not in PureWindowsPath(name).parts, "请用本集目录内的相对路径")
    p = (root / name).resolve()
    check(p.is_relative_to(root), "媒体路径越界")
    return p


def plan(file):
    data = json.loads(file.read_text(encoding="utf-8-sig"), parse_float=Decimal)
    fps = integer(data["fps"], 1, 120)
    shots = data["shots"]
    check(isinstance(shots, list) and shots, "镜头表为空")
    for k in ("mix", "dry"):
        if data.get(k):
            local(file.parent, data[k])
    offset, rows, sums, unknown, seen = 0, [], {}, [], set()
    for s in shots:
        name = tag(s["id"])
        check(name.casefold() not in seen, "镜头编号重复")
        seen.add(name.casefold())
        frames = integer(s["frames"])
        start = integer(s.get("in", 0), 0)
        mode = s["mode"]
        check(mode in ("reuse", "generate"), "mode 应填 reuse 或 generate")
        if s.get("file"):
            local(file.parent, s["file"])
        check(not s.get("approved") or s.get("file"), "已验收镜头须有文件")
        row = {"id": name, "timeline": [offset, offset + frames], "last": start + frames - 1,
               "seconds": round(frames / fps, 6), "approved": s.get("approved") is True}
        if mode == "generate":
            minimum = number(s["min"], True)
            step = number(s["step"], True)
            extra = (Fraction(start + frames, fps) - Fraction(minimum)) / Fraction(step)
            sec = minimum + max(0, -(-extra.numerator // extra.denominator)) * step
            row["request_seconds"] = str(sec)
            if "max" in s:
                check(sec <= number(s["max"], True), f"{name} 超过可生成时长")
            count = integer(s.get("count", 1))
            q = s.get("quote")
            if not q or q.get("price") is None or q.get("seconds") is None or number(q["seconds"]) != sec:
                unknown.append(name)
                row["estimate"] = "待核价"
            else:
                unit = tag(q["unit"])
                total = number(q["price"]) * count
                sums[unit] = sums.get(unit, 0) + total
                row["estimate"] = f"{total} {unit}"
        else:
            row["estimate"] = "复用，新增生成费为零"
        rows.append(row)
        offset += frames
    return data, {"shots": rows, "frames": offset, "seconds": round(offset / fps, 6),
                  "known_subtotals": {k: str(v) for k, v in sums.items()}, "unpriced": unknown}


def audio(path, seconds, tolerance=0.002):
    meta = probe(path)
    track = meta["audio"]
    check(track and abs(float(track.get("duration") or meta["duration"]) - seconds) <= tolerance,
          f"音轨缺失或长度与整集不符 {path.name}")


def video(path, fps, end):
    v = probe(path)["video"]
    check(v and Fraction(v["avg_frame_rate"]) == fps and Fraction(v["r_frame_rate"]) == fps
          and int(v["nb_read_frames"]) >= end, f"请核对帧率和用量 {path.name}")
    check(v.get("sample_aspect_ratio", "1:1") in ("1:1", "N/A")
          and not any(d.get("rotation") for d in v.get("side_data_list", [])), "请先转为方形像素、正向视频")
    return v


def media(file, join):
    root = file.parent
    data, report = plan(file)
    fps = data["fps"]
    clips = []
    length = report["frames"] / fps
    if join:
        master = local(root, data["mix"])
        audio(master, length)
    elif data.get("dry"):
        dry = local(root, data["dry"])
        audio(dry, length)
    for s, r in zip(data["shots"], report["shots"]):
        if join:
            check(r["approved"], f'{s["id"]} 尚未验收')
        if r["approved"]:
            path = local(root, s["file"])
            video(path, fps, r["last"] + 1)
            clips.append(path)
    if join:
        w, h = (integer(data[k], 16, 4096) for k in ("width", "height"))
        check(w % 2 == h % 2 == 0, "宽高须为偶数")
        args, filters = [], []
        for i, (s, path) in enumerate(zip(data["shots"], clips)):
            args.extend(["-protocol_whitelist", "file,pipe", "-i", path] if i else ["-i", path])
            start = s.get("in", 0)
            filters.append(f"[{i}:v:0]trim=start_frame={start}:end_frame={start+s['frames']},"
                           f"setpts=N/({fps}*TB),scale={w}:{h}:force_original_aspect_ratio=decrease:"
                           f"force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[v{i}]")
        filters.append("".join(f"[v{i}]" for i in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=0[out]")
        dest = workdir(root, "preview") / "cut.mp4"
        run("ffmpeg", *args, "-protocol_whitelist", "file,pipe", "-i", master, "-filter_complex", ";".join(filters),
            "-map", "[out]", "-map", f"{len(clips)}:a:0", "-r", fps, "-c:v", "libx264", "-crf", 17,
            "-preset", "fast", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dest)
        v = video(dest, fps, report["frames"])
        check((v["width"], v["height"], int(v["nb_read_frames"])) == (w, h, report["frames"]), "输出规格不符")
        audio(dest, length, 0.04)
        run("ffmpeg", "-i", dest, "-f", "null", "-")
        return {"file": str(dest), "frames": report["frames"], "seconds": length, "decoded": True}
    out = workdir(root, "prep")
    files = {}
    for s, r in zip(data["shots"], report["shots"]):
        name = r["id"]
        if r["approved"]:
            path = local(root, s["file"])
            files[s["file"]] = digest(path)
            for key, idx in (("first", s.get("in", 0)), ("last", r["last"])):
                dest = out / f"{name}-{key}.png"
                run("ffmpeg", "-i", path, "-map", "0:v:0", "-vf", f"select=eq(n\\,{idx})", "-frames:v", 1, dest)
                files[dest.name] = digest(dest)
        if s.get("sing") is True and data.get("dry"):
            dest = out / f"{name}-dry.wav"
            a, b = r["timeline"]
            run("ffmpeg", "-i", dry, "-map", "0:a:0", "-af", f"atrim=start={a/fps:.9f}:end={b/fps:.9f},asetpts=PTS-STARTPTS",
                "-c:a", "pcm_s16le", dest)
            audio(dest, (b-a)/fps)
            files[dest.name] = digest(dest)
    check(files, "没有已验收镜头或可切分的干声")
    write(out / "manifest.json", pretty({"plan_sha256": digest(file), "sha256": files, "timeline": report}))
    return str(out)


def stamp(t):
    ms = int((t * 1000).to_integral_value(rounding=ROUND_HALF_UP))
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def subs(file):
    blocks, prev = [], Decimal(0)
    with file.open(encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f, delimiter="\t"), 1):
            a, b = number(row["start"]), number(row["end"])
            text = "\n".join(x.strip() for x in (row["original"], row.get("translation") or "") if x.strip())
            check(prev <= a < b and stamp(a) != stamp(b) and text, f"检查字幕第 {i} 条时间或内容")
            blocks.append(f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}\n")
            prev = b
    check(blocks, "没有歌词")
    dest = workdir(file.parent, "subs") / "lyrics.srt"
    write(dest, "\n".join(blocks))
    return str(dest)


def main():
    p = argparse.ArgumentParser(description="不求人 · 翻唱项目本地助手。绝不提交生成任务。")
    commands = p.add_subparsers(dest="cmd", required=True)
    for name, help_text in [("init", "建角色或新一集"), ("status", "检查记录"), ("voice", "归档音色"),
                             ("probe", "检查媒体"), ("plan", "核算时长与已知费用"), ("prep", "提取已确认交界帧及口型干声"),
                             ("subs", "歌词 TSV 转 SRT"), ("join", "按剪辑单合片核验")]:
        cmd = commands.add_parser(name, help=help_text)
        if name in ("init", "status", "voice"):
            cmd.add_argument("project", type=Path)
        if name not in ("init", "status"):
            cmd.add_argument("file", type=Path)
        if name == "init":
            cmd.add_argument("--episode", default="01")
        if name == "voice":
            for key in ("role", "language", "purpose", "scope", "note"):
                cmd.add_argument("--" + key, required=True)
    a = p.parse_args()
    if hasattr(a, "file"):
        a.file = a.file.resolve()
    if a.cmd in ("init", "status", "voice"):
        result = {"init": init, "status": status, "voice": voice}[a.cmd](a)
    elif a.cmd in ("prep", "join"):
        result = media(a.file, a.cmd == "join")
    elif a.cmd == "plan":
        result = plan(a.file)[1]
    else:
        result = {"probe": probe, "subs": subs}[a.cmd](a.file)
    print(pretty(result) if isinstance(result, dict) else result)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ArithmeticError, KeyError, TypeError, AttributeError, csv.Error) as exc:
        sys.exit(f"请检查输入或媒体工具，未完成。{exc}")
