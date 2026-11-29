[CmdletBinding()]
param([switch] $Test, [switch] $NoRestore)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue).Source
if (-not $dotnet) { $dotnet = Join-Path $env:ProgramFiles 'dotnet\dotnet.exe' }
$env:DOTNET_CLI_HOME = Join-Path $project '.dotnet-cli'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:NUGET_HTTP_CACHE_PATH = Join-Path $project '.nuget\http-cache'
$env:NUGET_SCRATCH = Join-Path $project '.nuget\scratch'
$env:VSTEST_ARTIFACTS_DIRECTORY = Join-Path $project 'artifacts\test'
Push-Location -LiteralPath $project
try {
    if (-not $NoRestore) {
        & $dotnet restore ImageEditLite.sln --configfile NuGet.Config
        if ($LASTEXITCODE) { throw 'NuGet restore failed.' }
    }
    & $dotnet build ImageEditLite.sln --no-restore
    if ($LASTEXITCODE) { throw 'Build failed.' }
    if ($Test) {
        & $dotnet test ImageEditLite.sln --no-build --no-restore
        if ($LASTEXITCODE) { throw 'Tests failed.' }
    }
}
finally { Pop-Location }
