# Front door for daily use.
#   ai.ps1 chat "question"            one-off question to the local model (streams)
#   ai.ps1 task <repo> "what to do" [-Test "python -m pytest -q"] [-Hard] [-Cloud]
#   ai.ps1 do "<prompt>" -Repo <path> [-Test "cmd"] [-MaxAgents 3]   AUTO: picks task type, skill and best agent, fails over, never merges
#   ai.ps1 plan "<prompt>" [-Repo <path>]   show what auto would choose (JSON), runs nothing
#   ai.ps1 index <repo>               build local embeddings index
#   ai.ps1 search <repo> "query"      semantic search (no tokens spent)
#   ai.ps1 map <repo>                 symbol map of a repo
#   ai.ps1 context <repo> "task" [-Budget 3000]   repo map + best chunks within a token budget (prepend to any prompt)
#   ai.ps1 ui                         start everything and open the UI
#   ai.ps1 eval [-Model m] [-Repair 2]  run the private 18-task benchmark
#   ai.ps1 bench [-Model m]           speed/memory benchmark
#   ai.ps1 gateway                    start the multi-provider gateway (auto-switches free providers)
#   ai.ps1 evalgw <provider:model> [-Repair 2]   score a free hosted model on the same 18 tasks (needs a key; e.g. groq:openai/gpt-oss-120b)
#   ai.ps1 skills [name|all|suggest "task"|search words|import]   coding skills, one skill as a prompt, 3 best for a task, or (re)import Claude Code skills
#   ai.ps1 probe                      list the models each provider (with a key set) offers
#   ai.ps1 agents                     list every installed coding agent and whether it is wired to the gateway
#   ai.ps1 agent <id> <repo> [-Model auto]   run that agent on a repo in a throwaway worktree (opencode, qwen, pi, codex, kilo, ...)
#   ai.ps1 work <queue.txt> [-MaxTasks 10] [-MaxMinutes 120]   run a task queue until your limits
param(
    [Parameter(Position = 0)][string]$Cmd = 'help',
    [Parameter(Position = 1)][string]$A = '',
    [Parameter(Position = 2)][string]$B = '',
    [string]$Test = '', [switch]$Hard, [switch]$Cloud,
    [string]$Model = 'qwen2.5-coder:7b', [int]$Repair = 0, [int]$MaxTasks = 10, [int]$MaxMinutes = 120, [int]$Budget = 3000, [switch]$NoGateway, [string]$Skill = '', [string]$Agent = '', [string]$Repo = '', [int]$MaxAgents = 3
)
. "$PSScriptRoot\lib.ps1"
$env:PYTHONUTF8 = '1'
function Test-Gateway { try { Invoke-RestMethod 'http://127.0.0.1:8787/v1/models' -TimeoutSec 2 -Proxy $null | Out-Null; return $true } catch { return ($null -ne $_.Exception.Response) } }
function Py { & $VENV_PY -u @args; if ($LASTEXITCODE) { exit $LASTEXITCODE } }

