"""Edits a recorded take into the final demo video.

    uv run python demo/edit.py demo/output/uc1.1/take1 --intro demo/output/uc1.1/intro.mp4 \
        --outro demo/output/uc1.1/outro.mp4 --music demo/output/uc1.1/music.wav --out demo/output/uc1.1/demo.mp4

The stretches between the `wait_start` and `wait_end` marks play at `--speed` times; the recording already shows a
"4× speed" label over them. Everything plays at 1920×1080 and 30 fps. The music sits under the whole video and
fades out at the end.
"""

import argparse
import json
import subprocess
from pathlib import Path

SIZE = "1920:1080"
FPS = 30


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return float(out.strip())


def segments(marks: list[dict], end: float, speed: float) -> list[tuple[float, float, float]]:
    """Returns `(start, stop, speed)` pieces that cover the take, sped up between each wait's marks."""
    pieces: list[tuple[float, float, float]] = []
    cursor = 0.0
    start = None
    for mark in marks:
        if mark["kind"] == "wait_start":
            start = mark["t"]
        elif mark["kind"] == "wait_end" and start is not None:
            if start > cursor:
                pieces.append((cursor, start, 1.0))
            pieces.append((start, mark["t"], speed))
            cursor, start = mark["t"], None
    if end > cursor:
        pieces.append((cursor, end, 1.0))
    return pieces


def edit(take: Path, out: Path, intro: Path | None, outro: Path | None, music: Path | None, speed: float) -> None:
    raw = take / "raw.webm"
    marks = json.loads((take / "marks.json").read_text())["marks"]
    end = next((m["t"] for m in reversed(marks) if m["label"] == "end"), _duration(raw))
    pieces = segments(marks, min(end + 1.0, _duration(raw)), speed)

    inputs: list[str] = []
    filters: list[str] = []
    labels: list[str] = []
    norm = f"scale={SIZE}:force_original_aspect_ratio=decrease,pad={SIZE}:(ow-iw)/2:(oh-ih)/2,fps={FPS},setsar=1"
    index = 0
    if intro:
        inputs += ["-i", str(intro)]
        filters.append(f"[{index}:v]{norm},format=yuv420p[v{index}]")
        labels.append(f"[v{index}]")
        index += 1
    inputs += ["-i", str(raw)]
    raw_index = index
    index += 1
    for n, (start, stop, rate) in enumerate(pieces):
        filters.append(
            f"[{raw_index}:v]trim=start={start}:end={stop},setpts=(PTS-STARTPTS)/{rate},{norm},format=yuv420p[p{n}]"
        )
        labels.append(f"[p{n}]")
    if outro:
        inputs += ["-i", str(outro)]
        filters.append(f"[{index}:v]{norm},format=yuv420p[v{index}]")
        labels.append(f"[v{index}]")
        index += 1
    filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0[video]")
    maps = ["-map", "[video]"]
    if music:
        total = (_duration(intro) if intro else 0) + sum((b - a) / s for a, b, s in pieces)
        total += _duration(outro) if outro else 0
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        filters.append(
            f"[{index}:a]atrim=0:{total:.2f},afade=t=in:d=1.5,afade=t=out:st={max(total - 3, 0):.2f}:d=3,"
            f"volume=0.55[audio]"
        )
        maps += ["-map", "[audio]"]
    command = ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filters), *maps]
    command += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    if music:
        command += ["-c:a", "aac", "-b:a", "192k", "-shortest"]
    command.append(str(out))
    subprocess.run(command, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("take", type=Path, help="A folder that record.py wrote.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--intro", type=Path)
    parser.add_argument("--outro", type=Path)
    parser.add_argument("--music", type=Path)
    parser.add_argument("--speed", type=float, default=4.0)
    args = parser.parse_args()
    edit(args.take, args.out, args.intro, args.outro, args.music, args.speed)


if __name__ == "__main__":
    main()
