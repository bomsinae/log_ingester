# log_ingestor 인수인계 문서

## 1. 프로젝트 개요

`log_ingestor`는 Cloudflare R2에 저장된 Firewall Events 로그를 주기적으로 가져와 SQLite에 적재하고, FastAPI 기반 검색 API와 웹 UI로 조회하는 프로젝트이다.

운영 웹 UI 도메인은 `https://gmarket-rayid.bgfoo.com`이다.

![log_ingestor 시스템 구성도](system_architecture.svg)

전체 흐름은 다음과 같다.

```text
Cloudflare R2
  -> log_ingester.py
  -> SQLite 로그 DB(기본: 일별 회전 DB) + 상태 DB
  -> api_server.py
  -> templates/index.html 또는 API 클라이언트
```

주요 사용 목적은 RayID, IP, Action, 국가, 날짜 범위 기준으로 Cloudflare Firewall 이벤트를 빠르게 검색하고 CSV로 내보내는 것이다.

## 2. 주요 파일

| 파일 | 역할 |
| --- | --- |
| `log_ingester.py` | R2 객체 목록 조회, 최근 로그 파일 다운로드, gzip/JSONL 파싱, SQLite 적재, 처리 완료 키 기록, 오래된 DB 정리 |
| `api_server.py` | FastAPI 앱, 검색/통계/CSV/정리 API, Jinja2 UI 렌더링 |
| `db_utils.py` | 일별 DB 경로 계산, 보관 기간 기반 DB 파일 삭제, 상태 DB 초기화, 마이그레이션 메타 관리 |
| `config.py` | `.env` 로드 및 R2/DB 관련 환경변수 기본값 정의 |
| `templates/index.html` | Bootstrap/jQuery 기반 RayID 검색 UI와 CSV 다운로드 UI |
| `log_ingestor.service` | FastAPI 검색 서버용 systemd 서비스 예시 |
| `check_db.py` | 단일 `logs.db` 기준 테이블/스키마/최신 레코드 확인 스크립트 |
| `check_indexes.py` | 단일 `logs.db` 기준 인덱스/컬럼/레코드 수 확인 스크립트 |
| `requirements.txt` | Python 의존성 고정 목록 |

## 3. 실행 구성

### 의존성 설치

```bash
pip install -r requirements.txt
```

운영 서비스 파일은 `.venv/bin/gunicorn`을 사용하므로, systemd로 운영할 경우 프로젝트 루트에 `.venv`가 있고 `gunicorn`, `uvicorn`, `fastapi` 등이 설치되어 있어야 한다.

### 환경변수

`config.py`는 `python-dotenv`로 `.env`를 읽는다.

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `R2_ACCESS_KEY` | 없음 | Cloudflare R2 Access Key. 필수 |
| `R2_SECRET_KEY` | 없음 | Cloudflare R2 Secret Key. 필수 |
| `R2_ENDPOINT` | 코드 내 R2 endpoint | R2 S3 호환 엔드포인트 |
| `R2_BUCKET` | `logpush-gmarket` | 로그가 저장된 R2 버킷 |
| `R2_PREFIX` | 빈 문자열 | 조회할 객체 prefix |
| `LOG_DB_PATH` | `logs.db` | 단일 DB 모드 경로이자 기본 prefix 계산 기준 |
| `LOG_DB_ROTATE_DAILY` | `1` | `1/true/yes/y`면 일별 DB 회전 모드 |
| `LOG_DB_RETENTION_DAYS` | `5` | 최근 N일 DB만 보관 |
| `LOG_DB_DIR` | `LOG_DB_PATH`의 디렉토리 또는 `.` | 일별 DB 생성 위치 |
| `LOG_DB_PREFIX` | `LOG_DB_PATH`의 파일명 stem | 일별 DB 파일 prefix |
| `LEGACY_DB_PATH` | `LOG_DB_PATH` | 회전 모드 전환 전 단일 DB 경로 |
| `STATE_DB_PATH` | `${LOG_DB_DIR}/${LOG_DB_PREFIX}_state.db` | 처리 완료 키와 메타 저장 DB |

