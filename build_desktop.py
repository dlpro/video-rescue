"""Build and smoke-test a native desktop bundle on the target OS."""

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "VideoRescue"


def main():
    root = Path(__file__).resolve().parent
    output = Path(os.environ.get("BUNDLE_DIR", root / "dist")).resolve()
    output.mkdir(parents=True, exist_ok=True)
    work = output / "build"
    work.mkdir(exist_ok=True)
    args = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--onedir",
        "--name", NAME, "--distpath", str(output), "--workpath", str(work),
        "--specpath", str(work), "--log-level", "WARN", str(root / "desktop.py"),
    ]
    subprocess.run(args, cwd=root, check=True)
    folder = output / NAME
    executable = folder / (NAME + ".exe" if os.name == "nt" else NAME)
    if sys.platform == "darwin":
        folder = folder.with_suffix(".app")
        executable = folder / "Contents" / "MacOS" / NAME
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "TCL_LIBRARY", "TK_LIBRARY", "LD_LIBRARY_PATH"):
        env.pop(key, None)
    subprocess.run([str(executable), "--smoke-test"], env=env, check=True, timeout=45)
    target = output / f"{NAME}-{platform.system()}-{platform.machine()}"
    if sys.platform == "darwin":
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(folder), str(target) + ".zip"],
                       check=True)
    else:
        for doc in ("README.md", "LICENSE"):
            if (root / doc).is_file():
                shutil.copyfile(root / doc, folder / doc)
        fmt = "zip" if os.name == "nt" else "gztar"
        shutil.make_archive(str(target), fmt, root_dir=output, base_dir=folder.name)


if __name__ == "__main__":
    main()
