"""Executed with the registered AppX package identity. Never fall back to another home."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys


def package_value(method):
    buf=ctypes.create_unicode_buffer(4096)
    length=ctypes.c_ulong(len(buf))
    if getattr(ctypes.windll.kernel32,method)(ctypes.byref(length),buf):raise RuntimeError
    return buf.value


def start():
    mode=sys.argv[1]
    if mode not in ('official','relay','probe'):raise ValueError
    if package_value('GetCurrentPackageFamilyName')!='OpenAI.Codex_2p2nqsd0c76g0':raise RuntimeError
    app=Path(package_value('GetCurrentPackagePath'))/'app'
    exe=app/'ChatGPT.exe'
    if not exe.is_file():exe=app/'Codex.exe'
    if not exe.is_file():raise FileNotFoundError
    home=Path.home();relay=home/'.codex-relay';ui=relay/'desktop-data'
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('CODEX_','OPENAI_','CHATGPT_BASE_URL','MODE_'))}
    args=[str(exe)]
    if mode=='probe':
        Path(__file__).with_suffix('.verified').write_text('package OK',encoding='ascii');return
    if mode=='relay':
        if not ui.is_dir() or ui.resolve()!=ui or relay.resolve()!=relay:raise RuntimeError
        env['CODEX_HOME']=str(relay);env['CODEX_ELECTRON_USER_DATA_PATH']=str(ui)
        args.append('--user-data-dir='+str(ui))
    subprocess.Popen(args,env=env,cwd=app)

if __name__=='__main__':
    try:start()
    except Exception:
        ctypes.windll.user32.MessageBoxW(0,'桌面应用包或目录无法确认，未启动。','Codex 双环境',16)
