import contextlib
import io
import json
import shutil
import struct
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from video_rescue.atoms import Recording, inspect
from video_rescue.cli import main
from video_rescue.media import check_rows
from video_rescue.repair import publish, reference_for


def command(*args):
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
        code = main([*map(str, args), "--json"])
    return code, json.loads(stdout.getvalue())


class RescueTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "с пробелами.mp4"

    def test_invalid_data(self):
        self.source.write_bytes(b"12345678")
        code, data = command("analyze", self.source)
        self.assertEqual(code, 2)
        self.assertIn("error", data)

    def test_large_header_and_truncated_payload(self):
        self.source.write_bytes(struct.pack(">I4sQ", 1, b"mdat", 2**34) + b"abc")
        code, report = command("analyze", self.source)
        self.assertEqual(code, 0)
        self.assertEqual(report["media_bytes"], 3)
        self.assertTrue(report["truncated_mdat"])

    def test_zero_length_mdat_swallows_embedded_box_names(self):
        self.source.write_bytes(b"\0\0\0\0mdat\0\0\0\x08moov")
        info = inspect(self.source)
        self.assertEqual(info.index, "missing")
        self.assertEqual(info.report()["media_bytes"], 8)

    def test_refuse_fragmented_and_multiple_media(self):
        for extra in [b"moof", b"mdat"]:
            with self.subTest(extra=extra):
                self.source.write_bytes(b"\0\0\0\x09mdatX\0\0\0\x08" + extra)
                code, report = command("repair", self.source, "-r", "other.mp4")
                self.assertEqual(code, 2)
                self.assertIn("mdat", report["error"])

    def test_publish_does_not_replace_existing_file(self):
        self.source.write_bytes(b"original")
        other = self.root / "result.mp4"
        other.write_bytes(b"other")
        with self.assertRaises(FileExistsError):
            publish(other, self.source)
        self.assertEqual(self.source.read_bytes(), b"original")

    def test_no_repair_in_place(self):
        self.source.write_bytes(b"original")
        code, data = command("repair", self.source, "-r", "r.mp4", "-o", self.source)
        self.assertEqual(code, 2)
        self.assertIn("Перезапись", data["error"])
        self.assertEqual(self.source.read_bytes(), b"original")

    def test_timestamps_checked_separately_per_stream(self):
        rows = [
            "packet|stream_index=0|dts=-1",
            "packet|stream_index=0|dts=0",
            "packet|stream_index=1|dts=0",
            "frame|stream_index=0|pts=1",
            "frame|stream_index=1|pts=0",
            "frame|stream_index=0|pts=0",
        ]
        tracks = [{"index": 0, "codec_type": "video"}, {"index": 1, "codec_type": "audio"}]
        report = check_rows(rows, tracks, Recording(size=0, frames=2))
        self.assertEqual(report["timestamp_errors"], {"0:pts": 1})
        self.assertTrue(report["issues"])

    def test_missing_frames_and_audio_reported(self):
        rows = ["packet|stream_index=0|dts=0", "frame|stream_index=0|pts=0"]
        report = check_rows(
            rows, [{"index": 0, "codec_type": "video"}], Recording(size=0, frames=2, audio_tracks=1)
        )
        self.assertEqual(len(report["issues"]), 2)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Нужен FFmpeg")
class VideoTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "broken.mp4"
        self.ref = self.root / "reference.mp4"
        self.out = self.root / "result.mp4"

    def generate(self, path, pattern="testsrc2", size="320x240", seconds=3):
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"{pattern}=size={size}:rate=24",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=600:sample_rate=48000",
                "-t",
                str(seconds),
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-g",
                "24",
                "-threads",
                "1",
                "-bf",
                "0",
                "-c:a",
                "aac",
                str(path),
            ],
            check=True,
        )

    def damage(self, partial=True):
        original = self.root / "original.mp4"
        self.generate(original)
        data = original.read_bytes()
        start = data.index(b"moov") - 4
        self.assertGreater(start, data.index(b"mdat"))
        # Моделируем нехватку места при записи таблиц в конце файла.
        cut = data.index(b"stsc", start) + 6
        tail = b"\0" * 4 + data[start + 4 : cut] if partial else b""
        self.source.write_bytes(data[:start] + tail)
        return original

    def test_two_references_without_source_config_are_ambiguous(self):
        self.damage(partial=False)
        self.generate(self.ref)
        second = self.root / "second.mp4"
        shutil.copyfile(self.ref, second)
        with self.assertRaisesRegex(ValueError, "один образец"):
            reference_for(self.source, inspect(self.source), [self.ref, second])

    def test_partial_index_and_original(self):
        original = self.damage()
        info = inspect(self.source)
        self.assertEqual((info.index, info.frames, info.seconds), ("incomplete", 72, 3))
        self.assertEqual(info.dimensions, (320, 240))
        self.assertIsNotNone(info.config)
        code, data = command("verify", original, "--original", self.source)
        self.assertEqual(code, 0, data)
        self.assertEqual(data["streams"][0]["decoded"], 72)

    @unittest.skipUnless(shutil.which("untrunc"), "Нужен untrunc")
    def test_repair_with_reference_selection(self):
        self.damage()
        self.generate(self.ref, seconds=4)
        wrong = self.root / "other.mp4"
        self.generate(wrong, size="256x144", seconds=1)
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        code, data = command(
            "repair",
            self.source,
            "-r",
            wrong,
            "-r",
            self.ref,
            "--work-dir",
            self.root,
            "-o",
            self.out,
        )
        self.assertEqual(code, 0, data)
        self.assertTrue(data["config_match"])
        self.assertEqual(data["reference"], str(self.ref))
        self.assertEqual(data["streams"][0]["decoded"], 72)
        self.assertGreater(data["streams"][1]["decoded"], 0)
        self.assertTrue(self.out.is_file())
        self.assertEqual({p: p.read_bytes() for p in self.root.iterdir() if p != self.out}, before)

    @unittest.skipUnless(shutil.which("untrunc"), "Нужен untrunc")
    def test_no_index_warns_about_unconfirmed_reference(self):
        self.damage(partial=False)
        self.generate(self.ref, seconds=4)
        code, data = command("repair", self.source, "-r", self.ref)
        self.assertEqual(code, 1, data)
        self.assertFalse(data["config_match"])
        self.assertTrue(self.source.with_name("broken.recovered.mp4").is_file())
