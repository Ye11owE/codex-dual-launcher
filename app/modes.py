"""Isolated Codex profiles with offline conversation sync and a native launcher."""
import ctypes
import importlib.util
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
from urllib.parse import urlsplit

import psutil
import tomlkit
import win32crypt
import win32event
import win32gui
import win32process
import win32ts
import pywintypes

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
LOCAL = Path(os.environ['LOCALAPPDATA'])
STATE = LOCAL / 'CodexDualLauncher'
OFF = HOME / '.codex'
RELAY = HOME / '.codex-relay'
UI = RELAY / 'desktop-data'
CC = HOME / '.cc-switch'
# Cockpit supports a relocated data directory via a Windows junction.
CP = (HOME / '.cockpit_tools').resolve()
CSET = CC / 'settings.json'
PSET = CP / 'config.json'
OC = OFF / 'config.toml'
RC = RELAY / 'config.toml'
CAT = 'cc-switch-model-catalog.json'
MANAGERS = {'official': LOCAL / 'Cockpit Tools/cockpit-tools.exe', 'relay': LOCAL / 'Programs/CC Switch/cc-switch.exe'}
TITLES = {'official': '官方订阅', 'relay': '第三方中转'}
CC_FIELDS = ('codexConfigDir','preserveCodexOfficialAuthOnSwitch','unifyCodexSessionHistory')
CP_FIELDS = ('codex_auto_restore_takeover_on_launch','codex_launch_on_switch','codex_auto_switch_enabled',
             'codex_auto_switch_while_running','codex_auto_switch_primary_threshold',
             'codex_auto_switch_secondary_threshold','codex_auto_switch_account_scope_mode',
             'codex_auto_switch_selected_account_ids')
PS = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'

class Stop(Exception): pass

def check(ok, msg):
    if not ok: raise Stop(msg)

def box(text, flags=64):
    return ctypes.windll.user32.MessageBoxW(0, text, 'Codex  ·  双环境', flags | 0x10000)

def readj(p): return json.loads(p.read_text('utf-8-sig'))
def encodej(obj): return (json.dumps(obj, ensure_ascii=False, indent=2)+'\n').encode()
def readt(p): return tomllib.loads(p.read_text('utf-8-sig'))

def safe_path(p):
    check(not p.is_symlink() and not p.is_junction() and p.resolve()==p.absolute(),
          f'检测到重定向路径：{p.name}。已停止。')
    if p.is_file(): check(p.stat().st_nlink == 1, f'{p.name} 存在硬链接，已停止。')

def guard():
    for other in (OFF, RELAY, CC, STATE):
        check(not (CP.is_relative_to(other) or other.is_relative_to(CP)),
              'Cockpit 数据目录与其他环境重叠，已停止。')
    for p in (STATE, RELAY, OFF, CC, CP, UI, CSET, PSET, OC, RC, RELAY/CAT, OFF/CAT, RELAY/'auth.json',
              STATE/'managers.json', CC/'cc-switch.db', SYNC_DIR, SYNC_DIR/'enabled', SYNC_DIR/'history.json',
              SYNC_DIR/'sync-pending.json', STATE/'ready', STATE/'restored'):
        safe_path(p)
    check(RELAY.resolve()!=OFF.resolve(), '两个目录指向同一位置。')

def put(path, content, before):
    safe_path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
        tmp=Path(temp.name)
        temp.write(content); temp.flush(); os.fsync(temp.fileno())
    try:
        if before is None:
            check(not path.exists(),f'{path.name} 已存在，不覆盖。')
            tmp.rename(path)  # Windows rename fails if the destination exists.
        else:
            check(path.read_bytes()==before, f'{path.name} 正在被其他程序修改，已停止。')
            os.replace(tmp,path)
    finally: tmp.unlink(missing_ok=True)

def statefile(label): return STATE/(label+'.dpapi')

def save(label, obj):
    data=win32crypt.CryptProtectData(encodej(obj),'Codex Modes',None,None,None,1)
    put(statefile(label),data,None)
    check(load(label)==obj,'本地加密备份验证失败。')

def load(label):
    p=statefile(label);safe_path(p)
    return json.loads(win32crypt.CryptUnprotectData(p.read_bytes(),None,None,None,1)[1])

def patch(path, fields):
    before=path.read_bytes(); obj=json.loads(before)
    for k,v in fields.items():
        if v is None: obj.pop(k,None)
        else: obj[k]=v
    if obj!=json.loads(before): put(path,encodej(obj),before)

CLIENT='Codex / ChatGPT（含 CLI）'
APP_NAMES={'codex.exe':CLIENT,'chatgpt.exe':CLIENT,
           'cockpit-tools.exe':'Cockpit Tools','cc-switch.exe':'CC Switch'}
SCAN_ERRORS=(psutil.Error,pywintypes.error,OSError,ValueError)


