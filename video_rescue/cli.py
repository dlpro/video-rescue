"""Команды video-rescue."""

import argparse
import json
import sys
from pathlib import Path

from .atoms import inspect
from .media import verify
from .repair import repair


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="video-rescue", description="Восстановление записей MP4 и MOV"
    )
    cmds = root.add_subparsers(dest="command", required=True)
    for name, purpose in [
        ("analyze", "Прочитать структуру и сохранившиеся метаданные"),
        ("repair", "Восстановить копию по исправной записи"),
        ("verify", "Декодировать и проверить временные метки"),
    ]:
        sub = cmds.add_parser(name, help=purpose, description=purpose)
        sub.add_argument("file", type=Path, help="Входной файл")
        sub.add_argument("--json", action="store_true", help="Вывести отчёт JSON")
        if name == "repair":
            sub.add_argument(
                "-r",
                "--reference",
                type=Path,
                action="append",
                required=True,
                help="Исправная запись с теми же настройками. Можно указать несколько раз",
            )
            sub.add_argument(
                "-o",
                "--output",
                type=Path,
                help="Новый файл рядом с исходником или по указанному пути",
            )
            sub.add_argument("--work-dir", type=Path, help="Каталог для временных копий")
        if name == "verify":
            sub.add_argument(
                "--original", type=Path, help="Сравнить с сохранившимся индексом исходника"
            )
    return root


def display(data: dict) -> None:
    if "moov" in data:
        print(f"Размер: {data['bytes']} байт. Медиаданные: {data['media_bytes']} байт.")
        print(f"Блоков mdat: {data['mdat_count']}. Индекс moov: {data['moov']}.")
        if data["truncated_mdat"]:
            print("Блок mdat обрезан.")
        if data["fragmented"]:
            print("Фрагментированная запись. Восстановление не поддерживается.")
        if data["codec"]:
            print(f"Видео: {data['codec']}, {data['dimensions'][0]}x{data['dimensions'][1]}")
        if data["frames"]:
            print(f"По индексу: {data['frames']} кадров, {data['seconds']:.3f} с.")
        else:
            print("Число кадров и длительность по индексу определить не удалось.")
        return
    if "output" in data:
        print(f"Результат: {data['output']}")
    for stream in data["streams"]:
        print(
            f"Поток {stream['index']} ({stream.get('codec_name', '?')}): "
            f"{stream['decoded']} кадров, {stream.get('duration', '?')} с."
        )
    if data["expected_frames"]:
        print(f"Ожидалось видеокадров: {data['expected_frames']}")
    if data["timestamp_errors"] or data["missing_timestamps"]:
        print(
            f"Нарушения порядка: {data['timestamp_errors']}. Без меток: {data['missing_timestamps']}."
        )
    for issue in data["issues"]:
        print(f"Внимание: {issue}")
    if not data["issues"]:
        print("Проверки пройдены. Проверьте синхронизацию звука и полноту записи при просмотре.")


def progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "analyze":
            data = inspect(args.file).report()
        elif args.command == "verify":
            expected = inspect(args.original) if args.original else None
            data = verify(args.file, expected)
        else:
            output = args.output or args.file.with_name(args.file.stem + ".recovered.mp4")
            data = repair(args.file, args.reference, output, args.work_dir, progress)
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        display(data)
    return int(bool(data.get("issues")))
