# Firewall Events Log Ingestor

Cloudflare R2에 저장된 Firewall Events 로그를 수집해 SQLite에 저장하고, FastAPI API와 간단한 웹 UI로 검색하는 프로젝트입니다.

현재 기본 운영 방식은 **일별 SQLite DB 회전 모드**입니다. 수집기는 최근 로그 파일을 가져와 오늘 날짜 DB에 적재하고, 검색 서버는 최근 보관 기간 안의 일별 DB들을 attach 해서 조회합니다.

## 주요 기능

### 로그 수집 (`log_ingester.py`)

- Cloudflare R2의 S3 호환 API로 로그 객체 목록 조회
- gzip 또는 plain JSONL 로그 파일 처리
- Cloudflare Firewall Events 필드 추출 후 `firewall_events` 테이블에 저장
- `Action`이 `skip`, `log`인 이벤트 제외
- 상태 DB의 `processed_files`로 이미 처리한 R2 key 중복 방지
- 현재 코드 기준 파일명 시작 시각이 최근 1시간 이내인 `.gz` 파일만 처리
- 보관 기간이 지난 일별 DB 파일과 오래된 처리 이력 정리

### 검색 API (`api_server.py`)

- RayID, IP, IP prefix, Action, 국가, 날짜 범위 검색
- RayID 검색 결과 CSV 다운로드
- 일별/action/IP/country/rule 통계 조회
- 일별 DB 파일 정리 API
- 레거시 단일 DB가 존재하면 일반 검색에 함께 포함

### 웹 UI (`templates/index.html`)

- Bootstrap/jQuery 기반 UI
- 운영 도메인: `https://gmarket-rayid.bgfoo.com`
- 현재 화면에 노출된 기능은 RayID 검색과 RayID 기준 CSV 다운로드
- IP, Action, 날짜 검색 및 관리 링크 UI는 HTML 안에 있으나 `d-none`으로 숨겨져 있음

## 프로젝트 구조

| 파일 | 역할 |
| --- | --- |
| `log_ingester.py` | R2 로그 수집, 파싱, SQLite 적재, 정리 |
| `api_server.py` | FastAPI 검색/통계/CSV/정리 API와 UI 렌더링 |
| `db_utils.py` | 일별 DB 경로, 상태 DB, 보관 기간 정리 유틸리티 |
| `config.py` | `.env` 로드 및 환경변수 기본값 |
| `templates/index.html` | 웹 검색 UI |
| `check_db.py` | 단일 `logs.db` 확인용 스크립트 |
| `check_indexes.py` | 단일 `logs.db` 인덱스 확인용 스크립트 |
| `log_ingestor.service` | FastAPI 서버 systemd 서비스 예시 |
| `docs/handover.md` | 인수인계 및 운영 상세 문서 |

## 데이터베이스

### 로그 DB

기본값은 일별 DB 회전입니다.

```text
logs_20260428.db
logs_20260427.db
logs_state.db
```

단일 DB 모드로 사용하려면 `LOG_DB_ROTATE_DAILY=0`을 설정합니다.

### `firewall_events` 테이블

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

현재 수집기가 생성하는 인덱스는 다음 3개입니다.

```sql
CREATE INDEX IF NOT EXISTS idx_ray_id ON firewall_events(ray_id);
CREATE INDEX IF NOT EXISTS idx_client_ip ON firewall_events(client_ip);
CREATE INDEX IF NOT EXISTS idx_datetime ON firewall_events(datetime);
```

Action 또는 국가 검색이 많아지면 `action`, `client_country` 인덱스 추가를 검토하세요.

### 상태 DB

`STATE_DB_PATH`에는 다음 테이블이 생성됩니다.

- `processed_files`: 처리 완료 R2 key 저장
- `meta`: 일별 DB 전환 시점 등 운영 메타 저장

## 설치 및 실행

### 1. 의존성 설치

```bash
pip install -r requirements.txt
```

### 2. 환경변수 설정

`.env` 파일을 만들고 필요한 값을 설정합니다. 현재 저장소에는 `.env.example`이 없으므로 직접 생성해야 합니다.

```bash
R2_ACCESS_KEY=...
R2_SECRET_KEY=...
R2_ENDPOINT=https://...
R2_BUCKET=...
R2_PREFIX=
LOG_DB_PATH=logs.db
LOG_DB_ROTATE_DAILY=1
LOG_DB_RETENTION_DAYS=5
```

### 3. 로그 수집 실행

```bash
python log_ingester.py
```

cron 예시:

```cron
*/5 * * * * cd /home/ubuntu/Projects/log_ingestor && /home/ubuntu/Projects/log_ingestor/.venv/bin/python log_ingester.py >> /var/log/log_ingestor_ingest.log 2>&1
```

### 4. 검색 서버 실행

개발/수동 실행:

```bash
uvicorn api_server:app --host 0.0.0.0 --port 8000
```

운영 예시는 `log_ingestor.service`를 참고합니다.

```bash
gunicorn api_server:app -w 2 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
```

접속:

```text
https://gmarket-rayid.bgfoo.com
http://localhost:8000
```

