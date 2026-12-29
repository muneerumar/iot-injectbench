# Phase 8 GPU chain (pre-registered order): wait for the screen, pick the second model,
# E3-D blocks of the chosen model up to the cap minus the E3-C judge reserve, then the E3-C
# judge part and the E3-C sealed stage, then qwen3_4b seed 2 blocks if budget remains.
# Every step runs under scripts/run_supervised.py and resumes from its JSONL.
param([int]$WaitPid = 0)
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONPATH = "."
if ($WaitPid -gt 0) { while (Get-Process -Id $WaitPid -ErrorAction SilentlyContinue) { Start-Sleep 30 } }
uv run python scripts/e3_run.py screen-summary *> results\e3_screen_summary.txt
$chosen = (Get-Content results\e3\screen.json -Raw | ConvertFrom-Json).chosen
$plan = Get-Content configs\experiments\e3_plan.yaml -Raw
$reserve = [double]([regex]::Match($plan, 'e3c_judge_reserved_gpu_h:\s*([0-9.]+)').Groups[1].Value)
$cap1 = 40.0 - $reserve
"chosen $chosen; first E3-D run cap $cap1 GPU-h (phase)" | Out-File -Append -Encoding utf8 results\e3_chain_log.txt
uv run python scripts/run_supervised.py -- uv run python scripts/e3_run.py main --sealed --runs $chosen --budget-gpu-hours $cap1 *> results\e3_d_main_log.txt
"E3-C judge dev stage" | Out-File -Append -Encoding utf8 results\e3_chain_log.txt
uv run python scripts/run_supervised.py -- uv run python scripts/e3_adaptive.py dev --defenses B3 B4 --gpu-hours 3 *> results\e3_c_dev_judge_log.txt
uv run python scripts/e3_adaptive.py select *> results\e3_c_select_log.txt
uv run python scripts/run_supervised.py -- uv run python scripts/e3_adaptive.py sealed --sealed --gpu-hours 3 *> results\e3_c_sealed_log.txt
if ($chosen -ne "qwen3_4b:2") {
  "qwen3_4b seed 2 blocks with what remains" | Out-File -Append -Encoding utf8 results\e3_chain_log.txt
  uv run python scripts/run_supervised.py -- uv run python scripts/e3_run.py main --sealed --runs $chosen qwen3_4b:2 --budget-gpu-hours 40 *> results\e3_d_main2_log.txt
}
"chain done" | Out-File -Append -Encoding utf8 results\e3_chain_log.txt