switch ($Cmd) {
    'chat' {
        if (-not (Test-Ollama)) { & "$PSScriptRoot\start.ps1" }
        $body = @{ model = $Model; stream = $false; messages = @(@{ role = 'user'; content = $A }); options = @{ num_ctx = 8192 } } | ConvertTo-Json -Depth 5
        $r = Invoke-RestMethod "$OLLAMA_URL/api/chat" -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json' -Proxy $null -TimeoutSec 3600
        $r.message.content
        Write-Host ("[{0}, {1} tok/s]" -f $Model, [math]::Round($r.eval_count / ($r.eval_duration / 1e9), 2)) -ForegroundColor DarkGray
    }
    'task' {
        if (-not (Test-Ollama)) { & "$PSScriptRoot\start.ps1" }
        # no -Skill and no -Agent: auto selection (task type -> skill). -Skill none = no skill. -Agent <id> = auto.py do with that agent first.
        if ($Agent -and $Agent -ne 'aider') {
            $d = @("$ROOT\tools\auto.py", 'do', $B, '--repo', $A, '--max-agents', $MaxAgents, '--agents', $Agent)
            if ($Test) { $d += @('--test', $Test) }
            if (-not (Test-Gateway)) { & "$PSScriptRoot\start.ps1" -Gateway }
            Py @d; return
        }
        if (-not $Skill -or $Skill -eq 'auto') {
            $pj = & $VENV_PY -u "$ROOT\tools\auto.py" plan $B --repo $A | ConvertFrom-Json
            $Skill = $pj.skill
            Write-Host ("auto: type={0} skill={1}  ({2})" -f $pj.task_type, $(if ($Skill) { $Skill } else { 'none' }), $pj.reason) -ForegroundColor DarkGray
        } elseif ($Skill -eq 'none') { $Skill = '' }
        $args2 = @("$ROOT\tools\agent.py", '--repo', $A, '--prompt', $B)
        if ($Test) { $args2 += @('--test', $Test) }
        if ($Hard) { $args2 += '--hard' }
        if ($Cloud) { $args2 += '--cloud' }
        if ($Skill) { $args2 += @('--skill', $Skill, '--skill-budget', 2000) }
        Py @args2
    }
    'plan' { $p = @("$ROOT\tools\auto.py", 'plan', $A); if ($Repo) { $p += @('--repo', $Repo) }; Py @p }
    'do' {
        if (-not $A) { Write-Host 'usage: ai.ps1 do "<prompt>" -Repo <path> [-Test "cmd"] [-MaxAgents 3]'; exit 2 }
        if (-not $Repo) { $Repo = $B }
        if (-not $Repo) { Write-Host 'missing -Repo <path>'; exit 2 }
        if (-not (Test-Gateway)) { Write-Host 'starting the gateway first...'; & "$PSScriptRoot\start.ps1" -Gateway }
        $d = @("$ROOT\tools\auto.py", 'do', $A, '--repo', $Repo, '--max-agents', $MaxAgents)
        if ($Test) { $d += @('--test', $Test) }
        Py @d
    }
    'index'  { Py "$ROOT\tools\ctx.py" index $A }
    'search' { Py "$ROOT\tools\ctx.py" search $A $B }
    'map'    { Py "$ROOT\tools\ctx.py" map $A }
    'context' { Py "$ROOT\tools\ctx.py" context $A $B --budget $Budget }
    'ui' {
        & "$PSScriptRoot\start.ps1" -Gateway
        Start-Process "http://127.0.0.1:$UI_PORT/"
    }
    'eval'  { Py "$ROOT\eval\run_eval.py" --model $Model --repair $Repair }
    'bench' { Py "$ROOT\eval\bench.py" --model $Model }
    'gateway' { & "$PSScriptRoot\start.ps1" -Gateway }
    'evalgw'  { & "$PSScriptRoot\start.ps1" -Gateway; Py "$ROOT\eval\run_eval_gateway.py" --target $A --repair $Repair }
    'agents'  { Py "$ROOT\tools\agents.py" list }
    'agent'   { if (-not $A -or -not $B) { Write-Host 'usage: ai.ps1 agent <id> <repo> [-Model auto]'; exit 2 }; try { Invoke-RestMethod 'http://127.0.0.1:8787/v1/models' -TimeoutSec 2 -Proxy $null | Out-Null; $gwUp = $true } catch { $gwUp = ($null -ne $_.Exception.Response) }; if (-not $gwUp) { Write-Host 'starting the gateway first...'; & "$PSScriptRoot\start.ps1" -Gateway }; $m = if ($PSBoundParameters.ContainsKey('Model')) { $Model } else { 'auto' }; Py "$ROOT\tools\agents.py" run $A --repo $B --model $m }
    'skills'  { if (-not $A) { Py "$ROOT\tools\skills.py" list --coding } elseif ($A -eq 'all') { Py "$ROOT\tools\skills.py" list } elseif ($A -eq 'suggest') { Py "$ROOT\tools\skills.py" suggest $B } elseif ($A -eq 'search') { Py "$ROOT\tools\skills.py" list --search $B } elseif ($A -eq 'import') { Py "$ROOT\tools\skills.py" import } else { Py "$ROOT\tools\skills.py" show $A } }
    'probe'   { Py "$ROOT\tools\gateway.py" --probe }
    'work' {
        if (-not $NoGateway) { & "$PSScriptRoot\start.ps1" -Gateway } elseif (-not (Test-Ollama)) { & "$PSScriptRoot\start.ps1" }
        $w = @("$ROOT\tools\work.py", '--queue', $A, '--max-tasks', $MaxTasks, '--max-minutes', $MaxMinutes)
        if (-not $NoGateway) { $w += '--gateway' }
        Py @w
    }
    default { Get-Content $PSCommandPath -TotalCount 16 | Select-Object -Skip 1 | ForEach-Object { $_ -replace '^# ?', '' } }
}
