# 세션 인수인계 · 2026-12-19 KST

## 최신 재개 지점 · Phase 3.2 최종 보완 PASS

1. 승인된 discovery/phase3/data-foundation/remediation/CHECKPOINT.json과 REPORT.md가 최신 기준이다. 상위 디렉터리의 CHECKPOINT.json 및 015는 변경하지 않았다. 기존 조건부 평가는 이력으로 유지한다.
2. profiles.json이 가리키는 개별계약은 [실행 설명서](docs/migration/data-foundation.md)와 동일 옵션으로 검증한다. prior.json은 대표계좌 회귀 근거다. registry.json에서 규칙의 사례와 입력 검증 방법을 확인하고 dependency.json과 producer-tests.json에서 선행 출력 계약을 확인한다. 시험용 물리코드와 중간 행을 실측값으로 해석하지 않는다.
3. 별도 착수 지시가 오면 날짜·일수와 원금·이자 절사 경계부터 시작해 개별계약 입력을 연결한다. 외부 정의, 실제 대사, 업무 의도 이슈와 후속 검증은 보존한다. 엔진 개발은 이번 범위에서 시작하지 않았다.

## 이전 재개 지점 · Phase 3.2 CONDITIONAL PASS

1. 외부 discovery/phase3/data-foundation에서 CHECKPOINT.json과 REPORT.md를 확인한다. 대화면 조회는 bank.html, 질의와 원 단위 상세값은 bank.json을 사용한다. [복원 방법](docs/migration/data-foundation.md)에 따라 large.json이 지정하는 디렉터리의 manifest와 해시를 검증한다.
2. 조건별 증거는 deferred.json, crosschecks.json, readiness-final.json, vectors.json을 함께 본다. 기존 015를 수정하지 않는다. 상세 수치와 실행 로그, 입력 설정과 보조 가정은 Git 외부에 유지한다.
3. 입력을 더 확보하면 영향 규칙부터 재검증한다. 회계 계정별 원금 차이, 상위계정 이력, 원장 일정 및 외부 함수, 실제 대사 키와 결과가 중요하다. 다음 개발 지시 전까지 3.3 구현을 시작하지 않는다.

## 이전 재개 지점 · Phase 3.1 PASS · 설계 확장 015

1. 승인된 discovery의 phase3/design/REPORT-015.md를 확인한다. [읽기 전용 복원](docs/migration/design-release.md)으로 015 헤드와 객체들을 확인한다. Phase 2의 최신 개정은 여전히 014다. 두 체인에 같은 번호로 중복 저장하지 않는다.
2. verification-015.json.gz의 knowledge.digest는 e3b3d7d2a071f9033f5576af02d42134983f89b9a0eb7aace2d15b81d311f3a5다. 상세 원천 및 파생정보와 명세 조회 결과는 Git 외부에만 둔다. 최초 조사와 사용자 확인을 다시 수행하지 않는다.
3. 추가 근거가 오면 기존 규칙 ID, 요청별 이력과 원천별 변경 범위를 유지한다. 외부 자료가 필요한 경로와 업무 결정은 resolution과 queues를 본다. 실제 SP 기간과 관측 기간 차이는 재현 경로에서 보유 배포본을 따른다.
4. 다음 지시가 있을 때만 3.2에서 데이터 계약과 합성 목표의 적용 범위, 오류 경로, 독립 검증 분리부터 확인한다. 가상은행·엔진·벤치마크 구현은 아직 시작하지 않았다.

## 이전 재개 지점 · Phase 3.0.1 자료 조사 PASS

2026-12-19 사용자 확인을 반영한 phase3/REPORT-002.md 및 assessment-002.json을 001 위에 우선 적용한다. 의도된 추출월 차이만으로 충돌·보류·추가 요청을 만들지 않는다. 월 공통 설정은 연구 범위에서 재사용하며 명시적 유효기간, 이력과 실제 상충을 보존한다. 실적·관측값은 원시점을 유지하고 날짜별 파생 결과는 대상 시점에 맞게 산출할 대상이다. 요청 분류 변경은 없다.

