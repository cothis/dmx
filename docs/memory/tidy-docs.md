# tidy-docs (무인 문서 정리)

## 집행 후보

갱신: 2026-12-15 · a 3 · b 6 · c 25 · d 0

| 출처(파일:줄) | 규칙(짧게) | 분류 a·b·d | 막을 방법(d는 옮길 곳) 제안 | 근거(반복된 실수·대화 날짜, 없으면 -) |
|---|---|---|---|---|
| docs/memory.md:40, AGENTS.md:17 | 기존 checkout `main`에서 작업, 브랜치·worktree 금지 / force-push 금지 | b | 훅: `git checkout -b`·`git worktree add`·`git push --force*` 차단 | 2026-12-02 이력 재작성은 사용자 요청 예외(docs/memory.md:109) |
| docs/memory.md:67 | `git add -A` 말고 바꾼 경로만 stage | b | 훅: `git add -A`/`git add .` 경고·차단 | 2026-11-20 842165a에 다른 세션 코드가 섞임 |
| docs/memory.md:41, :108 | 태그·GitHub 릴리스·공증·공개 작업은 먼저 묻기 | b | 마탱 승인 규칙: `git tag`·`git push --tags`·`gh release`·`notarytool` 승인 필요 | - |
| docs/memory.md:105-107 | mataengd가 빌려준 안드로이드 에뮬레이터(`qemu-system-aarch64`) 끄지 않기 | b | 훅/마탱 승인 규칙: 부모가 mataengd인 PID에 `kill` 차단 | 2026-12-14 sysmon 알림 두 번째(PID 달라짐) |
| docs/memory.md:20-21 | `homebrew-dmx` 등 별도 공개 레포 만들지 않기 | b | 훅: `gh repo create` 차단 | 2026-11-20 사용자 거절 |
| AGENTS.md:26-27 | 모든 명령 `--json`, 실패는 `DMXError(code, message, hint)`, 대화형 프롬프트 없음 | a | `make test`에 명령마다 `--json` 지원·`readLine` 금지 검사 | - |
| AGENTS.md:30 | 게스트 입력은 sha256 고정, 고정 안 된 다운로드 금지 | a | 검사: 빌드 스크립트의 다운로드 URL마다 sha256 항목이 있는지 | - |
| AGENTS.md:31 | `~/.dmx`(커널·initramfs·캐시) 커밋 금지 | a | 검사/커밋 훅: 커널·initramfs·큰 바이너리 파일 차단 | - |
