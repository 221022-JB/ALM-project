# Phase 2.6 금융 업무 조회와 전환 준비

## 기준과 판단

월별 031과 통합 013을 입력으로 사용했다. 개정 014는 기존 통합 체인의 finance 항목만 추가한다. 명세, 원문 위치, 산식, 공식 메타데이터, 실행 계약과 기존 판정은 그대로다. 업무 해석은 연구용이며, 계산을 재현했거나 은행의 공식 동의어 또는 운영 정책을 검증했다는 뜻이 아니다.

기존 semantic.search는 개념명, 별칭, 영역, 일부 레이아웃 및 참조 명칭으로 명세를 찾는다. 산식·결과·프로그램 목적 및 날짜 역할의 구분은 별도 조사가 필요했다. 규칙마다 별개의 concept ID가 있어도 같은 계산을 재사용할 수 있고, 같은 표를 참조해도 측정 대상은 다르다. 따라서 규칙을 합치지 않고 기존 링크 위에 용어와 해석 근거를 붙였다. 별도 DB나 서비스는 사용하지 않는다.

## 조회 절차

D는 승인된 외부 discovery 디렉터리, S는 013에 등록된 업무 참조 및 코드 CSV 디렉터리다. 상세 결과와 파생된 업무 정보는 승인 범위에서만 보고 Git 또는 외부 서비스에 저장하지 않는다.

```sh
export PYTHONPATH=src
/usr/bin/python3 -B -m alm_agent.consolidation "$D" --term '금리 만기 갭'
/usr/bin/python3 -B -m alm_agent.consolidation "$D" --rule "$RULE"
/usr/bin/python3 -B -m alm_agent.consolidation "$D" --compare "$RULE" "$OTHER"
/usr/bin/python3 -B -m alm_agent.consolidation "$D" --program "$PROGRAM"
/usr/bin/python3 -B -m alm_agent.consolidation "$D" --group "$GROUP" --sources "$S" --row "$ROW"
```

1. term 결과의 terms는 계층·유형·목적과 표현을 제공한다. exact_expressions는 해석 어휘의 일치다. interpretation은 용도에 따라 선택한 대표 규칙, related는 관련 지표 탐색용이다. concept_candidate와 program_candidate는 제목 문맥만 일치한다. label, layout, reference, identity, rule_text, legacy_candidate는 추가 탐색 단서다. 표현의 일치만으로 산식이나 동의어를 확정하지 않는다. 문장에 여러 용어가 들어오면 후보를 함께 반환하며 조건을 자동 실행하지 않는다.
2. rule 결과에서 legacy의 원래 concept과 logic, sources의 원문 위치, specification의 계산 범위·수식·제외·예외·경계·테스트를 확인한다. scope는 업무 목적이고 contracts는 기술·코드·참조·단계·진입 계약이다. 코드 비교의 직접값·파생값과 공식 설명을 구분한다. 전행 미연결 도메인도 기존 [코드 조회](source-utilization.md)를 사용한다.
3. reference_sites의 분류·별칭·조건·행 후보를 group과 대조한다. row는 헤더를 1로 세는 CSV 레코드 번호다. 생략하면 분류 전체를 반환한다. 해시와 헤더를 확인하며 해당 행의 영향 후보와 SQL 위치를 보여 준다. 조건에 없는 사용여부나 표시순서를 임의 필터로 쓰지 않는다. 사이트가 없는 후보에는 과거 필터 근거가 있을 수 있다. 운영값이나 실제 조인 건수는 별도 확인한다.
4. upstream과 downstream에서 declared는 명세의 직접 의존, column_candidates는 같은 물리 컬럼에 대한 쓰기와 입력의 교집합이다. 레코드 대입은 DB 쓰기로 세지 않는다. 다음 규칙에서 같은 조회를 반복하고 조인, 통화, 시점, 시나리오를 대조한다. shared_logic과 program_candidates는 별도 근거다. 동일 SQL이나 컬럼만으로 변화 전파를 확정하지 않는다. program은 명세가 없는 진입점의 호출과 로그도 조회한다. 실행 순서, 성공, 금액을 추정하지 않는다.
5. compare는 명세의 10개 항목을 값 그대로 비교한다. compare_before_reuse는 대표 규칙 중 유사 업무를 찾는 출발점이다. 예컨대 계약·시나리오 원리금균등상환은 관찰 산식과 단위가 같아도 분기와 예외가 다르다. 두 갭은 산식 설명이 같아도 날짜와 결과가 다르다. 계절별 증감률과 평균은 그룹 단위부터 다르다. 할인 방식은 충격과 금리 단위를 먼저 확인한다.
6. 반복 조회는 Python에서 work, summary = run(directory)로 한 번 복원한 뒤 search(text, work.records, work.model), work.detail(rule), work.compare(ids), work.program(program), work.impact(rule), work.settings(root, group, row)를 사용한다. directory와 root에는 승인된 외부 Path를 넘긴다.

