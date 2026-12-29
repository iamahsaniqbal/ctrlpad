# SPDX-License-Identifier: GPL-3.0-or-later
# Builds dist\CtrlPad-<version>-setup.exe. Needs Python 3.13, Inno Setup 6, and first:
#   pip install --require-hashes -r packaging\windows\requirements.txt
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\..\.."
$version = python -c "import ctrlpad; print(ctrlpad.__version__)"
if ($LASTEXITCODE) { exit 1 }

# The Linux half is left out: it can't be used here.
python -m PyInstaller --noconfirm --log-level WARN --windowed --name CtrlPad --icon "$PSScriptRoot\ctrlpad.ico" `
    --paths . --distpath dist --workpath dist\build --specpath dist\build `
    --exclude-module ctrlpad.helper --exclude-module ctrlpad.system `
    --exclude-module PyQt6.QtDBus --exclude-module PyQt6.QtNetwork "$PSScriptRoot\run.py"
if ($LASTEXITCODE) { exit 1 }

$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
& $iscc /Qp "/DVersion=$version" "$PSScriptRoot\ctrlpad.iss"
if ($LASTEXITCODE) { exit 1 }
Get-Item "dist\CtrlPad-$version-setup.exe" | Select-Object Name, Length
