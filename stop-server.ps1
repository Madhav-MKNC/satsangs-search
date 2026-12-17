$PidFile = ".backend.pid"

if (Test-Path $PidFile) {
    $ProcessId = [int](Get-Content $PidFile)

    $Process = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue

    if ($Process) {
        Stop-Process -Id $ProcessId -Force
        Write-Host "Backend stopped! PID: $ProcessId" -ForegroundColor Green
    }
    else {
        Write-Host "Backend is not running." -ForegroundColor Yellow
    }

    Remove-Item $PidFile -Force
}
else {
    Write-Host "No backend PID file found." -ForegroundColor Yellow
}
