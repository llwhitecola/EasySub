"""打包单文件 exe，本机和 GitHub Actions 用的是同一份命令。

    python tools/build_exe.py 1.8.0      ->  dist/EasySubStudio-v1.8.0.exe
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HIDDEN = ["core.lyrics_fx", "core.media_ai", "core.sup_export", "core.translation_memory", "faster_whisper", "ctranslate2", "onnxruntime", "httpx", "PIL.Image", "cv2"]
COLLECT_ALL = ["webview", "pythonnet", "clr_loader", "imagequant"]
EXCLUDE = ["av", "cryptography", "hf_xet", "PIL._avif"]


def main() -> int:
    version = sys.argv[1].removeprefix("v") if len(sys.argv) == 2 else ""
    if not re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?", version):
        print("用法：python tools/build_exe.py 1.8.0", file=sys.stderr)
        return 2

    # PyInstaller only warns about a missing hidden import and then ships a broken exe.
    sys.path.insert(0, str(ROOT))
    missing = [m for m in HIDDEN + COLLECT_ALL if importlib.util.find_spec(m) is None]
    if missing:
        print(f"缺少依赖：{', '.join(missing)}，请先 pip install -r requirements-build.txt", file=sys.stderr)
        return 1

    # Check that this faster-whisper version can still import without bundled PyAV.
    # Do it in an isolated process so the stub cannot affect packaging itself.
    subprocess.run([
        sys.executable, "-c",
        "import sys, types; sys.modules['av'] = types.ModuleType('av'); from faster_whisper import WhisperModel",
    ], check=True, timeout=60)

    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    stamp = work / "version.txt"
    stamp.write_text(version, encoding="utf-8")

    numbers = tuple(map(int, version.split("-")[0].split("."))) + (0,)
    resource = work / "windows-version.txt"
    resource.write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, fileType=1),
  kids=[StringFileInfo([StringTable('080404B0', [
    StringStruct('ProductName', 'EasySub Studio'),
    StringStruct('FileDescription', 'EasySub Studio'),
    StringStruct('FileVersion', '{version}'),
    StringStruct('ProductVersion', '{version}')
  ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])])""", encoding="utf-8"
    )

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--noconsole"]
    cmd += ["--version-file", str(resource)]
    cmd += ["--name", f"EasySubStudio-v{version}", "--icon", str(ROOT / "icon.ico")]
    cmd += ["--distpath", str(ROOT / "dist"), "--workpath", str(work), "--specpath", str(work)]
    cmd += ["--add-data", f"{ROOT / 'ui'};ui", "--add-data", f"{stamp};."]
    opencv = Path(importlib.util.find_spec("cv2").origin).parent
    licenses = sorted(opencv.glob("LICENSE*.txt"))
    if not licenses:
        raise SystemExit("未找到 OpenCV 许可文件，请检查依赖版本")
    for license_file in licenses:
        cmd += ["--add-data", f"{license_file};licenses/OpenCV"]
    cmd += ["--collect-data", "faster_whisper"]
    for name in COLLECT_ALL:
        cmd += ["--collect-all", name]
    for name in HIDDEN:
        cmd += ["--hidden-import", name]
    for name in EXCLUDE:
        cmd += ["--exclude-module", name]
    subprocess.run([*cmd, str(ROOT / "app.py")], cwd=ROOT, check=True)

    exe = ROOT / "dist" / f"EasySubStudio-v{version}.exe"
    print(f"{exe}  {exe.stat().st_size / 1048576:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
