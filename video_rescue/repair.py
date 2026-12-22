"""Подбор образца, восстановление в отдельном каталоге и проверка результата."""

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .atoms import Recording, inspect
from .media import streams, tool, verify


def reference_for(source: Path, info: Recording, refs: list[Path]) -> tuple[Path, Recording]:
    """При потере описания кодека образец можно выбрать только явным указанием."""
    candidates = []
    for path in refs:
        if not path.is_file() or path.samefile(source):
            raise ValueError(f"Нужна отдельная исправная запись: {path}")
        try:
            ref = inspect(path)
        except ValueError:
            continue
        if ref.index != "present" or ref.fragmented or ref.video_tracks != 1 or not ref.config:
            continue
        if info.dimensions and info.dimensions != ref.dimensions:
            continue
        if info.codec and info.codec != ref.codec:
            continue
        if info.audio_tracks and info.audio_tracks != ref.audio_tracks:
            continue
        if info.config and info.config != ref.config:
            continue
        candidates.append((path, ref))
    if not candidates:
        raise ValueError("Нет совместимого образца. Проверьте кодек, разрешение и настройки записи")
    if not info.config and len(candidates) > 1:
        raise ValueError("В исходнике нет конфигурации кодека. Укажите один образец вручную")
    tool("ffprobe")
    for path, ref in candidates:
        try:
            tracks = streams(path)
        except ValueError:
            continue
        if any(s["codec_type"] == "video" for s in tracks):
            return path, ref
    raise ValueError("ffprobe не нашёл читаемых образцов с видео")


def copy_prefix(source: Path, dest: Path, length: int) -> None:
    with source.open("rb") as src, dest.open("xb") as dst:
        while length:
            data = src.read(min(4 * 1024 * 1024, length))
            if not data:
                raise ValueError("Не удалось дочитать исходную запись")
            dst.write(data)
            length -= len(data)


def publish(candidate: Path, output: Path) -> None:
    # O_EXCL защищает существующий файл даже при одновременном запуске двух процессов.
    with candidate.open("rb") as src:
        fd = os.open(
            output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
        )
        try:
            with os.fdopen(fd, "wb") as dst:
                shutil.copyfileobj(src, dst, 4 * 1024 * 1024)
        except BaseException:
            output.unlink(missing_ok=True)
            raise


def repair(
    source: Path,
    refs: list[Path],
    output: Path,
    work_dir: Path | None,
    progress: Callable[[str], None],
) -> dict:
    if os.path.lexists(output) or not output.parent.is_dir():
        raise ValueError("Выберите новый путь в существующей папке. Перезапись запрещена")
    if output.suffix.lower() not in (".mp4", ".mov", ".m4v"):
        raise ValueError("Расширение результата должно быть mp4, mov или m4v")
    info = inspect(source)
    if info.fragmented or len(info.media) != 1 or info.video_tracks > 1:
        raise ValueError("Нужна нефрагментированная запись с одним mdat и одной видеодорожкой")
    media = info.media[0]
    if media.start == media.end:
        raise ValueError("Блок mdat пуст")
    executable = tool("untrunc")
    ref, meta = reference_for(source, info, refs)
    progress(f"Образец: {ref.name}. Копирую данные во временный каталог.")
    with TemporaryDirectory(dir=work_dir, prefix="video-rescue-") as tmp:
        work = Path(tmp).resolve()
        need = media.end * 2 + ref.stat().st_size
        if work.stat().st_dev == output.parent.stat().st_dev:
            need += media.end
        elif shutil.disk_usage(output.parent).free < media.end:
            raise ValueError("Мало места для результата. Укажите -o на другом диске")
        if shutil.disk_usage(work).free < need:
            raise ValueError("Мало места для временных копий. Укажите --work-dir на другом диске")
        # Не передаём внешней программе исходные файлы или частично записанный индекс в конце.
        copy_prefix(source, work / "input.mp4", media.end)
        shutil.copyfile(ref, work / "reference.mp4")
        candidate = work / "result.mp4"
        progress("Восстанавливаю индекс через untrunc.")
        with (work / "repair.log").open("w+b") as log:
            proc = subprocess.run(
                [executable, "-n", "-dst", candidate.name, "reference.mp4", "input.mp4"],
                check=False,
                cwd=work,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            log.seek(max(0, log.tell() - 1500))
            tail = log.read().decode(errors="replace")
        if (
            proc.returncode
            or not candidate.is_file()
            or candidate.is_symlink()
            or candidate.stat().st_size == 0
        ):
            raise ValueError(f"untrunc не создал результат. {tail}")
        progress("Проверяю декодирование и временные метки.")
        report = verify(candidate, replace(info, audio_tracks=meta.audio_tracks))
        if not any(s["codec_type"] == "video" and s["decoded"] for s in report["streams"]):
            raise ValueError("Нет декодируемых видеокадров")
        if "premature end" in tail.lower():
            report["issues"].append("untrunc остановился до конца записи. Проверьте длительность")
        if not info.config:
            report["issues"].append(
                "Конфигурация исходника утрачена. Совместимость образца не подтверждена"
            )
        if media.incomplete:
            report["issues"].append("Блок mdat обрезан. Возможно, восстановлена лишь часть записи")
        publish(candidate, output)
    return {
        "output": str(output),
        "reference": str(ref),
        "config_match": bool(info.config),
        "untrunc_tail": tail.strip(),
        **report,
    }
