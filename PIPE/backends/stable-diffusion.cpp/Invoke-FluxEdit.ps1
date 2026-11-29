[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ReferenceImage,
    [Parameter(Mandatory)][string]$Prompt,
    [Parameter(Mandatory)][string]$OutputImage,
    [int]$Width = 384,
    [int]$Height = 384,
    [int]$Seed = 42
)

$ErrorActionPreference = 'Stop'
$exe = Join-Path $PSScriptRoot 'master-1127-79dc7ca-vulkan\sd-cli.exe'
$models = Join-Path $PSScriptRoot '..\..\models\flux2-klein-4b'
$referencePath = (Resolve-Path -LiteralPath $ReferenceImage).ProviderPath
$outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputImage)
if (Test-Path -LiteralPath $outputPath) {
    throw "Output already exists: $outputPath"
}

$options = @(
    '--diffusion-model', (Join-Path $models 'flux-2-klein-4b-Q4_0.gguf'),
    '--llm', (Join-Path $models 'Qwen3-4B-Q4_K_M.gguf'),
    '--vae', (Join-Path $models 'flux2-vae.safetensors'),
    '--backend', 'diffusion=Vulkan1,te=cpu,vae=Vulkan1',
    '--max-vram', 'Vulkan1=6',
    '--mmap', '--vae-tiling',
    '-r', $referencePath, '-p', $Prompt, '-o', $outputPath,
    '-W', "$Width", '-H', "$Height", '-s', "$Seed",
    '--sampling-method', 'euler', '--steps', '4', '--cfg-scale', '1'
)
& $exe @options
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $outputPath -PathType Leaf)) {
    throw "Image inference failed (exit $LASTEXITCODE): $outputPath"
}