기존 031 및 014를 유지한다. 이번 승인 자료와 기밀 결과는 Git 외부에 있다. 승인된 discovery 아래 phase3/REPORT-001.md의 I~K와 assessment-001.json.gz의 checks부터 확인한다. requests와 impact는 검토 후보이며 기존 요청 상태는 그대로다. 동일 입력 재검사는 보고서 K를 따른다. 원천 변경 시 캐시와 혼용하지 않는다. 승인 범위는 이번 자료의 정적 조사에 한정한다. 다음 지시 전까지 Phase 3.0.2는 진행하지 않는다.

## 이전 재개 지점 · Phase 2.7 PASS · Phase 2 종료

[최종 판정](PROJECT_STATUS.md)은 승인 자료와 보유 월별 SP 200개의 연구개발 범위에 한정한다. Phase 3은 착수 가능하나 별도 지시 전까지 미착수다. 판정만 기록했고 지식 개정은 추가하지 않았다. 기존 Genuine Deferred와 검증 요청을 유지한다.

### 종료 체크포인트 · Phase 1 증분 031 및 통합 014

월별 031 위에 승인된 외부 phase2/revision-00001.json.gz부터 00014까지 순차 복원한다. 014 체인 해시는 de6bac3d3643fee572cda6a45ed3a6966e1ab2382f1c2a8a11856217c1652d0a, 명세 상태는 280ae5b073496184로 시작한다. 부모 013은 81d30424d95f3da1로 시작한다. 다음 통합 개정은 015이며 새 변경 근거와 지시가 있을 때만 저장한다.

1. [금융 업무 조회 및 재현 절차](docs/migration/consolidation.md)를 따른다. 기본 명령은 PYTHONPATH=src /usr/bin/python3 -B -m alm_agent.consolidation "$D" 이다. preview_changed가 false인지 확인한다. 반복 조회는 한 번 복원한 Workbench를 사용한다.
2. 업무 질문은 term으로 후보를 찾고 rule·compare·program·group으로 근거를 확인한다. 프로그램명 일치, 관련 개념, 실제 명세 의존, 공유 컬럼 후보를 구분한다. 부분 근거는 검증 완료로 승격하지 않는다.
3. 전체 116개 테스트와 외부 저장본 검증을 통과했다. 개정 014는 finance만 바뀌었다. Phase 2.7에서 동일 기준으로 회귀와 복원 검사를 다시 통과했다. 금융 수치 및 Oracle 동등성 검증은 남아 있다. 원천 재분석·운영 접근·외부 전송 권한은 확대하지 않는다.

## 이력 · 자료별 계약 013

월별 031 위에 외부 phase2/revision-00001.json.gz부터 00013까지 순차 복원한다. 체인 해시는 81d30424d95f3da1, 명세 상태는 280ae5b073496184로 시작한다. 후속 개정 014의 입력 기준이다. 전체 판정은 004 당시의 이력으로 유지한다.

1. 기존 승인 범위에서 [자료별 재현 절차](docs/migration/source-utilization.md)를 따른다. 006의 레이아웃을 다시 분석할 필요가 없다. 008의 외부 검토 입력 reference-review-006.json과 각 단계의 체크포인트를 보존한다.
2. 007 코드, 008 업무 참조, 009~010 단계 로그, 011 진입 계약, 012 요청 묶음, 013 파생 코드 정정을 순서대로 적용한다. 코드에 관한 집계는 013을 우선한다. 재현 시 최신 requests와 acquisition.bundles를 함께 확인한다.
3. 외부 utilization-audit-00013.json.gz에 네 단계의 독립 재생성 차이 0건, 기술 계약 507개 보존, ID·참조 및 요청 검증 결과를 저장했다. 012 검증은 정정 전 이력이다.
4. 적용 기간·상태 기준, 참조 키 배수, 다른 기준일과 실행 ID, 배포 차이, 실행기와 재시작 정책은 관련 근거가 추가되면 해당 범위만 재검토한다. 사진의 실행 명령은 실행하지 않는다. 후속 단계는 미착수다.

