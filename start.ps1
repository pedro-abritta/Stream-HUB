# Inicia o StreamHub. Cria o ambiente virtual e instala/atualiza as dependências quando precisa.
# Uso: no PowerShell, dentro desta pasta: .\start.ps1

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Criei o arquivo .env. Preencha os Client IDs e Secrets da Twitch e da Kick e rode de novo." -ForegroundColor Yellow
    notepad .env
    exit
}

if (-not (Test-Path ".venv")) {
    Write-Host "Criando ambiente virtual..." -ForegroundColor Cyan
    python -m venv .venv
}

# Reinstala as dependências só quando o requirements.txt muda
$reqHash = (Get-FileHash "requirements.txt" -Algorithm SHA256).Hash
$hashFile = ".venv\.requirements.sha256"
$installed = if (Test-Path $hashFile) { Get-Content $hashFile } else { "" }
if ($reqHash -ne $installed) {
    Write-Host "Instalando dependências..." -ForegroundColor Cyan
    & .\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
    & .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar dependências" }
    Set-Content -Path $hashFile -Value $reqHash
}

& .\.venv\Scripts\python.exe -m app.main
