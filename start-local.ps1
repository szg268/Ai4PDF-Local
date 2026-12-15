param(
    [switch]$Stop
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$root = $PSScriptRoot
$sourceRoot = if (Test-Path -LiteralPath (Join-Path $root 'app.py')) { $root } else { Join-Path $root 'Ai4PDF-Local' }
$appPath = Join-Path $sourceRoot 'app.py'
$port = 8766
$model = 'translategemma:12b'
$baseUrl = "http://127.0.0.1:$port"
$localHome = Join-Path $env:LOCALAPPDATA 'Ai4PDF-Local'
$dataRoot = Join-Path $localHome 'data'
$pidFile = Join-Path $localHome 'ai4pdf-local.pid'
$logFile = Join-Path $localHome 'ai4pdf-local.out.log'
$errorFile = Join-Path $localHome 'ai4pdf-local.error.log'

function Read-OwnerRecord {
    if (!(Test-Path -LiteralPath $pidFile)) {
        return $null
    }
    try {
        return Get-Content -LiteralPath $pidFile -Raw -Encoding ASCII | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Get-OwnedProcess {
    param([object]$Record)

    if ($null -eq $Record -or !($Record.processId -as [int])) {
        return $null
    }

    $processId = [int]$Record.processId
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $processId" -ErrorAction SilentlyContinue
    if ($null -eq $process -or !$process.ExecutablePath) {
        return $null
    }

    try {
        $actualExecutable = [IO.Path]::GetFullPath($process.ExecutablePath)
        $recordedExecutable = [IO.Path]::GetFullPath([string]$Record.executable)
    } catch {
        return $null
    }

    if (![string]::Equals($actualExecutable, $recordedExecutable, [StringComparison]::OrdinalIgnoreCase)) {
        return $null
    }
    if ([string]$process.CreationDate.ToString('o') -ne [string]$Record.creationDate) {
        return $null
    }

    $commandLine = [string]$process.CommandLine
    if ($commandLine.IndexOf('app.py', [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        return $null
    }
    if ($commandLine.IndexOf("--port $port", [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        return $null
    }
    return $process
}

function Get-LocalHealth {
    try {
        $health = Invoke-RestMethod -Uri "$baseUrl/api/health" -TimeoutSec 2
        if ($health.application -eq 'Ai4PDF' -and $health.localReader -eq $true) {
            return $health
        }
    } catch {
        return $null
    }
    return $null
}

function Wait-ForHealth {
    param([int]$Seconds = 20)

    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        $health = Get-LocalHealth
        if ($null -ne $health) {
            return $health
        }
        Start-Sleep -Milliseconds 250
    }
    return $null
}

function Open-Reader {
    $chromeCandidates = @(
        (Get-Command chrome.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source),
        (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe'),
        (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
    )
    $chrome = $chromeCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if ($chrome) {
        Start-Process -FilePath $chrome -ArgumentList "$baseUrl/"
    } else {
        Start-Process "$baseUrl/"
    }
}

if ($Stop) {
    $record = Read-OwnerRecord
    $ownedProcess = Get-OwnedProcess $record
    if ($null -eq $ownedProcess) {
        Write-Host 'Ai4PDF-Local is not running, or the recorded process is not owned by this launcher.'
        exit 0
    }

    $processId = [int]$ownedProcess.ProcessId
    $target = Get-Process -Id $processId -ErrorAction Stop
    $target.Kill()
    if (!$target.WaitForExit(10000)) {
        throw "Ai4PDF-Local process $processId did not stop."
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    Write-Host 'Ai4PDF-Local stopped.'
    exit 0
}

New-Item -ItemType Directory -Path $localHome -Force | Out-Null
New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null

$mutex = New-Object System.Threading.Mutex($false, "Local\Ai4PDFLocal8766")
if (!$mutex.WaitOne(30000)) { throw "Another launch is still pending." }
try {
$existingRecord = Read-OwnerRecord
$ownedProcess = Get-OwnedProcess $existingRecord
if ($null -ne $ownedProcess) {
    $health = Wait-ForHealth 5
    if ($null -ne $health) {
        Open-Reader
        exit 0
    }
    throw "The recorded Ai4PDF-Local process is running but its health check failed. Stop it with stop-local.cmd first."
}

$health = Get-LocalHealth
if ($null -ne $health) {
    Open-Reader
    exit 0
}

$listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($null -ne $listener) {
    throw "Port $port is already in use by another process. Ai4PDF-Local was not started."
}

if (!(Test-Path -LiteralPath $appPath)) {
    throw "Ai4PDF-Local source was not found at $sourceRoot."
}

$primaryPython = Join-Path $env:USERPROFILE 'anaconda3\envs\ai4pdf-local\python.exe'
$fallbackPython = Join-Path $sourceRoot '.venv\Scripts\python.exe'
$python = $null
if (Test-Path -LiteralPath $primaryPython) {
    $python = $primaryPython
} elseif (Test-Path -LiteralPath $fallbackPython) {
    $python = $fallbackPython
}
if (!$python) {
    throw "Python was not found. Expected $primaryPython or $fallbackPython."
}

& $python -c "import flask, pymupdf, requests; from PIL import Image" *> $null
if ($LASTEXITCODE -ne 0) {
    throw "Python dependencies are missing. Run Ai4PDF-Local\setup.ps1 with the selected Python environment."
}
foreach ($asset in @(
    'node_modules\pdfjs-dist\build\pdf.mjs',
    'node_modules\katex\dist\katex.mjs'
)) {
    if (!(Test-Path -LiteralPath (Join-Path $sourceRoot $asset))) {
        throw "A frontend dependency is missing: $asset. Run Ai4PDF-Local\setup.ps1."
    }
}

try {
    $models = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3
    $foundModel = @($models.models | Where-Object { $_.name -eq $model -or $_.model -eq $model }).Count -gt 0
    if (!$foundModel) {
        Write-Warning "Model $model is missing. Install it with: ollama pull $model. Offline reading remains available."
    }
} catch {
    Write-Warning "Ollama is unavailable. Start Ollama to translate; offline reading remains available."
}

$env:AI4PDF_HOME = $localHome
$env:AI4PDF_DATA = $dataRoot
$started = Start-Process -FilePath $python -ArgumentList @('app.py', '--port', "$port") `
    -WorkingDirectory $sourceRoot -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $logFile -RedirectStandardError $errorFile

Start-Sleep -Milliseconds 300
$processInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $($started.Id)" -ErrorAction SilentlyContinue
if ($null -eq $processInfo) {
    throw "Ai4PDF-Local exited during startup. See $errorFile."
}

$record = @{
    processId = $started.Id
    executable = $processInfo.ExecutablePath
    creationDate = $processInfo.CreationDate.ToString('o')
    port = $port
    app = $appPath
}
$record | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding ASCII

$health = Wait-ForHealth
if ($null -eq $health) {
    throw "Ai4PDF-Local did not become ready. Check port $port and logs in $errorFile."
}

Open-Reader
Write-Host "Ai4PDF-Local is ready at $baseUrl/."


} finally { $mutex.ReleaseMutex(); $mutex.Dispose() }
