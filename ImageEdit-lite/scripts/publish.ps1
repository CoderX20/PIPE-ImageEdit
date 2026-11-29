[CmdletBinding()]
param(
    [string] $EngineDirectory = (Join-Path $PSScriptRoot '..\..\PIPE\dist\0.3.1\PIPE'),
    [switch] $NoRestore,
    [switch] $NoArchive
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue).Source
if (-not $dotnet) { $dotnet = Join-Path $env:ProgramFiles 'dotnet\dotnet.exe' }
$env:DOTNET_CLI_HOME = Join-Path $project '.dotnet-cli'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:NUGET_HTTP_CACHE_PATH = Join-Path $project '.nuget\http-cache'
$env:NUGET_SCRATCH = Join-Path $project '.nuget\scratch'
$label = "ImageEdit-lite-win-x64-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
$release = Join-Path $project "artifacts\publish\$label\ImageEdit-lite"
$buildOutput = Join-Path $project "artifacts\publish-build\$label"
$app = 'src\ImageEditLite.App\ImageEditLite.App.csproj'
$version = ([xml](Get-Content -Raw -LiteralPath (Join-Path $project $app))).Project.PropertyGroup.Version
$archive = Join-Path $project "..\releases\ImageEdit-lite-V$version-win-x64.zip"
$engineDir = (Resolve-Path -LiteralPath $EngineDirectory).Path
Push-Location -LiteralPath $project
try {
    if (-not $NoRestore) {
        & $dotnet restore ImageEditLite.sln --configfile NuGet.Config
        if ($LASTEXITCODE) { throw 'NuGet restore failed.' }
        & $dotnet restore $app -r win-x64 --configfile NuGet.Config -p:SelfContained=true
        if ($LASTEXITCODE) { throw 'Runtime restore failed.' }
    }
    & $dotnet publish $app --no-restore -c Release -r win-x64 --self-contained true "-p:ImageEditLiteBuildRoot=$buildOutput" -p:PublishSingleFile=false -p:PublishTrimmed=false -o $release
    if ($LASTEXITCODE) { throw 'Publish failed.' }
    & (Join-Path $PSScriptRoot 'stage-engine.ps1') -EngineDirectory $engineDir -Destination (Join-Path $release 'engine')
    Copy-Item -LiteralPath 'distribution\config' -Destination $release -Recurse
    Copy-Item -LiteralPath 'distribution\README.txt' -Destination $release
    $licenses = New-Item -ItemType Directory -Path (Join-Path $release 'licenses')
    $packs = Join-Path $project '.nuget\packages'
    $runtimeConfig = Get-Content -Raw -LiteralPath (Join-Path $release 'ImageEdit-lite.runtimeconfig.json') | ConvertFrom-Json
    $runtimeVersion = ($runtimeConfig.runtimeOptions.includedFrameworks | Where-Object name -EQ 'Microsoft.NETCore.App').version
    $netCorePack = Join-Path $packs "microsoft.netcore.app.runtime.win-x64\$runtimeVersion"
    $desktopPack = Join-Path $packs "microsoft.windowsdesktop.app.runtime.win-x64\$runtimeVersion"
    Copy-Item -LiteralPath (Join-Path $netCorePack 'LICENSE.TXT') -Destination (Join-Path $licenses.FullName 'dotnet-LICENSE.txt')
    Copy-Item -LiteralPath (Join-Path $netCorePack 'THIRD-PARTY-NOTICES.TXT') -Destination (Join-Path $licenses.FullName 'dotnet-THIRD-PARTY-NOTICES.txt')
    Copy-Item -LiteralPath (Join-Path $desktopPack 'LICENSE') -Destination (Join-Path $licenses.FullName 'wpf-LICENSE.txt')
    $toolkitVersion = ([xml](Get-Content -Raw -LiteralPath 'Directory.Packages.props')).Project.ItemGroup.PackageVersion |
        Where-Object Include -EQ 'CommunityToolkit.Mvvm' | Select-Object -ExpandProperty Version
    $toolkitPack = Join-Path $packs "communitytoolkit.mvvm\$toolkitVersion"
    Copy-Item -LiteralPath (Join-Path $toolkitPack 'License.md') -Destination (Join-Path $licenses.FullName 'CommunityToolkit-LICENSE.md')
    Copy-Item -LiteralPath (Join-Path $toolkitPack 'ThirdPartyNotices.txt') -Destination (Join-Path $licenses.FullName 'CommunityToolkit-ThirdPartyNotices.txt')
    foreach ($relative in 'models\gguf','models\onnx','models\encoders','data\cache','data\sessions','data\temp','data\logs') {
        New-Item -ItemType Directory -Path (Join-Path $release $relative) -Force | Out-Null
    }
    & (Join-Path $PSScriptRoot 'smoke-test.ps1') -EnginePath (Join-Path $release 'engine\PIPE.exe')
    if (-not $NoArchive) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $archive) | Out-Null
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $temporaryArchive = "$archive.partial"
        $zip = [IO.Compression.ZipFile]::Open($temporaryArchive, [IO.Compression.ZipArchiveMode]::Create)
        try {
            foreach ($file in Get-ChildItem -LiteralPath $release -File -Recurse) {
                $entry = 'ImageEdit-lite/' + [IO.Path]::GetRelativePath($release, $file.FullName).Replace('\', '/')
                $level = if ($file.Extension -in '.gguf', '.safetensors') { 'NoCompression' } else { 'Optimal' }
                [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $file.FullName, $entry, $level) | Out-Null
            }
        }
        finally { $zip.Dispose() }
        Move-Item -LiteralPath $temporaryArchive -Destination $archive
        Write-Output $archive
    }
    Write-Output $release
}
finally { Pop-Location }
