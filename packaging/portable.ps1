[CmdletBinding()]
param([ValidateSet("start","stop","status","setup-code","build","resume","check")][string]$Action = "start")
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Port = $env:BA_PORTABLE_PORT
if (-not $Port) { $Port = '8790' }
if ($Port -notmatch '^[1-9][0-9]{3,4}$' -or [int]$Port -lt 1024 -or [int]$Port -gt 65535) { throw 'Port 1024-65535 verwenden.' }
$env:BA_PORTABLE_PORT = $Port
$env:COMPOSE_PROFILES = $null
$env:COMPOSE_FILE = $null
$env:COMPOSE_PROJECT_NAME = $null
$env:COMPOSE_ENV_FILES = $null
$DockerBinary = (Get-Command docker.exe -CommandType Application).Source
$Endpoint = & $DockerBinary context inspect --format '{{.Endpoints.docker.Host}}'
if ($LASTEXITCODE -ne 0 -or $Endpoint -notmatch '^npipe:/+\./pipe/' -or ($env:DOCKER_HOST -and $env:DOCKER_HOST -notmatch '^npipe:/+\./pipe/')) { throw 'Lokalen Docker-Desktop-Kontext mit Linux-Containern verwenden.' }
function Invoke-BooksAudioCompose {
    & $DockerBinary compose --env-file (Join-Path $PSScriptRoot 'local.env') --project-name books-audio-portable --file (Join-Path $PSScriptRoot 'compose.local.yaml') @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose fehlgeschlagen ($LASTEXITCODE)." }
}
Invoke-BooksAudioCompose config --quiet
switch ($Action) {
    'check'      { return }
    'status'     { Invoke-BooksAudioCompose ps --all; return }
    'stop'       { Invoke-BooksAudioCompose stop; return }
    'setup-code' { Invoke-BooksAudioCompose exec -T books-audio cat /admin-state/web-auth/setup-token; return }
    'build'      { Invoke-BooksAudioCompose build books-audio; return }
    'start'      { Invoke-BooksAudioCompose build books-audio }
}
Invoke-BooksAudioCompose up --detach --no-build --pull never --wait --wait-timeout 150
Write-Output "Books & Audio · http://127.0.0.1:$Port/"
Write-Output 'Einrichtungscode einmalig mit portable.ps1 setup-code abrufen.'
if ($Action -eq 'start') { Start-Process "http://127.0.0.1:$Port/" }