def process_names():
    # Toolhelp reads image names without opening every process or caching PIDs.
    class Entry(ctypes.Structure):
        _fields_=[('size',ctypes.c_ulong),('usage',ctypes.c_ulong),('pid',ctypes.c_ulong),
                  ('heap',ctypes.c_size_t),('module',ctypes.c_ulong),('threads',ctypes.c_ulong),
                  ('parent',ctypes.c_ulong),('priority',ctypes.c_long),('flags',ctypes.c_ulong),
                  ('name',ctypes.c_wchar*260)]
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype=ctypes.c_void_p
    handle=ctypes.c_void_p(kernel.CreateToolhelp32Snapshot(2,0))  # TH32CS_SNAPPROCESS
    if handle.value==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
    try:
        row=Entry();row.size=ctypes.sizeof(row)
        if not kernel.Process32FirstW(handle,ctypes.byref(row)):raise ctypes.WinError(ctypes.get_last_error())
        result={}
        while True:
            name=row.name.lower()
            if name in APP_NAMES:result[row.pid]=name
            if not kernel.Process32NextW(handle,ctypes.byref(row)):break
        if ctypes.get_last_error()!=18:raise ctypes.WinError(ctypes.get_last_error())  # ERROR_NO_MORE_FILES
        return result
    finally:kernel.CloseHandle(handle)


def inventory():
    # Keep the union, including processes disappearing between the two reads.
    # WTS can see names unavailable through process handles. Never infer idle
    # from an incomplete scan, even for the non-graphical launch paths.
    try:
        sessions=win32ts.WTSEnumerateProcesses()
        check(sessions,'Windows 未返回进程列表，请刷新后重试。')
        found={pid:name.lower() for _,pid,name,_ in sessions if (name or '').lower() in APP_NAMES}
        found.update(process_names())
        return found
    except SCAN_ERRORS:
        raise Stop('无法完整检查 Windows 进程，已暂停操作。请刷新重试。') from None


def active_apps(processes):
    return {APP_NAMES[name] for name in processes.values()}


def running():
    return active_apps(inventory())

def blockers(mode, active):
    allowed={'official':'Cockpit Tools','relay':'CC Switch'}.get(mode)
    return sorted(active-{allowed})

def wait_clear(mode):
    while True:
        names=blockers(mode,running())
        if not names:return
        text='请先保存任务并完全退出：\n\n'+ '\n'.join('  •  '+n for n in names)
        text+='\n\n最小化到托盘不等于退出。请在托盘右键选择「退出」，然后点「重试」。\n不会强制结束任何进程。'
        if box(text,5|48)!=4: raise SystemExit

def db_matches(d):
    # Only ask SQLite for a boolean. Never print provider data or credentials.
    active=readj(CSET).get('currentProviderCodex')
    provider=d.get('model_providers',{}).get(d.get('model_provider'),{})
    url=provider.get('base_url'); key=provider.get('experimental_bearer_token')
    if not (active and url and key):return False
    conn=sqlite3.connect((CC/'cc-switch.db').as_uri()+'?mode=ro',uri=True,timeout=2)
    try:
        return bool(conn.execute("""select 1 from providers where app_type='codex' and id=?
            and instr(settings_config,?)>0 and instr(settings_config,?)>0""", (active,url,key)).fetchone())
    finally: conn.close()

def relay_doc(d):
    name=d.get('model_provider'); p=d.get('model_providers',{}).get(name,{})
    check(name=='custom' and p.get('experimental_bearer_token') and p.get('base_url'),
          '当前配置不是预期的 CC Switch 直连卡。未复制其他供应商。')
    clean={k:d[k] for k in ('model','model_reasoning_effort','model_provider','windows') if k in d}
    clean['model_providers']={name:{k:p[k] for k in ('name','wire_api','base_url','requires_openai_auth',
        'experimental_bearer_token','supports_websockets') if k in p}}
    # A migrated direct card uses its own bearer token even if the old shared
    # configuration also asked the app to retain an official login.
    clean['model_providers'][name]['requires_openai_auth']=False
    if d.get('model_catalog_json'):
        check(Path(d['model_catalog_json'])==OFF/CAT and (OFF/CAT).is_file(),'模型目录来源发生了变化。')
        clean['model_catalog_json']=str(RELAY/CAT)
    return tomlkit.dumps(clean).encode()

def official_doc(raw):
    doc=tomlkit.parse(raw.decode('utf-8-sig'))
    check(doc.get('model_provider','openai') in ('openai','custom') and not doc.get('profile') and not doc.get('chatgpt_base_url'),
          '官方目录中出现了未识别的配置方案，不自动覆盖。')
    if doc.get('model_provider')=='custom': doc.pop('model_provider')
    doc.pop('openai_base_url',None)
    if 'model_providers' in doc:
        doc['model_providers'].pop('custom',None)
        if not doc['model_providers']:doc.pop('model_providers')
    if doc.get('model_catalog_json') and Path(doc['model_catalog_json'])==OFF/CAT:doc.pop('model_catalog_json')
    out=tomlkit.dumps(doc).encode()
    validate_off(tomllib.loads(out.decode()))
    return out

def validate_off(d):
    check(d.get('model_provider','openai')=='openai' and not any(d.get(k) for k in ('openai_base_url','chatgpt_base_url','profile'))
          and 'openai' not in d.get('model_providers',{}), '官方目录仍有线路覆盖。请在 Cockpit 选择官方账号，确认后重试。')

def validate_cc():
    s=readj(CSET)
    check(Path(s.get('codexConfigDir') or '.')==RELAY and s.get('preserveCodexOfficialAuthOnSwitch') is False
          and s.get('unifyCodexSessionHistory') is False,
          '请核对 CC Switch 的 Codex 目录，并关闭保留官方登录和统一会话历史。')

