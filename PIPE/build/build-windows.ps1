[CmdletBinding()]
param(
    [string]$DistPath,
    [string]$WorkPath
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if (!$DistPath) { $DistPath = Join-Path $root 'dist' }
if (!$WorkPath) { $WorkPath = Join-Path $root 'build\work' }
$modelPath = 'models\flux2-klein-4b'
$modelSource = Join-Path (Split-Path -Parent $root) $modelPath
$backendPath = 'backends\stable-diffusion.cpp\master-1127-79dc7ca-vulkan'
$models = @('flux-2-klein-4b-Q4_0.gguf', 'Qwen3-4B-Q4_K_M.gguf', 'flux2-vae.safetensors')
foreach ($file in $models) {
    if (!(Test-Path -LiteralPath (Join-Path $modelSource $file) -PathType Leaf)) {
        throw "Missing default model component: $modelSource\$file"
    }
}
$backend = Join-Path $root $backendPath
if (!(Test-Path -LiteralPath (Join-Path $backend 'sd-cli.exe') -PathType Leaf)) {
    throw "Missing default inference backend: $backendPath\sd-cli.exe"
}
$python = Join-Path $root '.venv\Scripts\python.exe'
& $python -B -m PyInstaller --distpath $DistPath --workpath $WorkPath (Join-Path $PSScriptRoot 'PIPE.spec')
if ($LASTEXITCODE -ne 0) { throw "PyInstaller exited with $LASTEXITCODE" }
$compiler = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $compiler)) { throw 'Windows .NET Framework 4.x x64 compiler is required.' }
$gui = Join-Path $DistPath 'PIPE\PIPE-GUI.exe'
& $compiler /nologo /target:winexe /platform:x64 /codepage:65001 "/out:$gui"   /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll (Join-Path $PSScriptRoot 'PIPE-GUI.cs')
if ($LASTEXITCODE -ne 0) { throw "C# compiler exited with $LASTEXITCODE" }
$release = Join-Path $DistPath 'PIPE'
$modelDestination = New-Item -ItemType Directory -Force -Path (Join-Path $release $modelPath)
foreach ($file in $models) {
    Copy-Item -LiteralPath (Join-Path $modelSource $file) -Destination $modelDestination.FullName
}
$backendDestination = New-Item -ItemType Directory -Force -Path (Join-Path $release $backendPath)
Get-ChildItem -LiteralPath $backend -File |
    Where-Object { $_.Name -eq 'sd-cli.exe' -or $_.Extension -in '.dll', '.txt' } |
    Copy-Item -Destination $backendDestination.FullName
Copy-Item -LiteralPath (Join-Path $root 'docs\README.md') -Destination (Join-Path $DistPath 'PIPE\INTEGRATION.md')
Write-Output (Join-Path $DistPath 'PIPE\PIPE.exe')