## 이력 · 기술 계약 006

Phase 1 031 및 통합 004 기준 위에 005, 006을 순차 적용한다. 006 체인 해시는 2b6bb5b4b0ce5374, 개정 상태는 30efbddc3d7cfd16으로 시작한다. 다음 통합 개정은 007이다. 004의 전체 판정은 재심사하지 않았다. [레이아웃 검증 실행법](docs/migration/integration.md)을 따른다.

외부 phase2/layout-review-00006.md와 layout-check-00006.json.gz가 최신 기술 검토 근거다. 기존 004용 verify.py와 report.py는 006 검증에 사용하지 않는다. 006의 technical_contract 및 statement_contracts를 우선 조회한다. 004 물리 후보와 신규 확인 결과를 단순 합산하지 않는다. 특이 사례는 별칭 범위 충돌 4건, 형상 비교 154곳과 외부 레이아웃 58개다. Phase 3은 시작하지 않았다.

## 이력 · Phase 2 개정 004

사용자가 신규 5종의 현재 AI 환경 분석 및 Git 외부 discovery 저장을 승인했다. 다른 원본이나 외부 전송에는 이 승인을 확대하지 않는다. Phase 1은 031 고정, 별도 증분 032는 생성하지 않았다. 통합 체인 head는 c6498fd0a71bf379, 투영 해시는 f5b900269a966ed1로 시작한다. 판정은 CONDITIONAL PASS다.

1. 승인된 discovery 경로를 D, 같은 자원 루트의 phase2_sources를 S로 지정한다. 두 셸 변수는 export한다. 외부 phase2/review.json, revision-00001부터 00004까지, gate-00004.json.gz를 보존한다. acquisition-00004.md는 검토용 파생 목록이다.
2. [복원·조회](docs/migration/integration.md) 절차로 현재 상태를 읽는다. 외부 verify.py와 report.py는 이 세션에서 작성한 기술 검증 및 보고용 코드다. 원천자료와 구별하고 검토한 코드만 사용한다. 현재 검증은 개정 004에 한한다.
3. 다음 작업은 배포 차이 1건과 사전 예외 중 대표 계약 경로에 해당하는 항목의 적용 버전을 확인하는 것이다. 새 승인 근거를 받은 뒤 영향 요청과 규칙별 차이를 검토하고 통합 개정 005부터 저장한다. 동일 근거에서 개정을 강제로 만들지 않는다. Phase 3은 별도 착수 지시가 필요하다.

## 이력 · v4 증분 031

**Phase 1 정적 Discovery PASS.** 자동으로 Phase 2를 시작하지 않는다. D는 승인된 외부 discovery 디렉터리, ARCHIVE는 승인된 월별 ZIP이다. 다음 명령은 저장본과 원문 근거만 읽는다.

```sh
PYTHONPATH=src /usr/bin/python3 -B -m alm_agent.convergence "$D/monthly-v4" "$D/monthly-deep-v2.json" "$D/monthly-pilot-v3.json" "$D/monthly-v4/gate-010.json.gz"
PYTHONPATH=src /usr/bin/python3 -B -m alm_agent.release "$D/monthly-v4" "$D/monthly-deep-v2.json" "$D/monthly-pilot-v3.json" "$D/monthly-v4/gate-010.json.gz" --samples "$ARCHIVE" "$D/monthly-phase1-v1.json"
PYTHONPATH=src /usr/bin/python3 -B -m unittest discover -s tests
```

