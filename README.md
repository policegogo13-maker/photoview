# 포토뷰

Windows용 이미지 뷰어 · 편집기 · AI 업스케일.

- `app/` : 프로그램 코드. 포토뷰는 켜질 때 이 저장소의 `version.json` 을 확인해서 새 버전이면 `app/` 의 파일을 받아 스스로 업데이트합니다.
- `installer/` : 설치 스크립트 (설치 패키지 zip 안에 AI 모델 · GPU 라이브러리와 함께 들어갑니다).
- 새 버전 올리기: `app/` 수정 → `python make_manifest.py <새 번호> "바뀐 점"` → 커밋 · 푸시.
