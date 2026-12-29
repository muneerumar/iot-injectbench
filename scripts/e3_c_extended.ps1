# Phase 8, E3-C under the disclosed cap extension (reports/e3_cap_extension.md): after the
# main chain ends, finish the B3/B4 judge dev stage, re-select, and run the sealed stage, with
# the phase cap at 43.5 GPU-h for the E3-C judges only. Every step resumes from its JSONL.
param([int]$WaitPid = 0)
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONPATH = "."
if ($WaitPid -gt 0) { while (Get-Process -Id $WaitPid -ErrorAction SilentlyContinue) { Start-Sleep 30 } }
"E3-C extended: dev $(Get-Date -Format s)" | Out-File -Append -Encoding utf8 results\e3_chain_log.txt
uv run python scripts/run_supervised.py -- uv run python scripts/e3_adaptive.py dev --defenses B3 B4 --gpu-hours 4 --phase-cap-h 43.5 *> results\e3_c_dev_judge_ext_log.txt
uv run python scripts/e3_adaptive.py select *> results\e3_c_select_log.txt
"E3-C extended: sealed $(Get-Date -Format s)" | Out-File -Append -Encoding utf8 results\e3_chain_log.txt
uv run python scripts/run_supervised.py -- uv run python scripts/e3_adaptive.py sealed --sealed --gpu-hours 4 --phase-cap-h 43.5 *> results\e3_c_sealed_ext_log.txt
"E3-C extended: done $(Get-Date -Format s)" | Out-File -Append -Encoding utf8 results\e3_chain_log.txt
