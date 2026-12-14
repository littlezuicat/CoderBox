<#
.SYNOPSIS
    Prepares the Flutter module used by build_rustdesk_aar.ps1.
.DESCRIPTION
    Use a RustDesk 1.5.5 checkout with its submodules, Flutter 3.24.5,
    flutter_rust_bridge_codegen 1.80.1 with the uuid feature, and libclang.
#>
param(
    [Parameter(Mandatory)] [string]$RustDeskSource,
    [Parameter(Mandatory)] [string]$ModuleDir,
    [Parameter(Mandatory)] [string]$BridgeCodegen,
    [string]$LlvmPath,
    [string]$LlvmCompilerOptions
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $false
$source = (Resolve-Path -LiteralPath $RustDeskSource).Path
$codegen = (Resolve-Path -LiteralPath $BridgeCodegen).Path
$module = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ModuleDir)
$patchDir = Join-Path $PSScriptRoot "rustdesk"
$flutter = Join-Path $env:LOCALAPPDATA "Android\flutter\bin\flutter.bat"
$env:PATH = "$(Split-Path -Parent $flutter);$env:PATH"
$env:PUB_HOSTED_URL = "https://pub.flutter-io.cn"
$env:FLUTTER_STORAGE_BASE_URL = "https://storage.flutter-io.cn"
$env:RUST_LOG = "info"

$commit = git -C $source rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $commit -ne "c8fcee54fa301850cbe22190e0c2dc38ba4f67bf") {
    throw "Select the RustDesk 1.5.5 release checkout (c8fcee54)."
}
if (Test-Path -LiteralPath $module) { throw "Choose a new Flutter module directory: $module" }

Push-Location -LiteralPath (Join-Path $source "flutter")
try {
    & $flutter pub get --no-example
    if ($LASTEXITCODE -ne 0) { throw "Could not resolve the upstream Flutter packages" }
} finally {
    Pop-Location
}

Push-Location -LiteralPath $source
try {
    $bridgeArgs = @(
        "--rust-input", "src/flutter_ffi.rs",
        "--dart-output", "flutter/lib/generated_bridge.dart",
        "--c-output", "flutter/macos/Runner/bridge_generated.h"
    )
    if ($LlvmPath) { $bridgeArgs += @("--llvm-path", (Resolve-Path -LiteralPath $LlvmPath).Path) }
    if ($LlvmCompilerOptions) { $bridgeArgs += "--llvm-compiler-opts=$LlvmCompilerOptions" }
    & $codegen @bridgeArgs
    if ($LASTEXITCODE -ne 0) { throw "RustDesk Dart bridge generation failed" }
} finally {
    Pop-Location
}

& $flutter create --template=module --org cn.zuicat.majing --project-name rustdesk --no-pub $module
if ($LASTEXITCODE -ne 0) { throw "Could not create the Flutter module" }

$upstreamFlutter = Join-Path $source "flutter"
$modulePubspec = Join-Path $module "pubspec.yaml"
$moduleSettings = (Get-Content -Raw -LiteralPath $modulePubspec).Split(
    [string[]]@("  module:"), [StringSplitOptions]::None
)[1]
$upstreamPubspec = (Get-Content -Raw -LiteralPath (Join-Path $upstreamFlutter "pubspec.yaml")).TrimEnd()
Set-Content -LiteralPath $modulePubspec -Value "$upstreamPubspec`n`n  module:$moduleSettings" -Encoding utf8
Copy-Item -LiteralPath (Join-Path $upstreamFlutter "pubspec.lock") -Destination $module -Force
foreach ($directory in @("lib", "assets")) {
    robocopy.exe (Join-Path $upstreamFlutter $directory) (Join-Path $module $directory) /E /R:2 /W:1 /NFL /NDL /NP /NJH /NJS
    if ($LASTEXITCODE -ge 8) { throw "Could not copy Flutter $directory" }
}

Push-Location -LiteralPath $module
try {
    git apply (Join-Path $patchDir "embed.patch")
    if ($LASTEXITCODE -ne 0) { throw "The Majing embedding patch did not apply" }
    Copy-Item -LiteralPath (Join-Path $patchDir "majing_embedded.dart") -Destination "lib"
} finally {
    Pop-Location
}
Write-Host "Flutter module prepared at $module"
