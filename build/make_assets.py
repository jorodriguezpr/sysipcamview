"""Generate the .ico and the Windows version resource used by PyInstaller."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtGui import QGuiApplication  # noqa: E402

from sysipcamview import APP_NAME, DEVELOPER, __version__  # noqa: E402
from sysipcamview.views import make_icon  # noqa: E402

app = QGuiApplication([])
out = os.path.join(ROOT, "build")
icon = make_icon()
# multi-size .ico: write the largest; Windows scales down well from 256
ok = icon.pixmap(256, 256).save(os.path.join(out, "SysIPCamView.ico"), "ICO")
print("icon:", ok)

v = tuple(int(x) for x in __version__.split(".")) + (0,)
info = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{DEVELOPER["name"]}'),
      StringStruct('FileDescription', '{APP_NAME} - RTSP/ONVIF IP camera viewer'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', '{APP_NAME}'),
      StringStruct('LegalCopyright', 'Copyright 2026 {DEVELOPER["name"]} - Apache License 2.0'),
      StringStruct('OriginalFilename', '{APP_NAME}.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
with open(os.path.join(out, "version_info.txt"), "w", encoding="utf-8") as f:
    f.write(info)
print("version info written")