def validate_relay():
    validate_cc()
    check(not (RELAY/'auth.json').exists(),'中转目录存在独立登录文件。为防误用官方身份，请先检查该文件；启动器不会读取或删除它。')
    check(RC.is_file(),'中转配置不存在，请先在 CC Switch 选择一个中转站。')
    d=readt(RC); name=d.get('model_provider','openai'); p=d.get('model_providers',{}).get(name,{})
    check(p.get('requires_openai_auth',False) is False and not d.get('forced_login_method'),
          '这张卡要求额外登录。请在 CC Switch 选择无需官方登录的直连卡，勿在蓝色窗口登录官方账号。')
    u=urlsplit(p.get('base_url',''))
    check(name!='openai' and u.scheme=='https' and u.hostname and not u.username and not u.password
          and not any(d.get(k) for k in ('openai_base_url','chatgpt_base_url','profile'))
          and not d.get('model_providers',{}).get('openai') and p.get('experimental_bearer_token'),
          '中转线路未就绪。请使用 CC Switch 的 HTTPS 直连卡，不要混入官方线路或代理接管。')
    if d.get('model_catalog_json'):
        check(Path(d['model_catalog_json']).resolve().parent==RELAY.resolve(),'中转模型目录越界，已停止。')
    check(db_matches(d),'中转配置与 CC Switch 当前卡不一致。请重新应用目标直连卡，再启动中转版。')

def prefer_relay_mxc():
    # CC Switch may regenerate the file on card changes. Preserve explicit
    # choices and the legacy fallback, including any managed restrictions.
    before=RC.read_bytes()
    doc=tomlkit.parse(before.decode('utf-8-sig'))
    win=doc.get('windows',{})
    if ('prefer_mxc' in doc.get('features',{}) or win.get('allow_mxc') is False
            or win.get('sandbox','elevated')!='elevated'):
        return
    if 'features' not in doc:doc['features']=tomlkit.table()
    doc['features']['prefer_mxc']=True
    after=tomlkit.dumps(doc).encode('utf8')
    expected=tomllib.loads(before.decode('utf-8-sig'))
    expected.setdefault('features',{})['prefer_mxc']=True
    check(tomllib.loads(after.decode('utf8'))==expected,'中转配置发生了意外变化，已取消写入。')
    check(not blockers('relay',running()),'中转环境已启动，未更改沙箱设置。')
    put(RC,after,before)

def source_card():
    old=readj(CSET);d=readt(OC)
    check(not old.get('codexConfigDir') and db_matches(d),'CC Switch 当前卡与源配置不一致，未迁移。')
    raw=relay_doc(d);official_doc(OC.read_bytes())
    url=urlsplit(d['model_providers']['custom']['base_url'])
    check(url.scheme=='https' and url.hostname and not url.username and not url.password,
          '仅支持 HTTPS 直连卡。未执行迁移。')
    check(not d.get('forced_login_method'),'请先检查强制登录设置，未迁移。')
    return old,d,raw


def prepare():
    guard()
    check('CC Switch' not in running(),'请先退出 CC Switch。')
    if statefile('cc').exists():
        validate_relay();return
    check(not RELAY.exists(),'中转目录已存在，不自动覆盖。')
    old,d,raw=source_card()
    save('cc',{'settings':{k:old.get(k) for k in CC_FIELDS},'source':OC.read_text('utf-8-sig')})
    RELAY.mkdir(); UI.mkdir()
    if d.get('model_catalog_json'): put(RELAY/CAT,(OFF/CAT).read_bytes(),None)
    put(RC,raw,None)
    check('CC Switch' not in running() and readj(CSET)==old,'CC Switch 状态改变，已停止；请运行恢复。')
    patch(CSET,dict(codexConfigDir=str(RELAY),preserveCodexOfficialAuthOnSwitch=False,unifyCodexSessionHistory=False))
    validate_relay()

def first_run(auto):
    guard();validate_cc()
    check(not running(),'首次迁移需要退出 Codex 和两个管理器。')
    raw=OC.read_bytes();prev=readj(PSET)
    if not statefile('official').exists():
        original=tomllib.loads(load('cc')['source']); current=tomllib.loads(raw.decode('utf-8-sig'))
        for k in ('openai_base_url','model_providers','model_provider'):
            check(not current.get(k) or current.get(k)==original.get(k) or (k=='model_provider' and current[k]=='openai'),
                  '首次迁移前官方配置的供应商已发生变化，请先检查，不会自动覆盖。')
        out=official_doc(raw)
        settings={'codex_auto_restore_takeover_on_launch':False,'codex_launch_on_switch':True}
        if auto:
            ids=available_accounts()
            check(len(ids)>=2,'未找到两个可选官方账号。可以先选「否」完成隔离，之后在 Cockpit 中设置自动切号。')
            settings.update(codex_auto_switch_enabled=True,codex_auto_switch_primary_threshold=0,
                codex_auto_switch_secondary_threshold=0,codex_auto_switch_while_running=True,
                codex_auto_switch_account_scope_mode='selected_accounts',codex_auto_switch_selected_account_ids=ids)
        save('official',{'old':raw.decode('utf-8-sig'),'clean':out.decode(),'settings':{k:prev.get(k) for k in settings},'applied':settings})
    snap=load('official')
    check(raw.decode('utf-8-sig') in (snap['old'],snap['clean']),'配置已变更，已停止首次迁移。')
    check(not running() and all(prev.get(k) in (v,snap['applied'][k]) for k,v in snap['settings'].items()),'启动状态或 Cockpit 配置改变，请检查后重试。')
    if raw.decode('utf-8-sig')!=snap['clean']: put(OC,snap['clean'].encode(),raw)
    patch(PSET,snap['applied']);validate_off(readt(OC))
    put(STATE/'ready',b'1',None)

