#!/usr/bin/env python3
"""Build the Binance USDⓈ-M plugin packages into dist/."""
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIST = HERE / "dist"


def manifest(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def write_zip(path, files):
    DIST.mkdir(exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files:
            if isinstance(data, Path):
                archive.write(data, name)
            else:
                archive.writestr(name, data)
    print(f"{path.relative_to(HERE)} sha256 {hashlib.sha256(path.read_bytes()).hexdigest()}")


def dev():
    data = manifest("opentrader-plugin.dev.json")
    write_zip(DIST / "binance-usdm-dev.zip", [("opentrader-plugin.json", json.dumps(data, indent=2))])


def release():
    data = manifest("opentrader-plugin.json")
    entry = data["runtime"]["entry"]
    name = Path(entry).stem
    work = HERE / "build"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--clean", "--name", name,
        "--distpath", str(work / "bin"), "--workpath", str(work / "tmp"),
        "--specpath", str(work), str(HERE / "plugin.py")
    ], check=True)
    executable = work / "bin" / Path(entry).name
    if not executable.exists():
        sys.exit(f"{executable} was not built for {sys.platform}")
    write_zip(DIST / f'{data["id"]}-{data["version"]}.zip', [
        ("opentrader-plugin.json", json.dumps(data, indent=2)), (entry, executable)
    ])
    shutil.rmtree(work / "tmp", ignore_errors=True)


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "dev":
        dev()
    elif command == "release":
        release()
    else:
        sys.exit("Usage: python build.py [dev|release]")
