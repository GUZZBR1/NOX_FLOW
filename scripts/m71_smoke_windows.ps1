param(
    [string]$Environment = ".venv-windows-m71",
    [string]$EvidenceDirectory = "m71-windows-evidence",
    [string]$PhysicalDisplay = "\\.\DISPLAY2",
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
$ResultPath = Join-Path $Evidence "m71-windows-results.json"
$Gui = $null
$ScaleGui = $null
$Tracker = $null
$TrackerStop = $null
$TrackerOutput = $null
$OwnedProcessIds = @()
$OwnedProcessIdentities = @()
$Sequence = [System.Collections.Generic.List[object]]::new()
$Results = [ordered]@{}
$PhysicalEvidence = [ordered]@{}
$RunCompleted = $false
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

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class M71WindowEvidence {
    public delegate bool MonitorEnumProc(IntPtr monitor, IntPtr hdc, IntPtr rect, IntPtr data);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct MONITORINFOEX {
        public int Size;
        public RECT Monitor;
        public RECT Work;
        public uint Flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string Device;
    }

    [DllImport("user32.dll")]
    public static extern bool EnumDisplayMonitors(
        IntPtr hdc, IntPtr clip, MonitorEnumProc callback, IntPtr data);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern bool GetMonitorInfo(IntPtr monitor, ref MONITORINFOEX info);

    [DllImport("user32.dll")]
    public static extern uint GetDpiForWindow(IntPtr window);

    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr window, out RECT rect);

    [DllImport("user32.dll")]
    public static extern bool GetClientRect(IntPtr window, out RECT rect);

    [DllImport("user32.dll")]
    public static extern bool SetWindowPos(
        IntPtr window, IntPtr insertAfter, int x, int y, int width, int height, uint flags);

    [DllImport("user32.dll")]
    public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
}
"@

function Get-DisplayGeometry([string]$DeviceName) {
    $Match = $null
    $Callback = [M71WindowEvidence+MonitorEnumProc]{
        param([IntPtr]$Monitor, [IntPtr]$Hdc, [IntPtr]$Rect, [IntPtr]$Data)
        $Info = [M71WindowEvidence+MONITORINFOEX]::new()
        $Info.Size = [Runtime.InteropServices.Marshal]::SizeOf($Info)
        if ([M71WindowEvidence]::GetMonitorInfo($Monitor, [ref]$Info) -and
            $Info.Device -eq $DeviceName) {
            $script:MatchedDisplay = $Info
        }
        return $true
    }
    $script:MatchedDisplay = $null
    $PreviousContext = [M71WindowEvidence]::SetThreadDpiAwarenessContext([IntPtr](-4))
    try {
        if (-not [M71WindowEvidence]::EnumDisplayMonitors([IntPtr]::Zero, [IntPtr]::Zero, $Callback, [IntPtr]::Zero)) {
            throw "Não foi possível enumerar os monitores físicos."
        }
    }
    finally {
        if ($PreviousContext -ne [IntPtr]::Zero) {
            [M71WindowEvidence]::SetThreadDpiAwarenessContext($PreviousContext) | Out-Null
        }
    }
    $Match = $script:MatchedDisplay
    Remove-Variable MatchedDisplay -Scope Script -ErrorAction SilentlyContinue
    if ($null -eq $Match) {
        throw "Monitor $DeviceName não encontrado."
    }
    return $Match
}

function Get-MainWindowHandle([Diagnostics.Process]$Process) {
    $Deadline = [DateTime]::UtcNow.AddSeconds(15)
    do {
        $CandidateIds = @($Process.Id) + @(Get-DescendantProcessIds $Process.Id)
        foreach ($CandidateId in $CandidateIds) {
            $Candidate = Get-Process -Id $CandidateId -ErrorAction SilentlyContinue
            if ($null -eq $Candidate) {
                continue
            }
            $Candidate.Refresh()
            if ($Candidate.MainWindowHandle -ne [IntPtr]::Zero) {
                return $Candidate.MainWindowHandle
            }
        }
        Start-Sleep -Milliseconds 100
    } while ([DateTime]::UtcNow -lt $Deadline)
    throw "A janela do NoxFlow não ficou disponível no prazo."
}

