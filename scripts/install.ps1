<#
.SYNOPSIS
Installs Janett AI on Windows: checks the tools, pulls the models, writes .env, and starts the stack.

.DESCRIPTION
Run it from the repository root. The README's Install section describes each step.

  powershell -ExecutionPolicy Bypass -File scripts\install.ps1 [-Tier full|small] [-NoStart]

.PARAMETER Tier
full: Ornith 35B with a 32K context, Ornith 9B, and bge-m3. Needs 48 GB of memory. The default.
small: Ornith 9B and bge-m3. Needs 16 GB of memory.

.PARAMETER NoStart
Pull the models and write .env, but don't start the stack.
#>
param(
    [ValidateSet("full", "small")] [string] $Tier = "full",
    [switch] $NoStart
)
$ErrorActionPreference = "Stop"

function Fail([string] $Message) {
    Write-Error $Message -ErrorAction Continue
    exit 1
}
function Step([string] $Message) { Write-Host "==> $Message" }
function Invoke-Checked([string] $What, [scriptblock] $Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { Fail "$What failed with exit code $LASTEXITCODE." }
}
# Windows PowerShell 5.1 turns redirected stderr into a terminating error under "Stop", so a check needs "Continue".
function Test-Command([scriptblock] $Command) {
    $ErrorActionPreference = "Continue"
    & $Command *> $null
    return $LASTEXITCODE -eq 0
}
function New-Secret {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { $_.ToString("x2") })
}

if (-not (Test-Path compose.yaml)) { Fail "Run this from the repository root, where compose.yaml is." }

Step "Checking the tools"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Fail "Docker isn't installed. Install Docker Desktop: winget install --id Docker.DockerDesktop -e"
}
if (-not (Test-Command { docker compose version })) { Fail "Docker Compose v2 isn't available. Update Docker Desktop." }
if (-not (Test-Command { docker info })) { Fail "Docker isn't running. Start Docker Desktop, then run this again." }
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Fail "Ollama isn't installed. Install it: winget install --id Ollama.Ollama -e"
}
if (-not (Test-Command { ollama list })) { Fail "Ollama doesn't answer. Start Ollama from the Start menu, then run this again." }

Step "Pulling the $Tier tier's models"
$models = @("ornith-1.5:9b", "bge-m3")
if ($Tier -eq "full") { $models = @("ornith-1.5:35b") + $models }
foreach ($model in $models) {
    Invoke-Checked "ollama pull $model" { ollama pull $model }
}
if ($Tier -eq "full") {
    $have = ollama list | ForEach-Object { ($_ -split "\s+")[0] }
    if ($have -notcontains "ornith-1.5:35b-32k") {
        Step "Building ornith-1.5:35b-32k, Ornith 35B with a 32K context"
        $modelfile = New-TemporaryFile
        "FROM ornith-1.5:35b`nPARAMETER num_ctx 32768" | Set-Content -Path $modelfile -Encoding ascii
        Invoke-Checked "ollama create" { ollama create ornith-1.5:35b-32k -f $modelfile.FullName }
        Remove-Item $modelfile
    }
}

if (Test-Path .env) {
    Step "Keeping the existing .env"
} else {
    Step "Writing .env with new secrets"
    $model = if ($Tier -eq "small") { "ornith-1.5:9b" } else { "ornith-1.5:35b-32k" }
    $apiKey = New-Secret
    $dbPassword = New-Secret
    $lines = Get-Content .env.example | ForEach-Object {
        $_ -replace "^JANETT_API_KEY=.*", "JANETT_API_KEY=$apiKey" `
           -replace "^JANETT_DB_PASSWORD=.*", "JANETT_DB_PASSWORD=$dbPassword" `
           -replace "^JANETT_LLM_MODEL=.*", "JANETT_LLM_MODEL=$model"
    }
    # Write without a byte order mark, which Docker Compose would read as part of the first variable's name.
    [System.IO.File]::WriteAllLines((Join-Path (Get-Location) ".env"), [string[]] $lines)
}

if ($NoStart) {
    Write-Host "Done. Start Janett AI with: docker compose up -d --build --wait"
    exit 0
}
Step "Building and starting Janett AI. The first build takes a few minutes."
Invoke-Checked "docker compose up" { docker compose up -d --build --wait }
$port = (Get-Content .env | Where-Object { $_ -match "^JANETT_UI_PORT=" }) -replace "^JANETT_UI_PORT=", ""
if (-not $port) { $port = "8050" }
Write-Host "Janett AI is running at http://localhost:$port"
if ($Tier -eq "small") { Write-Host "On the AI Enabler tab, choose Ornith 1.5 9B (local)." }
