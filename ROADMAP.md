# 개발 로드맵

## 통합 기준 · 2026-12-19

| 단계 | 업무 범위 | 상태 |
|---|---|---|
| 0 | Project Foundation | 연구 기반 구축 |
| 1 | Legacy Discovery | PASS / CLOSED · 031 |
| 2 | Knowledge Integration | PASS / CLOSED · 014 |
| 3 | Financial Calculation Engine | 설계 및 단계별 구현 |
| 3.1 | Knowledge Integration & Transformation Design | PASS · 확장 015 · 기존 3.0.1 및 Assessment 002 재사용, 3.0.2~5를 통합 관리 |
| 3.2 | Data Foundation & Synthetic Bank | PASS · 합성 입력 및 선행 계약 검증, 기존 조건부 이력 보존 |
| 3.3 | Core Financial Engine | 미착수 |
| 3.4 | ALM, Regulatory & Legacy Simulation Engine | 미착수 |
| 3.5 | Integrated Execution & Validation | 미착수 |
| 4 | Web Application, Copilot & Agent Orchestration | 후속 |
| 5 | Advanced Dynamic Simulation & Analytics | 일별 확장과 동적 분석 |
| 6 | Optimization & Decision Intelligence | 후속 |

[단계별 선행조건·PASS 기준](docs/migration/design-release.md)을 적용한다. 운영 승인은 단계와 독립된 검증 수준으로 유지한다.

## Phase 3.2 최종 보완 시 사용자 확정 범위

- 3.4에 규제비율 산출 및 보정 기반을 마련한다. 실제 은행의 LCR·NSFR·갭 수준과 일치시키는 작업은 3.2의 입력 기준에서 분리했다.
- 3.5에 상세·그룹핑·익명 데이터의 금융 결과 비교를 수행한다. 계좌 및 고객 키 손실과 절사 순서를 검증한다.
- Phase 5에 실제 경제적 분포와 규제비율·갭의 고급 보정을 검토한다.
- 실제 원천과 실행 결과를 확보한 뒤 계좌 원장 및 Oracle 결과 동등성, 운영 적합성을 별도 판정한다.

## 통합 이전 계획 · 이력

| 단계 | 범위 | 완료 기준 |
| --- | --- | --- |
| 0 · Foundation | 아키텍처, 전환·대사 전략, 합성 스냅샷 계약·계산, 외부 원천 인벤토리 | 합성 잔액과 파일 변경 감지 테스트를 소스에서 재현 |
| 1 · Legacy Discovery | 대표 월별 배치의 실행 순서, 호출, 테이블·컬럼, SQL 산식 및 미해결 의존성 조사 | 핵심 출력 하나의 계보와 근거를 검토할 수 있고, 미확인 분기를 식별 |
| 2 · Knowledge Integration | 실행 근거·업무 용어·데이터 계약과 기존 명세 연결 | 근거 추적, 영향 재평가, 합성 계약과 개정 복원 검증 |
| 3 · Python Transformation | 승인된 입력 어댑터, 첫 월별 업무 산식 구현 | 기준 Oracle 결과 대비 단계별 대사 및 업무 승인 |
| 4 · 일별 확장과 위험 지표 | 날짜·캘린더 계약, 일별 가능 범위와 추정, 현금흐름·갭 및 우선 위험지표 | 월말 대사와 일별 기간 검증, 근사 오차 기록 |
| 5 · Dynamic ALM 및 Simulation | 재무상태표 전망, NII·NIM, 충격 및 확률 시나리오 | 잔액 이동 대사, 동일 입력 재현, 시나리오 비교와 검토 |
| 6 · Optimization 및 Copilot | 제약 평가와 전체 엔진 재계산, 승인된 도구 호출과 설명 | 후보 포트폴리오의 제약 검증, 추적 가능한 계산·보고 |
| 7 · 운영 전환 | 승인된 데이터·산식, 접근 제어, 감사 및 재현성 | Validation Mode 증거와 운영 승인 확보 |

상세 작업과 필요한 자료는 [PROJECT_STATUS.md](PROJECT_STATUS.md)와 [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)에 기록한다.
