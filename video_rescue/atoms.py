"""Чтение структуры ISO BMFF без загрузки медиаданных в память."""

import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO


@dataclass(frozen=True)
class Box:
    tag: bytes
    start: int
    end: int
    incomplete: bool = False
    to_eof: bool = False


def read_at(f: BinaryIO, offset: int, length: int) -> bytes:
    f.seek(offset)
    data = f.read(length)
    if len(data) != length:
        raise ValueError("Файл изменился или закончился раньше ожидаемого")
    return data


def boxes(f: BinaryIO, start: int, end: int) -> Iterator[Box]:
    """Ограничиваем чтение родителем, даже если запись оборвалась посреди бокса."""
    while start + 8 <= end:
        size, tag = struct.unpack(">I4s", read_at(f, start, 8))
        header = 8
        if size == 1:
            if start + 16 > end:
                return
            (size,) = struct.unpack(">Q", read_at(f, start + 8, 8))
            header = 16
            if not size:
                return
        stop = start + size if size else end
        if stop < start + header:
            return
        yield Box(tag, start + header, min(stop, end), stop > end, not size)
        start = stop


def child(f: BinaryIO, parent: Box, name: bytes, skip: int = 0) -> Box | None:
    return next((b for b in boxes(f, parent.start + skip, parent.end) if b.tag == name), None)


def timing(f: BinaryIO, stts: Box, scale: int) -> tuple[int, float] | None:
    if stts.incomplete or not scale or stts.start + 8 > stts.end:
        return None
    (n,) = struct.unpack(">I", read_at(f, stts.start + 4, 4))
    if stts.start + 8 + 8 * n != stts.end:
        return None
    count = ticks = 0
    for i in range(0, n, 8192):
        data = read_at(f, stts.start + 8 + 8 * i, 8 * min(8192, n - i))
        for samples, delta in struct.iter_unpack(">II", data):
            count += samples
            ticks += samples * delta
    return (count, ticks / scale) if count and ticks else None


CONFIG = {b"avc1": b"avcC", b"avc3": b"avcC", b"hev1": b"hvcC", b"hvc1": b"hvcC"}


@dataclass
class Recording:
    size: int
    media: list[Box] = field(default_factory=list)
    index: str = "missing"
    fragmented: bool = False
    video_tracks: int = 0
    audio_tracks: int = 0
    codec: str | None = None
    dimensions: tuple[int, int] | None = None
    config: bytes | None = None
    frames: int | None = None
    seconds: float | None = None

    def report(self) -> dict:
        return {
            "bytes": self.size,
            "mdat_count": len(self.media),
            "media_bytes": sum(m.end - m.start for m in self.media),
            "truncated_mdat": any(m.incomplete for m in self.media),
            "moov": self.index,
            "fragmented": self.fragmented,
            "video_tracks_found": self.video_tracks,
            "audio_tracks_found": self.audio_tracks,
            "codec": self.codec,
            "dimensions": self.dimensions,
            "frames": self.frames,
            "seconds": self.seconds,
        }


def video_details(f: BinaryIO, mdia: Box, info: Recording) -> None:
    minf = child(f, mdia, b"minf")
    stbl = minf and child(f, minf, b"stbl")
    if not stbl:
        return
    desc = child(f, stbl, b"stsd")
    if desc:
        entry = next(boxes(f, desc.start + 8, desc.end), None)
        if entry and entry.start + 78 <= entry.end:
            info.codec = entry.tag.decode("ascii", "replace")
            info.dimensions = struct.unpack(">HH", read_at(f, entry.start + 24, 4))
            if entry.tag in CONFIG:
                cfg = child(f, entry, CONFIG[entry.tag], 78)
                if cfg and not cfg.incomplete and 0 < cfg.end - cfg.start <= 65536:
                    info.config = read_at(f, cfg.start, cfg.end - cfg.start)
    mdhd = child(f, mdia, b"mdhd")
    stts = child(f, stbl, b"stts")
    if mdhd and stts and mdhd.start < mdhd.end:
        version = read_at(f, mdhd.start, 1)[0]
        offset = mdhd.start + (20 if version == 1 else 12)
        if version in (0, 1) and offset + 4 <= mdhd.end:
            (scale,) = struct.unpack(">I", read_at(f, offset, 4))
            times = timing(f, stts, scale)
            if times:
                info.frames, info.seconds = times


def inspect(path: Path) -> Recording:
    if not path.is_file():
        raise ValueError(f"Нет обычного файла: {path}")
    info = Recording(path.stat().st_size)
    with path.open("rb") as f:
        for box in boxes(f, 0, info.size):
            if box.tag == b"mdat":
                if len(info.media) >= 1024:
                    raise ValueError("Слишком много блоков mdat")
                info.media.append(box)
            elif box.tag == b"moof":
                info.fragmented = True
            elif box.tag == b"moov":
                info.index = "incomplete" if box.incomplete or box.to_eof else "present"
                for track in boxes(f, box.start, box.end):
                    if track.tag == b"mvex":
                        info.fragmented = True
                    if track.tag != b"trak":
                        continue
                    mdia = child(f, track, b"mdia")
                    hdlr = mdia and child(f, mdia, b"hdlr")
                    if not hdlr or hdlr.start + 12 > hdlr.end:
                        continue
                    kind = read_at(f, hdlr.start + 8, 4)
                    if kind == b"vide":
                        info.video_tracks += 1
                        if info.video_tracks == 1:
                            video_details(f, mdia, info)
                    elif kind == b"soun":
                        info.audio_tracks += 1
    if not info.media and info.index == "missing":
        raise ValueError("Не найдены mdat и moov. Проверьте формат файла")
    return info
