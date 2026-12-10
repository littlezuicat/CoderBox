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

$ErrorActionPreference = "Continue"
$flBin = "$env:LOCALAPPDATA\Android\flutter\bin"
$sdk = "$env:LOCALAPPDATA\Android\Sdk"
$androidRoot = Split-Path -Parent $PSScriptRoot

if (-not $FlutterModuleDir -or -not (Test-Path $FlutterModuleDir)) {
    Write-Host "Usage: .\scripts\build_rustdesk_aar.ps1 -FlutterModuleDir <path-to-rustdesk-aar-mod>"
    exit 1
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

Set-Location $FlutterModuleDir
& "$flBin\flutter.bat" pub get --suppress-analytics
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& "$flBin\flutter.bat" build aar --no-debug --no-profile --target-platform android-arm64 --suppress-analytics
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$dstRepo = Join-Path $androidRoot "rustdesk-repo"
if (Test-Path $dstRepo) { Remove-Item $dstRepo -Recurse -Force }
Copy-Item "$FlutterModuleDir\build\host\outputs\repo" $dstRepo -Recurse -Force
Write-Host "RustDesk AAR Maven repo updated at $dstRepo"
