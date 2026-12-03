$ErrorActionPreference = 'Stop'
$exe = (Resolve-Path 'release-assets/EpicSevenGearManager.exe').Path
$report = 'release-assets/Defender-scan.txt'
$hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant()
$header = @("File: EpicSevenGearManager.exe", "SHA-256: $hash", "UTC: $([datetime]::UtcNow.ToString('o'))")

# Hosted Windows images can ship without a running Defender service.
try { $status = Get-MpComputerStatus -ErrorAction Stop } catch { $status = $null }
if (!$status -or !$status.AntivirusEnabled -or !$status.AntivirusSignatureVersion) {
    ($header + 'Status: NOT SCANNED. An active Microsoft Defender scanner with signatures was unavailable on this runner.') |
        Set-Content -LiteralPath $report -Encoding ascii
    Write-Host 'Microsoft Defender unavailable on this runner.'
    exit 0
}
$scanner = Join-Path $env:ProgramFiles 'Windows Defender\MpCmdRun.exe'
$platform = Join-Path $env:ProgramData 'Microsoft\Windows Defender\Platform'
if (Test-Path -LiteralPath $platform) {
    $installed = Get-ChildItem -LiteralPath $platform -Recurse -File -Filter MpCmdRun.exe |
        Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    if ($installed) { $scanner = $installed.FullName }
}
if (!(Test-Path -LiteralPath $scanner -PathType Leaf)) {
    ($header + 'Status: NOT SCANNED. Defender command-line scanner was unavailable on this runner.') |
        Set-Content -LiteralPath $report -Encoding ascii
    Write-Host 'Microsoft Defender command-line scanner unavailable.'
    exit 0
}
$output = & $scanner -Scan -ScanType 3 -File $exe -DisableRemediation 2>&1
$code = $LASTEXITCODE
$output | Out-Host
if ($code -ne 0) { throw "Defender scan returned $code. Review runner output before releasing." }
($header + "Status: SCANNED. MpCmdRun custom scan completed with exit code 0 (remediation disabled)." +
    "Defender engine: $($status.AMEngineVersion)" + "Definitions: $($status.AntivirusSignatureVersion)" +
    "Definitions updated UTC: $($status.AntivirusSignatureLastUpdated.ToUniversalTime().ToString('o'))" +
    '' + ($output | ForEach-Object { ([string]$_).Replace($exe, 'EpicSevenGearManager.exe') })) |
    Set-Content -LiteralPath $report -Encoding utf8