def restore():
    require_idle()
    check(statefile('cc').exists(),'没有已记录的迁移。')
    # Keep a fresh recovery point and leave relay files/sessions intact.
    save('before-restore-'+str(time.time_ns()),{'toml':OC.read_text('utf-8-sig'),
          'cc':{k:readj(CSET).get(k) for k in CC_FIELDS},'cp':{k:readj(PSET).get(k) for k in CP_FIELDS}})
    if statefile('official').exists():
        snap=load('official');raw=OC.read_bytes();doc=tomlkit.parse(raw.decode('utf-8-sig'));orig=tomlkit.parse(snap['old'])
        for k in ('model_provider','openai_base_url','model_catalog_json'):
            if k in orig:doc[k]=orig[k]
            else:doc.pop(k,None)
        if 'custom' in orig.get('model_providers',{}):
            if 'model_providers' not in doc:doc['model_providers']={}
            doc['model_providers']['custom']=orig['model_providers']['custom']
        out=tomlkit.dumps(doc).encode();tomllib.loads(out.decode());put(OC,out,raw)
        patch(PSET,snap['settings'])
    patch(CSET,load('cc')['settings'])
    put(STATE/'restored',b'1',None)

def available_accounts():
    # v1.6.3 keeps the old JSON index after migration. Never reuse it.
    db=CP/'codex_accounts.sqlite'
    safe_path(db)
    check(db.is_file(),'无法确认当前 Cockpit 账号列表，请在 Cockpit 内设置自动切号。')
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=2)) as con:
        rows=con.execute("""SELECT DISTINCT account_id FROM summaries WHERE source=0
            AND lower(plan_type) IN ('plus','pro','team','free','enterprise','business','edu')
            AND account_id IS NOT NULL AND account_id != ''""")
        return [row[0] for row in rows]


def switch_status():
    cfg=readj(PSET)
    if not cfg.get('codex_auto_switch_enabled'):return '关'
    try: ids=set(available_accounts())
    except (Stop,sqlite3.Error,OSError):return '开，无法核实当前账号范围'
    chosen=cfg.get('codex_auto_switch_selected_account_ids') or []
    count=len(ids.intersection(chosen)) if cfg.get('codex_auto_switch_account_scope_mode')=='selected_accounts' else len(ids)
    info=f'开，现有官方账号 {len(ids)} 个，监控范围匹配 {count} 个'
    if count<2:info+='\n无法自动切号，请在 Cockpit 中添加或重新勾选至少两个可用账号。'
    else:info+='（未验证额度及授权有效性）'
    return info


def child_env(mode):
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('CODEX_','OPENAI_','CHATGPT_BASE_URL'))}
    if mode=='relay':
        env.update(CODEX_HOME=str(RELAY),CODEX_ELECTRON_USER_DATA_PATH=str(UI))
    return env


def powershell(script,env=None):
    result=subprocess.run([str(PS),'-NoProfile','-NonInteractive','-Command',script],env=env,
            capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=75)
    check(result.returncode==0,'Windows 商店版启动失败。请检查 ChatGPT 应用是否仍安装；没有回退到默认目录。')


def package(mode):
    check(mode in ('official','relay','probe'),'未知启动参数。')
    env=child_env('official');env.update(MODE_HELPER=str(ROOT/'package.py'),
            MODE_PYTHON=str(Path(sys.executable).with_name('pythonw.exe')),MODE_NAME=mode)
    powershell('''$ErrorActionPreference='Stop'
$p=Get-AppxPackage -Name OpenAI.Codex | Where-Object { $_.PackageFamilyName -eq 'OpenAI.Codex_2p2nqsd0c76g0' } | Select-Object -First 1
if (!$p) {throw 'Package not found'}
$argsText='-I -B "'+$env:MODE_HELPER+'" '+$env:MODE_NAME
Invoke-CommandInDesktopPackage -PackageFamilyName $p.PackageFamilyName -AppId App -PreventBreakaway -Command $env:MODE_PYTHON -Args $argsText
''',env)


def package_role(exe, args):
    # The Store can move the same package to a different volume. Some builds
    # ship Codex.exe for both Electron and the CLI; the directory matters.
    desktop=exe.parent.name.lower()=='app'
    app=exe.parent if desktop else exe.parent.parent
    if (app.name.lower()!='app' or not app.parent.match('OpenAI.Codex_*__2p2nqsd0c76g0')
            or app.parent.parent.name.lower()!='windowsapps'):
        return 'other'
    if desktop and exe.name.lower() in ('chatgpt.exe','codex.exe'):
        return 'helper' if any(x.startswith('--type=') for x in args) else 'desktop'
    if exe.name.lower()=='codex.exe' and exe.parent.name.lower()=='resources':
        return 'server' if 'app-server' in args else 'aux'
    return 'other'


