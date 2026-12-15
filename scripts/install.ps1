<#
.SYNOPSIS
Installs Janett AI on Windows: installs WSL 2, Docker Desktop, and Ollama if they're missing, pulls the models, writes
.env, and starts the app.

.DESCRIPTION
Run it from the repository root. It asks before it installs anything, and you can run it again at any time.

  powershell -ExecutionPolicy Bypass -File scripts\install.ps1 [-Tier full|small|demo] [-Yes] [-NoStart]

.PARAMETER Tier
full: Ornith 35B with a 32K context, Ornith 9B, and bge-m3. Needs 48 GB of memory. About 30 GB to download.
small: Ornith 9B and bge-m3. Needs 16 GB of memory. About 8 GB to download.
demo: A scripted demo that replays a fixed analysis. Needs no model and no Ollama.
Without -Tier, the script suggests a tier from this machine's memory, or keeps the one in .env.

.PARAMETER Yes
Don't ask: accept the suggested tier and the software installs.

.PARAMETER NoStart
Set everything up, but don't start the app.
#>
param(
    [ValidateSet("", "full", "small", "demo")] [string] $Tier = "",
    [switch] $Yes,
    [switch] $NoStart
)
$ErrorActionPreference = "Stop"

function Fail([string] $Message) {
    [Console]::Error.WriteLine("error: $Message")
    exit 1
}
function Step([string] $Message) { Write-Host "==> $Message" }
function Test-Tool([string] $Name) { [bool] (Get-Command $Name -ErrorAction SilentlyContinue) }
function Invoke-Checked([string] $What, [scriptblock] $Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { Fail "$What failed with exit code $LASTEXITCODE." }
}
# Windows PowerShell 5.1 turns redirected stderr into a terminating error under "Stop", so a check needs "Continue".
function Test-Command([scriptblock] $Command) {
    $ErrorActionPreference = "Continue"
    $global:LASTEXITCODE = 1
    try { & $Command *> $null } catch { return $false }
    return $LASTEXITCODE -eq 0
}
function Wait-Command([int] $Seconds, [scriptblock] $Command) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while (-not (Test-Command $Command)) {
        if ((Get-Date) -gt $deadline) { return $false }
        Start-Sleep -Seconds 2
    }
    return $true
}
# Asks a yes or no question. Enter means yes.
function Confirm-Step([string] $Question) {
    if ($Yes) { return $true }
    $answer = Read-Host "$Question [Y/n]"
    return (-not $answer) -or ($answer -match "^[Yy]")
}
function New-Secret {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { $_.ToString("x2") })
}
# An installer changes the saved PATH, which this window doesn't see until it reads it again.
function Update-Path {
    $saved = @("Machine", "User") | ForEach-Object { [Environment]::GetEnvironmentVariable("Path", $_) }
    $env:Path = (@($env:Path) + $saved | Where-Object { $_ }) -join [IO.Path]::PathSeparator
}

function Get-EnvValue([string] $Name) {
    $line = Get-Content .env | Where-Object { $_ -match "^$Name=" } | Select-Object -Last 1
    if ($line) { return $line.Substring($Name.Length + 1).Trim() }
    return ""
}
function Set-EnvValue([string] $Name, [string] $Value) {
    $lines = @(Get-Content .env | ForEach-Object { if ($_ -match "^$Name=") { "$Name=$Value" } else { $_ } })
    if ($lines -notcontains "$Name=$Value") { $lines += "$Name=$Value" }
    # Write without a byte order mark, which Docker Compose would read as part of the first variable's name.
    [System.IO.File]::WriteAllLines((Join-Path (Get-Location).Path ".env"), [string[]] $lines)
}
function Get-EnvTier {
    if ((Get-EnvValue "JANETT_SCRIPTED_MODEL") -eq "1" -and (Get-EnvValue "JANETT_EMBED_MODEL") -eq "hash") {
        return "demo"
    }
    if ((Get-EnvValue "JANETT_LLM_MODEL") -eq "ornith-1.5:9b") { return "small" }
    return "full"
}

