<#
.SYNOPSIS
  Stream Delta Exchange public WebSocket channels (no auth, no dependencies).
.DESCRIPTION
  Uses System.Net.WebSockets.ClientWebSocket. Sends enable_heartbeat, subscribes, then
  writes one JSON message per line to the pipeline (or appends to -Out as JSONL).
  Channel spec: NAME or NAME:SYM1,SYM2 (split on the FIRST colon, so MARK:BTCUSD stays intact).
.EXAMPLE
  ./Watch-DeltaWs.ps1 -Channel 'v2/ticker:BTCUSD','all_trades:BTCUSD' -Seconds 15
.EXAMPLE
  ./Watch-DeltaWs.ps1 -Channel 'candlestick_1m:BTCUSD' -Seconds 60 -Out candles.jsonl
.EXAMPLE
  ./Watch-DeltaWs.ps1 -Exchange Global -Channel 'mark_price:MARK:BTCUSDT' -Seconds 10 | ConvertFrom-Json | Select symbol,price
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory)][string[]]$Channel,
  [double]$Seconds = 30,
  [ValidateSet('India','Global')][string]$Exchange = 'India',
  [string[]]$Types,          # keep only these message types
  [string]$Out
)
$ErrorActionPreference = 'Stop'
$url = @{ India = 'wss://socket.india.delta.exchange'; Global = 'wss://socket.delta.exchange' }[$Exchange]
$channels = foreach ($c in $Channel) {
  $i = $c.IndexOf(':')
  if ($i -lt 0) { @{ name = $c } } else { @{ name = $c.Substring(0, $i); symbols = @($c.Substring($i + 1).Split(',') | Where-Object { $_ }) } }
}

if ($Out) {
  $dir = Split-Path -Parent $Out
  if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
}
$ws = [System.Net.WebSockets.ClientWebSocket]::new()
$ws.Options.KeepAliveInterval = [TimeSpan]::FromSeconds(20)
[void]$ws.ConnectAsync([uri]$url, [Threading.CancellationToken]::None).GetAwaiter().GetResult()
function Send-Json($obj) {
  $bytes = [Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Depth 6 -Compress))
  [void]$ws.SendAsync([ArraySegment[byte]]::new($bytes), 'Text', $true, [Threading.CancellationToken]::None).GetAwaiter().GetResult()
}
Send-Json @{ type = 'enable_heartbeat' }
Send-Json @{ type = 'subscribe'; payload = @{ channels = @($channels) } }

$buf = [byte[]]::new(1MB)
$deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
$count = 0
try {
  while ($ws.State -eq 'Open' -and [DateTime]::UtcNow -lt $deadline) {
    $ms = [IO.MemoryStream]::new()
    $cts = [Threading.CancellationTokenSource]::new([TimeSpan]::FromSeconds([Math]::Max(1, ($deadline - [DateTime]::UtcNow).TotalSeconds)))
    try {
      do {
        $res = $ws.ReceiveAsync([ArraySegment[byte]]::new($buf), $cts.Token).GetAwaiter().GetResult()
        $ms.Write($buf, 0, $res.Count)
      } while (-not $res.EndOfMessage)
    } catch [OperationCanceledException] { break }
    if ($res.MessageType -eq 'Close') { Write-Warning 'server closed socket'; break }
    $text = [Text.Encoding]::UTF8.GetString($ms.ToArray())
    $type = ($text | ConvertFrom-Json).type
    if ($type -eq 'heartbeat') { continue }
    if ($type -eq 'subscriptions') { Write-Host "subscribed: $text" -ForegroundColor DarkGray; continue }
    if ($Types -and $type -notin $Types) { continue }
    $count++
    if ($Out) { Add-Content -Path $Out -Value $text -Encoding utf8 } else { $text }
  }
} finally {
  if ($ws.State -eq 'Open') {
    # .Wait() timeout so a slow close handshake never hangs the script
    [void]$ws.CloseAsync('NormalClosure', 'bye', [Threading.CancellationToken]::None).Wait(3000)
  }
  $ws.Dispose()
  Write-Host "$count messages" -ForegroundColor DarkGray
}
