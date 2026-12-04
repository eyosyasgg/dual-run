Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Net.Http

$inbox = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'DualRun Received\@SESSION@'
[void][IO.Directory]::CreateDirectory($inbox)
$handler = [Net.Http.HttpClientHandler]::new()
$handler.UseProxy = $false
$handler.AllowAutoRedirect = $false
$client = [Net.Http.HttpClient]::new($handler)
$client.BaseAddress = [Uri]'@URL@'
$client.DefaultRequestHeaders.Add('X-Dual-Run-Token', '@TOKEN@')
$client.Timeout = [TimeSpan]::FromMinutes(15)
$received = @{}

$form = New-Object Windows.Forms.Form
$form.Text = 'Dual-run file drop'
$form.ClientSize = [Drawing.Size]::new(450, 200)
$form.StartPosition = 'CenterScreen'
$drop = New-Object Windows.Forms.Label
$drop.SetBounds(12, 12, 426, 68)
$drop.TextAlign = 'MiddleCenter'
$drop.BorderStyle = 'FixedSingle'
$drop.Text = 'Drop files here to send to Omarchy'
$drop.AllowDrop = $true
$status = New-Object Windows.Forms.Label
$status.SetBounds(12, 92, 426, 55)
$status.Text = 'Click Receive files after dropping files on the Omarchy panel.'
$receive = New-Object Windows.Forms.Button
$receive.SetBounds(12, 156, 195, 32)
$receive.Text = 'Receive files'
$open = New-Object Windows.Forms.Button
$open.SetBounds(222, 156, 216, 32)
$open.Text = 'Open received files'
$open.Add_Click({ Start-Process explorer.exe -ArgumentList ('"' + $inbox + '"') })

$drop.Add_DragEnter({
    param($sender, $event)
    if ($event.Data.GetDataPresent([Windows.Forms.DataFormats]::FileDrop)) {
        $event.Effect = [Windows.Forms.DragDropEffects]::Copy
    }
})
$drop.Add_DragDrop({
    param($sender, $event)
    $status.Text = 'Sending files...'
    $form.Update()
    try {
        foreach ($file in $event.Data.GetData([Windows.Forms.DataFormats]::FileDrop)) {
            if (![IO.File]::Exists($file)) { throw 'Drop regular files individually.' }
            $stream = [IO.File]::OpenRead($file)
            try {
                if ($stream.Length -gt 2GB) { throw 'Files must be at most 2 GiB.' }
                $body = [Net.Http.StreamContent]::new($stream)
                $body.Headers.ContentLength = $stream.Length
                try {
                    $path = '/files/' + [Uri]::EscapeDataString([IO.Path]::GetFileName($file))
                    $response = $client.PutAsync($path, $body).GetAwaiter().GetResult()
                    try { [void]$response.EnsureSuccessStatusCode() }
                    finally { $response.Dispose() }
                } finally { $body.Dispose() }
            } finally { $stream.Dispose() }
        }
        $status.Text = 'Sent. Open received files in the Omarchy panel.'
    } catch { $status.Text = $_.Exception.Message }
})
$receive.Add_Click({
    $status.Text = 'Receiving files...'
    $form.Update()
    try {
        $list = $client.GetStringAsync('/files').GetAwaiter().GetResult()
        $count = 0
        foreach ($item in ($list | ConvertFrom-Json)) {
            if ($received.ContainsKey($item.id)) { continue }
            $name = [string]$item.name
            if ($name -ne [IO.Path]::GetFileName($name) -or !$name -or $name -eq '.' -or $name -eq '..') {
                throw 'Invalid file name from host.'
            }
            $destination = Join-Path $inbox $name
            $i = 1
            while ([IO.File]::Exists($destination) -or [IO.Directory]::Exists($destination)) {
                $destination = Join-Path $inbox ("$i-$name")
                $i++
            }
            $temp = Join-Path $inbox ('.partial-' + [Guid]::NewGuid().ToString('N'))
            $reply = $client.GetAsync("/files/$($item.id)", [Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
            try {
                [void]$reply.EnsureSuccessStatusCode()
                $source = $reply.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
                try {
                    $dest = [IO.File]::Open($temp, [IO.FileMode]::CreateNew)
                    try {
                        $source.CopyTo($dest)
                        if ($dest.Length -ne $reply.Content.Headers.ContentLength) { throw 'File transfer ended early.' }
                    } finally { $dest.Dispose() }
                } finally { $source.Dispose() }
                [IO.File]::Move($temp, $destination)
                $received[$item.id] = $true
                $count++
            } finally {
                $reply.Dispose()
                [IO.File]::Delete($temp)
            }
        }
        $status.Text = "Received $count file(s). Open received files to move them."
    } catch { $status.Text = $_.Exception.Message }
})
$form.Controls.AddRange(@($drop, $status, $receive, $open))
try { [void]$form.ShowDialog() }
finally { $client.Dispose(); $form.Dispose() }
