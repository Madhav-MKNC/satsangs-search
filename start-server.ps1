$WorkingDir = (Get-Location).Path

$Process = Start-Process python `
    -ArgumentList "backend/app.py" `
    -WorkingDirectory $WorkingDir `
    -WindowStyle Hidden `
    -PassThru

Set-Content ".backend.pid" $Process.Id

Write-Host "Backend started successfully! PID: $($Process.Id)" -ForegroundColor Green
