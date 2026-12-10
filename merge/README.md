> **2026-12-11: 합치기 끝남 (버전 2).** PC 쪽 최신 포토뷰(인쇄 창 · 이미지 보정 · 파일 복사/붙여넣기 · 측면 버튼 · 알씨식 도구 등)와
> 이 저장소의 기능(폴더 타일 · 영역 선택 복사/저장 · 자동 업데이트)을 합쳐 `app/` 에 올렸다. 주소창은 PC 쪽 것(찾기 칸 포함)을 남겼다.
> 아래는 합치기 전 기록이다.

# 다른 포토뷰 코드에 합칠 때 보는 안내

이 저장소의 `app/` 는 예전 포토뷰 코드(파이썬 소스 판)에 아래 기능을 더한 것이다.
`merge/image_viewer.diff` 는 그 예전 코드 대비 바뀐 부분 전체(통합 diff)다. 새 파일은 `app/updater.py` 하나.

## 더한 기능
1. **모아보기(F) 폴더 타일** — 썸네일 격자 맨 앞에 "⬆ 위 폴더" 타일, 이어서 하위 폴더 타일. 클릭 = 선택, 더블클릭/Enter = 열기.
   - `_grid_subdirs`, `_parent_of`, `_draw_folder_icon`, `_draw_up_icon`, `_grid_hit`, `_grid_open_dir`, `_render_grid`(폴더 칸 + 사진 칸 번호 매기기)
2. **Backspace = 상위 폴더** (모아보기 · 폴더 트리에서. 사진 크게 보기에서는 예전처럼 이전 사진). 올라간 뒤 방금 나온 폴더를 골라 둔다. — `go_up`
3. **주소창** — 평소에는 경로 단계 글자(누르면 그 폴더로), `›` 누르면 그 폴더의 하위 폴더 메뉴, 길면 앞을 `«` 로 접음. 빈 곳 클릭 / Ctrl+L / Alt+D = 직접 입력(Enter 이동, Esc 취소, 따옴표 붙은 경로 · 사진 파일 경로 · `D:` 도 됨). 입력칸은 bindtags 에서 루트를 빼 Backspace 등 단축키가 안 먹게 함.
   - `_build_addr`, `_addr_edit`, `_addr_show_crumbs`, `_path_steps`, `_crumbs_build`, `_crumb_menu`, `_crumb_hidden_menu`, `_addr_go`
   - 합칠 코드에 이미 주소창 · ← → ↑ · "이 폴더에서 찾기"가 있으면 그것을 살리고, 단계 클릭 · › 메뉴 · « 접기만 그 주소창에 얹을 것.
4. **영역 선택 → 복사 · 저장** — Ctrl/Shift+드래그 = 영역 선택, Ctrl+A = 전체 선택. 위 막대: 원본 크기 복사(Ctrl+C/Enter) · 저장, 보이는 크기(화면 배율 `zoom`) 복사 · 저장. 선택 표시 옆에 원본/화면 크기 표시. 오른쪽 클릭 메뉴에도 추가. `_write(path, img=...)` 로 다른 이미지도 저장 가능하게 함.
   - `_start_select`, `select_all`, `_sel_image`, `sel_copy`, `sel_save`, `sel_purpose == "select"`
5. **자동 업데이트** — `app/updater.py` + 도움말 메뉴(업데이트 확인 · 자동 업데이트 켜기/끄기 · 버전 표시), 시작 4초 뒤 확인.
   - 지금 방식은 `.py` 파일을 바꾸는 방식이라 **PyInstaller exe 로 묶은 포토뷰에는 맞지 않는다.** exe 판은 GitHub Release 에 프로그램 폴더 zip 을 올리고, 앱이 받아서 종료 후 작은 도우미(배치 등)로 폴더를 바꾸고 다시 켜는 방식으로 다시 만들 것.
   - `version.json` 의 `version` 숫자를 올려야 업데이트가 잡힌다. 저장소 `policegogo13-maker/photoview`, 브랜치 `main`.

## 합친 뒤
- 합친 코드를 이 저장소에 올리고, 자동 업데이트가 받을 버전 정보(`version.json` 또는 Release)를 갱신.
- 개인 설정(settings.json), 사용자 경로, 프로젝트 폴더 이름은 올리지 말 것 (공개 저장소).
