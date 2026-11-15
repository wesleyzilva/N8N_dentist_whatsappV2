# Setup em um comando (Windows / PowerShell):  .\setup.ps1
# Se o PowerShell bloquear scripts: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = (Get-Command py -ErrorAction SilentlyContinue)
if ($py) { $python = "py"; $pyArgs = @("-3") } else { $python = "python"; $pyArgs = @() }

if (-not (Test-Path ".venv")) {
    Write-Host "Criando ambiente virtual .venv ..."
    & $python @pyArgs -m venv .venv
}
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $venvPy -m pip install -q --upgrade pip
& $venvPy -m scripts.setup @args
Write-Host ""
Write-Host "Para usar depois:  .\.venv\Scripts\Activate.ps1"