def registered_process(pid):
    # Validate the OS package identity before executing the login probe
    # from a non-default WindowsApps volume.
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.restype=ctypes.c_void_p
    handle=ctypes.c_void_p(kernel.OpenProcess(0x1000,False,pid))
    if not handle:return False
    try:
        size=ctypes.c_ulong(256);buf=ctypes.create_unicode_buffer(size.value)
        return (kernel.GetPackageFamilyName(handle,ctypes.byref(size),buf)==0
                and buf.value=='OpenAI.Codex_2p2nqsd0c76g0')
    finally:kernel.CloseHandle(handle)


def server_exe():
    for pid,name in inventory().items():
        if name!='codex.exe':continue
        try:
            p=psutil.Process(pid)
            exe=Path(p.exe())
            if (package_role(exe,p.cmdline())=='server'
                    and (exe.parent.parent.parent.parent==Path(os.environ['ProgramFiles'])/'WindowsApps'
                         or registered_process(pid)) and p.is_running()):
                return exe
        except SCAN_ERRORS:continue


def login_state(mode):
    # The CLI reports cached login only. Never display its raw output.
    try:
        exe=server_exe()
        if not exe:return '未确认'
        res=subprocess.run([str(exe),'login','status'],env=child_env(mode),
            cwd=RELAY if mode=='relay' else OFF,capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,timeout=12)
        output=(res.stdout+res.stderr).lower()
        if res.returncode==0 and b'chatgpt' in output:return 'ChatGPT'
        if res.returncode==0 and b'api key' in output:return 'API Key'
        if res.returncode==1 and b'not logged' in output:return '无'
    except (OSError,subprocess.TimeoutExpired):pass
    return '未确认'


def main_windows(pids):
    # EnumWindows is ordered by z-order. Minimized main windows are visible too.
    result={}
    def visit(hwnd,_):
        try:
            pid=win32process.GetWindowThreadProcessId(hwnd)[1]
            if pid not in pids or not win32gui.IsWindowVisible(hwnd):return True
            style=win32gui.GetWindowLong(hwnd,-20)
            # A taskbar window can have a hidden owner. Ignore floating palettes
            # and dialogs unless Windows explicitly treats them as app windows.
            if not style & 0x80 and (not win32gui.GetWindow(hwnd,4) or style & 0x40000):
                result.setdefault(pid,hwnd)
        except pywintypes.error:pass  # Window closed during enumeration.
        return True
    try:win32gui.EnumWindows(visit,None)
    except pywintypes.error:raise Stop('无法核对窗口，请稍后刷新。') from None
    return result


def local_path(value):
    return Path(value.strip('"').removeprefix('\\\\?\\'))


def client_profile(env,args,desktop):
    # Environment keys are case insensitive on Windows. Do not infer an
    # account from a window caption or the manager that happens to be open.
    env={k.upper():v for k,v in env.items()}
    home=local_path(env['CODEX_HOME']) if env.get('CODEX_HOME') else OFF
    key='relay' if home==RELAY else 'official' if home==OFF else 'unknown'
    if desktop:
        ui=env.get('CODEX_ELECTRON_USER_DATA_PATH')
        paths=[]
        for i,arg in enumerate(args):
            if arg.lower().startswith('--user-data-dir='):
                paths.append(local_path(arg.split('=',1)[1]))
            elif arg.lower()=='--user-data-dir':
                if i+1==len(args):return 'unknown'
                paths.append(local_path(args[i+1]))
        if key=='relay' and (not ui or local_path(ui)!=UI or not paths or any(p!=UI for p in paths)):
            return 'unknown'
        if key=='official' and (ui or paths):
            # A default Electron data directory can be explicit in newer builds.
            roaming=Path(os.environ['APPDATA'])
            defaults={roaming/'Codex',roaming/'ChatGPT'}
            if ui:paths.append(local_path(ui))
            if len(set(paths))>1 or any(p not in defaults for p in paths):return 'unknown'
    return key


def inspect_client(pid,name,hwnd):
    proc=psutil.Process(pid)
    exe=local_path(proc.exe())
    if exe.name.lower()!=name:raise ValueError('process changed')
    args=proc.cmdline()
    role=package_role(exe,args)
    if role=='helper':return None
    if role=='other':
        # A standalone CLI can coexist with a healthy desktop. It still
        # blocks any write or new launch; never use it to verify a profile.
        if name=='codex.exe' and not hwnd and 'app-server' not in args:
            return 'unknown','cli',None
        return 'unknown',role,None
    if (exe.parent if role=='desktop' else exe.parent.parent).parent.parent!=Path(os.environ['ProgramFiles'])/'WindowsApps':
        if not registered_process(pid):return 'unknown','other',None
    key=client_profile(proc.environ(),args,role=='desktop')
    target=None
    if role=='server' and win32ts.ProcessIdToSessionId(pid)!=win32ts.ProcessIdToSessionId(os.getpid()):
        return 'unknown','foreign',None
    if role=='desktop' and hwnd and key in TITLES:
        if win32ts.ProcessIdToSessionId(pid)==win32ts.ProcessIdToSessionId(os.getpid()):
            target={'pid':pid,'hwnd':hwnd,'born':round(proc.create_time()*1000)}
    if not proc.is_running():raise psutil.NoSuchProcess(pid)
    return key,role,target


