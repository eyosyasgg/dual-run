# Installed once for the signed-in user. The VM provides the agent digest.
$ErrorActionPreference = 'Stop'
$log = Join-Path $PSScriptRoot 'startup.log'
try {
    $markers = (Get-CimInstance Win32_ComputerSystem).OEMStringArray
    $marker = $markers | Where-Object { $_ -cmatch '^dual-run:drag-out:[0-9a-f]{64}$' } | Select-Object -First 1
    if (!$marker) { return }
    $expected = $marker.Substring('dual-run:drag-out:'.Length)
    $mutex = [Threading.Mutex]::new($false, 'Local\DualRunExplorerDrag')
    if (!$mutex.WaitOne(0)) { return }
    'Waiting for the dual-run connection.' | Set-Content $log
    $client = New-Object Net.WebClient
    $client.Proxy = $null
    $hash = [Security.Cryptography.SHA256]::Create()
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            $bytes = $client.DownloadData('http://10.0.2.4:8765/agent.ps1')
            break
        } catch {
            if ($attempt -eq 29) { throw }
            Start-Sleep -Seconds 2
        }
    }
    $digest = [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
    if ($digest -cne $expected) { throw 'Agent digest differs from the one supplied by this VM.' }
    & ([ScriptBlock]::Create([Text.Encoding]::UTF8.GetString($bytes)))
} catch {
    $_.ToString() | Add-Content $log
    throw
} finally {
    if ($mutex) { $mutex.Dispose() }
}
