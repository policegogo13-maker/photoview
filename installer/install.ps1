# 포토뷰 설치 스크립트 (현재 사용자용, 관리자 권한 불필요)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$AppName = '포토뷰'
$Src     = Join-Path $PSScriptRoot 'app'
$Dest    = Join-Path $env:LOCALAPPDATA 'Programs\PhotoView'
$Exts    = @('.jpg','.jpeg','.jpe','.png','.bmp','.gif','.tif','.tiff','.webp','.ico','.jfif','.tga','.ppm','.pcx')
$PyVer   = '3.12.10'
$PyUrl   = "https://www.python.org/ftp/python/$PyVer/python-$PyVer-amd64.exe"

function Step($t) { Write-Host ''; Write-Host "▶ $t" -ForegroundColor Cyan }
function Fail($t) {
    Write-Host ''; Write-Host "✖ $t" -ForegroundColor Red
    Read-Host '엔터를 누르면 창이 닫힙니다'; exit 1
}

Write-Host '==============================================' -ForegroundColor Magenta
Write-Host '   포토뷰 설치' -ForegroundColor Magenta
Write-Host '==============================================' -ForegroundColor Magenta

if (-not (Test-Path (Join-Path $Src 'image_viewer.py'))) {
    Fail "설치 파일을 찾지 못했습니다. zip 파일을 먼저 '압축 풀기' 한 다음, 풀린 폴더에서 설치.bat 를 실행하세요."
}

# ---------- 1. Python 3.12 찾기 / 설치 ----------
Step 'Python 3.12 확인'
function Find-Python {
    $cands = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        (Join-Path $env:ProgramFiles 'Python312\python.exe')
    )
    foreach ($c in $cands) { if (Test-Path $c) { return $c } }
    try {
        $p = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $p -and (Test-Path $p.Trim())) { return $p.Trim() }
    } catch {}
    return $null
}
$Py = Find-Python
if (-not $Py) {
    Write-Host "  Python 3.12 이 없어 내려받아 설치합니다 (약 25MB)..."
    $inst = Join-Path $env:TEMP "python-$PyVer-amd64.exe"
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $PyUrl -OutFile $inst -UseBasicParsing
    } catch { Fail "Python 을 내려받지 못했습니다. 인터넷 연결을 확인하세요.`n$($_.Exception.Message)" }
    Write-Host '  설치 중... (1~2분)'
    $p = Start-Process -FilePath $inst -Wait -PassThru -ArgumentList `
        '/quiet','InstallAllUsers=0','PrependPath=0','Include_launcher=1','InstallLauncherAllUsers=0','Include_tcltk=1','Include_pip=1','Include_test=0','Shortcuts=0'
    Remove-Item $inst -ErrorAction SilentlyContinue
    $Py = Find-Python
    if (-not $Py) { Fail "Python 설치에 실패했습니다 (코드 $($p.ExitCode))." }
}
$PyW = Join-Path (Split-Path $Py) 'pythonw.exe'
Write-Host "  사용: $Py"

# ---------- 2. 필요한 라이브러리 ----------
Step '필요한 라이브러리 설치 (처음엔 몇 분 걸릴 수 있습니다)'
& $Py -m pip install --user --upgrade --disable-pip-version-check --no-warn-script-location `
    pillow numpy opencv-python pywin32 flatbuffers packaging protobuf sympy
if ($LASTEXITCODE -ne 0) { Fail '라이브러리 설치에 실패했습니다. 인터넷 연결을 확인하고 다시 실행하세요.' }

# ---------- 3. 프로그램 복사 ----------
Step "프로그램 복사 → $Dest"
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
# 사용자 설정(settings.json)은 남기고 나머지를 덮어쓴다
Copy-Item -Path (Join-Path $Src '*') -Destination $Dest -Recurse -Force
Copy-Item -Path (Join-Path $PSScriptRoot 'uninstall.ps1') -Destination $Dest -Force
Set-Content -Path (Join-Path $Dest 'python_path.txt') -Value $PyW -Encoding UTF8 -NoNewline
Set-Content -Path (Join-Path $Dest '제거.bat') -Encoding Default -Value `
    "@echo off`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0uninstall.ps1`""

# ---------- 4. 바로가기 ----------
Step '바탕화면 · 시작 메뉴 바로가기'
$Exe  = Join-Path $Dest 'PhotoView.exe'
$Ico  = Join-Path $Dest 'photoview.ico'
$ws   = New-Object -ComObject WScript.Shell
$desk = [Environment]::GetFolderPath('Desktop')
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) "$AppName.lnk"
foreach ($l in @((Join-Path $desk "$AppName.lnk"), $menu)) {
    $s = $ws.CreateShortcut($l)
    $s.TargetPath = $Exe; $s.WorkingDirectory = $Dest
    $s.IconLocation = "$Ico,0"; $s.Description = '이미지 뷰어 · 편집기 · AI 업스케일'
    $s.Save()
}

# ---------- 5. 이미지 뷰어로 등록 ----------
Step '사진 형식에 포토뷰 연결'
$extList = ($Exts | ForEach-Object { "'$_'" }) -join ','
$code = "import sys; sys.path.insert(0, r'$Dest'); import winassoc; winassoc.register([$extList])"
& $Py -c $code
if ($LASTEXITCODE -ne 0) { Fail '연결 프로그램 등록에 실패했습니다.' }

# 프로그램 추가/제거 목록에 등록
$un = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PhotoView'
New-Item -Path $un -Force | Out-Null
Set-ItemProperty $un DisplayName $AppName
Set-ItemProperty $un DisplayIcon "$Ico"
Set-ItemProperty $un Publisher $AppName
Set-ItemProperty $un DisplayVersion '1.0'
Set-ItemProperty $un InstallLocation $Dest
Set-ItemProperty $un UninstallString "powershell -NoProfile -ExecutionPolicy Bypass -File `"$Dest\uninstall.ps1`""
Set-ItemProperty $un NoModify 1 -Type DWord
Set-ItemProperty $un NoRepair 1 -Type DWord

# ---------- 6. 기본 앱 선택 ----------
Write-Host ''
Write-Host '==============================================' -ForegroundColor Green
Write-Host '  설치 완료! 바탕화면에 "포토뷰" 아이콘이 생겼습니다.' -ForegroundColor Green
Write-Host '==============================================' -ForegroundColor Green
Write-Host ''
Write-Host '마지막으로 기본 뷰어 지정 (Windows 보안상 직접 한 번 골라야 합니다):'
Write-Host '  곧 열리는 [설정 > 기본 앱 > 포토뷰] 화면에서'
Write-Host '  - 위쪽에 "기본값 설정" 버튼이 있으면 누르기 (한 번에 끝)'
Write-Host '  - 없으면 .jpg, .png 등 형식마다 눌러서 "포토뷰" 선택'
Write-Host ''
Read-Host '엔터를 누르면 설정 화면이 열립니다'
try { Start-Process 'ms-settings:defaultapps?registeredAppUser=PhotoView' }
catch { Start-Process 'ms-settings:defaultapps' }
