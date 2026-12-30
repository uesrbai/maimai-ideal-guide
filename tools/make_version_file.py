"""生成 PyInstaller 的 Windows 版本信息文件（产品名、版本号写进 maiig-setup.exe 的“属性 → 详细信息”）。
SignPath 开源签名要求：产品名 = 项目名，同一次构建里版本号一致。"""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
v = re.search(r"__version__\s*=\s*'([^']+)'", open(os.path.join(ROOT, 'maimai_rectify', '__init__.py'), encoding='utf-8').read()).group(1)
nums = [int(x) for x in re.findall(r'\d+', v)[:4]] + [0] * 4
t = tuple(nums[:4])
out = sys.argv[1] if len(sys.argv) > 1 else 'version_info.txt'
open(out, 'w', encoding='utf-8').write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'maimai-ideal-guide contributors'),
      StringStruct('FileDescription', 'maimai-ideal-guide installer and launcher (maiig)'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', 'maiig-setup'),
      StringStruct('LegalCopyright', 'AGPL-3.0-only'),
      StringStruct('OriginalFilename', 'maiig-setup.exe'),
      StringStruct('ProductName', 'maimai-ideal-guide'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")
print(v)
