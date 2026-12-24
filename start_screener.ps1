# Console front end for the screener: start the app, show progress until it answers, open the
# browser, then show the app's output live with a status line and a few keys. Started by "Start Screener.bat".
# Keep this file ASCII: Windows PowerShell reads it in the system code page.
param([int]$Port = 5099, [string]$Script = 'macd_divergence_screener_v5.py', [switch]$NoBrowser)   # overridable so the launcher can be tested

$url = "http://127.0.0.1:$Port"
$log = "$env:TEMP\divergence-screener-$Port.log"          # warnings and errors
$out = "$env:TEMP\divergence-screener-$Port.out.log"      # the app's own messages
try { $Host.UI.RawUI.WindowTitle = "Divergence Screener  $url" } catch {}
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch {}      # same as chcp 65001

$esc = [string][char]27
$live = -not [Console]::IsOutputRedirected
$ansi = $live -and $Host.UI.SupportsVirtualTerminal -and -not $env:NO_COLOR

function Get-Width { try { $w = $Host.UI.RawUI.WindowSize.Width } catch { $w = 0 }; if ($w -gt 20) { $w } else { 100 } }
function Paint($text, $code) { if ($ansi) { "${esc}[${code}m$text${esc}[0m" } else { "$text" } }
function Write-Status($text) {      # the bottom line, redrawn in place
    if (-not $live) { return }
    $max = (Get-Width) - 1
    $bare = $text -replace "$esc\[[0-9;]*m"
    if ($bare.Length -gt $max) { $text = $bare = $bare.Substring(0, $max) }      # a wrapped line cannot be redrawn
    if ($ansi) { Write-Host "`r$text${esc}[K" -NoNewline } else { Write-Host ("`r" + $bare.PadRight($max)) -NoNewline }
}
function Write-Line($text = '') { Write-Status ''; if ($live) { Write-Host "`r" -NoNewline }; Write-Host $text }
function Say($text, $code) { Write-Line ('  ' + (Paint $text $code)) }

function Test-Port { $c = New-Object Net.Sockets.TcpClient; try { $c.ConnectAsync('127.0.0.1', $Port).Wait(200) } catch { $false } finally { $c.Close() } }
function Test-App { try { $null = Invoke-WebRequest "$url/" -UseBasicParsing -TimeoutSec 5; $true } catch { $false } }
function Open-Browser { if (-not $NoBrowser) { Start-Process $url } }

function Open-Log($path) {
    $file = New-Object IO.FileStream($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
    @{ reader = New-Object IO.StreamReader($file, [Text.Encoding]::UTF8); rest = '' }
}
function Read-Log($t) {     # the lines finished since the last call; .rest keeps an unfinished one
    $parts = @(($t.rest + $t.reader.ReadToEnd()) -split "`n")
    $t.rest = $parts[-1]
    if ($parts.Count -gt 1) { $parts[0..($parts.Count - 2)] | ForEach-Object { $_.TrimEnd("`r") } }
}
function Show-Log {
    Write-Line
    foreach ($path in $log, $out) {
        try { $t = Open-Log $path } catch { continue }
        Say $path 90
        Read-Log $t | Select-Object -Last 12 | ForEach-Object { Write-Line ('    ' + (Paint ($_ -replace "$esc\[[0-9;]*m") 90)) }
        $t.reader.Close()
    }
    Write-Line
}
function Show-New {         # what the app wrote since the last call
    foreach ($line in Read-Log $outLog) { Write-Line $line }
    foreach ($line in Read-Log $errLog) { Write-Line ('  ' + (Paint $line 93)) }
}

if ((Test-Port) -and (Test-App)) {
    Write-Line
    Say 'Already running. Opening it in your browser.' 92
    Open-Browser; Start-Sleep 2; exit 0
}

# The app writes to files, never to this window: a stalled console must not be able to stall the app.
$vars = @{ SCREENER_PORT = $Port; SCREENER_CONSOLE = $(if ($ansi) { 'ansi' } else { 'plain' }); PYTHONIOENCODING = 'utf-8:replace'
           COLUMNS = Get-Width }
$vars.Keys | ForEach-Object { Set-Item "Env:$_" $vars[$_] }
$app = Start-Process python -ArgumentList '-u', $Script -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $log
$vars.Keys | ForEach-Object { Remove-Item "Env:$_" }
$spin = '|/-\'; $i = 0; $sw = [Diagnostics.Stopwatch]::StartNew(); $ready = $false
while (-not $ready) {
    if ($app.HasExited) { Say 'The screener stopped while starting. Last lines of its log:' 91; Show-Log; exit 1 }
    if ($sw.Elapsed.TotalSeconds -gt 90) { Say 'No answer after 90 seconds. Last lines of its log:' 91; Show-Log; Stop-Process -Id $app.Id -Force; exit 1 }
    Write-Status (Paint ("  {0}  Starting the screener ... {1:0.0}s" -f $spin[$i++ % 4], $sw.Elapsed.TotalSeconds) 93)
    Start-Sleep -Milliseconds 120
    if (Test-Port) { $ready = Test-App }
}
$outLog = Open-Log $out; $errLog = Open-Log $log
Show-New
Write-Line
Say ("Ready in {0:0.0}s" -f $sw.Elapsed.TotalSeconds) 92
Open-Browser
Write-Line ('  ' + (((('O', 'open in browser'), ('L', 'show log'), ('Q', 'quit')) | ForEach-Object { (Paint $_[0] 96) + ' ' + (Paint $_[1] 90) }) -join '    '))
Say 'Closing this window also stops the screener.' 90
Write-Line

$up = [Diagnostics.Stopwatch]::StartNew(); $dot = [char]0x25CF
while (-not $app.HasExited) {
    Show-New
    Write-Status ('  ' + (Paint "$dot Running" 92) + (Paint ("  {0:hh\:mm\:ss}" -f $up.Elapsed) 90))
    Start-Sleep -Milliseconds 250
    if (-not [Console]::IsInputRedirected -and [Console]::KeyAvailable) {
        switch ([Console]::ReadKey($true).Key) {
            'O' { Open-Browser }
            'L' { Show-Log }
            'Q' { Stop-Process -Id $app.Id -Force; Say 'Stopped.' 90; Start-Sleep 1; exit 0 }
        }
    }
}
Show-New
Say 'The screener stopped. Its last messages are above.' 91; exit 1
