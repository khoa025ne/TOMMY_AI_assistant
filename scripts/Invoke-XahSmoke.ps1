[CmdletBinding()]
param(
    [string]$PythonExe,
    [switch]$ConsentXah,
    [switch]$AttestVerifiedTerms,
    [switch]$ReadMaskedKey,
    [ValidatePattern('\A[0-9a-f]{32}\z')]
    [string]$DryRunId,
    [ValidatePattern('\A[0-9]{1,3}(\.[0-9]{1,4})?\z')]
    [string]$MaxCallVnd,
    [ValidatePattern('\A[0-9A-Za-z][0-9A-Za-z._-]{0,119}\z')]
    [string]$PriceRef,
    [ValidatePattern('\A[0-9A-Za-z][0-9A-Za-z._-]{0,119}\z')]
    [string]$RetentionRef,
    [ValidatePattern('\A[0-9A-Za-z][0-9A-Za-z._-]{0,119}\z')]
    [string]$CapabilityRef,
    [ValidatePattern('\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})\z')]
    [string]$ValidUntil
)

Set-PSDebug -Off
$ErrorActionPreference = 'Stop'

if (-not ($ConsentXah -and $AttestVerifiedTerms -and $DryRunId -and $MaxCallVnd -and
        $PriceRef -and $RetentionRef -and $CapabilityRef -and $ValidUntil)) {
    throw 'Can dry-run-id, du bang chung da xac minh va hai flag xac nhan truoc khi chay.'
}

$workspace = Split-Path -Parent $PSScriptRoot
if (-not $PythonExe) {
    $PythonExe = Join-Path $workspace '.venv\Scripts\python.exe'
}
$python = Get-Item -LiteralPath $PythonExe
if ($python.PSIsContainer -or $python.Name -ine 'python.exe') {
    throw 'PythonExe phai tro den python.exe cua moi truong Tommy.'
}
if (-not $env:LOCALAPPDATA -or -not [IO.Path]::IsPathRooted($env:LOCALAPPDATA)) {
    throw 'Thieu LOCALAPPDATA cho ledger cua Windows user.'
}

$launch = New-Object System.Diagnostics.ProcessStartInfo
$launch.FileName = $python.FullName
$launch.UseShellExecute = $false
$launch.CreateNoWindow = $true
$launch.WorkingDirectory = $workspace
$launch.EnvironmentVariables['PYTHONPATH'] = Join-Path $workspace 'src'
$launch.EnvironmentVariables.Remove('TOMMY_XAH_API_KEY')
$launch.Arguments = @(
    '-m', 'tommy.core.model.xah_smoke', '--execute', '--consent-xah', '--attest-verified-terms',
    "--dry-run-id=$DryRunId", "--max-call-vnd=$MaxCallVnd", "--price-ref=$PriceRef",
    "--retention-ref=$RetentionRef", "--capability-ref=$CapabilityRef", "--valid-until=$ValidUntil"
) -join ' '

$secure = $null
$buffer = [IntPtr]::Zero
try {
    if ($ReadMaskedKey) {
        $secure = Read-Host 'Dan API key moi, sau do Enter' -AsSecureString
    } else {
        $file = Join-Path $env:LOCALAPPDATA 'TommyAI\secrets\xah-api-key.dpapi'
        $secure = ConvertTo-SecureString -String ([IO.File]::ReadAllText($file))
    }
    $buffer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $launch.EnvironmentVariables['TOMMY_XAH_API_KEY'] =
        [Runtime.InteropServices.Marshal]::PtrToStringBSTR($buffer)
    $child = [Diagnostics.Process]::Start($launch)
} catch {
    [Console]::Error.WriteLine('Khong the khoi dong tien trinh smoke voi credential cuc bo.')
    exit 1
} finally {
    $launch.EnvironmentVariables.Remove('TOMMY_XAH_API_KEY')
    if ($buffer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($buffer)
    }
    if ($null -ne $secure) {
        $secure.Dispose()
    }
}

try {
    $child.WaitForExit()
    exit $child.ExitCode
} finally {
    $child.Dispose()
}