1. `gate-010`은 고정된 검토 기준점이다. `historical`은 당시 수치다. v2 위에 v3, v4 배치와 규칙, 001~010, 이어서 011~031을 `convergence.resume`으로 복원한다. 031의 head 시작값은 `56f5ac7859b1764d`이다. 정적 명세 567개, `work`는 빈 사전이다. 미결 ID가 필요할 때만 외부 환경에서 첫 명령에 `--queue`를 붙인다.
2. 011~018은 기존 명세·함수·범위와 계산열 검토, 019~025는 신규 계산과 기존 계약·검증, 026~030은 행 구성·변경·조회·상태와 배치 처리, 031은 표본 재검증 및 근거 보완이다. 031 이전의 일부 변경은 기존 확인 필드 때문에 Confirmed로 집계됐다. 이력은 그대로 두고 현재 집계는 필드 차이와 고유 ID를 사용한다.
3. 신규 근거가 있을 때만 032부터 이어간다. `evidence_requests`로 영향 범위를 조회하고 `reactivation`으로 선택한 자료 버전의 재검토안을 만든다. `apply`로 사전 검증하고 `advance(state=...)`로 반영한다. `cycle`은 검토안 선택 함수를 반복 호출한다. 근거와 업무 해석은 담당 에이전트가 제공한다. 동일 근거·처리기 부재로 중단되면 실제 잔여 큐를 확인한다.
4. 후속 구현 승인 시 원문 연계 명세의 계산 경로별 경계 예시와 테스트를 먼저 준비한다. 외부 정의나 실제 자료가 필요한 경로는 계약과 검증 시점을 분리한다. 공통화 설계 22개는 별도 적용 범위를 유지한다. 전체 재추출이나 독립 Registry 복제는 필요 없다.

## 이력 · v4 증분 010 및 릴리스 검토 저장

**Phase 1 CONDITIONAL PASS.** 최초 업무 검토 395개와 부분 검토 868개가 남았다. Phase 2는 보류한다. 승인된 외부 discovery 경로를 D, 월별 원본 ZIP을 ARCHIVE로 설정한다.

```sh
PYTHONPATH=src /usr/bin/python3 -B -m alm_agent.release "$D/monthly-v4" "$D/monthly-deep-v2.json" "$D/monthly-pilot-v3.json" "$D/monthly-v4/gate-010.json.gz" --samples "$ARCHIVE" "$D/monthly-phase1-v1.json"
PYTHONPATH=src /usr/bin/python3 -B -m unittest discover -s tests
```

1. 업무 지식 기준은 v2에 v3 증분, v4 rules와 increment-001~010을 차례로 적용한 결과다. gate-010은 해당 버전의 검토 판단과 파생 색인이다. 검토 판단은 annotations에 있다. 원문 표본을 다시 읽지 않을 때는 --samples 인자 전체를 생략한다.
2. 다음 신규 증분은 011이다. gate-010의 queue 첫 구간부터 시작한다. 002~008 배치별 대기는 각각 41, 122, 58, 70, 34, 29, 41건이다. open_sql_candidates와 annotations.pending_conflicts를 같이 확인한다. 하위 계산이 아직 열린 제어 규칙 및 기존 부분 검토는 review에서 Partial로 찾는다.
3. contracts의 missing은 형식상 빈 필드다. 출력 열 후보의 evidence는 저장된 expressions 문자열 안의 시작 포함, 끝 제외 위치다. 물리 컬럼 순번과 업무 동등성은 미확정이다. 초안 승격에는 기존 ID를 유지하는 버전 검토가 필요하다. 같은 논리를 새 ID로 다시 등록하지 않는다.
4. 자료 확보 후 requests에서 기존 이슈 ID를 찾고, 원래 review 배치와 closure의 decisions 및 issue_rules로 영향을 좁힌다. 새 증분 작성 후에는 새 번호의 검토본을 생성하고 이전 판단을 명시적으로 이관한다. 이전 검토본은 이전 체인에서만 검증한다.

## 이력 · v4 증분 002