### 로그 수집 실행

```bash
python log_ingester.py
```

현재 `get_recent_keys()`는 파일명 시작 시각을 기준으로 최근 1시간 이내의 `.gz` 객체만 처리한다. `test`가 포함된 key는 건너뛴다. 이미 처리한 key는 상태 DB의 `processed_files` 테이블로 중복 적재를 방지한다.

주기 실행은 cron 또는 별도 scheduler로 구성한다.

```cron
*/5 * * * * cd /home/ubuntu/Projects/log_ingestor && /home/ubuntu/Projects/log_ingestor/.venv/bin/python log_ingester.py >> /var/log/log_ingestor_ingest.log 2>&1
```

### 검색 서버 실행

개발/수동 실행:

```bash
uvicorn api_server:app --host 0.0.0.0 --port 8000
```

systemd 예시는 `log_ingestor.service`에 있다.

```ini
ExecStart=/home/ubuntu/Projects/log_ingestor/.venv/bin/gunicorn api_server:app -w 2 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
```

## 4. 데이터 저장 방식

### 로그 DB

기본값은 일별 회전 DB 모드이다.

예시:

```text
logs_20260428.db
logs_20260427.db
logs_state.db
```

`log_ingester.py`는 실행 시점의 UTC 날짜로 오늘 DB 파일을 열고 `firewall_events` 테이블과 인덱스를 생성한다.

생성되는 테이블:

