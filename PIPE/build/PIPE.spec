# -*- mode: python ; coding: utf-8 -*-

from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata

root = Path(SPECPATH).parent
packages = ("numpy", "opencv-python-headless", "Pillow", "pyvips", "pyvips-binary",
            "psutil", "onnxruntime", "nvidia-ml-py", "cffi")
binaries = collect_dynamic_libs("onnxruntime")
data = []
for package in packages:
    try:
        metadata = distribution(package)
    except PackageNotFoundError:
        continue
    data += copy_metadata(package)
    if package == "pyvips-binary":
        binaries += [(str(metadata.locate_file(item)), ".") for item in metadata.files
                     if str(item).lower().endswith(".dll")]

analysis = Analysis([str(root / "pipe_main.py")], pathex=[str(root)], binaries=binaries,
                    datas=data, excludes=["pytest", "tkinter"])
archive = PYZ(analysis.pure)
engine = EXE(archive, analysis.scripts, [], exclude_binaries=True, name="PIPE",
             console=True, upx=False)
release = COLLECT(engine, analysis.binaries, analysis.datas, name="PIPE", upx=False)