승인된 외부 discovery 디렉터리를 D로 지정한다. [상태](PROJECT_STATUS.md)와 [논리 분해 절차](docs/migration/logical-review.md)를 참조한다.

```sh
PYTHONPATH=src /usr/bin/python3 -B -m alm_agent.closure "$D/monthly-v4" "$D/monthly-deep-v2.json" "$D/monthly-pilot-v3.json"
PYTHONPATH=src /usr/bin/python3 -B -m unittest discover -s tests
```

1. 검증 결과에서 증분 002와 effective_rules 합계 139를 확인한다. 원본 전체 추출은 반복하지 않는다.
2. 먼저 divergent_links의 미연결 2구간을 호출 전후 상태와 대조한다. 이어서 배치 003의 245구간부터 분기·의존성이 큰 순서로 검토한다. 배치 번호 002부터 008까지 대기 건수는 차례로 92, 245, 121, 104, 67, 65, 50이다. 총 154개 원천의 P1 696건과 P2 48건이다.
3. 다음 신규 검토 증분은 003이다. P0의 최초 분류 대기는 해소됐지만 부분 연결, 제어·호출 847구간, Pilot 부분 검토 13구간도 계속 추적한다. 참조 연결로 검토 이슈를 종결하지 않는다.
4. 기존 질문 6건은 보류했다. 승인된 추가 근거 확보 후 영향 구간만 다시 확인한다. Phase 2는 시작하지 않았다.

## v3 재개 순서

1. 승인된 외부 discovery 디렉터리를 D로 설정한다. 아래 명령은 원본 SP를 열지 않고 기준 해시·참조와 재반영 결과를 검증한다. v1과 v2는 변경하지 않는다.

```sh
PYTHONPATH=src /usr/bin/python3 -B -m alm_agent.knowledge "$D/monthly-deep-v2.json" "$D/monthly-pilot-v3.json"
PYTHONPATH=src /usr/bin/python3 -B -m unittest discover -s tests
```

2. 외부 monthly-pilot-v3.json의 revision.changes에서 kind=logic, review=Partially Reviewed를 필터한다. 해당 ranges와 source.index.structures의 logic 참조를 사용한다. 승인된 원본의 해시가 같을 때 해당 구간만 조회한다.
3. 보고서 평잔 일자집합과 통화 보정, 재가격 경계·키 상태를 우선 확인한다. question이 있는 규칙 6건에서 의도를 검증한다. 관찰과 사용자 판단을 분리한다. 외부 양식·공식 코드·DDL·로그·실제 결과 의존은 자료 확보 전까지 보류한다.
4. 기준 변경은 ID와 이전 digest를 보존하고 명세·테스트·계보 영향을 함께 기록한다. 실제 계산과 내부명은 외부에만 둔다. 이후 소규모 집합으로 확장할 때 아래 v2 업무 순서와 미검토 논리 구간을 함께 적용한다.

## v2 인수인계 이력

1. 승인된 Git 외부 자료 루트의 discovery/에서 monthly-deep-review-v2.md와 monthly-deep-v2.json을 먼저 읽는다. v1은 추출·비교 기준이다. monthly-phase1-v1.json은 파일·관계·테이블, monthly-business-v1.json은 컬럼·초기 규칙, monthly-review-v1.md는 집계·일별 검토에 사용한다. [초기 FAIL](docs/migration/phase1-validation.md)과 과거 자료 요청 중 월별 SP 확보 항목은 최신 상태에서 제외한다.
2. **T02**에서 F2 계약 현금흐름의 미검토 상환·예외 경계를 먼저 좁힌다. 후속 재가격·갭의 입력이므로 F3와 연결되는 상태만 이어서 본다. 기존 규칙 ID·파일 해시·근거 행을 대조하고 승인 월별 SP에서 빠진 구간만 읽는다. T03에서 같은 근거를 재사용한다.
3. T03~T05의 중요 분기를 선별하고 관련된 T06 계보와 T07 집계·일별 제약을 함께 보완한다. 전달 판별은 relationship과 proof를 함께 본다. 기존 status는 추론 당시 값이다. 직접 검토 수는 depth만으로 집계하지 않는다.
4. 각 Task 종료 시 외부 discovery/에 버전별 변경분을 저장한다. 규칙 ID, 근거 위치, 관찰·추론, 미해결 사유, 검증 질문, 다음 위치를 남기고 v1·v2를 보존한다. 저장소에는 비기밀 요약만 남긴다.
5. T08 변경분 검증 후 T09 사용자 답변을 규칙별로 기록한다. T10에서 수정 이력과 영향 범위를 반영하고 M3·M4 해소 여부 및 미확인 범위를 근거로 PASS 여부를 재판정한다. Phase 2 진입은 별도 결정이다.

