# Third-party components

## pip 의존성 (함께 설치됨)

| 패키지 | 라이선스 | 용도 |
|---|---|---|
| mcp (Model Context Protocol Python SDK) | MIT | MCP 서버 |
| multilspy (Microsoft) | MIT | 언어 서버 제어 |
| PyYAML | MIT | 규칙팩 읽기 |

## 앱에 함께 들어 있는 것

| 구성 요소 | 라이선스 | 용도 |
|---|---|---|
| Pretendard Variable (orioncactus/pretendard 1.3.9) | SIL Open Font License 1.1 — `src/beom_workbench/app/web/fonts/OFL.txt` | 데스크톱 앱 글꼴 (수정 없이 그대로) |

## 외부 엔진 (사용자가 별도 설치, 서브프로세스로만 호출, 재배포하지 않음)

| 엔진 | 라이선스 | 용도 |
|---|---|---|
| git | GPL-2.0 | 파일 목록, 커밋 고정 |
| codebase-memory-mcp | MIT | 구조 지도 |
| ast-grep | MIT | 진입점 규칙팩 |
| rust-analyzer | MIT / Apache-2.0 | Rust LSP |
| jedi-language-server | MIT | Python LSP |
| typescript-language-server | MIT | TS/JS LSP |
| jdtls | EPL-2.0 | Java LSP (외부 프로세스로만) |
| Joern | Apache-2.0 | 데이터 흐름 |
| impeccable 검출기 (npm `impeccable`, 버전 고정) | Apache-2.0 | 디자인 점검의 'AI 티' 검출 — `setup --apply design-detector` 로 툴킷 폴더에 받음 |
| 기본 디자인 스킬 (커밋 고정, 글 파일만) — impeccable (pbakaus/impeccable), Hallmark (Nutlope/hallmark), frontend-design (anthropics/skills) | Apache-2.0 / MIT / Apache-2.0 | 시안·화면을 만드는 디자이너와 디자인 리뷰어의 지침 — `setup --apply design-skills` 로 툴킷 폴더에 받음 (파일마다 sha256 확인, `core/design-skills.lock.json`). 단계마다 어느 글을 쓸지는 그 파일의 `recipe` 가 정하고, 툴킷이 그 글을 지시에 그대로 넣는다 (수정하지 않음). 스킬 폴더에 든 라이선스 파일은 함께 받음 |
| unslop 디자인 스킬 (heydamir/unslop, 커밋 고정, 글 파일만) | CC-BY-4.0 — "unslop" by Damir Sokolovsky (heydamir), <https://github.com/heydamir/unslop> | 위와 같은 방식 — 방향 다섯 줄, 간격·세부·색·글꼴 다듬기 단계, AI 티 목록(`references/signs.md`)을 그대로(수정 없이) 지시에 넣는다 |
| Basecoat (hunvreus/basecoat, npm `basecoat-css` 1.3.0 — 스타일 팩 CSS·스크립트, 같은 태그의 부품 문서) | MIT — `LICENSE.md` 를 함께 받음 | 시안·화면의 부품 (shadcn/ui 와 같은 부품을 클래스로) — `setup --apply design-parts` 로 툴킷 폴더에 받음 (파일마다 sha256 확인, `core/design-parts.lock.json`). 시안 폴더의 `parts/` 에 팩 CSS·스크립트·라이선스를 그대로(수정 없이) 복사하고, 디자이너에게 부품 문서를 그대로 건넨다 |
| Lucide (npm `lucide-static` 1.87.0 — `icon-nodes.json`·`tags.json`) | ISC — `LICENSE` 를 함께 받음 | 시안·화면의 아이콘 — 위와 같은 방식으로 받고, 찾은 아이콘을 인라인 SVG 로 건넨다 |
| stable-diffusion.cpp (leejet/stable-diffusion.cpp, 릴리스 고정, 실행 파일) | MIT | 디자인에 넣을 그림을 이 PC 에서 만들기 — `setup --apply image-gen` 으로 고르면 툴킷 폴더에 받음 (파일마다 sha256 확인, `core/image-gen.lock.json`) |
| Z-Image Turbo 모델 (leejet/Z-Image-Turbo-GGUF·Comfy-Org/z_image_turbo 의 VAE) · Qwen3-4B (unsloth/Qwen3-4B-GGUF), 커밋 고정 | Apache-2.0 | 위 그림 생성기의 모델 — 함께 받음 |
| coverage.py | Apache-2.0 | Python 실행 검증(L3), `setup` 으로 설치 |
| ScanCode (선택) | Apache-2.0, 데이터 CC-BY-4.0 | 정밀 라이선스 스캔 — 내장 스캐너로 부족할 때만 별도 설치 |
| Docker Engine (Moby, Debian `docker.io`) | Apache-2.0 | 남의 코드 격리 실행 — Windows 는 WSL 배포판 `beom-sandbox` 안에서 (`setup --apply sandbox`). Docker Desktop 은 쓰지 않아도 됨 (일정 규모 이상 회사의 업무 사용은 유료 구독 조건) |
| Antigravity CLI (`agy`, Google) | Google 약관 | Gemini 에이전트 (선택, 사용자가 설치·로그인) |
| Windows UI Automation (OS 기본) | Windows 구성 요소 | 네이티브 앱 화면 확인 — PowerShell 로 호출, 설치할 것 없음 |
| WSL Debian 배포판 | 구성 패키지별 자유 소프트웨어 라이선스 | 위 Docker Engine 의 실행 환경 (외부, 사용자 PC 에 설치) |

multilspy 의 PHP 기본 서버(Intelephense)는 비공개 상용이라 사용하지 않는다.
