[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$PayloadPath
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$payload = (Resolve-Path -LiteralPath $PayloadPath).Path
$mainExe = Join-Path $payload "NoxFlow.exe"
$helperExe = Join-Path $payload "tools\yt-dlp\yt-dlp.exe"
$migrationRoot = Join-Path $payload "_internal\noxflow\adapters\database\migrations"
$requiredRootFiles = @(
    "README.txt",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "VERSION.txt",
    "docs\USER_GUIDE.md",
    "licenses\LGPL-3.0.txt",
    "licenses\GPL-3.0.txt",
    "licenses\CPython-PSF.txt",
    "licenses\PyInstaller-GPL2-exception.txt",
    "licenses\yt-dlp-Unlicense.txt",
    "licenses\SQLAlchemy-MIT.txt",
    "licenses\Alembic-MIT.txt"
)

foreach ($required in @($mainExe, $helperExe, $migrationRoot)) {
    if (-not (Test-Path -LiteralPath $required)) {
        throw "Release incomplete; missing: $required"
    }
}
foreach ($relativePath in $requiredRootFiles) {
    $required = Join-Path $payload $relativePath
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Release documentation/license missing: $required"
    }
}

$migrationNames = @("env.py", "script.py.mako", "versions\0001_initial_foundation.py", "versions\0004_m6_queue.py", "versions\0005_queue_technical_detail.py")
foreach ($name in $migrationNames) {
    $path = Join-Path $migrationRoot $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Migration missing from bundle: $path"
    }
}

$versionOutput = & $helperExe --version 2>&1
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace(($versionOutput | Out-String))) {
    throw "Frozen yt-dlp helper failed with exit code $LASTEXITCODE"
}
$moduleVersionOutput = & $helperExe -m yt_dlp --version 2>&1
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace(($moduleVersionOutput | Out-String))) {
    throw "Frozen yt-dlp helper rejected '-m yt_dlp' (exit code $LASTEXITCODE)"
}
if (($versionOutput | Select-Object -First 1) -ne "2026.08.19") {
    throw "Unexpected frozen yt-dlp version: $($versionOutput | Select-Object -First 1)"
}

$mainVersion = (Get-Item -LiteralPath $mainExe).VersionInfo
if ($mainVersion.ProductVersion -ne "1.0.0rc1" -or $mainVersion.FileVersion -ne "1.0.0.1") {
    throw "Unexpected version metadata: product=$($mainVersion.ProductVersion), file=$($mainVersion.FileVersion)"
}

$bundledFfmpeg = @(Get-ChildItem -LiteralPath $payload -Recurse -File | Where-Object {
    $_.Name -in @("ffmpeg.exe", "ffprobe.exe")
})
if ($bundledFfmpeg.Count -ne 0) {
    throw "FFmpeg policy violation; external tool was bundled: $($bundledFfmpeg.FullName -join ', ')"
}

$qtDlls = @(Get-ChildItem -LiteralPath $payload -Recurse -File -Filter "Qt6*.dll")
$qtPlatform = @(Get-ChildItem -LiteralPath $payload -Recurse -File -Filter "qwindows.dll")
if ($qtDlls.Count -eq 0 -or $qtPlatform.Count -eq 0) {
    throw "Qt runtime incomplete; Qt DLLs or qwindows platform plugin are missing."
}

[pscustomobject]@{
    Payload = $payload
    MainExecutable = $mainExe
    YtDlpVersion = ($versionOutput | Select-Object -First 1)
    MigrationFiles = $migrationNames.Count
    RootDocumentationFiles = $requiredRootFiles.Count
    QtDlls = $qtDlls.Count
    QtPlatformPlugins = $qtPlatform.Count
    FfmpegPolicy = "external-PATH"
} | Format-List
