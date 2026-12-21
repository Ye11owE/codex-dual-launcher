"""Interactive, local-only configuration. Installing files does not migrate profiles."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import modes as m


def manager_files():
    chosen = {}
    path = m.STATE / 'managers.json'
    known = m.readj(path) if path.exists() else {}
    for mode, fallback in m.MANAGERS.items():
        name = fallback.name
        folder = 'Cockpit Tools' if mode == 'official' else 'CC Switch'
        candidates = [Path(known.get(mode, str(fallback))), fallback,
                      m.LOCAL / folder / name, m.LOCAL / 'Programs' / folder / name,
                      Path(os.environ['ProgramFiles']) / folder / name]
        found = next((p for p in candidates if p.is_file()), None)
        answer = input(f'{folder} 程序路径（回车采用 {found or "未找到，请填写完整路径"}）\n> ').strip().strip('"')
        exe = Path(answer) if answer else found
        m.check(exe and exe.is_absolute() and exe.is_file() and exe.name.lower() == name,
                f'请选择已安装的 {name} 文件。')
        chosen[mode] = str(exe)
    return chosen


def preflight():
    m.require_idle()
    for p in [m.CSET, m.PSET, m.OC, m.CC/'cc-switch.db']:
        m.check(p.is_file(), f'未找到 {p}。请先完成相应软件的初始化。')
    m.check(isinstance(m.readj(m.PSET), dict), 'Cockpit 配置格式不兼容。')
    m.powershell("$p=Get-AppxPackage -Name OpenAI.Codex | Where-Object { $_.PackageFamilyName -eq 'OpenAI.Codex_2p2nqsd0c76g0' }; if (!$p -or !(Test-Path -LiteralPath (Join-Path $p.InstallLocation 'app\\ChatGPT.exe'))) {exit 1}")
    if m.statefile('cc').exists():
        m.validate_relay()
    else:
        m.check(not m.RELAY.exists(), '中转目录已存在。请勿覆盖其他安装或迁移工具创建的环境。')
        m.source_card()


def configure():
    preflight()
    managers = manager_files()
    ready = (m.STATE/'ready').is_file()
    if not ready:
        print('将备份相关配置，把当前 HTTPS 直连卡和密钥写入 .codex-relay，并将 CC Switch 指向此目录。')
        print('将移除默认目录的中转覆盖，关闭 CC Switch 保留官方登录和统一历史，关闭 Cockpit 启动时恢复接管，开启切号后启动。')
        print('不更改自动切号选项。聊天和项目同步默认关闭。请先自行备份原始目录。')
    else:
        print('已完成迁移，仅更新两个管理器的程序路径。')
    if input('确认以上路径可信并继续？输入 YES 确认，其他输入取消\n> ').strip() != 'YES':
        print('已取消。'); return
    m.require_idle()
    path = m.STATE/'managers.json'
    m.put(path, m.encodej(managers), path.read_bytes() if path.exists() else None)
    if not ready:
        m.prepare()
        m.first_run(False)
    print('配置完成。请从 CodexLauncher.exe 启动。')


def history(enable):
    def confirm(message):
        print(message)
        return not enable or input('输入 SYNC 同意开启，其他输入取消\n> ').strip() == 'SYNC'
    if m.set_history(enable, confirm):
        print('已开启，下次启动时同步。' if enable else '已暂停同步，现有副本保留。')
    else:
        print('设置未更改。')


def shortcut():
    import win32com.client
    from win32com.shell import shell, shellcon
    desktop = Path(shell.SHGetFolderPath(0,shellcon.CSIDL_DESKTOPDIRECTORY,0,0))
    path = desktop/'Codex Dual Launcher.lnk'
    exe = m.ROOT.parent/'CodexLauncher.exe'
    m.check(exe.is_file(), '请先运行 install.cmd 构建程序。')
    m.check(not path.exists() and not path.is_symlink(), '同名快捷方式已存在，未覆盖。')
    link = win32com.client.Dispatch('WScript.Shell').CreateShortcut(str(path))
    link.TargetPath = str(exe)
    link.WorkingDirectory = str(m.ROOT.parent)
    link.IconLocation = str(exe)+',0'
    link.Save()
    print('桌面快捷方式已创建。')


def main():
    print('Codex Dual Launcher   /   Windows 预览版')
    print('1  检查首次迁移条件（只读）\n2  首次迁移或更新管理器路径\n3  开启对话与项目同步\n4  暂停同步\n5  创建桌面快捷方式\n6  恢复迁移前设置\n0  退出')
    action = input('请选择 > ').strip()
    if action == '0':return
    lock = m.win32event.CreateMutex(None,False,'Local\\CodexDualLauncherOperation')
    m.check(m.win32event.WaitForSingleObject(lock,0) in (0,128), '已有启动或配置操作正在进行。')
    try:
        if action == '1':
            preflight();print('基础条件通过。请在迁移时确认两个程序路径。')
        elif action == '2':configure()
        elif action in ('3','4'):history(action == '3')
        elif action == '5':shortcut()
        elif action == '6':
            m.require_idle()
            print('将恢复原线路和相关管理器设置，停用启动器。不会删除中转配置、历史和备份。')
            if input('输入 RESTORE 确认恢复 > ').strip() == 'RESTORE':
                m.restore();print('已恢复。')
        else:raise m.Stop('无效选项。')
    finally:m.win32event.ReleaseMutex(lock)


if __name__ == '__main__':
    try:main()
    except (KeyboardInterrupt, EOFError):sys.exit('已停止。若写入已开始，请先检查备份。')
    except m.Stop as exc:sys.exit(str(exc))
    except Exception as exc:sys.exit(f'操作中止（{type(exc).__name__}）。请检查软件版本和备份。原始错误可能含隐私，已隐藏。')
