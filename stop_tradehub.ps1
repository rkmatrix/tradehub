# Stop all TradeHub services by killing whatever is listening on the canonical ports.
$ErrorActionPreference = "Continue"
$Ports = @(5050, 5051, 5052, 5053, 5054)

foreach ($port in $Ports) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if (-not $conns) { Write-Host "Port $port : nothing listening" -ForegroundColor Gray; continue }
    foreach ($c in $conns) {
        $pid_ = $c.OwningProcess
        try {
            $p = Get-Process -Id $pid_ -ErrorAction Stop
            Write-Host "Port $port : killing PID $pid_ ($($p.ProcessName))" -ForegroundColor Yellow
            Stop-Process -Id $pid_ -Force
        } catch {
            Write-Host "Port $port : PID $pid_ already gone" -ForegroundColor Gray
        }
    }
}
Write-Host ""
Write-Host "TradeHub stopped." -ForegroundColor Green
