"""Build a Windows x64 ZIP from a clean launcher build. No user profiles included."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
NAME = 'Codex-Profile-Switcher-v0.4.0-preview-win-x64'
# https://www.python.org/downloads/release/python-31317/
EMBED = 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip'
HASHES = {
    'embed.zip':'9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38',
    'psutil-7.1.3-cp37-abi3-win_amd64.whl':'f39c2c19fe824b47484b96f9692932248a54c43799a84282cfe58d05a6449efd',
    'pywin32-311-cp313-cp313-win_amd64.whl':'718a38f7e5b058e76aee1c56ddd06908116d35147e133427e59a3983f703a20d',
    'tomlkit-0.13.2-py3-none-any.whl':'7a974427f6e119197f670fbbbeae7bef749a6c14e793db934baefc1b5f03efde',
    'zstandard-0.25.0-cp313-cp313-win_amd64.whl':'1f830a0dac88719af0ae43b8b2d6aef487d437036468ef3c2ea59c51f9d55fd5',
}


def runtime(target,cache):
    for name,digest in HASHES.items():
        archive=cache/name
        if not archive.is_file():
            url=EMBED
            if name!='embed.zip':
                project,version=name.split('-')[:2]
                with urlopen(f'https://pypi.org/pypi/{project}/{version}/json',timeout=45) as response:
                    url=next(item['url'] for item in json.load(response)['urls'] if item['filename']==name)
            with urlopen(url,timeout=90) as response:
                archive.write_bytes(response.read())
        if hashlib.sha256(archive.read_bytes()).hexdigest()!=digest:
            raise ValueError('Unexpected archive checksum: '+name)
        with ZipFile(archive) as z:
            z.extractall(target if name=='embed.zip' else target/'Lib/site-packages')
    (target/'python313._pth').write_text('python313.zip\n.\nLib\\site-packages\nimport site\n',encoding='ascii')
    subprocess.run([str(target/'python.exe'),'-I','-B','-c',
        'import psutil,tomlkit,win32event,win32crypt,win32gui,win32process,win32ts,win32com.client,zstandard,sqlite3; from win32com.shell import shell'],
        check=True,timeout=30)


def build(folder,cache):
    folder.mkdir()
    for name in ('CodexLauncher.exe','app/modes.py','app/package.py','app/history_sync.py',
                 'app/configure.py','README.md','docs/guide.md','docs/README.en.md',
                 'docs/launcher.png','docs/switch.png','docs/tools.png','docs/setup.png','.github/SECURITY.md'):
        out=folder/name.replace('.github/','docs/')
        out.parent.mkdir(parents=True,exist_ok=True)
        if name.endswith('.md'):
            content=(ROOT/name).read_text('utf8').replace('../.github/SECURITY.md','SECURITY.md')
            out.write_text(content,encoding='utf8')
        else:shutil.copyfile(ROOT/name,out)
    runtime(folder/'app/runtime',cache)
    subprocess.run([str(folder/'CodexLauncher.exe'),'--selftest'],check=True,timeout=45)
    with ZipFile(folder.parent/(NAME+'.zip.tmp'),'w',ZIP_DEFLATED) as z:
        for f in folder.rglob('*'):
            if f.is_file():z.write(f,NAME+'/'+f.relative_to(folder).as_posix())
    shutil.copyfile(folder.parent/(NAME+'.zip.tmp'),ROOT/(NAME+'.zip'))


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        build(Path(tmp)/NAME,Path(sys.argv[1]).resolve() if len(sys.argv)==2 else Path(tmp))
