param(
    [string]$Environment = ".venv-windows-m71",
    [string]$EvidenceDirectory = "m71-windows-evidence",
    [switch]$AutomatedOnly
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$Evidence = Join-Path $Root $EvidenceDirectory
$Sandbox = Join-Path $env:TEMP "NOX_FLOW M7.1 Vídeos"
New-Item -ItemType Directory -Force $Evidence, $Sandbox | Out-Null
New-Item -ItemType Directory -Force (Join-Path $Sandbox "AppData\Roaming") | Out-Null
New-Item -ItemType Directory -Force (Join-Path $Sandbox "AppData\Local") | Out-Null

$env:APPDATA = Join-Path $Sandbox "AppData\Roaming"
$env:LOCALAPPDATA = Join-Path $Sandbox "AppData\Local"
$env:TEMP = Join-Path $Sandbox "Temp"
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
$env:UV_PROJECT_ENVIRONMENT = $Environment
$Scripts = Join-Path $Root "$Environment\Scripts"
$Transcript = Join-Path $Evidence "m71-windows-smoke.log"
Start-Transcript -Path $Transcript -Force

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program falhou com código $LASTEXITCODE."
    }
}

function Read-PassFail([string]$Prompt) {
    $Answer = (Read-Host "$Prompt [PASS/FAIL]").Trim().ToUpperInvariant()
    if ($Answer -notin @("PASS", "FAIL")) {
        throw "Resposta inválida; use somente PASS ou FAIL."
    }
    return $Answer
}

function Get-DescendantProcessIds([int]$RootId) {
    $Pending = [System.Collections.Generic.Queue[int]]::new()
    $Found = [System.Collections.Generic.List[int]]::new()
    $Pending.Enqueue($RootId)
    while ($Pending.Count -gt 0) {
        $ParentId = $Pending.Dequeue()
        $Children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $ParentId")
        foreach ($Child in $Children) {
            $ChildId = [int]$Child.ProcessId
            if (-not $Found.Contains($ChildId)) {
                $Found.Add($ChildId)
                $Pending.Enqueue($ChildId)
            }
        }
    }
    return @($Found)
}