```sql
CREATE TABLE IF NOT EXISTS firewall_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ray_id TEXT NOT NULL,
    datetime TEXT NOT NULL,
    action TEXT,
    client_ip TEXT,
    client_country TEXT,
    client_asn INTEGER,
    client_asn_description TEXT,
    client_request_host TEXT,
    client_request_method TEXT,
    client_request_path TEXT,
    client_request_query TEXT,
    client_request_user_agent TEXT,
    client_referer_host TEXT,
    client_referer_path TEXT,
    client_referer_query TEXT,
    edge_response_status INTEGER,
    origin_response_status INTEGER,
    rule_id TEXT,
    description TEXT,
    source TEXT,
    kind TEXT,
    edge_colo_code TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

현재 수집기가 생성하는 인덱스:

```sql
CREATE INDEX IF NOT EXISTS idx_ray_id ON firewall_events(ray_id);
CREATE INDEX IF NOT EXISTS idx_client_ip ON firewall_events(client_ip);
CREATE INDEX IF NOT EXISTS idx_datetime ON firewall_events(datetime);
```

주의: README에는 `idx_action`, `idx_client_country`도 언급되어 있지만 현재 코드에서는 생성하지 않는다. action/country 조회가 느리면 인덱스 추가를 검토한다.

### 상태 DB

`STATE_DB_PATH`에는 다음 테이블이 생성된다.

```sql
CREATE TABLE IF NOT EXISTS processed_files (
    key TEXT PRIMARY KEY,
    processed_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

`processed_files`는 R2 객체 중복 처리 방지에 사용된다. `meta`의 `migration_started_at_utc`는 일별 DB 전환 후 레거시 단일 DB를 언제 삭제할지 판단하는 기준이다.

## 5. 수집 로직

1. `log_ingester.py` import 시점에 DB와 상태 DB 연결을 생성한다.
2. R2 credential이 없으면 즉시 실패한다.
3. `list_objects_v2` paginator로 `R2_BUCKET`/`R2_PREFIX` 아래 객체를 훑는다.
4. 객체 파일명 앞부분의 `YYYYMMDDTHHMMSSZ`를 파싱한다.
5. 최근 1시간 이내이며 `.gz`이고 아직 처리하지 않은 key만 다운로드한다.
6. gzip이면 압축 해제하고, 각 라인을 JSON으로 파싱한다.
7. `Action`이 `skip` 또는 `log`이면 저장하지 않는다.
8. `RayID`가 있는 이벤트만 `firewall_events`에 batch insert한다.
9. DB commit 이후 `processed_files`에 key를 기록한다.
10. 수집 종료 후 `LOG_DB_RETENTION_DAYS` 기준으로 오래된 일별 DB 파일과 오래된 processed key를 정리한다.

오류가 발생한 파일은 rollback 후 다음 파일 처리를 계속한다. 한 파일 내부에서 JSON 파싱 실패 라인은 warning 로그만 남기고 건너뛴다.

## 6. API 및 UI

FastAPI 앱 이름은 `app`이고 제목은 `Firewall Events Search API`, 버전은 `2.0.0`이다.

| 엔드포인트 | 설명 |
| --- | --- |
| `GET /` | `templates/index.html` 렌더링 |
| `GET /search?rayid=...&limit=50&offset=0` | RayID 기준 상세 검색 |
| `GET /search_by_ip?ip=...` | 정확한 IP 검색 |
| `GET /search_by_ip_prefix?prefix=...` | IP prefix 검색 |
| `GET /search_by_action?action=...&limit=50` | Action 검색 |
| `GET /search_by_country?country=...&limit=50` | 국가 코드 검색 |
| `GET /search_by_date?start=...&end=...&limit=100` | UTC 문자열 기준 날짜 범위 검색 |
| `GET /export_csv?rayid=...` | RayID 검색 결과 CSV 다운로드 |
| `GET /stats` | 일별/action/IP/country/rule 통계 |
| `GET /cleanup_old?days=30` | 일별 DB 파일 정리 |

일별 회전 모드에서 API는 최근 `LOG_DB_RETENTION_DAYS`일 안에 존재하는 DB들을 SQLite `ATTACH DATABASE`로 붙이고 `UNION ALL`로 조회한다. 레거시 단일 DB(`LEGACY_DB_PATH`)가 있으면 일반 검색에는 포함하지만, `/stats`는 성능을 위해 레거시 DB를 제외한다.

웹 UI는 현재 RayID 검색과 CSV 다운로드 카드가 노출되어 있다. IP/action/date 검색 UI와 관리 링크는 HTML에 있으나 `d-none`으로 숨겨져 있다.

운영 접속 주소:

```text
https://gmarket-rayid.bgfoo.com
```

## 7. 운영 점검

### 수집 상태 확인

```bash
tail -f /var/log/log_ingestor_ingest.log
```

로그에서 확인할 메시지:

```text
R2 연결 성공
로그 수집 시작
Processing: ...
Firewall events 저장: N건
파일 처리 완료: ...
로그 수집 완료. 처리된 파일: N개
자동 정리 완료: ...
```

### DB 확인

일별 DB 모드에서는 `check_db.py`, `check_indexes.py`가 기본 `logs.db`만 본다. 운영 DB가 일별 파일이면 직접 대상 DB를 지정해 확인하는 편이 정확하다.

```bash
sqlite3 logs_YYYYMMDD.db "SELECT COUNT(*) FROM firewall_events;"
sqlite3 logs_YYYYMMDD.db "PRAGMA index_list(firewall_events);"
sqlite3 logs_state.db "SELECT COUNT(*) FROM processed_files;"
```

단일 DB 모드 또는 레거시 DB 확인:

```bash
python check_db.py
python check_indexes.py
```

### API 확인

```bash
curl "https://gmarket-rayid.bgfoo.com/stats"
curl "https://gmarket-rayid.bgfoo.com/search?rayid=<RayID>"
curl "http://localhost:8000/stats"
curl "http://localhost:8000/search?rayid=<RayID>"
```

## 8. 장애 대응

### R2 연결 실패

확인 항목:

- `.env`의 `R2_ACCESS_KEY`, `R2_SECRET_KEY`
- `R2_ENDPOINT`, `R2_BUCKET`, `R2_PREFIX`
- 운영 서버에서 R2 endpoint로 outbound 통신 가능 여부
- R2 key 권한에 `list_objects_v2`, `get_object` 권한이 있는지

수집기는 import/초기화 시 `s3.list_buckets()`로 연결 테스트를 하므로, credential이나 권한 문제가 있으면 실행 초기에 실패한다.

### 데이터가 안 쌓임

확인 항목:

- R2 객체 파일명이 `YYYYMMDDTHHMMSSZ_...` 형식을 따르는지
- 현재 시각 기준 최근 1시간 이내 객체가 있는지
- key에 `test` 문자열이 들어가 필터링된 것은 아닌지
- 파일 확장자가 `.gz`인지
- 로그 라인에 `RayID`가 있는지
- `Action`이 `skip` 또는 `log`라서 의도적으로 제외된 것은 아닌지
- 상태 DB `processed_files`에 이미 key가 기록되어 있지 않은지

### 검색 결과가 느림

확인 항목:

- 조회 대상 일별 DB 개수와 각 DB 크기
- `ray_id`, `client_ip`, `datetime` 외 검색 조건의 인덱스 부재
- 레거시 DB가 크면 일반 검색에서 같이 붙어 느릴 수 있음
- `/stats`의 rule 집계는 각 DB에서 최근 200,000건 샘플 기반으로 계산됨

필요시 `action`, `client_country`, 복합 인덱스 추가를 검토한다.

### 레거시 DB 삭제

회전 모드에서 `LEGACY_DB_PATH`가 존재하면 `migration_started_at_utc`가 상태 DB에 기록된다. 그 시점으로부터 보관일수가 지나면 수집기 정리 로직 또는 `/cleanup_old` 호출에서 레거시 DB 파일을 삭제할 수 있다.

운영에서 레거시 DB 보존이 필요하면 `LEGACY_DB_PATH`와 `LOG_DB_RETENTION_DAYS` 설정을 신중히 확인한다.

## 9. 현재 코드상 주의점

- `log_ingester.py`가 모듈 import 시점에 DB 연결과 R2 연결 테스트를 수행한다. 테스트 작성이나 함수 단위 재사용 시 부작용이 크다.
- 최근 처리 범위가 현재 코드 기준 1시간이다. Git 상태상 `log_ingester.py`에는 기존 3시간에서 1시간으로 바뀐 미커밋 변경이 있다.
- `process_log_file()`은 한 파일의 이벤트를 메모리에 모은 뒤 한 번에 insert한다. 파일이 매우 커지면 메모리 사용량이 증가할 수 있다.
- `mark_processed()`는 파일 처리 commit 이후에 실행된다. 이 순서는 중복 방지 측면에서 적절하지만, 상태 DB 기록 직전에 프로세스가 죽으면 다음 실행에서 같은 파일을 재처리할 수 있다.
- 테이블에는 `ray_id` unique 제약이 없다. 같은 파일이나 같은 이벤트가 재처리되면 중복 row가 생길 수 있다.
- `/cleanup_old`는 인증 없이 호출 가능하다. 외부 노출 환경이면 접근 제어가 필요하다.
- 웹 UI에서 API 응답값을 HTML 문자열로 직접 삽입한다. 내부 도구라면 위험이 낮지만, 외부 입력이 섞이는 환경에서는 XSS 방어가 필요하다.
- `api_server.py`의 `_open_attached_connection()`에서 메모리 DB에 `PRAGMA journal_mode=WAL`을 설정하지만, 실제 attached DB 읽기에는 큰 의미가 없다.

## 10. 추천 개선 과제

1. 수집기를 import-safe 구조로 리팩터링한다. DB/R2 연결은 `run()` 내부 또는 명시적 factory에서 만들도록 분리한다.
2. 중복 적재 방지를 위해 `(ray_id, datetime, rule_id)` 등 운영 데이터 특성에 맞는 unique index 또는 dedupe 전략을 검토한다.
3. action/country 검색이 자주 쓰이면 `idx_action`, `idx_client_country`를 실제 생성한다.
4. `/cleanup_old` 같은 관리 API에 인증 또는 네트워크 접근 제한을 추가한다.
5. `check_db.py`, `check_indexes.py`가 일별 DB와 상태 DB 경로를 인자로 받도록 개선한다.
6. 대형 로그 파일 대응을 위해 `process_log_file()` insert를 일정 batch 크기로 나눠 commit하도록 개선한다.
7. 기본 운영 절차에 smoke test를 추가한다: 수집 실행, 최신 DB count 증가 확인, `/stats`, `/search` 확인.
