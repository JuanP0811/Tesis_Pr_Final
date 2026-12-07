param([Parameter(Mandatory=$true)][string]$CaseRoot, [Parameter(Mandatory=$true)][int]$ControllerPid)
$ErrorActionPreference = 'Stop'
$allCaseProcesses = @(Get-CimInstance Win32_Process)
$ignoredAncestors = [System.Collections.Generic.HashSet[int]]::new()
[void]$ignoredAncestors.Add($PID)
$ancestorPid = $ControllerPid
while ($ancestorPid -gt 0 -and $ignoredAncestors.Add($ancestorPid)) {
    $ancestorEntry = $allCaseProcesses | Where-Object { $_.ProcessId -eq $ancestorPid } | Select-Object -First 1
    if ($null -eq $ancestorEntry) { break }
    $ancestorPid = [int]$ancestorEntry.ParentProcessId
}
$remainingCaseProcesses = @($allCaseProcesses | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains($CaseRoot) -and -not $ignoredAncestors.Contains([int]$_.ProcessId)
} | Select-Object ProcessId,ParentProcessId,Name)
ConvertTo-Json -InputObject $remainingCaseProcesses -Depth 3 -Compress
