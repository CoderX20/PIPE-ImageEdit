[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $Destination,
    [string] $EngineDirectory = (Join-Path $PSScriptRoot '..\..\PIPE\dist\0.3.3\PIPE')
)

$ErrorActionPreference = 'Stop'
$source = (Resolve-Path -LiteralPath $EngineDirectory).Path
foreach ($item in 'PIPE.exe', '_internal', 'backends') {
    if (-not (Test-Path -LiteralPath (Join-Path $source $item))) {
        throw "Missing PIPE distribution item: $item"
    }
}
$modelFolder = 'models\flux2-klein-4b'
$weights = 'flux-2-klein-4b-Q4_0.gguf', 'Qwen3-4B-Q4_K_M.gguf', 'flux2-vae.safetensors'
foreach ($weight in $weights) {
    if (-not (Test-Path -LiteralPath (Join-Path $source "$modelFolder\$weight") -PathType Leaf)) {
        throw "Missing bundled model component: $weight"
    }
}
$destinationPath = [IO.Path]::GetFullPath($Destination)
$releaseRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\artifacts\publish'))
if (-not $destinationPath.StartsWith($releaseRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Stage the engine under artifacts\publish.'
}
if (Test-Path -LiteralPath $destinationPath) { throw "Destination already exists: $destinationPath" }
New-Item -ItemType Directory -Path $destinationPath | Out-Null
foreach ($item in 'PIPE.exe', '_internal', 'backends', 'INTEGRATION.md') {
    $file = Join-Path $source $item
    if (Test-Path -LiteralPath $file) {
        Copy-Item -LiteralPath $file -Destination $destinationPath -Recurse
    }
}
$modelDestination = New-Item -ItemType Directory -Path (Join-Path $destinationPath $modelFolder) -Force
foreach ($weight in $weights) {
    Copy-Item -LiteralPath (Join-Path $source "$modelFolder\$weight") -Destination $modelDestination.FullName
}
