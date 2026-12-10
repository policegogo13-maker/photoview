# 포토뷰 제거
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$AppName = '포토뷰'
$Dest    = Join-Path $env:LOCALAPPDATA 'Programs\PhotoView'
$Exts    = @('.jpg','.jpeg','.jpe','.png','.bmp','.gif','.tif','.tiff','.webp','.ico','.jfif','.tga','.ppm','.pcx')

$ans = Read-Host '포토뷰를 이 컴퓨터에서 제거할까요? (Y/N)'
if ($ans -notmatch '^[yYㅛ]') { exit 0 }

$pyw = $null
$cfg = Join-Path $Dest 'python_path.txt'
if (Test-Path $cfg) { $pyw = (Get-Content $cfg -Raw -Encoding UTF8).Trim() }
$py = if ($pyw) { Join-Path (Split-Path $pyw) 'python.exe' } else { $null }
if ($py -and (Test-Path $py)) {
    $extList = ($Exts | ForEach-Object { "'$_'" }) -join ','
    & $py -c "import sys; sys.path.insert(0, r'$Dest'); import winassoc; winassoc.unregister([$extList])"
}

Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) "$AppName.lnk") -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) "$AppName.lnk") -ErrorAction SilentlyContinue
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PhotoView' -Recurse -ErrorAction SilentlyContinue

# 실행 중인 이 스크립트가 폴더 안에 있으므로 잠시 뒤 폴더를 지운다
Start-Process cmd -WindowStyle Hidden -ArgumentList "/c timeout /t 2 >nul & rmdir /s /q `"$Dest`""
Write-Host '제거했습니다. (Python 은 다른 프로그램이 쓸 수 있어 남겨 둡니다)' -ForegroundColor Green
Read-Host '엔터를 누르면 창이 닫힙니다'
