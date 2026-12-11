<#
.SYNOPSIS
    Quietly rebuilds the embedded RustDesk 1.5.5 Flutter Add-to-App AAR for MajingToolbox Android.
.DESCRIPTION
    Runs at Idle priority with 2 logical cores so it stays quiet on laptops.
    Requires:
      - Flutter 3.24.5 at $env:LOCALAPPDATA\Android\flutter
      - JDK 17 (for Flutter 3.24.5 / Gradle 7.5 AAR packaging)
      - Android SDK at $env:LOCALAPPDATA\Android\Sdk
      - A prepared Flutter module directory containing RustDesk 1.5.5 Dart sources + generated_bridge.dart
#>
param(
    [string]$FlutterModuleDir = "",
    [string]$Jdk17Home = "C:\Program Files\Eclipse Adoptium\jdk-17.0.18.8-hotspot"
)

$ErrorActionPreference = "Stop"
# Robocopy uses exit codes 1 through 7 for successful copies with changes.
$PSNativeCommandUseErrorActionPreference = $false
$flBin = "$env:LOCALAPPDATA\Android\flutter\bin"
$sdk = "$env:LOCALAPPDATA\Android\Sdk"
$androidRoot = Split-Path -Parent $PSScriptRoot

if (-not $FlutterModuleDir -or -not (Test-Path -LiteralPath $FlutterModuleDir -PathType Container)) {
    throw "Usage: .\scripts\build_rustdesk_aar.ps1 -FlutterModuleDir <path-to-rustdesk-aar-mod>"
}
$moduleDir = (Resolve-Path -LiteralPath $FlutterModuleDir).Path
if (-not (Test-Path -LiteralPath (Join-Path $moduleDir "pubspec.yaml") -PathType Leaf)) {
    throw "Flutter module is missing pubspec.yaml: $moduleDir"
}

$env:JAVA_HOME = $Jdk17Home
$env:ANDROID_HOME = $sdk
$env:ANDROID_SDK_ROOT = $sdk
$env:PATH = "$Jdk17Home\bin;$flBin;$sdk\platform-tools;$env:PATH"
$env:PUB_HOSTED_URL = "https://pub.flutter-io.cn"
$env:FLUTTER_STORAGE_BASE_URL = "https://storage.flutter-io.cn"

$self = [System.Diagnostics.Process]::GetCurrentProcess()
$self.PriorityClass = [System.Diagnostics.ProcessPriorityClass]::Idle
try { $self.ProcessorAffinity = [IntPtr]0x3 } catch {}

& "$flBin\flutter.bat" config --jdk-dir="$Jdk17Home" --suppress-analytics
if ($LASTEXITCODE -ne 0) { throw "Flutter JDK configuration failed: $LASTEXITCODE" }

Push-Location -LiteralPath $moduleDir
try {
    & "$flBin\flutter.bat" pub get --suppress-analytics
    if ($LASTEXITCODE -ne 0) { throw "Flutter dependency resolution failed: $LASTEXITCODE" }

    & "$flBin\flutter.bat" build aar --no-debug --no-profile --target-platform android-arm64 --suppress-analytics
    if ($LASTEXITCODE -ne 0) { throw "Flutter AAR build failed: $LASTEXITCODE" }
} finally {
    Pop-Location
}

$builtRepo = Join-Path $moduleDir "build\host\outputs\repo"
$artifact = "cn\zuicat\majing\rustdesk\flutter_release\1.0\flutter_release-1.0.aar"
if (-not (Test-Path -LiteralPath (Join-Path $builtRepo $artifact) -PathType Leaf)) {
    throw "The build did not produce the expected RustDesk Flutter AAR: $artifact"
}

$androidRoot = (Resolve-Path -LiteralPath $androidRoot).Path
$repo = Join-Path $androidRoot "rustdesk-repo"
$scratch = Join-Path $androidRoot ".rustdesk-repo-$([Guid]::NewGuid())"
$staged = Join-Path $scratch "staged"
$backup = Join-Path $scratch "backup"
New-Item -ItemType Directory -Path $scratch | Out-Null
$published = $false
try {
    robocopy.exe $builtRepo $staged /E /R:2 /W:1 /NFL /NDL /NP /NJH /NJS
    if ($LASTEXITCODE -ge 8 -or -not (Test-Path -LiteralPath (Join-Path $staged $artifact) -PathType Leaf)) {
        throw "Failed to stage the RustDesk Maven repository"
    }
    if (Test-Path -LiteralPath $repo) { [IO.Directory]::Move($repo, $backup) }
    try {
        [IO.Directory]::Move($staged, $repo)
        $published = $true
    } catch {
        if (Test-Path -LiteralPath $backup) { [IO.Directory]::Move($backup, $repo) }
        throw
    }
} finally {
    # Keep the backup available if rollback also failed.
    if ($published -or -not (Test-Path -LiteralPath $backup)) {
        $resolvedScratch = (Resolve-Path -LiteralPath $scratch).Path
        if ((Split-Path -Parent $resolvedScratch) -eq $androidRoot -and $resolvedScratch -eq $scratch) {
            Remove-Item -LiteralPath $resolvedScratch -Recurse -Force
        }
    }
}
Write-Host "RustDesk AAR Maven repo updated at $repo"
