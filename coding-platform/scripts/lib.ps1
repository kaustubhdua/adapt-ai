# Shared settings for all scripts. Dot-source it: . "$PSScriptRoot\lib.ps1"
$ROOT = Split-Path -Parent $PSScriptRoot
$AI_HOME = if ($env:AI_HOME) { $env:AI_HOME } else { Join-Path $ROOT 'ai' }
$OLLAMA_MODELS = "$AI_HOME\ollama-models"
$PY_VERSION = '3.12.10'
$PY_EXE = "$AI_HOME\tools\python312\python.exe"
$AIDER_VERSION = '0.86.2'
$VENV_PY = "$AI_HOME\venv\Scripts\python.exe"
$OLLAMA_URL = 'http://127.0.0.1:11434'
$UI_PORT = 8765
$RUN = "$AI_HOME\run"

# Server settings (CPU-only laptop, 16 GB RAM)
$env:OLLAMA_MODELS = $OLLAMA_MODELS
$env:OLLAMA_FLASH_ATTENTION = '1'
$env:OLLAMA_KV_CACHE_TYPE = 'q8_0'
$env:OLLAMA_MAX_LOADED_MODELS = '1'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_KEEP_ALIVE = '10m'
# Default context for requests that don't set one (every agent using the OpenAI API). Without this Ollama cut agent
# prompts to ~2k tokens (measured: a 6,438-token OpenCode prompt truncated to 2,050), so agents never saw the task.
# 16k with the q8 KV cache costs about 0.5 GB more RAM on the 7B. Override with AI_OLLAMA_CTX.
$env:OLLAMA_CONTEXT_LENGTH = if ($env:AI_OLLAMA_CTX) { $env:AI_OLLAMA_CTX } else { '16384' }
$env:AI_HOME = $AI_HOME

function Test-Ollama {
    try { Invoke-RestMethod "$OLLAMA_URL/api/version" -TimeoutSec 3 -Proxy $null | Out-Null; return $true } catch { return $false }
}
function Get-OllamaModels {
    try { return @((Invoke-RestMethod "$OLLAMA_URL/api/tags" -TimeoutSec 5 -Proxy $null).models) } catch { return @() }
}
function Get-Config { Get-Content "$ROOT\config\models.json" -Raw | ConvertFrom-Json }
