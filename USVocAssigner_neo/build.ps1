$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:UV_CACHE_DIR = Join-Path $PSScriptRoot '.uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $PSScriptRoot '.managed-python'

if (Get-Process -Name USVocAssigner -ErrorAction SilentlyContinue) {
    throw 'Close all running USVocAssigner windows before rebuilding.'
}
& '.\vendor\uv.exe' --no-config venv --python 3.12 --managed-python .build-venv
if ($LASTEXITCODE -ne 0) { throw 'Python setup failed' }
& '.\vendor\uv.exe' --no-config pip install --python '.build-venv\Scripts\python.exe' -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }

# Build into a staging directory; keep the previous distribution until success.
$stage = Join-Path $PSScriptRoot ('.build-dist-staging-' + [guid]::NewGuid().ToString('N'))
$backup = Join-Path $PSScriptRoot ('.build-dist-previous-' + [guid]::NewGuid().ToString('N'))
$dist = Join-Path $PSScriptRoot 'dist'
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    & '.\.build-venv\Scripts\python.exe' -m PyInstaller --noconfirm --clean --distpath (Join-Path $stage 'dist') USVocAssigner.spec
    if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
    $newDist = Join-Path $stage 'dist'
    $newExe = Join-Path $newDist 'USVocAssigner\USVocAssigner.exe'
    $newInternal = Join-Path $newDist 'USVocAssigner\_internal'
    if (!(Test-Path -LiteralPath $newExe -PathType Leaf) -or !(Test-Path -LiteralPath $newInternal -PathType Container)) {
        throw 'Build did not create the complete application.'
    }

    # The root executable must be run-able, not an isolated copy of an onedir binary.
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    if (!(Test-Path -LiteralPath $compiler)) {
        $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
    }
    if (!(Test-Path -LiteralPath $compiler)) { throw '.NET Framework C# compiler not found.' }
    $launcher = Join-Path $stage 'USVocAssigner.exe'
    & $compiler /nologo /target:winexe /optimize+ /reference:System.Windows.Forms.dll "/out:$launcher" (Join-Path $PSScriptRoot 'launcher\Launcher.cs')
    if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $launcher)) { throw 'Launcher build failed' }

    $hadPrevious = Test-Path -LiteralPath $dist
    if ($hadPrevious) { Move-Item -LiteralPath $dist -Destination $backup }
    try {
        Move-Item -LiteralPath $newDist -Destination $dist
        Copy-Item -LiteralPath $launcher -Destination (Join-Path $PSScriptRoot 'USVocAssigner.exe') -Force
        # A Git checkout of the current repository has the Python project nested one level.
        $parent = Split-Path -Parent $PSScriptRoot
        if ((Split-Path -Leaf $PSScriptRoot) -eq 'USVocAssigner_neo' -and (Test-Path -LiteralPath (Join-Path $parent '.git'))) {
            Copy-Item -LiteralPath $launcher -Destination (Join-Path $parent 'USVocAssigner.exe') -Force
        }
    } catch {
        if (Test-Path -LiteralPath $dist) { Remove-Item -LiteralPath $dist -Recurse -Force }
        if ($hadPrevious -and (Test-Path -LiteralPath $backup)) { Move-Item -LiteralPath $backup -Destination $dist }
        throw
    }
    if ($hadPrevious) { Remove-Item -LiteralPath $backup -Recurse -Force }

    # These exact obsolete names were previously checked into the repository.
    # Clean them only after the new distribution and launchers are installed.
    foreach ($legacy in @('dist_gpu', 'dist_gpu_geometry', 'dist_selection_spatial_20261124')) {
        $path = Join-Path $PSScriptRoot $legacy
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Recurse -Force
        }
    }
    Write-Host "Latest application: $(Join-Path $dist 'USVocAssigner\USVocAssigner.exe')"
    Write-Host "Convenience launcher: $(Join-Path $PSScriptRoot 'USVocAssigner.exe')"
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
