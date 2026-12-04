# tidy-docs (무인 문서 정리)

## 집행 후보

갱신: 2026-12-05 · a 4 · b 7 · c 25 · d 0

| 출처(파일:줄) | 규칙(짧게) | 분류 a·b·d | 막을 방법(d는 옮길 곳) 제안 | 근거(반복된 실수·대화 날짜, 없으면 -) |
|---|---|---|---|---|
| docs/memory.md:42, AGENTS.md:17 | 기존 checkout `main`에서 작업, 브랜치·worktree 금지 / force-push 금지 | b | 훅: `git checkout -b`·`git worktree add`·`git push --force*` 차단 | 2026-12-02 이력 재작성은 사용자 요청 예외(docs/memory.md:125) |
| docs/memory.md:71 | `git add -A` 말고 바꾼 경로만 stage | b | 훅: `git add -A`/`git add .` 경고·차단 | 2026-11-20 842165a에 다른 세션 코드가 섞임 |
| docs/memory.md:43, :123 | 태그·GitHub 릴리스·공증·공개 작업은 먼저 묻기 | b | 마탱 승인 규칙: `git tag`·`git push --tags`·`gh release`·`notarytool` 승인 필요 | - |
| docs/memory.md:20-21 | `homebrew-dmx` 등 별도 공개 레포 만들지 않기 | b | 훅: `gh repo create` 차단 | 2026-11-20 사용자 거절 |
| docs/memory.md:63-66 | `make kernel/qemu/fex/build`를 VM 실행 중 동시에 돌리지 않기 | b | 훅 또는 Makefile 잠금: `.build/release/dmx` 재서명 전 실행 중인 dmx 확인 | 2026-11-20 빌드 30배 느려짐 |
| docs/memory.md:94 | `rm -rf .build` 전에 PLAN·HANDOFF가 가리키는 보존물 확인 | b | 훅: `rm -rf .build` 경고 | 2026-11-04 |
| docs/memory.md:56 | 임시 DMX_HOME 테스트는 DOCKER_HOST도 설정 | a | 린트: `scripts/test-*.py`에서 DMX_HOME을 바꾸는 곳에 DOCKER_HOST 설정이 있는지 검사 | 2026-11-20 설치된 엔진을 깨움 |
| AGENTS.md:26-27 | 모든 명령 `--json`, 실패는 `DMXError(code, message, hint)`, 대화형 프롬프트 없음 | a | `make test`에 명령마다 `--json` 지원·`readLine` 금지 검사 | - |
| AGENTS.md:30 | 게스트 입력은 sha256 고정, 고정 안 된 다운로드 금지 | a | 검사: 빌드 스크립트의 다운로드 URL마다 sha256 항목이 있는지 | - |
| AGENTS.md:31 | `~/.dmx`(커널·initramfs·캐시) 커밋 금지 | a | 검사/커밋 훅: 커널·initramfs·큰 바이너리 파일 차단 | - |
