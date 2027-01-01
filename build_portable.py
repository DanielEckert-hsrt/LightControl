"""Build a self-contained Windows ZIP from an isolated staging directory."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def build() -> None:
    root = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp) / "dist"
        subprocess.run(
            [
                sys.executable, "-m", "PyInstaller", "--onedir", "--windowed",
                "--name", "LightControl", "--icon", str(root / "lightcontrol.ico"),
                "--add-data", f"{root / 'lightcontrol.ico'}:.",
                "--add-data", f"{root / 'ui/index.html'}:ui",
                "--add-data", f"{root / 'ui/icon.png'}:ui",
                "--collect-binaries", "cuesdk", "--copy-metadata", "cuesdk",
                "--specpath", temp, "--workpath", str(Path(temp) / "build"),
                "--distpath", str(stage), "main.py",
            ],
            cwd=root, check=True,
        )
        shutil.copy2(root / "LICENSE", stage / "LightControl")
        archive = shutil.make_archive(str(root / "dist" / "LightControl-portable"), "zip", stage)
        print(archive)


if __name__ == "__main__":
    build()
