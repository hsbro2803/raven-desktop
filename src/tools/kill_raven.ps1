# Убить все процессы Raven (бэкенд, оболочку, мозг)
Get-Process Raven, 'Raven Desktop', RavenWindow, 'llama-server' -ErrorAction SilentlyContinue |
    Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
Get-Process | Where-Object { $_.ProcessName -like '*Raven*' -or $_.ProcessName -like '*llama*' } |
    Select-Object Id, ProcessName | Format-Table -AutoSize
Write-Output "=== KILL DONE ==="
