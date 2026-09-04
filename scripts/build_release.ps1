[CmdletBinding()]
param(
    [string]$Version = "1.0.0rc1",
    [string]$Python = "",
    [switch]$SkipInstaller,
    [switch]$ValidateOnly
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$expected = [ordered]@{
    Version = "1.0.0rc1"
    Python = "3.12.13"
    Architecture = "AMD64"
    PyInstaller = "6.22.2"
    PySide6 = "6.11.1"
    YtDlp = "2026.08.19"
    SqlAlchemy = "2.0.51"
    Alembic = "1.18.5"
    InnoSetup = "6.7.3"
}

function Stop-Build([string]$Message) {
    throw "BUILD ABORTADO: $Message"
}

function Assert-ExitCode([string]$Step) {
    if ($LASTEXITCODE -ne 0) {
        Stop-Build "$Step falhou com codigo $LASTEXITCODE."
    }
}

function Get-Sha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

if ($Version -ne $expected.Version) {
    Stop-Build "versao solicitada '$Version'; esta receita suporta apenas $($expected.Version)."
}

$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$releaseDir = Join-Path $repo "release"
$buildRoot = Join-Path $releaseDir ".build"
$outputRoot = Join-Path $repo "release-output"
$payloadName = "NoxFlow-$Version-windows-x64"
$payload = Join-Path $outputRoot $payloadName
$lockfile = Join-Path $repo "uv.lock"
$projectFile = Join-Path $repo "pyproject.toml"
$baselinePath = Join-Path $releaseDir "baseline-manifest.json"

if ([string]::IsNullOrWhiteSpace($Python)) {
    $Python = Join-Path $repo ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    Stop-Build "Python de build nao encontrado: $Python"
}
if (-not (Test-Path -LiteralPath $lockfile -PathType Leaf)) {
    Stop-Build "lockfile ausente: $lockfile"
}
if (-not (Test-Path -LiteralPath $projectFile -PathType Leaf)) {
    Stop-Build "pyproject.toml ausente."
}
if (-not (Test-Path -LiteralPath $baselinePath -PathType Leaf)) {
    Stop-Build "manifesto de proveniencia da baseline ausente: $baselinePath"
}

$environmentOutput = & $Python -c "import platform, struct, PyInstaller, PySide6, yt_dlp, sqlalchemy, alembic, noxflow; print(platform.python_version(), platform.machine(), struct.calcsize('P') * 8, noxflow.__version__, PyInstaller.__version__, PySide6.__version__, yt_dlp.version.__version__, sqlalchemy.__version__, alembic.__version__)"
Assert-ExitCode "inspecao do ambiente Python"
$environmentParts = @($environmentOutput -split " ")
if ($environmentParts.Count -ne 9) {
    Stop-Build "saida inesperada ao inspecionar o ambiente Python."
}
$environment = [pscustomobject]@{
    python = $environmentParts[0]
    architecture = $environmentParts[1]
    pointer_bits = [int]$environmentParts[2]
    app = $environmentParts[3]
    pyinstaller = $environmentParts[4]
    pyside6 = $environmentParts[5]
    yt_dlp = $environmentParts[6]
    sqlalchemy = $environmentParts[7]
    alembic = $environmentParts[8]
}
if ($environment.python -ne $expected.Python) {
    Stop-Build "Python $($environment.python); esperado exatamente $($expected.Python)."
}
if ($environment.architecture -ne $expected.Architecture -or $environment.pointer_bits -ne 64) {
    Stop-Build "arquitetura Python $($environment.architecture)/$($environment.pointer_bits)-bit; esperado AMD64/64-bit."
}
if (-not [Environment]::Is64BitOperatingSystem) {
    Stop-Build "Windows x64 e obrigatorio."
}
foreach ($check in @(
    @("app", "Version"),
    @("pyinstaller", "PyInstaller"),
    @("pyside6", "PySide6"),
    @("yt_dlp", "YtDlp"),
    @("sqlalchemy", "SqlAlchemy"),
    @("alembic", "Alembic")
)) {
    $actual = $environment.($check[0])
    $wanted = $expected.($check[1])
    if ($actual -ne $wanted) {
        Stop-Build "$($check[0]) $actual; esperado exatamente $wanted."
    }
}

$uvCommand = Get-Command uv.exe -ErrorAction SilentlyContinue
if ($null -eq $uvCommand) {
    Stop-Build "uv.exe nao encontrado; nao e possivel validar o lock e a sincronizacao."
}
$uv = $uvCommand.Source
& $uv lock --check --offline
Assert-ExitCode "uv lock --check --offline"
& $uv sync --frozen --extra dev --python $Python --offline --check
Assert-ExitCode "uv sync --frozen --offline --check"
$uvVersion = (& $uv --version | Select-Object -First 1)
Assert-ExitCode "leitura da versao do uv"

$head = (git -C $repo rev-parse HEAD | Select-Object -First 1).Trim()
if ([string]::IsNullOrWhiteSpace($head)) {
    Stop-Build "nao foi possivel ler o HEAD Git."
}
$branch = (git -C $repo branch --show-current | Select-Object -First 1).Trim()
if ([string]::IsNullOrWhiteSpace($branch)) {
    Stop-Build "nao foi possivel ler a branch Git."
}
$status = @(git -C $repo status --porcelain=v1)
$baseline = Get-Content -LiteralPath $baselinePath -Raw | ConvertFrom-Json
if ($baseline.git.head -ne $head -or $baseline.git.branch -ne $branch) {
    Stop-Build "a fonte nao corresponde ao HEAD/branch congelados na baseline."
}

$iscc = $null
$innoVersion = $null
if (-not $SkipInstaller) {
    $isccCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    ) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) -and (Test-Path -LiteralPath $_ -PathType Leaf) }
    $iscc = $isccCandidates | Select-Object -First 1
    if ($null -eq $iscc) {
        Stop-Build "Inno Setup $($expected.InnoSetup) nao encontrado; use -SkipInstaller apenas para build sem instalador."
    }
    $innoUninstaller = Join-Path (Split-Path $iscc -Parent) "unins000.exe"
    if (-not (Test-Path -LiteralPath $innoUninstaller -PathType Leaf)) {
        Stop-Build "nao foi possivel comprovar a versao do Inno Setup em $iscc."
    }
    $innoVersion = (Get-Item -LiteralPath $innoUninstaller).VersionInfo.ProductVersion.Trim()
    if ($innoVersion -ne $expected.InnoSetup) {
        Stop-Build "Inno Setup $innoVersion; esperado exatamente $($expected.InnoSetup)."
    }
}

