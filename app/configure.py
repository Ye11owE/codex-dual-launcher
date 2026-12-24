"""Local setup API for the WPF window. Discovery never starts a candidate."""
import json
import os
from pathlib import Path
import re
import sys
import winreg

sys.path.insert(0, str(Path(__file__).resolve().parent))
import modes as m

LABELS = {'official': 'Cockpit Tools', 'relay': 'CC Switch'}


def local_file(path, name):
    # Don't probe UNC shares supplied by uninstall entries or shortcuts.
    try:
        return (path.is_absolute() and len(path.drive)==2 and
                path.name.lower()==name.lower() and
                m.ctypes.windll.kernel32.GetDriveTypeW(path.anchor)==3 and path.is_file())
    except (ValueError, OSError):
        return False


def reg_string(key, field):
    try:
        value, kind = winreg.QueryValueEx(key, field)
        if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            return os.path.expandvars(value.strip())
    except OSError:
        pass
    return ''


def registered():
    root = r'Software\Microsoft\Windows\CurrentVersion'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for arch in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            access = winreg.KEY_READ | arch
            for mode, exe in m.MANAGERS.items():
                try:
                    with winreg.OpenKey(hive, root+'\\App Paths\\'+exe.name, 0, access) as key:
                        yield mode, Path(reg_string(key, '').strip('"'))
                except OSError:
                    pass
            try:
                with winreg.OpenKey(hive, root+r'\Uninstall', 0, access) as parent:
                    for index in range(winreg.QueryInfoKey(parent)[0]):
                        try:
                            with winreg.OpenKey(parent, winreg.EnumKey(parent,index), 0, access) as key:
                                label = re.sub('[^a-z0-9]', '', reg_string(key,'DisplayName').lower())
                                for mode, title in LABELS.items():
                                    if not label.startswith(title.lower().replace(' ','')):
                                        continue
                                    folder = reg_string(key,'InstallLocation').strip('"')
                                    icon = re.sub(r',\s*-?\d+$','',reg_string(key,'DisplayIcon')).strip('"')
                                    if folder:yield mode, Path(folder)/m.MANAGERS[mode].name
                                    if icon:yield mode, Path(icon)
                        except OSError:
                            pass
            except OSError:
                pass


def shortcuts():
    import win32com.client
    from win32com.shell import shell, shellcon
    try:
        wsh=win32com.client.Dispatch('WScript.Shell')
        for folder in (shellcon.CSIDL_DESKTOPDIRECTORY, shellcon.CSIDL_COMMON_DESKTOPDIRECTORY,
                       shellcon.CSIDL_PROGRAMS, shellcon.CSIDL_COMMON_PROGRAMS):
            root=Path(shell.SHGetFolderPath(0,folder,0,0))
            if len(root.drive)!=2 or m.ctypes.windll.kernel32.GetDriveTypeW(root.anchor)!=3:continue
            for mode,title in LABELS.items():
                for label in (title,title.replace(' ','-'),title.replace(' ','')):
                    for file in (root/(label+'.lnk'), root/label/(label+'.lnk')):
                        if file.is_file():
                            yield mode,Path(wsh.CreateShortcut(str(file)).TargetPath)
    except (OSError, m.pywintypes.error, m.pywintypes.com_error):
        pass


def fixed_roots():
    # Portable installations often have no registry entry. Check a bounded
    # set of locations only, avoiding full-disk recursion or network shares.
    for drive in os.listdrives():
        if m.ctypes.windll.kernel32.GetDriveTypeW(drive)==3:
            root=Path(drive)
            yield from (root,root/'Apps',root/'Programs',root/'Program Files',root/'Program Files (x86)')


def discover():
    found={k:{} for k in LABELS}
    def add(mode, path, origin):
        choices=found[mode]
        if path not in choices and local_file(path,m.MANAGERS[mode].name):
            choices[path]=origin
    saved=m.STATE/'managers.json'
    m.safe_path(m.STATE); m.safe_path(saved)
    if saved.is_file():
        try:
            known=m.readj(saved)
            for key in LABELS:add(key,Path(known.get(key,'')),'已保存')
        except (ValueError,TypeError,AttributeError,OSError):
            pass
    for proc in m.psutil.process_iter(['name']):
        for key,exe in m.MANAGERS.items():
            if (proc.info['name'] or '').lower()==exe.name.lower():
                try:add(key,Path(proc.exe()),'运行中的程序')
                except m.SCAN_ERRORS:pass
    for key,path in registered():add(key,path,'Windows 安装记录')
    for key,exe in m.MANAGERS.items():
        add(key,exe,'常用目录')
        for root in (m.LOCAL,m.LOCAL/'Programs',*(Path(os.environ[n]) for n in
                     ('ProgramFiles','ProgramFiles(x86)') if n in os.environ)):
            for folder in (LABELS[key],exe.stem):
                add(key,root/folder/exe.name,'常用目录')
    for key,path in shortcuts():add(key,path,'快捷方式')
    for root in fixed_roots():
        for key,exe in m.MANAGERS.items():
            for folder in (LABELS[key],exe.stem,LABELS[key].replace(' ','')):
                add(key,root/folder/exe.name,'本地磁盘')
    return {k:[{'path':str(p),'origin':origin} for p,origin in v.items()] for k,v in found.items()}