def runtime_snapshot():
    processes=inventory()
    active=active_apps(processes)
    clients={pid:n for pid,n in processes.items() if APP_NAMES[n]==CLIENT}
    handles=main_windows(clients) if clients else {}
    windows={};roles=set();profiles=set();rows=[];helpers=[];servers=set()
    visible=False;ambiguous=False
    labels={'server':'后端服务','desktop':'后台客户端','aux':'辅助进程 / CLI',
            'other':'其他安装位置 / CLI','unreadable':'权限不足或正在退出',
            'cli':'独立 CLI','foreign':'其他 Windows 会话'}
    for pid,name in clients.items():
        try:item=inspect_client(pid,name,handles.get(pid))
        except SCAN_ERRORS:item=('unknown','unreadable',None)
        if item is None:
            helpers.append(pid);continue
        key,role,target=item
        roles.add(role);profiles.add(key)
        if key=='unknown' and role!='cli':ambiguous=True
        if role=='server':servers.add(key)
        if target:windows.setdefault(key,target)
        shown=bool(handles.get(pid)) and role not in ('server','aux')
        visible|=shown
        label='可见窗口' if target else ('窗口已打开 · ' if shown else '')+labels[role]
        if key=='unknown' and role=='desktop':label='窗口已打开 · 目录参数待核对' if shown else '后台客户端 · 目录参数待核对'
        rows.append(f'{TITLES.get(key,"目录待确认")}  ·  {label}  ·  {name}  PID {pid}')
    if helpers and not rows:
        profiles.add('unknown')
        rows.append('仅检测到客户端子进程  ·  PID '+', '.join(map(str,helpers)))
    if {'official','relay'}<=profiles:current='mixed'
    elif len(profiles)==1:current=next(iter(profiles))
    else:current='unknown' if clients else ''
    paired=windows.keys() & servers
    complete=current in paired
    verified=next(iter(paired)) if len(paired)==1 and current!='mixed' and not ambiguous else ''
    activity=[TITLES[k]+('运行中' if k in paired else '有窗口') for k in windows]
    activity.extend(TITLES[k]+'仅后台' for k in TITLES if k in profiles and k not in windows)
    if visible and not windows:activity.append('检测到桌面窗口')
    if 'cli' in roles:activity.append('另有独立 CLI')
    if ambiguous or (helpers and not roles):activity.append('有进程待确认')
    if windows and not paired:activity.append('同目录后端待确认')
    return active,{'current':current,'complete':complete,'windows':windows,'visible':visible,
                   'paired':sorted(paired),'verified':verified,'transient':'unreadable' in roles or not rows or not current,
                   'activity':'   ·   '.join(activity),'processes':'\n'.join(rows)}


def verify(mode):
    _,snapshot=runtime_snapshot()
    if snapshot.get('verified')==mode:return 'ok'
    if snapshot['current']=='unknown' and (snapshot['transient'] or mode in snapshot['windows']):
        return 'waiting'
    if snapshot['current'] and snapshot['current']!=mode:return 'mismatch'
    return 'ok' if snapshot['complete'] else 'waiting'


def confirm_launch(mode, progress=None):
    if progress:progress('正在核对客户端、线路和登录状态…')
    last=''
    for attempt in range(100):
        time.sleep(.6)
        result=verify(mode)
        if result=='mismatch':break
        if result!='ok':
            if progress and attempt%5==4:
                _,snapshot=runtime_snapshot()
                note=snapshot['activity'] or '等待桌面窗口出现…'
                if note!=last:progress(note);last=note
            continue
        state=login_state(mode)
        check(verify(mode)=='ok','核对期间客户端已重启或退出。请打开「详细检查」。')
        check(('Cockpit Tools' if mode=='relay' else 'CC Switch') not in running(),
              '另一管理器已经启动，请先退出并检查状态。')
        if mode=='official':
            validate_off(readt(OC))
            if state!='ChatGPT':
                box('绿色 · 已打开官方目录，但未确认 ChatGPT 登录。\n\n请先退出 Codex，在 Cockpit 选择已授权的官方账号。如果授权已失效，请在 Cockpit 重新授权。切号后若未自动打开，再选择官方订阅。',48)
        else:
            validate_relay()
            check(state=='无','蓝色 · 无法确认中转目录没有官方登录。请先不要发送消息，打开「详细检查」。')
            if not progress:box('蓝色 · 第三方中转\n\n客户端和后端均在 .codex-relay，未检测到官方登录，配置与 CC Switch 当前卡一致。\n\n切卡后请退出客户端，再选择第三方中转。若看到官方邮箱，请先打开「详细检查」。')
        return
    _,snapshot=runtime_snapshot()
    detail=snapshot['activity'] or '尚未检测到 Codex 进程'
    raise Stop(detail+'。未确认窗口和后端都使用所选目录。请在「详细检查」核对后再发消息，不会重复启动。')


SYNC_DIR=STATE/'HistorySync'

def require_idle():
    guard()
    busy=running()
    check(not busy,'请先保存任务并完全退出 '+'、'.join(sorted(busy))+'，包括系统托盘。')
    check(not (STATE/'restored').exists(), '已恢复旧配置，请勿在原备份上再次迁移。')
    check(not (SYNC_DIR/'sync-pending.json').exists(), '检测到未完成的历史同步，请先检查恢复记录。')