## 전환 준비 및 검증 한계

| 관찰 범위 | 확인 결과 | 구현 전 할 일 |
|---|---|---|
| 전 명세 | 567개 모두 기존 readiness의 14개 필드가 있고 18개 업무 영역에 연결된다. 대표 해석을 직접 연결한 명세는 87개다. 나머지는 제목·프로그램 목적 등에서 탐색한다. | 후보를 실제 적용 조건과 대조한다. 규칙별 공식 의미 확정률로 해석하지 않는다. |
| 물리 입출력 | SQL 입력 489개, 명시적 DB 쓰기 369개, 양쪽 모두 367개다. 입력만 122개, 쓰기만 2개, 둘 다 직접 식별되지 않은 명세는 76개다. | 조회 전용·함수·지역변수·전체 레코드·동적 경로를 구분한다. 200개 모두가 결함이거나 구현 불가라는 의미는 아니다. |
| 계약 | 5종 중 하나 이상 있는 명세는 554개다. 013의 516개는 기술 계약을 제외한 4종 기준이다. 5종 직접 연결이 없는 13개에도 산식·단위·경계와 원문 범위가 남아 있다. | 계산 호출부와 인자 정밀도, 달력, 분모 0, NULL, 절사 조건을 명세별로 확인한다. |
| 공통 데이터 | 기존 canonical 후보 485개 명세, 별도 조정일 후보 120개 명세다. 두 수치는 중복 가능하다. | MaturityBasis로 CashFlow를 감싸고 유동성·금리 조정일을 분리한다. 원래 지급일·발생일·계약만기·차기재가격일을 유지한다. 조정일 부재 시 대체는 해당 명세에서만 적용한다. 일별 관측이나 금액 부호를 자동 추론하지 않는다. |
| 영향 | 166개 명세에 명시적 후속 의존, 338개에 컬럼 기반 후속 후보가 있다. | 신상품·시나리오 재사용 시 데이터 단위, 가중 방식, 환율과 집계 전 키 배수를 대조한다. |
| 실행·대사 | review_by_stage가 기존 요청을 전환·금융대사·운영검증 단계별로 연결한다. | 그룹 단위 부분 근거는 개별 이슈 해결을 보증하지 않는다. missing_direct_contracts는 직접 근거 부재이며 일괄 차단 판정이 아니다. |

연구 구현은 명세에 근거한 입력, 단위와 경계 사례를 정하는 수준부터 가능하다. 외부 함수가 결과를 결정하면 승인된 함수 계약이 필요하며 호출을 모사한 결과로 동등성을 주장할 수 없다. 일치하는 기준일·대상 키·통화·자료 버전의 원장과 중간 단계, 최종 Oracle 결과, 승인 허용오차가 있어야 수치 대사가 가능하다. 일별 확장, 역스트레스, 최적화 등의 후보는 공통 입력과 의존성을 찾는 데만 사용한다. 신규 엔진의 존재를 의미하지 않는다.

## 변경 및 재현

finance_terms.py의 표현·상하 관계·역할·목적·대표 규칙을 수정하고 테스트한다. 개념을 구분해야 하면 related로 연결한다. 이름 충돌, 순환, 잘못된 규칙과 요청 연결을 거부한다. 새 SP와 명세는 기존 discovery 및 통합 계약 갱신부터 수행한다. 기존 명세를 복제하거나 폐기하지 않는다. 명세 및 모델 해시, 함수명, 주제·요청 연결을 다시 계산한다. 읽기 요청에서 preview_changed가 참이면 현재 코드로 재계산한 미저장 결과다. 기록 당시 결과는 integration.replay의 model["finance"]로 확인한다.

```sh
PYTHONPATH="src:$HOME/.local/share/alm-dev/sqlglot-26" /usr/bin/python3 -B -m unittest discover -s tests
PYTHONPATH=src /usr/bin/python3 -B tests/check_consolidated_snapshot.py "$D" "$S"
PYTHONPATH=src /usr/bin/python3 -B -m alm_agent.consolidation "$D"
```

마지막 명령은 읽기 전용이다. 후속 저장 지시가 있을 때만 --write를 붙인다. 차이가 없으면 새 개정을 만들지 않는다. 저장 시 부모 해시를 검사하고 복원한 전체 상태와 재생성 결과를 대조한다. 외부 검증 스크립트는 현재 200개 SP 기준의 회귀 검사다. 범위가 바뀔 때 예상치를 재검토한다. Gate 판정은 여기서 수행하지 않는다.
