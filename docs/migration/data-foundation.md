# Phase 3.2 실행 및 복구

## 범위와 환경

로컬 연구용 모듈은 alm_agent.bank다. 시스템 환경을 변경하지 않고 프로젝트 전용 가상환경을 사용한다. Python 3.9.6과 DuckDB 1.3.2에서 검증했다. 후자는 pyproject.toml의 foundation 선택 의존성이다. 기존 전체 회귀에는 layout 선택 의존성도 필요하다. 경로는 실행 환경에 맞게 지정한다. 자료, 설정, 보고서, 진단 로그, 임시 저장소는 승인된 Git 외부 영역에 둔다. 아래 절차에서 ROOT는 승인된 자료 루트다. 동일 출력에 여러 프로세스가 동시에 쓰지 않도록 한다.

~~~sh
umask 077
export PYTHONPATH="$PWD/src:$HOME/.local/share/alm-dev/sqlglot-26"
export PY="$PWD/.venv/bin/python"
export ROOT="$HOME/orca/alm-resources"
export B="$ROOT/synthetic" F="$ROOT/discovery/phase3/data-foundation"
bank_task() { "$PY" -B -m alm_agent.bank "$@"; }
bank_task env
bank_task config "$B" --config "$F/closing.json" --size large
bank_task resume "$B" --config "$F/closing.json" --size large
SNAP=$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["root"])' "$F/large.json")
bank_task restore "$SNAP"
bank_task quality "$SNAP"
bank_task reconcile "$SNAP"
bank_task aggregate "$SNAP" --grain cohort
bank_task query "$SNAP" --question 5
bank_task report "$SNAP" --out "$F/bank.html"
bank_task supplement "$SNAP" --config "$F/policy.json"
bank_task load "$F/demo.csv" --config "$F/demo.json"
bank_task fixtures "$F/fixtures.json"
"$PY" -B -m unittest discover -s tests
~~~

신규 작업 경로에서 template 명령은 일반 설정을, policy 명령은 보조 가정을 쓴다. 이미 존재하면 중단한다. 완성된 데이터셋을 인자로 받는 명령과 생성 상위 디렉터리를 인자로 받는 명령을 구분한다.

~~~sh
bank_task template "$F/new-example.json"
bank_task policy "$F/new-policy.json"
bank_task generate "$B" --size micro
bank_task generate "$B" --config "$F/new-example.json" --count 400 --seed 7 --date 2024-02-29
bank_task benchmark "$SNAP" --out "$F/bench-large.json"
~~~

micro, small, medium, large는 100, 1만, 10만, 100만 행이다. count가 우선한다. 일반 예시는 소형 장부이며 대규모 프로파일에서는 대표 잔액도 축소된다. 외부 보정 설정은 풀당 한 계좌 이상이 필요하다. 잠정 결산 목표의 날짜는 고정한다. 일자 변경은 별도 목표 버전 또는 일반 예시에서 수행한다.

## 자료와 단위