def history_module():
    spec=importlib.util.spec_from_file_location('history_sync',ROOT/'history_sync.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def set_history(enable, confirm):
    # Called under the operation mutex.
    flag = SYNC_DIR/'enabled'
    paused = SYNC_DIR/'paused'
    def validate():
        require_idle()
        check((STATE/'ready').is_file(), '请先完成迁移。')
        safe_path(paused)
        check(not (flag.exists() and paused.exists()), '检测到两种同步标记，请检查 HistorySync 目录。')
        for marker in (flag, paused):
            check(not marker.exists() or marker.is_file(), '同步标记异常，请检查 HistorySync 目录。')
    validate()
    if flag.is_file() == enable:
        return False
    if enable:
        h = history_module()
        for home in (OFF, RELAY):
            for name in (h.STATE, h.HISTORY, h.DESKTOP):
                safe_path(home/name)
                check((home/name).is_file(), f'缺少 {name}。请在两个环境各创建一条测试会话，再退出。')
        try:
            h.check_versions(OFF, RELAY)
        except h.HistoryError as exc:
            raise Stop(str(exc)) from None
        message = ('开启对话与项目同步？下次启动时会复制所有符合条件的本地对话、工具输出、文件片段和项目归属，写入目标数据库。'
                   '\n\n通过中转续聊时，相关历史可能发送给第三方。请先备份两个环境，含有敏感对话时请取消。')
    else:
        message = '暂停同步？已复制的内容会保留。暂停期间请勿在两边分别续写同一条对话。'
    if not confirm(message):
        return False
    validate()
    check(flag.is_file() != enable, '同步状态已变化，请刷新后重试。')
    if not enable:
        flag.rename(paused)
    elif paused.exists():
        paused.rename(flag)
    else:
        put(flag, b'1', None)
    return True


def sync_chats(mode):
    module = history_module()
    source,dest=(OFF,RELAY) if mode=='relay' else (RELAY,OFF)
    target=readt(dest/'config.toml')
    try:
        return module.synchronize(source,dest,SYNC_DIR,mode,
            target.get('model_provider','openai'),target.get('model'),
            lambda:not blockers(mode,running()))
    except module.HistoryError as ex:
        raise Stop(str(ex)) from None

def manager_paths():
    path=STATE/'managers.json'
    if not path.exists():return MANAGERS
    data=readj(path)
    result={key:Path(data[key]) for key in TITLES}
    for key,exe in result.items():
        check(exe.is_absolute() and exe.name.lower()==MANAGERS[key].name.lower() and exe.is_file(),
              '管理器路径已变化，请在「工具 → 环境设置」重新选择。')
    return result


def launch(mode, progress=None):
    if progress:progress('正在检查配置和运行环境…')
    guard()
    check((STATE/'ready').is_file(),'请先在「环境设置」完成迁移。')
    validate_cc()
    check(not (SYNC_DIR/'sync-pending.json').exists(),'请先检查未完成的同步记录。')
    if progress:
        check(not blockers(mode,running()),'运行状态已变化，请刷新后重新选择。')
    else:wait_clear(mode)
    time.sleep(.45)
    check(not blockers(mode,running()),'检测到进程重新启动，已暂停切换。')
    if mode=='official':validate_off(readt(OC))
    exe=manager_paths()[mode];check(exe.is_file(),'找不到对应的管理器，请检查安装路径。')
    if mode=='relay':validate_relay()
    if (SYNC_DIR/'enabled').is_file():
        if progress:progress('正在同步对话与项目分组…')
        try:
            sync_chats(mode)
        except Exception as exc:
            reason=str(exc) if isinstance(exc,Stop) else type(exc).__name__
            raise Stop('历史同步未完成，本次没有启动新窗口。\n'+reason+
                       '\n请退出客户端后重试。原始历史仍在各自目录。') from None
    manager='Cockpit Tools' if mode=='official' else 'CC Switch'
    if progress:progress('正在检查 '+manager+'…')
    active=running()
    check(not blockers(mode,active),'同步或检查期间出现新进程，未启动管理器或客户端。')
    if manager not in active:
        subprocess.Popen([str(exe)],cwd=exe.parent,env=child_env(mode))
        time.sleep(2.5)
    active=running()
    check(manager in active, f'{manager} 未能启动，请检查后重试。')
    check(not (active-{manager,CLIENT}),'检测到其他管理器，已暂停启动。')
    if CLIENT in active:
        return confirm_launch(mode,progress)
    if mode=='relay':
        while True:
            try:
                validate_relay()
                prefer_relay_mxc()
                validate_relay()
                break
            except Stop as exc:
                if progress:raise
                if box(str(exc)+'\n\n请在 CC Switch 修正后重试。',5|48)!=4:return
    else:validate_off(readt(OC))
    if progress:progress('正在打开 Codex…')
    check(running()=={manager},'客户端或管理器状态发生变化，本次已取消。')
    package(mode)
    confirm_launch(mode,progress)


def status():
    guard();lines=[]
    if (SYNC_DIR/'sync-pending.json').exists():
        lines.append('历史同步：上次同步中断，请先检查恢复记录。')
    elif not (SYNC_DIR/'enabled').is_file():
        lines.append('历史同步：已关闭。')
    elif (SYNC_DIR/'history.json').is_file():
        item=readj(SYNC_DIR/'history.json')
        lines.append('切换时双向同步：已开启。最近写入'+TITLES[item['target']]+' '+
                     str(item['count'])+' 条主对话，'+item['at'])
    else:lines.append('切换时双向同步：已开启，等待首次同步。')
    for name,fn in [('CC Switch 目录',validate_cc),('中转配置与当前卡',validate_relay),('官方线路',lambda:validate_off(readt(OC)))]:
        if name=='官方线路' and not (STATE/'ready').exists() and not (STATE/'restored').exists():
            lines.append('默认目录：等待首次迁移，暂不能按官方直连判断');continue
        try:fn();lines.append(name+'：正常')
        except Stop as ex:lines.append(name+'：'+str(ex))
        except Exception:lines.append(name+'：待检查')
    lines.append('官方迁移：'+('已回退' if (STATE/'restored').exists() else '已完成' if (STATE/'ready').exists() else '等待首次配置'))
    try:lines.append('Cockpit 自动切号：'+switch_status())
    except (OSError,ValueError):lines.append('未检测到可用的 Cockpit 配置。')
    if '中转配置与当前卡：正常' in lines and readt(RC).get('features',{}).get('prefer_mxc') is True:
        lines.append('蓝色 Windows 沙箱：已设置优先使用 MXC')
    active,snapshot=runtime_snapshot()
    lines.append('运行中：'+('、'.join(sorted(active)) or '无'))
    mode=snapshot['current']
    if mode:
        lines[:0]=[snapshot['activity'],snapshot['processes'],'']
        if snapshot['complete']:
            lines.insert(0,'本地登录缓存：'+login_state(mode)+'（不验证远端授权或计费）')
        else:
            if mode=='mixed':lines.insert(0,'两个目录均有进程。')
            elif snapshot['verified']:lines.insert(0,'窗口和后端已匹配。切换前请先退出独立命令行。')
            elif snapshot['paired']:lines.insert(0,'窗口和后端已匹配，还有其他进程待核对。')
            elif snapshot['visible']:lines.insert(0,'已检测到窗口，尚未完全核实窗口与后端所在目录。')
            else:lines.insert(0,'已检测到后台进程，未发现可返回的主窗口。')
            lines.insert(1,'请先保存任务，从托盘退出客户端并结束独立命令行任务，再切换环境。')
    return '\n'.join(lines)


def panel_snapshot():
    guard()
    active,snapshot=runtime_snapshot()
    sync='blocked' if (SYNC_DIR/'sync-pending.json').exists() else 'on' if (SYNC_DIR/'enabled').is_file() else 'off'
    last=''
    if sync=='on' and (SYNC_DIR/'history.json').is_file():
        record=readj(SYNC_DIR/'history.json')
        last=record['at'][:16]+'  ·  '+TITLES[record['target']]
    result={**snapshot,'sync':sync,'last':last,'ready':(STATE/'ready').is_file(),
            'restored':(STATE/'restored').exists(),'busy':bool(active),
            'canRestore':statefile('cc').is_file(),'active':'、'.join(sorted(active))}
    for key in TITLES:
        result[key]='、'.join('Codex' if n.startswith('Codex /') else n for n in blockers(key,active))
    return result


def report(text):
    print(json.dumps({'progress':text}),flush=True)


def main():
    mode=sys.argv[1] if len(sys.argv)==2 else 'status'
    if mode=='panel':
        print(json.dumps(panel_snapshot()))
        return
    if mode=='details':
        print(json.dumps({'text':status()}))
        return
    if mode=='status':
        text=status()
        if sys.stdout:print(text)
        else:box(text)
        return
    lock=win32event.CreateMutex(None,False,'Local\\CodexDualLauncherOperation')
    if win32event.WaitForSingleObject(lock,0) not in (0,128):raise Stop('另一个切换操作正在进行。')
    try:
        check(not (STATE/'restored').exists(),'已恢复迁移前设置，双环境入口已停用。')
        if mode=='restore':
            wait_clear('setup')
            if box('恢复迁移前的线路、CC Switch 目录和修改过的 Cockpit 设置？\n将回到原来的共用配置，可能再次发生覆盖。不会删除中转文件或聊天。',4|48|256)==6:
                restore();box('已回退，双环境入口停用。中转资料和加密备份保留。')
        elif mode in ('panel-sync-on','panel-sync-off'):
            set_history(mode=='panel-sync-on', lambda prompt: box(prompt,4|48|256)==6)
            print(json.dumps(panel_snapshot()),flush=True)
        elif mode in ('panel-official','panel-relay'):
            check((STATE/'ready').is_file(),'双环境尚未完成首次设置，请打开「环境设置」。')
            launch(mode[6:],report)
            print(json.dumps({'done':True}),flush=True)
        elif mode in TITLES:launch(mode)
        else:raise Stop('未知操作。')
    finally:win32event.ReleaseMutex(lock)

if __name__=='__main__':
    try:main()
    except Exception as exc:
        text=str(exc) if isinstance(exc,Stop) else ('操作未完成：'+type(exc).__name__+'。请检查文件权限、应用版本及配置；不会显示密钥或原始错误。')
        if len(sys.argv)==2 and sys.argv[1] in ('panel','details','panel-official','panel-relay','panel-sync-on','panel-sync-off'):
            print(json.dumps({'error':text}),flush=True)
        elif sys.stderr:print(text,file=sys.stderr)
        else:box(text,16)
        sys.exit(1)