function Set-PhysicalWindowTarget(
    [Diagnostics.Process]$Process,
    [M71WindowEvidence+MONITORINFOEX]$Display,
    [double]$ExpectedScale
) {
    $Handle = Get-MainWindowHandle $Process
    $PreviousContext = [M71WindowEvidence]::SetThreadDpiAwarenessContext([IntPtr](-4))
    try {
        $WorkWidth = $Display.Work.Right - $Display.Work.Left
        $WorkHeight = $Display.Work.Bottom - $Display.Work.Top
        if (-not [M71WindowEvidence]::SetWindowPos(
            $Handle,
            [IntPtr]::Zero,
            $Display.Work.Left,
            $Display.Work.Top,
            $WorkWidth,
            $WorkHeight,
            0x0004
        )) {
            throw "Não foi possível posicionar a janela dentro da área útil do monitor."
        }
        Start-Sleep -Milliseconds 250
        $Rect = [M71WindowEvidence+RECT]::new()
        $Client = [M71WindowEvidence+RECT]::new()
        if (-not [M71WindowEvidence]::GetWindowRect($Handle, [ref]$Rect) -or
            -not [M71WindowEvidence]::GetClientRect($Handle, [ref]$Client)) {
            throw "Não foi possível medir a janela física."
        }
        $Dpi = [M71WindowEvidence]::GetDpiForWindow($Handle)
    }
    finally {
        if ($PreviousContext -ne [IntPtr]::Zero) {
            [M71WindowEvidence]::SetThreadDpiAwarenessContext($PreviousContext) | Out-Null
        }
    }
    $Width = $Client.Right - $Client.Left
    $Height = $Client.Bottom - $Client.Top
    $OuterWidth = $Rect.Right - $Rect.Left
    $OuterHeight = $Rect.Bottom - $Rect.Top
    $ExpectedDpi = [int][Math]::Round(96 * $ExpectedScale)
    if ([Math]::Abs($Dpi - $ExpectedDpi) -gt 1) {
        throw "DPI real $Dpi não corresponde à escala solicitada ($ExpectedDpi)."
    }
    if ($Rect.Left -lt $Display.Work.Left -or $Rect.Top -lt $Display.Work.Top -or
        $Rect.Right -gt $Display.Work.Right -or $Rect.Bottom -gt $Display.Work.Bottom) {
        throw "A janela excede a área útil do desktop físico 1024x640."
    }
    return [ordered]@{
        display = $Display.Device
        monitor_pixels = @(
            ($Display.Monitor.Right - $Display.Monitor.Left),
            ($Display.Monitor.Bottom - $Display.Monitor.Top)
        )
        work_area_pixels = @(
            ($Display.Work.Right - $Display.Work.Left),
            ($Display.Work.Bottom - $Display.Work.Top)
        )
        client_pixels = @($Width, $Height)
        outer_window_pixels = @($OuterWidth, $OuterHeight)
        dpi = $Dpi
        scale_percent = [int][Math]::Round(($Dpi / 96.0) * 100)
    }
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

function Stop-OwnedProcessTree([Diagnostics.Process]$RootProcess) {
    try {
        $RootProcess.Refresh()
        if (-not $RootProcess.HasExited) {
            $script:OwnedProcessIds += $RootProcess.Id
            $RootProcess.Kill()
        }
    }
    catch {
        Write-Warning "Não foi possível encerrar o processo raiz próprio $($RootProcess.Id): $_"
    }

    foreach ($Identity in @($script:OwnedProcessIdentities)) {
        $Process = Get-Process -Id $Identity.pid -ErrorAction SilentlyContinue
        try {
            if ($null -ne $Process -and
                $Process.StartTime.ToFileTimeUtc() -eq $Identity.start_time_filetime -and
                -not $Process.HasExited) {
                $script:OwnedProcessIds += $Process.Id
                $Process.Kill()
            }
        }
        catch {
            Write-Warning "Não foi possível encerrar o descendente próprio $($Identity.pid): $_"
        }
    }
}

function Stop-OwnedTracker {
    if ($null -ne $script:TrackerStop) {
        New-Item -ItemType File -Force $script:TrackerStop -ErrorAction SilentlyContinue | Out-Null
    }
    if ($null -ne $script:Tracker) {
        Wait-Job $script:Tracker -Timeout 5 -ErrorAction SilentlyContinue | Out-Null
        Receive-Job $script:Tracker -ErrorAction SilentlyContinue | Out-Null
        Remove-Job $script:Tracker -Force -ErrorAction SilentlyContinue
        $script:Tracker = $null
    }
    if ($null -ne $script:TrackerOutput -and (Test-Path $script:TrackerOutput)) {
        $script:OwnedProcessIdentities += @(
            Get-Content $script:TrackerOutput |
                Where-Object { $_ -match '^\d+\|\d+$' } |
                ForEach-Object {
                    $Parts = $_ -split '\|', 2
                    [ordered]@{ pid = [int]$Parts[0]; start_time_filetime = [long]$Parts[1] }
                }
        )
        $script:OwnedProcessIds += @($script:OwnedProcessIdentities | ForEach-Object { $_.pid })
    }
}

function Assert-OwnedProcessesExited {
    $StillActive = @()
    foreach ($Identity in $script:OwnedProcessIdentities) {
        $Process = Get-Process -Id $Identity.pid -ErrorAction SilentlyContinue
        if ($null -ne $Process -and
            $Process.StartTime.ToFileTimeUtc() -eq $Identity.start_time_filetime) {
            $StillActive += $Identity
        }
    }
    $script:OwnedProcessIdentities = @($StillActive)
    $script:OwnedProcessIds = @($StillActive | ForEach-Object { $_.pid })
    if ($StillActive.Count -gt 0) {
        throw "Processos pertencentes ao smoke permaneceram ativos: $($script:OwnedProcessIds -join ', ')."
    }
}

function Confirm-OwnedRootExited([Diagnostics.Process]$Process) {
    $Process.Refresh()
    if (-not $Process.HasExited) {
        throw "O processo pertencente ao smoke $($Process.Id) permaneceu ativo."
    }
    $script:OwnedProcessIds = @($script:OwnedProcessIds | Where-Object { $_ -ne $Process.Id })
}

function Add-ManualCheck([string]$Id, [string]$Prompt) {
    $Result = Read-PassFail $Prompt
    $Sequence.Add([ordered]@{
        order = $Sequence.Count + 1
        id = $Id
        result = $Result
        recorded_at = [DateTime]::UtcNow.ToString("o")
    })
    return $Result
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
    $null = Get-MainWindowHandle $Gui
    $TrackerStop = Join-Path $Sandbox "stop-process-tracker"
    $TrackerOutput = Join-Path $Sandbox "owned-processes.txt"
    Remove-Item $TrackerStop, $TrackerOutput -Force -ErrorAction SilentlyContinue
    $Gui.Refresh()
    $RootStartFileTime = $Gui.StartTime.ToFileTimeUtc()
    $Tracker = Start-Job -ArgumentList $Gui.Id, $RootStartFileTime, $TrackerStop, $TrackerOutput -ScriptBlock {
        param([int]$RootId, [long]$RootStartFileTime, [string]$StopPath, [string]$OutputPath)
        $Active = [System.Collections.Generic.Dictionary[int,long]]::new()
        $Observed = [System.Collections.Generic.HashSet[string]]::new()
        $RootObserved = $false
        while (-not (Test-Path $StopPath)) {
            $Processes = @(Get-CimInstance Win32_Process)
            $Root = $Processes | Where-Object { [int]$_.ProcessId -eq $RootId } | Select-Object -First 1
            if (-not $RootObserved -and $null -ne $Root -and
                $Root.CreationDate.ToFileTimeUtc() -eq $RootStartFileTime) {
                $Active.Add($RootId, $RootStartFileTime)
                $Observed.Add("$RootId|$RootStartFileTime") | Out-Null
                $RootObserved = $true
            }

            $CurrentById = @{}
            foreach ($Process in $Processes) {
                $CurrentById[[int]$Process.ProcessId] = $Process
            }
            foreach ($KnownId in @($Active.Keys)) {
                $Current = $CurrentById[$KnownId]
                if ($null -eq $Current -or
                    $Current.CreationDate.ToFileTimeUtc() -ne $Active[$KnownId]) {
                    $Active.Remove($KnownId)
                }
            }
            $Added = $true
            while ($Added) {
                $Added = $false
                foreach ($Process in $Processes) {
                    $ProcessId = [int]$Process.ProcessId
                    if ($Active.ContainsKey([int]$Process.ParentProcessId) -and
                        -not $Active.ContainsKey($ProcessId)) {
                        $Created = $Process.CreationDate.ToFileTimeUtc()
                        $Active.Add($ProcessId, $Created)
                        $Observed.Add("$ProcessId|$Created") | Out-Null
                        $Added = $true
                    }
                }
            }
            $Observed |
                Sort-Object |
                Set-Content -Encoding ascii $OutputPath
            Start-Sleep -Milliseconds 100
        }
    }

    $Results["startup_seis_paginas"] = Add-ManualCheck "startup_seis_paginas" `
        "A janela abriu sem traceback e as seis páginas abrem pelo teclado"
    $Results["teclado_fluxo"] = Add-ManualCheck "teclado_fluxo" `
        "Sem mouse: Ctrl+L, Tab, Shift+Tab, Enter, Espaço, Esc e setas completaram o fluxo sem focus trap"
    $Results["video"] = Add-ManualCheck "video" `
        "Um vídeo real pequeno foi analisado, baixado e validado com ffprobe"
    $Results["mp3"] = Add-ManualCheck "mp3" `
        "Uma saída MP3 real foi gerada e bitrate, metadata e reprodução foram validados"
    $Results["legenda"] = Add-ManualCheck "legenda" `
        "Uma legenda real existente foi descoberta, gerada e validada"
    $Results["fila_estados"] = Add-ManualCheck "fila_estados" `
        "A fila exibiu enqueue, waiting, running, progress e complete coerentes"
    $Results["fila_pause"] = Add-ManualCheck "fila_pause" `
        "Pause foi acionado durante uma operação aplicável e o estado persistido ficou coerente"
    $Results["fila_resume"] = Add-ManualCheck "fila_resume" `
        "Resume foi acionado no item pausado e o processamento continuou"
    $Results["fila_cancel"] = Add-ManualCheck "fila_cancel" `
        "Cancel foi acionado numa operação controlada e o estado persistido ficou coerente"
    $Results["fila_retry"] = Add-ManualCheck "fila_retry" `
        "Retry foi acionado num cenário transitório seguro e concluiu coerentemente"
    $Results["historico_arquivo"] = Add-ManualCheck "historico_arquivo" `
        "O item concluído apareceu no Histórico e Abrir arquivo abriu o artefato correto"
    $Results["historico_pasta"] = Add-ManualCheck "historico_pasta" `
        "Abrir pasta abriu somente o diretório do artefato correto"
    $Results["settings_persistencia"] = Add-ManualCheck "settings_persistencia" `
        "Configurações foram salvas, o app foi fechado e reaberto, e os valores persistiram"
    $Results["diagnostico"] = Add-ManualCheck "diagnostico" `
        "Diagnóstico detectou yt-dlp, FFmpeg, ffprobe, banco, diretórios e espaço corretamente"
    $Results["path_unicode"] = Add-ManualCheck "path_unicode" `
        "Download, Histórico e abertura funcionaram no destino com espaços e Unicode isolado pelo smoke"
    $Results["shutdown_ativo"] = Add-ManualCheck "shutdown_ativo" `
        "O app foi fechado durante operação FFmpeg ativa e encerrou normalmente"

    if (-not $Gui.WaitForExit(15000)) {
        throw "O aplicativo não encerrou no prazo após o fechamento solicitado."
    }
    $OwnedProcessIds = @($Gui.Id)
    Stop-OwnedTracker
    $OwnedProcessIds = @($OwnedProcessIds | Sort-Object -Unique)
    Assert-OwnedProcessesExited
    Confirm-OwnedRootExited $Gui
    $Gui = $null

    foreach ($Scale in @(
        [ordered]@{ Label = "100%"; Factor = 1.0 },
        [ordered]@{ Label = "125%"; Factor = 1.25 },
        [ordered]@{ Label = "150%"; Factor = 1.5 },
        [ordered]@{ Label = "175%"; Factor = 1.75 }
    )) {
        Read-Host "Configure $PhysicalDisplay na escala real $($Scale.Label) do Windows e pressione Enter para abrir uma nova sessão"
        $Display = Get-DisplayGeometry $PhysicalDisplay
        $DisplayWidth = $Display.Monitor.Right - $Display.Monitor.Left
        $DisplayHeight = $Display.Monitor.Bottom - $Display.Monitor.Top
        $WorkWidth = $Display.Work.Right - $Display.Work.Left
        $WorkHeight = $Display.Work.Bottom - $Display.Work.Top
        if ($DisplayWidth -ne 1024 -or $DisplayHeight -ne 640) {
            throw "$PhysicalDisplay está em ${DisplayWidth}x${DisplayHeight}; o gate exige resolução física exata 1024x640. Resultado: NÃO VALIDADO."
        }
        $ScaleGui = Start-Process -FilePath (Join-Path $Scripts "noxflow-gui.exe") -PassThru
        $OwnedProcessIds += $ScaleGui.Id
        $Measurement = Set-PhysicalWindowTarget $ScaleGui $Display $Scale.Factor
        $PhysicalEvidence["escala_$($Scale.Label)"] = $Measurement
        $Results["escala_$($Scale.Label)"] = Add-ManualCheck "escala_$($Scale.Label)" `
            "$($Scale.Label) real medido (DPI $($Measurement.dpi)), janela contida na área útil do desktop físico 1024x640 em ${PhysicalDisplay}: sidebar, seis páginas, ações essenciais e diálogos estão alcançáveis por scroll, sem corte"
        Read-Host "Feche esta sessão somente pelo teclado (Alt+F4) e pressione Enter"
        if (-not $ScaleGui.WaitForExit(15000)) {
            throw "A sessão física $($Scale.Label) não encerrou pelo teclado no prazo."
        }
        Confirm-OwnedRootExited $ScaleGui
        $ScaleGui = $null
    }

    if ($Results.Values -contains "FAIL") {
        throw "O smoke registrou FAIL; consulte $ResultPath."
    }
    $RunCompleted = $true
    Write-Host "Smoke M7.1 Windows concluído com PASS. Evidências: $Evidence"
}
finally {
    Stop-OwnedTracker
    if ($null -ne $ScaleGui) {
        Stop-OwnedProcessTree $ScaleGui
        $ScaleGui = $null
    }
    if ($null -ne $Gui) {
        Stop-OwnedProcessTree $Gui
        $Gui = $null
    }
    if (-not $AutomatedOnly) {
        $Artifacts = @(
            Get-ChildItem -File $Evidence -ErrorAction SilentlyContinue |
                ForEach-Object {
                    [ordered]@{
                        path = $_.FullName
                        bytes = $_.Length
                        last_write_utc = $_.LastWriteTimeUtc.ToString("o")
                    }
                }
        )
        [ordered]@{
            completed = $RunCompleted
            checks = $Results
            sequence = @($Sequence)
            physical_evidence = $PhysicalEvidence
            owned_process_ids = @($OwnedProcessIds | Sort-Object -Unique)
            artifacts = $Artifacts
        } | ConvertTo-Json -Depth 6 | Set-Content -Encoding utf8 $ResultPath
    }
    Stop-Transcript
}