$validation = [pscustomobject]@{
    Status = "VALIDACAO ESTRITA APROVADA"
    Version = $environment.app
    Python = $environment.python
    Architecture = "$($environment.architecture)/$($environment.pointer_bits)-bit"
    PyInstaller = $environment.pyinstaller
    PySide6 = $environment.pyside6
    YtDlp = $environment.yt_dlp
    LockfileSha256 = Get-Sha256 $lockfile
    Head = $head
    Branch = $branch
    Dirty = ($status.Count -ne 0)
    BaselineManifest = $baselinePath
    InnoSetup = $innoVersion
}
$validation | Format-List
if ($ValidateOnly) {
    return
}

# Only these exact repository-local generated targets may be cleaned.
foreach ($target in @($buildRoot, $outputRoot)) {
    $fullTarget = [System.IO.Path]::GetFullPath($target)
    if (-not $fullTarget.StartsWith($repo + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
        Stop-Build "recusa de limpeza fora do repositorio: $fullTarget"
    }
    if (Test-Path -LiteralPath $fullTarget) {
        Remove-Item -LiteralPath $fullTarget -Recurse -Force
    }
}
New-Item -ItemType Directory -Path $buildRoot, $outputRoot | Out-Null

$helperDist = Join-Path $buildRoot "helper-dist"
$mainDist = Join-Path $buildRoot "main-dist"
$probeDist = Join-Path $buildRoot "probe-dist"
& $Python -m PyInstaller --noconfirm --clean --distpath $probeDist --workpath (Join-Path $buildRoot "probe-work") (Join-Path $releaseDir "runtime_probe.spec")
Assert-ExitCode "build do probe de runtime"
$probeExe = Join-Path $probeDist "NoxFlow.RuntimeProbe\NoxFlow.RuntimeProbe.exe"
$probeData = Join-Path $buildRoot "probe dados c cedilha"
$probeFirst = & $probeExe $probeData
Assert-ExitCode "probe de runtime limpo"
$probeSecond = & $probeExe $probeData
Assert-ExitCode "reinicio do probe de runtime"
foreach ($probeOutput in @($probeFirst, $probeSecond)) {
    $probeResult = $probeOutput | ConvertFrom-Json
    if (-not $probeResult.available -or $probeResult.revision -ne "0005_queue_technical_detail") {
        Stop-Build "schema inesperado no probe de runtime."
    }
}

& $Python -m PyInstaller --noconfirm --clean --distpath $helperDist --workpath (Join-Path $buildRoot "helper-work") (Join-Path $releaseDir "ytdlp_helper.spec")
Assert-ExitCode "build do helper yt-dlp"
& $Python -m PyInstaller --noconfirm --clean --distpath $mainDist --workpath (Join-Path $buildRoot "main-work") (Join-Path $releaseDir "noxflow.spec")
Assert-ExitCode "build principal"

Copy-Item -LiteralPath (Join-Path $mainDist "NoxFlow") -Destination $payload -Recurse
$toolParent = Join-Path $payload "tools"
New-Item -ItemType Directory -Path $toolParent | Out-Null
Copy-Item -LiteralPath (Join-Path $helperDist "yt-dlp") -Destination (Join-Path $toolParent "yt-dlp") -Recurse

Copy-Item -LiteralPath (Join-Path $repo "LICENSE") -Destination (Join-Path $payload "LICENSE")
Copy-Item -LiteralPath (Join-Path $repo "THIRD_PARTY_NOTICES.md") -Destination (Join-Path $payload "THIRD_PARTY_NOTICES.md")
Copy-Item -LiteralPath (Join-Path $releaseDir "README.txt") -Destination (Join-Path $payload "README.txt")
Copy-Item -LiteralPath (Join-Path $releaseDir "VERSION.txt") -Destination (Join-Path $payload "VERSION.txt")
Copy-Item -LiteralPath (Join-Path $releaseDir "licenses") -Destination (Join-Path $payload "licenses") -Recurse
$payloadDocs = Join-Path $payload "docs"
New-Item -ItemType Directory -Path $payloadDocs | Out-Null
Copy-Item -LiteralPath (Join-Path $repo "docs\guia_usuario_m8.md") -Destination (Join-Path $payloadDocs "USER_GUIDE.md")

& (Join-Path $repo "scripts\probe_release.ps1") -PayloadPath $payload
if (-not $?) { Stop-Build "probe estatico da distribuicao falhou." }

$zipPath = Join-Path $outputRoot "$payloadName.zip"
Compress-Archive -LiteralPath $payload -DestinationPath $zipPath -CompressionLevel Optimal

$installerPath = Join-Path $outputRoot "NoxFlow-Setup-$Version-windows-x64.exe"
if (-not $SkipInstaller) {
    & $iscc "/DSourceDir=$payload" "/DArtifactDir=$outputRoot" (Join-Path $releaseDir "NoxFlow.iss")
    Assert-ExitCode "compilacao do instalador"
    if (-not (Test-Path -LiteralPath $installerPath -PathType Leaf)) {
        Stop-Build "o compilador nao produziu o instalador esperado."
    }
}

$artifacts = @($zipPath)
if (Test-Path -LiteralPath $installerPath -PathType Leaf) {
    $artifacts += $installerPath
}
$artifactRecords = @($artifacts | Sort-Object | ForEach-Object {
    $item = Get-Item -LiteralPath $_
    [pscustomobject]@{
        name = $item.Name
        size = $item.Length
        sha256 = Get-Sha256 $item.FullName
    }
})
$payloadInventory = @(Get-ChildItem -LiteralPath $payload -Recurse -File | Sort-Object FullName | ForEach-Object {
    [pscustomobject]@{
        path = $_.FullName.Substring($payload.Length + 1).Replace("\", "/")
        size = $_.Length
        sha256 = Get-Sha256 $_.FullName
    }
})
$inputPaths = @(
    $projectFile,
    $lockfile,
    $baselinePath,
    (Join-Path $releaseDir "noxflow.spec"),
    (Join-Path $releaseDir "ytdlp_helper.spec"),
    (Join-Path $releaseDir "runtime_probe.spec"),
    (Join-Path $releaseDir "NoxFlow.iss"),
    (Join-Path $repo "scripts\build_release.ps1"),
    (Join-Path $repo "scripts\probe_release.ps1")
)
$inputRecords = @($inputPaths | ForEach-Object {
    [pscustomobject]@{
        path = $_.Substring($repo.Length + 1).Replace("\", "/")
        sha256 = Get-Sha256 $_
    }
})
$manifest = [ordered]@{
    schema_version = 1
    version = $Version
    built_at_utc = (Get-Date).ToUniversalTime().ToString("o")
    git = [ordered]@{ head = $head; branch = $branch; dirty = ($status.Count -ne 0); status_porcelain = $status }
    baseline_manifest = "release/baseline-manifest.json"
    environment = [ordered]@{
        python = $environment.python
        architecture = $environment.architecture
        pointer_bits = $environment.pointer_bits
        pyinstaller = $environment.pyinstaller
        pyside6 = $environment.pyside6
        yt_dlp = $environment.yt_dlp
        sqlalchemy = $environment.sqlalchemy
        alembic = $environment.alembic
        uv = $uvVersion
        inno_setup = $innoVersion
        ffmpeg_policy = "external-PATH"
        code_signed = $false
    }
    lockfile_sha256 = Get-Sha256 $lockfile
    inputs = $inputRecords
    payload = [ordered]@{ name = $payloadName; file_count = $payloadInventory.Count; files = $payloadInventory }
    artifacts = $artifactRecords
}
$manifestPath = Join-Path $outputRoot "BUILD_MANIFEST.json"
$manifestJson = $manifest | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText($manifestPath, $manifestJson + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))

$hashTargets = @($artifacts + $manifestPath)
$hashLines = foreach ($artifact in ($hashTargets | Sort-Object)) {
    "{0}  {1}" -f (Get-Sha256 $artifact), (Split-Path $artifact -Leaf)
}
$hashPath = Join-Path $outputRoot "SHA256SUMS.txt"
[System.IO.File]::WriteAllLines($hashPath, $hashLines, [System.Text.UTF8Encoding]::new($false))

Get-Item -LiteralPath ($artifacts + $manifestPath + $hashPath) | Select-Object Name, Length, FullName
