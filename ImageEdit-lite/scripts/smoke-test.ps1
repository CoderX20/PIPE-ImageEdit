[CmdletBinding()]
param([string] $EnginePath)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue).Source
if (-not $dotnet) { $dotnet = Join-Path $env:ProgramFiles 'dotnet\dotnet.exe' }
$env:DOTNET_CLI_HOME = Join-Path $project '.dotnet-cli'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:VSTEST_ARTIFACTS_DIRECTORY = Join-Path $project 'artifacts\test'
$previousEngine = $env:IMAGEEDITLITE_TEST_ENGINE
if ($EnginePath) { $env:IMAGEEDITLITE_TEST_ENGINE = (Resolve-Path -LiteralPath $EnginePath).Path }
Push-Location -LiteralPath $project
try {
    & $dotnet test 'tests\ImageEditLite.IntegrationTests\ImageEditLite.IntegrationTests.csproj' --no-restore
    if ($LASTEXITCODE) { throw 'PIPE smoke test failed.' }
}
finally {
    $env:IMAGEEDITLITE_TEST_ENGINE = $previousEngine
    Pop-Location
}
