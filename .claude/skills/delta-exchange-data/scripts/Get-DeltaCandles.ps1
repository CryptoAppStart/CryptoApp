<#
.SYNOPSIS
  Fetch Delta Exchange OHLC candles over any date range (public API, no auth).
.DESCRIPTION
  Pages /v2/history/candles in windows of 4000 candles (server cap), de-duplicates,
  sorts oldest-first and writes CSV or JSON (by -Out extension) or returns objects.
.EXAMPLE
  ./Get-DeltaCandles.ps1 -Symbol BTCUSD -Resolution 5m -Days 1 -Out btc_5m.csv
.EXAMPLE
  ./Get-DeltaCandles.ps1 -Symbol OI:BTCUSD -Resolution 1h -Start 2026-11-01 -End 2026-11-20 -Out oi.json
.EXAMPLE
  ./Get-DeltaCandles.ps1 -Exchange Global -Symbol BTCUSDT -Resolution 1d -Days 30 | Select -Last 3
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$Symbol,
  [ValidateSet('5s','1m','3m','5m','15m','30m','1h','2h','4h','6h','1d','1w')][string]$Resolution = '1h',
  [string]$Start,            # unix seconds or date string (UTC)
  [string]$End,              # default: now
  [double]$Days,             # alternative to -Start
  [ValidateSet('India','Global')][string]$Exchange = 'India',
  [string]$Out
)
$ErrorActionPreference = 'Stop'
$base = @{ India = 'https://api.india.delta.exchange'; Global = 'https://api.delta.exchange' }[$Exchange]
$step = @{ '5s'=5; '1m'=60; '3m'=180; '5m'=300; '15m'=900; '30m'=1800; '1h'=3600; '2h'=7200; '4h'=14400; '6h'=21600; '1d'=86400; '1w'=604800 }[$Resolution]

function ConvertTo-Unix([string]$s) {
  if ($s -match '^\d+$') { return [long]$s }
  $dto = [DateTimeOffset]::Parse($s, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeUniversal)
  return $dto.ToUnixTimeSeconds()
}
$endTs = if ($End) { ConvertTo-Unix $End } else { [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
if ($Start) { $startTs = ConvertTo-Unix $Start }
elseif ($Days) { $startTs = $endTs - [long]($Days * 86400) }
else { throw 'Give -Start or -Days' }

$rows = @{}
$t = $startTs
while ($t -lt $endTs) {
  $chunkEnd = [Math]::Min($t + $step * 4000, $endTs)
  $url = "$base/v2/history/candles?symbol=$([uri]::EscapeDataString($Symbol))&resolution=$Resolution&start=$t&end=$chunkEnd"
  for ($try = 0; $try -lt 5; $try++) {
    $r = Invoke-WebRequest $url -UserAgent 'cryptoapp-data/1.0' -SkipHttpErrorCheck
    if ($r.StatusCode -ne 429) { break }
    $ms = [int]($r.Headers['X-RATE-LIMIT-RESET'] | Select-Object -First 1); if (-not $ms) { $ms = 1000 }
    Write-Warning "429 rate limited, sleeping $($ms/1000)s"; Start-Sleep -Milliseconds ($ms + 500)
  }
  if ($r.StatusCode -ne 200) { throw "HTTP $($r.StatusCode): $($r.Content)" }
  $res = ($r.Content | ConvertFrom-Json).result
  foreach ($c in $res) { $rows[[long]$c.time] = $c }
  Write-Verbose ("{0} -> {1}: {2} rows" -f [DateTimeOffset]::FromUnixTimeSeconds($t).UtcDateTime, [DateTimeOffset]::FromUnixTimeSeconds($chunkEnd).UtcDateTime, @($res).Count)
  $t = $chunkEnd
  Start-Sleep -Milliseconds 200
}

$candles = $rows.Keys | Where-Object { $_ -ge $startTs -and $_ -lt $endTs } | Sort-Object | ForEach-Object {
  $c = $rows[$_]
  [pscustomobject]@{
    time = [long]$c.time
    datetime_utc = [DateTimeOffset]::FromUnixTimeSeconds($c.time).UtcDateTime.ToString('yyyy-MM-dd HH:mm:ss')
    open = $c.open; high = $c.high; low = $c.low; close = $c.close; volume = $c.volume
  }
}
Write-Host "$(@($candles).Count) candles $Symbol $Resolution ($Exchange)" -ForegroundColor DarkGray
if ($Out) {
  $dir = Split-Path -Parent $Out
  if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
  if ($Out -like '*.json') { $candles | ConvertTo-Json -Depth 3 | Set-Content -Encoding utf8 $Out }
  else { $candles | Export-Csv -NoTypeInformation -Encoding utf8 $Out }
  Write-Host "written to $Out" -ForegroundColor DarkGray
} else { $candles }