- model은 설정을 검증하고 회계단위·계정별 총액을 배분한다. share 미지정 시 목표액과 대표 상한의 비로 행 수를 정한다. 정수 난수 가중치의 누적 비율을 절사한 뒤 인접한 두 누적액의 차를 저장한다. 마지막 계좌에 차액을 몰지 않는다. prior_amount는 보정 전 기대 가중치 기준이다. 보정 전후 합과 환산 차이는 reconcile로 확인한다.
- terms, cycles, modes, grace 배열은 같은 값의 반복으로 확률을 조절한다. floating, secured_pct는 백분율이다. cap은 대표 원화 상한, dispersion은 양의 정수 가중치 범위, market.ppm과 spread는 연율 백만분율이다. variability는 가산폭 변동 범위다. 하나의 고객 유형은 여러 상품에 걸칠 수 있다. customers와 accounts_per_contract를 조절한다. 계약 내 계좌는 금리·만기·고객을 공유한다.
- account의 amount는 총 장부 배분액 원, native_minor는 한 대표 계약의 원통화 최소단위다. scale은 원화 1, USD 100이다. fx는 원통화당 원화 환율의 10만 배다. 대표 원금 × representative_count의 환산액을 원 단위로 반올림하고 fx_residual을 더하면 amount가 된다. 환산 잔차는 현금흐름에 포함하지 않는다. 신용한도·개별 절사·행동 분포는 대표 가중치로 원본과 같아지지 않는다. bridge는 거래성 원금으로 생성하지 않은 부호 있는 장부다.
- 금액은 정수, 금리 가중 분자와 분모는 DECIMAL(38,0)으로 저장한다. 비율 표시는 최종 단계에서만 반올림한다. NULL은 만기 없는 상품과 더 이상 변경일이 없는 계약 등에 한해 허용한다. 계좌의 first_reset은 계약 후 첫 금리변경, next_reset은 기준일 다음 1회다. 최초 금리 결정이나 미래 잔액 전망과 구분한다.
- supplement는 별도 정책 버전을 기준으로 대표계좌와 일대일인 가정 자료를 만든다. 월중 평잔은 실행월 내 유효일 동안 잔액이 일정하다는 가정이다. 미사용 한도·담보·예금 속성은 연구용 입력이며 규제 판정은 수행하지 않는다. 과거에 금리가 이미 변경된 계약은 계약 시점 금리도 가정한다. 기준금리 대용치는 스냅샷 보정에만 쓰며 과거 실제 고시값으로 해석하지 않는다.
- 생성 파일은 계좌, 계약 키, 고객 키와 4종 집계다. 계약·고객 집계는 키에 상품 등 보존 차원을 추가하므로 고객 수는 clients에서 센다. aggregate --grain contract/customer/cohort/aggregate로 조회하고 새 --out 경로로 선택 저장할 수 있다. 만기 및 재가격일은 cohort에서 유지한다. 더 낮은 정보 수준의 정확 계산 여부는 quality의 capabilities에서 확인한다. Exact는 명시된 입력 보존 기준이며 미구현 엔진의 결과 검증을 뜻하지 않는다.

## 교체와 검증

load는 UTF-8 CSV 잔액 슬라이스를 검증하고 Canonical Portfolio로 읽는다. demo.json의 fields는 논리명에서 물리명으로 연결한다. origin, privacy, kind는 별도 속성이다. as_of, from, until은 ISO 일자, 입력 period는 YYYYMMDD다. Bank 원천 연결은 없다. validation.grouped는 승인된 집계 행과 컬럼 매핑, 수준, 출처, 처리 상태를 받아 정수 통계량과 계산 요건을 확인한다. 결측이나 잘못된 정밀도를 임의 치환하지 않는다. 익명성은 인증하지 않는다.

storage.restore가 반환하는 로컬 DuckDB 연결에서 필요한 열만 조회한다. account에서 pools, clients, agreements로 각각 다대일이다. 통화가 다른 원금 원단위는 합산하지 않는다. Context, PositionMapping, Portfolio는 대표 원통화 잔액 교체 검증에서 재사용한다. 실제 지급 이벤트와 CashFlow는 후속 범위다. 원천형 CSV CLI는 메모리 내 소규모 교체 검증에 사용하고 대형 작업은 Parquet 경로를 사용한다.

버전, 엔진, 전체 설정, 행 수에 따른 디렉터리 안에 파일별 SHA-256과 건수, 생성 시각, 판정이 들어 있다. 부분 완료는 같은 generate 또는 resume으로 마지막 검증된 파일부터 재개한다. 미완료 파일은 체크포인트에 포함되지 않는다. 검증 완료 파일이 손상되면 중단한다. 손상본은 보존하고 별도 승인 경로에서 같은 설정으로 새로 생성해 비교한다. 생성 의미가 변경되면 bank 스키마 버전을 올린다. 벤치마크는 정렬된 투영 CSV에 대한 두 프로세스의 동일 작업 결과와 시간, RSS를 기록한다. 첫 실행은 OS 파일 캐시를 비우지 않는다.

