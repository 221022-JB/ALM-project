# ALM Agent

Phase 3.2 [가상은행 생성·복원과 검증](docs/migration/data-foundation.md)은 로컬 연구용입니다. 금융 계산 엔진은 후속 단계에서 구현합니다.

Phase 3.1의 [전환 설계](docs/architecture/transformation.md), [외부 증분 복원 및 단계별 검증 기준](docs/migration/design-release.md), [통합 로드맵](ROADMAP.md)을 참고하세요.

Phase 2는 월별 SP 200개 기준의 연구개발 범위에서 PASS로 종료했습니다. [최종 판정](PROJECT_STATUS.md), [금융 업무 조회와 복원](docs/migration/consolidation.md), [통합 계약](docs/migration/integration.md)을 참고하세요.

Oracle 10g 기반 월별 은행 자산·부채관리(ALM) 배치를 Python 금융 계산 플랫폼으로 전환하는 연구 프로젝트입니다. 장기 목표는 일별·월별 위험 측정, 동적 재무상태표, 시나리오와 최적화, 자연어 분석을 연결하는 ALM Digital Twin 및 ALM Copilot입니다.

Phase 0 예제는 두 기준일의 합성 코호트 스냅샷으로 통화별 자산, 부채 및 순잔액을 계산합니다. 실행 결과에는 합성 데이터와 연구 산식 버전이 표시됩니다.

## 로컬 실행

Python 3.9 이상이 필요합니다. 아래 명령은 소스에서 바로 실행되며 외부 라이브러리 설치가 필요 없습니다.

```sh
PYTHONPATH=src python3 -m alm_agent
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

기본 Python 명령이 누락된 pyenv 환경을 가리키는 macOS에서는, 버전을 확인한 뒤 `python3` 대신 `/usr/bin/python3`를 사용할 수 있습니다.

승인된 외부 원천의 연결 및 파일 변경 확인 방법은 [원천자료 관리](docs/migration/legacy-discovery.md#외부-원천자료-관리)에 정리했습니다.

Git에는 비밀값이 없는 설정 예시(`.env.example`, `config/alm.example.toml`), 메타데이터 스키마와 매핑 템플릿(`metadata/`), 합성 테스트 입력(`tests/fixtures/synthetic/`)을 둘 수 있습니다. 실제 은행 원천자료와 제한된 파생물은 승인된 외부 경로에서 관리합니다. 저장소 루트의 `data/`와 `output/`은 로컬 입력 및 생성물용 제외 경로입니다.

| 경로 | 역할 |
| --- | --- |
| `src/alm_agent/` | 스냅샷 계약, 합성 어댑터, 잔액 계산, 외부 원천 인벤토리 및 CLI |
| `tests/` | 합성 데이터 기반 단위·통합 테스트 |
| [docs/architecture/foundation.md](docs/architecture/foundation.md) | 목표 아키텍처와 데이터·시간·계산 경계 |
| [docs/migration/legacy-discovery.md](docs/migration/legacy-discovery.md) | 외부 원천 연결, PL/SQL 분석, 전환, 대사 및 재변환 절차 |
| [ROADMAP.md](ROADMAP.md) | 단계별 범위와 완료 기준 |
| [PROJECT_STATUS.md](PROJECT_STATUS.md) | 구현 상태와 Phase 1 준비도 |
| [ASSUMPTIONS.md](ASSUMPTIONS.md) · [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md) | 연구 가정과 업무 확인 항목 |
| [pyproject.toml](pyproject.toml) | 패키지 메타데이터 및 빌드 설정 |
| [AGENTS.md](agents.md) | 프로젝트 개발 지침. Git에는 기존 파일명 `agents.md`로 기록되어 있습니다. |

Phase 1의 ZIP·개별 PL/SQL 분석 도구는 `python3 -m alm_agent.discovery`로 실행합니다. 선택한 소스의 인벤토리와 소스 행에 근거한 정적 분석 후보를 생성합니다. [실행 방법 및 보고서 필드](docs/migration/legacy-discovery.md#phase-1-정적-분석-실행)
