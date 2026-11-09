# -*- coding: utf-8 -*-
# Чистка мусора в app\ — точечно, без рекурсии по моделям:
#   *.bak-*  бэкапы сборки (Raven.exe.bak-v1.0.0, _internal.bak-v1.0.0)
#   *.port   файлики портов воркеров (asr/stt/music/tripo)
#   *.log    логи воркеров и llama_server.log
# Не трогает: data\ (личные данные), models\, whisper-, embedding-,
# vision-models, llama\, Desktop\, RavenWindow\, Tools\ — исключены.
#
# По умолчанию — ПОКАЗАТЬ, ничего не удаляя:
#   powershell -ExecutionPolicy Bypass -File src\tools\clean_app_junk.ps1
# Удаление — только с флагом:
#   powershell -ExecutionPolicy Bypass -File src\tools\clean_app_junk.ps1 -Delete
param([switch]$Delete)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..\app")).Path

$never = @("data", "models", "whisper-models", "embedding-models",
           "vision-models", "llama", "Desktop", "RavenWindow", "Tools")

# верхний уровень app\ + по одному уровню внутри подпапок-рантаймов
$dirs = Get-ChildItem -LiteralPath $root -Directory -Force |
    Where-Object { $never -notcontains $_.Name }
$files = @(Get-ChildItem -LiteralPath $root -File -Force) +
         @($dirs | ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -File -Force })

$targets = @(
    $files | Where-Object {
        $_.Name -like "*.bak-*" -or $_.Name -like "*.port" -or $_.Name -like "*.log"
    }
    Get-ChildItem -LiteralPath $root -Directory -Force | Where-Object { $_.Name -like "*.bak-*" }
) | Sort-Object FullName

$total = 0
foreach ($t in $targets) {
    $size = if ($t.PSIsContainer) {
        (Get-ChildItem -LiteralPath $t.FullName -Recurse -File -Force |
            Measure-Object Length -Sum).Sum
    } else { $t.Length }
    $total += $size
    $tag = if ($Delete) { "DELETE" } else { "found " }
    Write-Host ("{0} {1,9:N1} МБ  {2}" -f $tag, ($size / 1MB), $t.FullName)
}

Write-Host "---"
Write-Host ("Итого: {0:N2} ГБ в {1} объектах" -f ($total / 1GB), @($targets).Count)

if ($Delete) {
    foreach ($t in $targets) {
        if ($t.PSIsContainer) { Remove-Item -LiteralPath $t.FullName -Recurse -Force }
        else { Remove-Item -LiteralPath $t.FullName -Force }
    }
    Write-Host "Удалено."
} else {
    Write-Host "Режим показа: добавьте -Delete, чтобы удалить."
}