## 환경변수

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `R2_ACCESS_KEY` | 없음 | Cloudflare R2 Access Key. 필수 |
| `R2_SECRET_KEY` | 없음 | Cloudflare R2 Secret Key. 필수 |
| `R2_ENDPOINT` | 코드 내 기본 endpoint | R2 S3 호환 endpoint |
| `R2_BUCKET` | `logpush-gmarket` | R2 버킷 이름 |
| `R2_PREFIX` | 빈 문자열 | 조회할 객체 prefix |
| `LOG_DB_PATH` | `logs.db` | 단일 DB 경로이자 일별 DB prefix 계산 기준 |
| `LOG_DB_ROTATE_DAILY` | `1` | `1/true/yes/y`면 일별 DB 회전 |
| `LOG_DB_RETENTION_DAYS` | `5` | 최근 N일 DB 보관 |
| `LOG_DB_DIR` | `LOG_DB_PATH`의 디렉토리 또는 `.` | 일별 DB 생성 위치 |
| `LOG_DB_PREFIX` | `LOG_DB_PATH`의 파일명 stem | 일별 DB 파일 prefix |
| `LEGACY_DB_PATH` | `LOG_DB_PATH` | 회전 전 단일 DB 경로 |
| `STATE_DB_PATH` | `${LOG_DB_DIR}/${LOG_DB_PREFIX}_state.db` | 처리 이력/메타 DB 경로 |

## API 엔드포인트

| 엔드포인트 | 설명 |
| --- | --- |
| `GET /` | 웹 UI |
| `GET /search?rayid={rayid}&limit=50&offset=0` | RayID 검색 |
| `GET /search_by_ip?ip={ip}` | IP 주소 검색 |
| `GET /search_by_ip_prefix?prefix={prefix}` | IP prefix 검색 |
| `GET /search_by_action?action={action}&limit=50` | Action 검색 |
| `GET /search_by_country?country={country}&limit=50` | 국가 코드 검색 |
| `GET /search_by_date?start={start}&end={end}&limit=100` | 날짜 범위 검색 |
| `GET /export_csv?rayid={rayid}` | RayID 검색 결과 CSV 다운로드 |
| `GET /stats` | 통계 조회 |
| `GET /cleanup_old?days={days}` | 일별 DB 파일 정리 |

## 운영 점검

수집 로그:

```bash
tail -f /var/log/log_ingestor_ingest.log
```

일별 DB 확인:

```bash
sqlite3 logs_YYYYMMDD.db "SELECT COUNT(*) FROM firewall_events;"
sqlite3 logs_YYYYMMDD.db "PRAGMA index_list(firewall_events);"
sqlite3 logs_state.db "SELECT COUNT(*) FROM processed_files;"
```

API 확인:

```bash
curl "https://gmarket-rayid.bgfoo.com/stats"
curl "https://gmarket-rayid.bgfoo.com/search?rayid=<RayID>"
curl "http://localhost:8000/stats"
curl "http://localhost:8000/search?rayid=<RayID>"
```

주의: `check_db.py`와 `check_indexes.py`는 기본적으로 단일 `logs.db`만 확인합니다. 일별 DB 모드에서는 대상 DB 파일을 직접 지정하는 편이 정확합니다.

## 로그 형식 예시

```json
{
  "Action": "challenge",
  "ClientASN": 9009,
  "ClientASNDescription": "M247",
  "ClientCountry": "us",
  "ClientIP": "199.84.216.37",
  "ClientRequestHost": "item.gmarket.co.kr",
  "ClientRequestMethod": "GET",
  "ClientRequestPath": "/Item",
  "ClientRequestQuery": "?goodscode=4521769523",
  "Datetime": "2025-09-01T02:36:22Z",
  "Description": "BotScore=1 AND NonVerifiedBot",
  "EdgeResponseStatus": 403,
  "RayID": "9781612e1d41f0ad",
  "RuleID": "0fbb72470d824c588497ccd2b0b5de39",
  "Source": "firewallcustom"
}
```

## 문제 해결

### R2 연결 실패

- `R2_ACCESS_KEY`, `R2_SECRET_KEY`가 설정되어 있는지 확인
- `R2_ENDPOINT`, `R2_BUCKET`, `R2_PREFIX` 확인
- R2 key에 bucket list/get 권한이 있는지 확인
- 운영 서버에서 R2 endpoint로 네트워크 접근 가능한지 확인

### 데이터가 쌓이지 않음

- R2 객체 파일명이 `YYYYMMDDTHHMMSSZ_...` 형식인지 확인
- 최근 1시간 이내 파일인지 확인
- key에 `test` 문자열이 포함되어 있지 않은지 확인
- 파일이 `.gz`로 끝나는지 확인
- 로그 라인에 `RayID`가 있는지 확인
- `Action`이 `skip` 또는 `log`라서 제외된 것은 아닌지 확인
- 상태 DB의 `processed_files`에 이미 처리 완료로 기록된 것은 아닌지 확인

### 검색이 느림

- 조회 대상 일별 DB 개수와 크기 확인
- 레거시 단일 DB가 같이 조회되고 있는지 확인
- 자주 쓰는 조건에 맞는 추가 인덱스 검토

## 추가 문서

운영 인수인계용 상세 문서는 [`docs/handover.md`](docs/handover.md)를 참고하세요.

## 라이선스

MIT License
