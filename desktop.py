"""Graphical front end for video-rescue."""

import os
import sys
import queue
import threading
import tkinter as tk
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from video_rescue.atoms import inspect
from video_rescue.cli import display
from video_rescue.media import verify
from video_rescue.repair import repair


def process(action, source, reference=None, output=None, progress=lambda _: None):
    if action == "analyze":
        report = inspect(source).report()
    elif action == "verify":
        report = verify(source)
    else:
        if not reference or not output:
            raise ValueError("Выберите образец и новый файл результата.")
        report = repair(source, [reference], output, None, progress)
    text = StringIO()
    with redirect_stdout(text):
        display(report)
    return text.getvalue().strip()


class App:
    def __init__(self, root):
        self.root = root
        root.title("Video Rescue")
        root.minsize(550, 460)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.source = tk.StringVar()
        self.reference = tk.StringVar()
        self.events = queue.Queue()
        self.busy = False
        frame = ttk.Frame(root, padding=20)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(9, weight=1)
        ttk.Label(frame, text="Восстановление видео", font=("TkDefaultFont", 17, "bold")).grid(
            row=0, column=0, sticky="w")
        ttk.Label(frame, text="MP4 и MOV   ·   Исходная запись не изменяется").grid(
            row=1, column=0, sticky="w", pady=(3, 14))
        self.controls = []
        for row, title, var in [(2, "Запись для анализа или восстановления", self.source),
                                (4, "Исправный образец с теми же настройками", self.reference)]:
            ttk.Label(frame, text=title).grid(row=row, column=0, sticky="w")
            entry = ttk.Entry(frame, textvariable=var, width=48)
            entry.grid(row=row + 1, column=0, sticky="ew", pady=(4, 10))
            button = ttk.Button(frame, text="Выбрать…", command=lambda v=var: self.choose(v))
            button.grid(row=row + 1, column=1, padx=(8, 0), pady=(4, 10))
            self.controls.extend((entry, button))
        actions = ttk.Frame(frame)
        actions.grid(row=6, column=0, columnspan=2, sticky="ew", pady=6)
        for action, label in [("analyze", "Анализ"), ("verify", "Проверить запись"),
                              ("repair", "Восстановить копию…")]:
            btn = ttk.Button(actions, text=label, command=lambda a=action: self.start(a))
            btn.pack(side="left", expand=True, fill="x", padx=2)
            self.controls.append(btn)
        self.bar = ttk.Progressbar(frame, mode="indeterminate")
        self.bar.grid(row=7, column=0, columnspan=2, sticky="ew", pady=8)
        ttk.Label(frame, text="Отчёт").grid(row=8, column=0, sticky="w")
        self.result = tk.Text(frame, width=56, height=10, wrap="word", padx=10, pady=8)
        self.result.grid(row=9, column=0, columnspan=2, sticky="nsew", pady=(4, 0))
        self.show("Начните с анализа. Для проверки нужен ffprobe, для восстановления "
                  "также untrunc. Образец нужен только для восстановления.")

    def show(self, text):
        self.result.configure(state="normal")
        self.result.delete("1.0", "end")
        self.result.insert("1.0", text)
        self.result.configure(state="disabled")

    def choose(self, var):
        path = filedialog.askopenfilename(title="Выберите запись")
        if path:
            var.set(path)

    def start(self, action):
        source = Path(self.source.get()).expanduser()
        if not source.is_file():
            self.show("Выберите исходный файл.")
            return
        reference = output = None
        if action == "repair":
            reference = Path(self.reference.get()).expanduser()
            if not reference.is_file() or reference.samefile(source):
                self.show("Выберите отдельный исправный образец.")
                return
            name = filedialog.asksaveasfilename(title="Новый файл результата",
                                              initialfile=source.stem + ".recovered.mp4",
                                              defaultextension=".mp4")
            if not name:
                return
            output = Path(name)
            if output.exists():
                self.show("Выберите новое имя. Существующий файл не изменён.")
                return

        def worker():
            try:
                result = process(action, source, reference, output, self.events.put)
            except Exception as exc:
                result = "Ошибка. " + str(exc)
            self.events.put((result,))

        self.busy = True
        for widget in self.controls:
            widget.state(["disabled"])
        self.show("Чтение записи…")
        self.bar.start()
        threading.Thread(target=worker).start()
        self.root.after(80, self.poll)

    def poll(self):
        while not self.events.empty():
            event = self.events.get()
            if isinstance(event, str):
                self.show(event)
                continue
            self.bar.stop()
            for widget in self.controls:
                widget.state(["!disabled"])
            self.busy = False
            self.show(event[0])
            return
        self.root.after(80, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo("Обработка", "Дождитесь завершения операции.")
        else:
            self.root.destroy()


if __name__ == "__main__":
    if sys.platform == "darwin":
        os.environ["PATH"] = os.environ.get("PATH", "/usr/bin:/bin") + ":/opt/homebrew/bin:/usr/local/bin"
    window = tk.Tk()
    App(window)
    if "--smoke-test" in sys.argv:
        window.after(300, window.destroy)
    window.mainloop()
