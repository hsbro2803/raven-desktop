# Убить воркеры музыки Raven (висят с устаревшим кодом)
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match 'raven_music_worker' } |
    ForEach-Object {
        Write-Output ("killed " + $_.ProcessId)
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
Write-Output "=== WORKERS CLEANED ==="