function Select-Tier {
    $gb = [math]::Floor((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
    # Windows reports less than the installed memory, so the limits sit a little under 48 and 16.
    $suggested = if ($gb -ge 44) { "full" } elseif ($gb -ge 14) { "small" } else { "demo" }
    Write-Host "This machine has about $gb GB of memory, so the $suggested tier fits it."
    Write-Host "  full   The best results. Needs 48 GB of memory and a 30 GB download."
    Write-Host "  small  A smaller model. Needs 16 GB of memory and an 8 GB download."
    Write-Host "  demo   Replays a fixed analysis, with no AI model to download."
    if ($Yes) { return $suggested }
    while ($true) {
        $answer = Read-Host "Which tier? Press Enter for $suggested"
        if (-not $answer) { return $suggested }
        if (@("full", "small", "demo") -contains $answer) { return $answer.ToLower() }
        Write-Host "Type full, small, or demo."
    }
}

function Install-Wsl {
    Step "Turning on WSL 2, which Docker Desktop needs. Windows asks for permission."
    try {
        $process = Start-Process wsl.exe -ArgumentList "--install", "--no-distribution" -Verb RunAs -Wait -PassThru
    } catch {
        Fail "WSL 2 wasn't installed, because Windows didn't get permission. $manual"
    }
    if ($process.ExitCode -ne 0) {
        Fail "WSL 2 didn't install (exit code $($process.ExitCode)). Open PowerShell as administrator and run: wsl --install"
    }
    Write-Host ""
    Write-Host "Restart Windows now. Then open PowerShell in this folder and run this script again. It goes on from here."
    exit 0
}
function Install-Package([string] $Name, [string] $Id) {
    Step "Installing $Name. Windows might ask for permission."
    Invoke-Checked "Installing $Name" { winget install --id $Id -e --source winget }
    Update-Path
}
function Start-App([string] $Name, [string[]] $Paths) {
    $path = $Paths | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($path) { Start-Process $path } else { Write-Host "Open $Name from the Start menu." }
}

$manual = "See 'Install the tools by hand' in README.md."
if (-not ((Test-Path compose.yaml) -and (Test-Path .env.example))) {
    Fail "Run this from the repository root, where compose.yaml is."
}

if (-not $Tier) {
    if (Test-Path .env) {
        $Tier = Get-EnvTier
        Step "Using the $Tier tier, as .env does. To change it, add -Tier."
    } else {
        $Tier = Select-Tier
    }
}

Step "Checking the tools"
Update-Path
$needDocker = -not (Test-Tool "docker")
$needWsl = $needDocker -and -not (Test-Command { wsl.exe --version })
$needOllama = ($Tier -ne "demo") -and -not (Test-Tool "ollama")
$missing = @()
if ($needWsl) { $missing += "WSL 2" }
if ($needDocker) { $missing += "Docker Desktop" }
if ($needOllama) { $missing += "Ollama" }
if ($missing) {
    Write-Host "This machine needs: $($missing -join ', ')"
    if ($needDocker) {
        Write-Host "Docker Desktop is free for personal use, education, and small businesses. Larger companies and"
        Write-Host "government agencies need a paid plan: https://docs.docker.com/subscription/desktop-license/"
    }
    if ($needWsl) { Write-Host "Windows must restart after WSL 2 is turned on. Save your work first." }
    if (-not (Test-Tool "winget")) {
        Fail "winget isn't available. Install App Installer from the Microsoft Store, then run this again. $manual"
    }
    if (-not (Confirm-Step "Install it now?")) { Fail "Nothing was installed. $manual" }
    if ($needWsl) { Install-Wsl }
    if ($needDocker) { Install-Package "Docker Desktop" "Docker.DockerDesktop" }
    if ($needOllama) { Install-Package "Ollama" "Ollama.Ollama" }
}
if (-not (Test-Tool "docker")) { Fail "Docker is installed, but this window can't find it. Open a new PowerShell window and run this again." }

if (-not (Test-Command { docker info })) {
    Step "Starting Docker Desktop. If it opens a window, accept its terms. You can skip signing in."
    Start-App "Docker Desktop" @(
        "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
        "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe"
    )
    if (-not (Wait-Command 600 { docker info })) {
        Fail "Docker Desktop didn't start within 10 minutes. Open it, follow what it says, then run this again. A restart of Windows might help."
    }
}
if (-not (Test-Command { docker compose version })) { Fail "Docker Compose v2 isn't available. Update Docker Desktop." }

if ($Tier -ne "demo") {
    if (-not (Test-Tool "ollama")) { Fail "Ollama is installed, but this window can't find it. Open a new PowerShell window and run this again." }
    if (-not (Test-Command { ollama list })) {
        Step "Starting Ollama"
        Start-App "Ollama" @("$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe")
        if (-not (Wait-Command 60 { ollama list })) { Fail "Ollama doesn't answer. Start Ollama from the Start menu, then run this again." }
    }

    Step "Downloading the $Tier tier's models. If this stops, run the script again, and it picks up where it left off."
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
}

$isNew = -not (Test-Path .env)
if ($isNew) {
    Step "Writing .env with new secrets"
    Copy-Item .env.example .env
    Set-EnvValue "JANETT_API_KEY" (New-Secret)
    Set-EnvValue "JANETT_DB_PASSWORD" (New-Secret)
}
if (-not $isNew -and (Get-EnvTier) -eq $Tier) {
    Step "Keeping the existing .env"
} else {
    if (-not $isNew) { Step "Changing .env to the $Tier tier, and keeping its secrets" }
    if ($Tier -eq "full") { Set-EnvValue "JANETT_LLM_MODEL" "ornith-1.5:35b-32k" }
    if ($Tier -eq "small") { Set-EnvValue "JANETT_LLM_MODEL" "ornith-1.5:9b" }
    if ($Tier -eq "demo") {
        Set-EnvValue "JANETT_SCRIPTED_MODEL" "1"
        Set-EnvValue "JANETT_EMBED_MODEL" "hash"
    } else {
        Set-EnvValue "JANETT_SCRIPTED_MODEL" ""
        Set-EnvValue "JANETT_EMBED_MODEL" "bge-m3"
    }
}

if ($NoStart) {
    Write-Host "Done. Start Janett AI with: docker compose up -d --build --wait"
    exit 0
}
Step "Building and starting Janett AI. The first build takes a few minutes."
Invoke-Checked "docker compose up" { docker compose up -d --build --wait }
$port = Get-EnvValue "JANETT_UI_PORT"
if (-not $port) { $port = "8050" }
$bind = Get-EnvValue "JANETT_UI_BIND"
if (@("", "127.0.0.1", "0.0.0.0") -contains $bind) { $bind = "localhost" }
$url = "http://${bind}:$port"
if ($Tier -ne "demo") {
    # Single quotes only: Windows PowerShell 5.1 drops double quotes inside an argument.
    $check = "import os, urllib.request as u; u.urlopen(os.environ['JANETT_OLLAMA_HOST'] + '/api/tags', timeout=10)"
    if (-not (Test-Command { docker compose exec -T api python -c $check })) {
        Fail "Janett AI started at $url, but it can't reach Ollama, so the AI features won't work. Check that Ollama runs in the system tray."
    }
}
Write-Host ""
Write-Host "Janett AI is running. Open $url in your browser."
if ($Tier -eq "small") { Write-Host "On the AI Enabler tab, choose Ornith 1.5 9B (local)." }
if ($Tier -eq "demo") { Write-Host "On the AI Enabler tab, choose Scripted demo (no model)." }
Write-Host "To stop it, run: docker compose down"