## 판정 경계

기존 설계 확장과 원천은 읽기 전용이다. release 결과는 외부 체크포인트와 readiness-final에서 확인한다. 규칙별 정상 입력과 경계 사례가 있어도 선행 상태, 계층과 예외 처리, 계산 결과 동등성까지 검증한 것은 아니다. 거래성 원장과 비거래성 조정 구분, 원본 대체 계약, 독립 대사는 실제 기반을 바꿀 때 재검증한다.

## 최종 보완 · 개별 계약

개별 계약은 계산 모듈의 테스트 입력이다. 대표계좌의 금액이나 가중치를 복제하지 않는다. 이 모드의 포트폴리오 전체에 은행의 재무등식을 강제하지 않는다. 결산 대사는 기존 대표계좌 데이터셋에서 유지한다. 앞 절의 환경 변수와 bank_task를 사용한다.

~~~sh
bank_task individual "$B/individual" --count 19 --date 2024-02-29 --seed 3202
bank_task individual "$B/individual" --size micro --date 2026-11-30 --seed 3202
bank_task individual "$B/individual" --size small --date 2026-11-30 --seed 3202
~~~

반환된 디렉터리에 contracts.parquet와 manifest.json이 있다. 같은 명령을 다시 실행하면 스키마, 해시, 식별 관계, 원금·금리·일정과 두 잔액 입력 형식을 검사한다. 기존 대표계좌 전용 restore와 집계 명령은 기존 manifest를 사용한다. 개별 계약은 최대 10만 건까지 허용하며 이번 대형 기준은 1만 건이다. 첫 19건은 고정 사례로 유지하고 이후 행의 금액·잔여기간·금리는 시드와 상품에 따라 달라진다.

- original_minor는 약정액 또는 적립 목표, native_minor는 현재 원금이다. 무기한 수신에는 약정 원금이 없으며 미사용한도는 limit_minor만 있다. 적립식은 납입 회수에 따라 늘어나고 원금균등은 거치 후 잔여회차에 따라 줄어든다. 원리금균등 정상 원장은 최초 실행 시점에 한정한다. 이후 회차는 별도 상태 입력으로 검증한다. 약정 원금과 은행 장부의 실증 대사는 하지 않았다.
- book_krw는 연구용 환산 장부다. 원통화 최소단위와 정수 환율의 곱을 한 번 원 단위 반올림한다. accrued_minor는 원금과 분리한 입력 잔액이다. 실제 충당금과 평가조정은 기존 bridge만 참조한다.
- 지급·재가격 날짜는 기준일의 영업 종료 시점에서 본 약정 일정이다. 월말 고정 또는 계약 일자 상한 정책을 사용한다. 이 일정은 Legacy 산출 결과가 아니다. 변동금리 최초·직전·차기 일자를 구분한다. 할인채의 선취와 이자주기 0, 고정금리의 재가격주기 0은 상품 맥락에 따라 검증한다.
- 계좌별 입력은 단일 계약이고 동일 고객이 여러 계약을 가진다. case_id와 계좌키는 데이터셋 안에서만 고유하다. 포트폴리오 간 연결에는 데이터셋 ID가 추가로 필요하다. 시드가 같은 표준·소형 프로파일을 합산하지 않는다.
- 별도 승인 경로의 remediation에서 inputs.json은 대표 조회와 표본, registry.json은 규칙별 근거, dependency.json은 생성 순서, producer-tests.json은 독립적인 후속 모듈 입력 예시다. 테스트 전용 중간 상태를 합성 원천이나 기대 결과로 사용하지 않는다. 기밀자료를 포함한 조회는 해당 승인 경로에서만 수행한다.

검증 단계에서는 입력 준비도, 로직 근거와 결과 검증을 서로 구분한다. 입력 테스트가 있더라도 외부 호출 및 실제 실행 결과의 재현은 별도 검증 대상이다.