try {
    Invoke-Checked "uv" @("lock", "--check")
    Invoke-Checked "uv" @("sync", "--frozen", "--extra", "dev", "--python", "3.12.13")

    Invoke-Checked (Join-Path $Scripts "python.exe") @("--version")
    Invoke-Checked "ffmpeg" @("-version")
    Invoke-Checked "ffprobe" @("-version")
    $env:NOXFLOW_TEST_FFMPEG = (Get-Command ffmpeg -ErrorAction Stop).Source
    $env:NOXFLOW_TEST_FFPROBE = (Get-Command ffprobe -ErrorAction Stop).Source
    Invoke-Checked (Join-Path $Scripts "ruff.exe") @("check", "src", "tests")
    Invoke-Checked (Join-Path $Scripts "ruff.exe") @("format", "--check", "src", "tests")
    Invoke-Checked (Join-Path $Scripts "mypy.exe") @("--no-incremental")
    Invoke-Checked (Join-Path $Scripts "pytest.exe") @("-q")

    foreach ($Scale in @(1, 1.25, 1.5, 1.75)) {
        $env:QT_QPA_PLATFORM = "windows"
        Invoke-Checked (Join-Path $Scripts "python.exe") @(
            "tests/manual/m71_gui_probe.py",
            "--scale", "$Scale",
            "--physical-width", "1024",
            "--physical-height", "640"
        )
    }

    if ($AutomatedOnly) {
        $AutomaticResults = [ordered]@{
            windows = (Get-CimInstance Win32_OperatingSystem).Caption
            windows_version = (Get-CimInstance Win32_OperatingSystem).Version
            automatic_gates = "PASS"
            ffmpeg_integrations = "PASS"
            qt_windows_100 = "PASS"
            qt_windows_125 = "PASS"
            qt_windows_150 = "PASS"
            qt_windows_175 = "PASS"
            physical_keyboard = "NÃO VALIDADO"
            physical_1024x640 = "NÃO VALIDADO"
            physical_scaling = "NÃO VALIDADO"
        }
        $AutomaticResultPath = Join-Path $Evidence "m71-windows-automatic-results.json"
        $AutomaticResults | ConvertTo-Json | Set-Content -Encoding utf8 $AutomaticResultPath
        Write-Host "Smoke automático Windows concluído. Evidências: $Evidence"
        return
    }

    Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
    $Gui = Start-Process -FilePath (Join-Path $Scripts "noxflow-gui.exe") -PassThru
    if (-not $Gui.WaitForInputIdle(15000)) {
        throw "A janela não ficou pronta para interação no prazo."
    }
    $TrackerStop = Join-Path $Sandbox "stop-process-tracker"
    $TrackerOutput = Join-Path $Sandbox "owned-processes.txt"
    Remove-Item $TrackerStop, $TrackerOutput -Force -ErrorAction SilentlyContinue
    $Tracker = Start-Job -ArgumentList $Gui.Id, $TrackerStop, $TrackerOutput -ScriptBlock {
        param([int]$RootId, [string]$StopPath, [string]$OutputPath)
        $Known = [System.Collections.Generic.HashSet[int]]::new()
        $Known.Add($RootId) | Out-Null
        while (-not (Test-Path $StopPath)) {
            $Processes = @(Get-CimInstance Win32_Process)
            $Added = $true
            while ($Added) {
                $Added = $false
                foreach ($Process in $Processes) {
                    if ($Known.Contains([int]$Process.ParentProcessId) -and
                        $Known.Add([int]$Process.ProcessId)) {
                        $Added = $true
                    }
                }
            }
            $Known | Sort-Object | Set-Content -Encoding ascii $OutputPath
            Start-Sleep -Milliseconds 100
        }
        return @($Known)
    }

    $Results = [ordered]@{}
    $Results["startup_seis_paginas"] = Read-PassFail `
        "A janela abriu sem traceback e as seis páginas abrem pelo teclado"
    $Results["teclado_fluxo"] = Read-PassFail `
        "Sem mouse: URL/Shorts/playlist/canal, Resultados, seleção, fila, Downloads, Histórico, Configurações e Diagnóstico foram operados sem focus trap"
    $Results["midia_fila_historico"] = Read-PassFail `
        "Vídeo, MP3 ou legenda; enqueue/progresso/pause/retomar/cancelar; e Histórico abrir arquivo/pasta funcionaram no path Unicode"
    $Results["shutdown_ativo"] = Read-PassFail `
        "O app foi fechado durante operação FFmpeg ativa e encerrou normalmente"

    if (-not $Gui.WaitForExit(15000)) {
        throw "O aplicativo não encerrou no prazo após o fechamento solicitado."
    }
    New-Item -ItemType File -Force $TrackerStop | Out-Null
    Wait-Job $Tracker -Timeout 5 | Out-Null
    $OwnedProcessIds = @($Gui.Id)
    if (Test-Path $TrackerOutput) {
        $OwnedProcessIds += @(Get-Content $TrackerOutput | ForEach-Object { [int]$_ })
    }
    $OwnedProcessIds += @(Receive-Job $Tracker -ErrorAction SilentlyContinue)
    Remove-Job $Tracker -Force -ErrorAction SilentlyContinue
    $OwnedProcessIds = @($OwnedProcessIds | Sort-Object -Unique)
    foreach ($ProcessId in $OwnedProcessIds) {
        if (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) {
            throw "O processo pertencente ao smoke $ProcessId permaneceu ativo."
        }
    }

    foreach ($ScaleLabel in @("100%", "125%", "150%", "175%")) {
        $Results["escala_$ScaleLabel"] = Read-PassFail `
            "$ScaleLabel físico em 1024x640: sidebar, seis páginas, ações essenciais e diálogos estão visíveis ou alcançáveis por scroll, sem corte"
    }

    $ResultPath = Join-Path $Evidence "m71-windows-results.json"
    $Results | ConvertTo-Json | Set-Content -Encoding utf8 $ResultPath
    if ($Results.Values -contains "FAIL") {
        throw "O smoke registrou FAIL; consulte $ResultPath."
    }
    Write-Host "Smoke M7.1 Windows concluído com PASS. Evidências: $Evidence"
}
finally {
    Stop-Transcript
}
