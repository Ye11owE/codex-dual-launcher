@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto deps
py -3.13 -I -m venv .venv 2>nul || py -3.12 -I -m venv .venv 2>nul || python -I -m venv .venv || goto fail
:deps
"%PY%" -I -c "import sys,struct;sys.exit(not ((3,12) <= sys.version_info[:2] <= (3,13) and struct.calcsize('P')==8))" || goto fail
"%PY%" -I -m pip install --disable-pip-version-check --only-binary=:all: --index-url https://pypi.org/simple -r requirements.txt || goto fail
"%PY%" -I -B -X utf8 build_launcher.py || goto fail
"%PY%" -I -B -X utf8 -c "import subprocess;subprocess.run([r'.\CodexLauncher.exe','--selftest'],check=True,timeout=45)" || goto fail
echo Build OK. No profiles changed. Run manage.cmd for setup.
if /i not "%~1"=="--ci" pause
exit /b 0
:fail
echo Build failed. Check Python 3.12/3.13 x64, pip, .NET Framework and README.md.
if /i not "%~1"=="--ci" pause
exit /b 1