def validate_paths(data):
    result={}
    for mode,exe in m.MANAGERS.items():
        path=Path(data.get(mode,'').strip().strip('"'))
        m.check(local_file(path,exe.name),f'请选择本机已安装的 {exe.name} 文件。')
        result[mode]=str(path)
    return result


def preflight():
    m.require_idle()
    for p in [m.CSET,m.PSET,m.OC,m.CC/'cc-switch.db']:
        m.check(p.is_file(),f'未找到 {p.parent.name}\\{p.name}。请先打开对应程序完成初始化。')
    m.check(isinstance(m.readj(m.PSET),dict),'Cockpit 配置格式不兼容。')
    m.powershell(r"""$p=Get-AppxPackage -Name OpenAI.Codex | Where-Object { $_.PackageFamilyName -eq 'OpenAI.Codex_2p2nqsd0c76g0' } | Select-Object -First 1
if (!$p) {exit 1}
$base=Join-Path $p.InstallLocation 'app'
if (!(Test-Path -LiteralPath (Join-Path $base 'ChatGPT.exe')) -and !(Test-Path -LiteralPath (Join-Path $base 'Codex.exe'))) {exit 1}""")
    if m.statefile('cc').exists():
        m.validate_relay()
    else:
        m.check(not m.RELAY.exists(),'中转目录已存在。请勿覆盖其他安装或迁移工具创建的环境。')
        m.source_card()


def configure(data,apply):
    managers=validate_paths(data)
    ready=(m.STATE/'ready').is_file()
    m.check(data.get('ready') is ready,'配置状态已变化，请重新打开设置。')
    if ready:m.require_idle()
    else:preflight()
    if not apply:return {'checked':True}
    m.check(data.get('confirm') is True,'请先确认所选路径与配置变更。')
    m.require_idle()
    path=m.STATE/'managers.json'
    m.put(path,m.encodej(managers),path.read_bytes() if path.exists() else None)
    if not ready:
        m.prepare()
        m.first_run(False)
    return {'done':True}


def shortcut():
    import win32com.client
    from win32com.shell import shell, shellcon
    desktop=Path(shell.SHGetFolderPath(0,shellcon.CSIDL_DESKTOPDIRECTORY,0,0))
    path=desktop/'Codex Dual Launcher.lnk'
    exe=m.ROOT.parent/'CodexLauncher.exe'
    m.check(exe.is_file(),'找不到启动器，请检查安装目录。')
    m.check(not path.exists() and not path.is_symlink(),'桌面已存在同名快捷方式，未覆盖。')
    link=win32com.client.Dispatch('WScript.Shell').CreateShortcut(str(path))
    link.TargetPath=str(exe)
    link.WorkingDirectory=str(exe.parent)
    link.IconLocation=str(exe)+',0'
    link.Save()


def handle(action,data):
    if action=='discover':return discover()
    lock=m.win32event.CreateMutex(None,False,'Local\\CodexDualLauncherOperation')
    m.check(m.win32event.WaitForSingleObject(lock,0) in (0,128),'已有启动或配置操作正在进行。')
    try:
        if action in ('check','apply'):return configure(data,action=='apply')
        if action=='shortcut':shortcut()
        elif action=='restore':
            m.check(data.get('confirm') is True,'恢复已取消。')
            m.restore()
        else:raise m.Stop('未知的设置操作。')
        return {'done':True}
    finally:m.win32event.ReleaseMutex(lock)


if __name__=='__main__':
    try:
        print(json.dumps(handle(sys.argv[1],json.loads(sys.stdin.buffer.readline(65536)))))
    except Exception as exc:
        text=str(exc) if isinstance(exc,m.Stop) else f'设置未完成（{type(exc).__name__}）。请检查文件权限和软件版本。'
        print(json.dumps({'error':text}))
        sys.exit(1)
