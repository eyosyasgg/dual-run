# Run in the active Explorer user's session. Close PowerShell to stop.
$ErrorActionPreference = 'Stop'
$log = Join-Path $env:LOCALAPPDATA 'dual-run-drag.log'
trap { $_.ToString() | Add-Content $log; exit 1 }
'Agent started at sign-in.' | Set-Content $log
$base = 'http://10.0.2.4:8765'
$client = New-Object Net.WebClient
$client.Proxy = $null
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        $sessionKey = $client.DownloadString("$base/session")
        if ($sessionKey -cnotmatch '^[a-f0-9]{64}$') { throw 'Invalid session response.' }
        break
    } catch {
        if ($attempt -eq 29) { throw }
        Start-Sleep -Seconds 2
    }
}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms,System.Drawing -TypeDefinition @'
using System;
using System.Windows.Forms;
public class DualRunEdge : Form {
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    public static extern bool SetProcessDPIAware();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    public static extern short GetAsyncKeyState(int key);
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams {
        get { var cp = base.CreateParams; cp.ExStyle |= 0x08000080; return cp; }
    }
}
'@
$ErrorActionPreference = 'Stop'
[void][DualRunEdge]::SetProcessDPIAware()
$edge = New-Object DualRunEdge
$edge.FormBorderStyle = 'None'
$edge.ShowInTaskbar = $false
$edge.TopMost = $true
$edge.Opacity = 0.02
$edge.AllowDrop = $true
$client.Headers['X-Dual-Run'] = $sessionKey
$edge.Add_DragEnter({
    param($sender,$e)
    $e.Effect = [Windows.Forms.DragDropEffects]::None
    try {
        if (($e.KeyState -band 1) -eq 0 -or !$e.Data.GetDataPresent([Windows.Forms.DataFormats]::FileDrop)) { return }
        [string[]]$files = $e.Data.GetData([Windows.Forms.DataFormats]::FileDrop)
        if ($files.Count -ne 1 -or ![IO.File]::Exists($files[0])) { return }
        $client.Headers['X-Dual-Run'] = $sessionKey
        $id = $client.DownloadString("$base/gesture")
        $file = [IO.FileInfo]::new($files[0])
        if ($file.Length -gt 16MB) { Write-Host 'Prototype limit is 16 MiB.'; return }
        $url = "$base/offer/$id/" + [Uri]::EscapeDataString($file.Name)
        $client.Headers['X-Dual-Run'] = $sessionKey
        [void]$client.UploadData($url, 'PUT', [IO.File]::ReadAllBytes($file.FullName))
        Write-Host "Offered $($file.Name). Keep holding and drag into the host folder."
    } catch { $_.ToString() | Add-Content $log }
})
# Make the OLE target available before Explorer reaches the right edge.
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 20
$timer.Add_Tick({
    $point = [Windows.Forms.Cursor]::Position
    $bounds = [Windows.Forms.Screen]::FromPoint($point).Bounds
    $left = [DualRunEdge]::GetAsyncKeyState(1) -lt 0
    if ($left) {
        if (!$edge.Visible) {
            $edge.Bounds = [Drawing.Rectangle]::new(($bounds.Right - 40), $bounds.Top, 40, $bounds.Height)
            $edge.Show()
        }
    } elseif ($edge.Visible) { $edge.Hide() }
})
Write-Host 'Ready. Drag one small Explorer file slowly through the right edge into the host folder.'
$timer.Start()
[void]$client.DownloadString("$base/ready")
'Ready' | Add-Content $log
try { [Windows.Forms.Application]::Run() }
finally { $timer.Dispose(); $edge.Dispose(); $client.Dispose() }
