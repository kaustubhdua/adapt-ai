# Load a fine-tuned GGUF (downloaded from Kaggle/Colab) into the local Ollama as a new model tag.
#   load-finetune.ps1 -Gguf D:\path\model.Q4_K_M.gguf -Name my-coder            create it
#   load-finetune.ps1 -Gguf D:\path\model.Q4_K_M.gguf -Name my-coder -DryRun    only print the Modelfile + command
# The GGUF is COPIED next to the Modelfile in ai\models-custom\ so the model survives moving the download.
param(
    [Parameter(Mandatory = $true)][string]$Gguf,
    [Parameter(Mandatory = $true)][string]$Name,
    [int]$NumCtx = 8192,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\lib.ps1"   # $ROOT, $AI_HOME, $OLLAMA_MODELS, Test-Ollama

if ($Name -notmatch '^[a-z0-9][a-z0-9._-]*(:[A-Za-z0-9._-]+)?$') {
    throw "Name '$Name' must be lowercase letters/digits/.-_ with an optional :tag (e.g. my-coder or my-coder:v1)."
}
if (-not $DryRun -and -not (Test-Path -LiteralPath $Gguf -PathType Leaf)) {
    throw "GGUF not found: $Gguf (use -DryRun to preview without a file)."
}

$dir = Join-Path $AI_HOME 'models-custom'
$safe = $Name -replace '[:/\\]', '_'
$ggufDest = Join-Path $dir ($safe + '.gguf')
$modelfile = Join-Path $dir ($safe + '.Modelfile')

# Qwen2.5 ChatML template (Go template syntax, as used by Ollama's own qwen2.5-coder tags, simplified: no tool calls).
$template = @'
{{- if .System }}<|im_start|>system
{{ .System }}<|im_end|>
{{ end }}
{{- range .Messages }}<|im_start|>{{ .Role }}
{{ .Content }}<|im_end|>
{{ end }}<|im_start|>assistant

'@
$content = @"
FROM ./$($safe).gguf
TEMPLATE """$template"""
SYSTEM """You are an expert programmer. Follow the task exactly."""
PARAMETER num_ctx $NumCtx
PARAMETER temperature 0.2
PARAMETER stop "<|im_start|>"
PARAMETER stop "<|im_end|>"
PARAMETER stop "<|endoftext|>"
"@

$env:OLLAMA_MODELS = $OLLAMA_MODELS
$exe = (Get-Command ollama -ErrorAction SilentlyContinue).Source
if (-not $exe) { $exe = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }

if ($DryRun) {
    Write-Host "[dry-run] nothing is written or created." -ForegroundColor Yellow
    Write-Host "Would copy:  $Gguf  ->  $ggufDest"
    Write-Host "Would write: $modelfile`n"
    Write-Host $content
    Write-Host "`nWould run (OLLAMA_MODELS=$OLLAMA_MODELS):`n  `"$exe`" create $Name -f `"$modelfile`""
} else {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    if ((Resolve-Path -LiteralPath $Gguf).Path -ne $ggufDest) { Copy-Item -LiteralPath $Gguf -Destination $ggufDest -Force }
    # UTF-8 without BOM (a BOM would break the first FROM line)
    [IO.File]::WriteAllText($modelfile, $content, (New-Object Text.UTF8Encoding($false)))
    if (-not (Test-Ollama)) { & "$PSScriptRoot\start.ps1" }
    Push-Location $dir   # FROM ./file.gguf is resolved relative to the Modelfile
    try { & $exe create $Name -f $modelfile } finally { Pop-Location }
    if ($LASTEXITCODE) { throw "ollama create failed (exit $LASTEXITCODE)." }
    Write-Host "Created model '$Name'." -ForegroundColor Green
}

Write-Host @"

NEXT STEPS (nothing here is claimed to be better until you measure it):
  1. Evaluate on the private benchmark and compare with the base model:
       scripts\ai.ps1 eval -Model qwen2.5-coder:7b     (baseline, if not already recorded)
       scripts\ai.ps1 eval -Model $Name
     Keep the fine-tune only if its pass rate is higher. If not, say so and keep the base model.
  2. To use it, edit config\models.json -> "roles", e.g. "fast": "$Name"
     (keep the old value noted so you can switch back), and add a line under "licences" for it
     (base model Qwen2.5-Coder-7B is Apache-2.0; your training data's rights are yours to confirm).
"@
