<#
.SYNOPSIS
Wires a local Windows pineSpeak git clone (e.g. C:\_tools\pineSpeak in GitHub Desktop)
so every push to GitHub (origin/main) also pushes directly to Spark (10.89.1.246:/home/ehm_eckx/pineSpeak)
for instant deployment, while falling back cleanly to Spark's 20s GitHub auto-sync timer when off-LAN.
#>
param(
  [string]$RepoPath = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path,
  [string]$SparkUrl = 'ssh://ehm_eckx@10.89.1.246/home/ehm_eckx/pineSpeak'
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path (Join-Path $RepoPath '.git'))) {
  throw "Not a git repository: $RepoPath"
}

$existing = & git -C $RepoPath remote get-url spark 2>$null
if ($LASTEXITCODE -eq 0 -and $existing) {
  & git -C $RepoPath remote set-url spark $SparkUrl
} else {
  & git -C $RepoPath remote add spark $SparkUrl
}

$hookDir = Join-Path $RepoPath '.git\hooks'
New-Item -ItemType Directory -Force -Path $hookDir | Out-Null
$hookPath = Join-Path $hookDir 'pre-push'

$hookScript = @'
#!/bin/sh
# PineSpeak auto-push mirror: when pushing main to GitHub (origin), also push directly
# to Spark over LAN SSH so /home/ehm_eckx/pineSpeak and pinespeak.service update immediately.
# Non-blocking on off-LAN: Spark's pinespeak-git-sync.timer still pulls from GitHub within 20s.
remote_name="$1"
if [ "$remote_name" != "origin" ]; then
  exit 0
fi

push_main=0
while read local_ref local_sha remote_ref remote_sha; do
  if [ "$remote_ref" = "refs/heads/main" ] && [ "$local_sha" != "0000000000000000000000000000000000000000" ]; then
    push_main=1
  fi
done

if [ "$push_main" -eq 1 ]; then
  if [ -x "/c/Windows/System32/OpenSSH/ssh.exe" ]; then
    export GIT_SSH_COMMAND="/c/Windows/System32/OpenSSH/ssh.exe -o BatchMode=yes -o ConnectTimeout=4"
  else
    export GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=4"
  fi
  echo "[pinespeak] Syncing main to Spark (10.89.1.246)..." >&2
  git push --no-verify spark main >&2 || echo "[pinespeak] Direct Spark push skipped (off-LAN or dirty tree); Spark timer will pull from GitHub." >&2
fi
exit 0
'@

# Write with Unix LF line endings and no BOM so Git Bash / GitHub Desktop executes cleanly
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($hookPath, ($hookScript -replace "`r`n", "`n"), $utf8NoBom)

Write-Host "Configured Spark remote ($SparkUrl) and pre-push hook at: $hookPath"
