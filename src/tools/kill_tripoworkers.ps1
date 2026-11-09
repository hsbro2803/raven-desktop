# Убить воркеры 3D Raven
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match 'raven_tripo_worker' } |
    ForEach-Object {
        Write-Output ("killed " + $_.ProcessId)
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
Write-Output "=== TRIPO CLEANED ==="
