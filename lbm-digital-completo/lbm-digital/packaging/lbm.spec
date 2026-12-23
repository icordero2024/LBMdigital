# PyInstaller: ejecutar desde la carpeta del proyecto:  pyinstaller packaging\lbm.spec --noconfirm
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [("app/templates", "app/templates"), ("app/static", "app/static"), ("app/migrations", "app/migrations")]
datas += collect_data_files("tzdata")
hidden = collect_submodules("keyring.backends") + ["waitress", "tzdata"]

a = Analysis(["../run_lbm.py"], pathex=[".."], datas=[(f"../{s}", d) for s, d in datas[:3]] + datas[3:],
             hiddenimports=hidden, excludes=["tkinter", "pytest"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="LBM digital", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="LBM digital")
