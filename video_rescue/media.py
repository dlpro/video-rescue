"""Сканирование кадров и пакетов через ffprobe."""

import json
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from .atoms import Recording


def tool(name: str) -> str:
    executable = shutil.which(name)
    if not executable:
        raise ValueError(f"Установите {name} и добавьте его в PATH")
    return str(Path(executable).resolve())


def streams(path: Path, issues: list[str] | None = None) -> list[dict]:
    result = subprocess.run(
        [
            tool("ffprobe"),
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-show_entries",
            "stream=index,codec_type,codec_name,width,height,nb_frames,duration",
            "-of",
            "json",
            str(path.resolve()),
        ],
        check=False,
        capture_output=True,
        text=True,
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if result.returncode or (result.stderr.strip() and issues is None):
        raise ValueError(f"ffprobe: {result.stderr.strip()[:400] or 'не удалось прочитать файл'}")
    if issues is not None and result.stderr.strip():
        issues.append(result.stderr.strip()[:400])
    return [
        s
        for s in json.loads(result.stdout).get("streams", [])
        if s.get("codec_type") in ("audio", "video")
    ]


def check_rows(rows: Iterable[str], tracks: list[dict], expected: Recording | None) -> dict:
    ids = {str(s["index"]) for s in tracks}
    last = {}
    violations = Counter()
    counts = Counter()
    missing = 0
    errors = []
    for line in rows:
        kind, *pairs = line.strip().split("|")
        if kind not in ("packet", "frame"):
            if kind and len(errors) < 3:
                errors.append(line.strip()[:300])
            continue
        fields = dict(p.split("=", 1) for p in pairs if "=" in p)
        idx = fields.get("stream_index")
        if idx not in ids:
            continue
        field = "pts" if kind == "frame" else "dts"
        if kind == "frame":
            counts[idx] += 1
        raw = fields.get(field, "N/A")
        if raw == "N/A":
            missing += 1
            continue
        value = int(raw)
        key = (idx, field)
        if key in last and value <= last[key]:
            violations[f"{idx}:{field}"] += 1
        last[key] = value

    video = [s for s in tracks if s["codec_type"] == "video"]
    audio = [s for s in tracks if s["codec_type"] == "audio"]
    if not video:
        errors.append("Нет видеодорожки")
    for stream in tracks:
        i = str(stream["index"])
        stream["decoded"] = counts[i]
        if not counts[i] or (i, "dts") not in last:
            errors.append(f"Дорожка {i} не декодирована или нет DTS")
        declared = stream.get("nb_frames", "")
        if stream["codec_type"] == "video" and declared.isdigit() and int(declared) != counts[i]:
            errors.append(f"Дорожка {i}: число кадров отличается от индекса")
    if violations or missing:
        errors.append("Проверьте временные метки")
    if expected and video:
        if expected.frames and video[0]["decoded"] != expected.frames:
            errors.append("Число видеокадров отличается от исходного")
        if (
            expected.seconds
            and video[0].get("duration") not in (None, "N/A")
            and abs(float(video[0]["duration"]) - expected.seconds) > 1
        ):
            errors.append("Длительность отличается от исходной более чем на секунду")
        if len(audio) < expected.audio_tracks:
            errors.append("Отсутствуют ожидаемые аудиодорожки")
    return {
        "streams": tracks,
        "expected_frames": expected.frames if expected else None,
        "expected_seconds": expected.seconds if expected else None,
        "timestamp_errors": dict(violations),
        "missing_timestamps": missing,
        "issues": errors,
    }


def verify(path: Path, expected: Recording | None = None) -> dict:
    if not path.is_file():
        raise ValueError(f"Нет обычного файла: {path}")
    issues = []
    tracks = streams(path, issues)
    args = [
        tool("ffprobe"),
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-show_packets",
        "-show_frames",
        "-show_entries",
        "packet=stream_index,dts:frame=media_type,stream_index,pts",
        "-of",
        "compact=p=1:nk=0",
        str(path.resolve()),
    ]
    with subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as proc:
        try:
            report = check_rows(proc.stdout, tracks, expected)
        except BaseException:
            proc.kill()
            raise
        report["issues"].extend(issues)
        if proc.wait():
            report["issues"].append("ffprobe завершился с ошибкой")
    return report
