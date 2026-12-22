import shutil
import struct
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop import App, process


class WindowTest(unittest.TestCase):
    @unittest.skipUnless(all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe", "untrunc")),
                         "FFmpeg and untrunc required")
    def test_restore_and_verify(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            sample = folder / "Образец 1.mp4"
            broken = folder / "Обрыв 1.mp4"
            result = folder / "Новая копия.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=320x240:rate=24", "-f", "lavfi", "-i",
                            "sine=frequency=600:sample_rate=48000", "-t", "3", "-c:v",
                            "libx264", "-g", "24", "-threads", "1", "-bf", "0", "-c:a",
                            "aac", str(sample)], check=True)
            data = sample.read_bytes()
            start = data.index(b"moov") - 4
            broken.write_bytes(data[:start] + bytes(4) + data[start + 4:data.index(b"stsc") + 6])
            before = broken.read_bytes()
            self.assertIn("72", process("analyze", broken))
            self.assertIn(str(result), process("repair", broken, sample, result))
            self.assertIn("72", process("verify", result))
            self.assertEqual(broken.read_bytes(), before)
            self.assertEqual(sample.read_bytes(), data)

    def test_analyze_and_protect_original(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        app = App(root)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Запись 1.mp4"
            data = struct.pack(">I4s", 12, b"mdat") + b"abcd"
            path.write_bytes(data)
            app.source.set(str(path))
            app.start("analyze")
            deadline = time.monotonic() + 10
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            self.assertFalse(app.busy)
            self.assertIn("Блоков mdat: 1", app.result.get("1.0", "end"))
            ref = path.with_name("sample.mov")
            ref.write_bytes(data)
            app.reference.set(str(ref))
            with patch("desktop.filedialog.asksaveasfilename", return_value=str(path)):
                app.start("repair")
            self.assertIn("не изменён", app.result.get("1.0", "end"))
            self.assertEqual(path.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