## 자료별 검증 한계

- 월별 SP만으로 분기·예외·후속 상태, 정적 호출 및 생산·소비 근거, 집계 키와 월말 의존성을 추가 확인할 수 있다.
- 외부 호출 내부와 동적 보고 셀 의미는 본문·공식이 필요하다. 업무 의도는 사용자 확인 대상이다. 이 부분만 자료 또는 답변 대기다.
- 실제 순서는 배치로그, 키·정밀도는 스키마, 값 의미는 코드도메인·비표준 코드 유효값 테이블이 필요하다. 중복·집계 손실·금액 대사와 일별 재현에는 실제 금융데이터, 동일 기준일 Oracle 결과 및 일별 이벤트가 필요하다. 정적 발견의 판정과 수치 검증을 분리한다.

## 구현과 결정 근거

| 기존 모듈 | 현재 역할과 결정 근거 |
| --- | --- |
| `contracts.py`, `synthetic.py`, `engine.py`, `__main__.py` | 기준일 스냅샷, 합성 코호트 어댑터, 통화별 Decimal 잔액 예제와 CLI. 금융 엔진을 원천 테이블 및 AI에서 독립시킨다. |
| `source_inventory.py` | 선택한 외부 파일의 상대 경로와 SHA-256을 기록해 원천 버전을 식별한다. |
| `discovery.py`, `plsql.py` | ZIP 직접 판독, 엄격한 디코딩, 객체·관계 후보와 행 근거 추출, 콘텐츠 해시 기반 재사용. 어휘 분석의 한계를 고려해 복합 산식은 별도 업무 기록으로 대조한다. |

물리 이름·근거·업무 개념을 구분하고 버전을 보존하는 방향을 유지한다. 향후 Semantic Layer, Lightweight Ontology, Knowledge Graph 및 Tool Calling은 이 근거를 재사용할 후보이며 현 체크포인트에서는 설계 방향으로만 관리한다.

## 로컬 작업 상태 · v2 당시

체크포인트는 단일 `main` worktree에 문서로 저장했다. HEAD는 `76d103f`이며 로컬 `origin/main`과 같은 커밋이다. 스테이징된 변경은 없다. 다음 세션은 이 작업 디렉터리에서 재개한다. 워크트리의 미커밋 파일이 인수인계 대상에 포함된다.

- 수정된 기존 파일은 `ASSUMPTIONS.md`, `OPEN_QUESTIONS.md`, `PROJECT_STATUS.md`, `README.md`, `docs/migration/legacy-discovery.md`다.
- 미추적 파일은 이 인수인계 문서, `docs/migration/phase1-validation.md`, `src/alm_agent/discovery.py`, `src/alm_agent/plsql.py`, `tests/test_discovery.py`, `tests/fixtures/synthetic/complex_batch.sql`이다.
- v2 종료 시 저장소 루트에서 `PYTHONPATH=src /usr/bin/python3 -B -m unittest discover -s tests`로 19개 통과, 0개 실패를 확인했다. 테스트는 합성 자료를 사용한다.
