$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:UV_CACHE_DIR = Join-Path $PSScriptRoot '.uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $PSScriptRoot '.managed-python'
& '.\vendor\uv.exe' --no-config venv --python 3.12 --managed-python .build-venv
if ($LASTEXITCODE -ne 0) { throw 'Python setup failed' }
& '.\vendor\uv.exe' --no-config pip install --python '.build-venv\Scripts\python.exe' -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& '.\.build-venv\Scripts\python.exe' -m PyInstaller --noconfirm --clean USVocAssigner.spec
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
