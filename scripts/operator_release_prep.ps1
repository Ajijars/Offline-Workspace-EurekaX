# Non-destructive Operator Release Helper for EurekaX.
# Dry-run by default: NEVER modifies .env or data/eurekax.db without explicit switches,
# and NEVER prints any secret value to the terminal.
#
# Usage:
#   .\scripts\operator_release_prep.ps1                           # Audit only (read-only)
#   .\scripts\operator_release_prep.ps1 -RotateJwt                # Back up .env & replace JWT_SECRET_KEY with CSPRNG
#   .\scripts\operator_release_prep.ps1 -InitEncryptionKey        # Back up .env & add DATA_SOURCE_ENCRYPTION_KEY if missing
#   .\scripts\operator_release_prep.ps1 -ApplyEncryption          # Backup-verified migration of data/eurekax.db (requires key in .env)

param(
    [switch]$RotateJwt,
    [switch]$InitEncryptionKey,
    [switch]$ApplyEncryption,
    [string]$DbPath = "data\eurekax.db",
    [string]$EnvPath = ".env",
    [string]$BackupDir = "backups"
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$py = Join-Path $repoRoot "venv\Scripts\python.exe"
$ts = Get-Date -Format "yyyyMMddHHmmss"

if (-not (Test-Path $py)) { throw "Python venv not found at $py" }
if (-not (Test-Path $EnvPath)) { throw "Env file not found at $EnvPath" }

# Read existing .env safely into ordered lines
$lines = Get-Content -Path $EnvPath -Encoding UTF8

function Set-EnvEntry([string[]]$allLines, [string]$key, [string]$val) {
    $found = $false
    $updated = foreach ($l in $allLines) {
        if ($l -match "^\s*$([regex]::Escape($key))\s*=") {
            $found = $true
            "$key=$val"
        } else {
            $l
        }
    }
    if (-not $found) { $updated = @($updated) + "$key=$val" }
    return ,$updated
}

function Get-EnvValue([string[]]$allLines, [string]$key) {
    foreach ($l in $allLines) {
        if ($l -match "^\s*$([regex]::Escape($key))\s*=(.*)$") {
            return $Matches[1].Trim()
        }
    }
    return ""
}

$jwt = Get-EnvValue $lines "JWT_SECRET_KEY"
$dsKey = Get-EnvValue $lines "DATA_SOURCE_ENCRYPTION_KEY"
$isPlaceholder = ($jwt -eq "eurekax-super-secret-change-me-in-production")

Write-Output "=== AUDIT (NO VALUES PRINTED) ==="
Write-Output ("JWT_LEN=" + $jwt.Length + " IS_PLACEHOLDER=" + $isPlaceholder)
Write-Output ("DATA_SOURCE_ENCRYPTION_KEY_SET=" + [bool]$dsKey)
Write-Output ("DB_EXISTS=" + (Test-Path $DbPath))

$envModified = $false
if ($RotateJwt) {
    $newJwt = & $py -c "import secrets; print(secrets.token_urlsafe(48))"
    $lines = Set-EnvEntry $lines "JWT_SECRET_KEY" $newJwt
    $envModified = $true
    Write-Output "Rotated JWT_SECRET_KEY (value hidden). Existing tokens will be invalidated on restart."
}

if ($InitEncryptionKey) {
    if ($dsKey) {
        Write-Output "DATA_SOURCE_ENCRYPTION_KEY already set; leaving unchanged."
    } else {
        $dsKey = & $py -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
        $lines = Set-EnvEntry $lines "DATA_SOURCE_ENCRYPTION_KEY" $dsKey
        $lines = Set-EnvEntry $lines "REQUIRE_CONNECTION_ENCRYPTION" "true"
        $envModified = $true
        Write-Output "Generated DATA_SOURCE_ENCRYPTION_KEY (value hidden). STORE AN OFFLINE RECOVERY COPY!"
    }
}

if ($envModified) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    icacls $BackupDir /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)(F)" | Out-Null
    $envBak = Join-Path $BackupDir "env.bak.$ts"
    Copy-Item $EnvPath $envBak
    icacls $envBak /inheritance:r /grant:r "${env:USERNAME}:(R,W)" | Out-Null
    $resolvedEnv = (Resolve-Path $EnvPath).Path
    [System.IO.File]::WriteAllLines($resolvedEnv, [string[]]$lines, [System.Text.UTF8Encoding]::new($false))
    icacls $EnvPath /inheritance:r /grant:r "${env:USERNAME}:(R,W)" | Out-Null
    Write-Output "Backed up old .env to $envBak (ACL restricted) and wrote UTF-8 no-BOM $EnvPath."
}

if ($ApplyEncryption) {
    if (-not $dsKey) {
        throw "DATA_SOURCE_ENCRYPTION_KEY is not set. Run with -InitEncryptionKey first."
    }
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    icacls $BackupDir /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)(F)" | Out-Null
    $dbBak = Join-Path $BackupDir "eurekax.pre_encrypt.$ts.db"
    $env:DATA_SOURCE_ENCRYPTION_KEY = $dsKey
    try {
        & $py (Join-Path $repoRoot "scripts\encrypt_data_sources.py") --db $DbPath --backup-out $dbBak --apply
        if ($LASTEXITCODE -ne 0) { throw "Encryption migration failed!" }
        icacls $dbBak /inheritance:r /grant:r "${env:USERNAME}:(R,W)" | Out-Null
    } finally {
        Remove-Item Env:DATA_SOURCE_ENCRYPTION_KEY -ErrorAction SilentlyContinue
    }
} else {
    Write-Output "Dry-run DB status:"
    & $py (Join-Path $repoRoot "scripts\encrypt_data_sources.py") --db $DbPath
}
