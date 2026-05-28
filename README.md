# Firewall Events Log Ingestor

Cloudflare R2에 저장된 Firewall Events 로그(JSONL/gzip)를 수집해 SQLite에 저장하고, FastAPI API와 웹 UI로 RayID를 검색하는 프로젝트입니다.

현재 기본 운영 방식은 **일별 SQLite DB 회전 모드**입니다. 수집기는 최근 R2 로그 파일을 오늘 날짜 DB에 적재하고, 검색 서버는 최근 보관 기간 안의 일별 DB를 읽기 전용으로 attach 해서 조회합니다.

## 현재 상태 요약

- 운영 웹 UI: `https://gmarket-rayid.bgfoo.com`
- 기본 DB 모드: `LOG_DB_ROTATE_DAILY=1`
- 기본 보관 기간: 최근 5일(`LOG_DB_RETENTION_DAYS=5`)
- 수집 대상: 파일명 시작 시각이 최근 12시간 이내이고 `.gz`로 끝나는 R2 객체
- 제외 대상: R2 key에 `test`가 포함된 파일, `Action`이 `skip`, `log`, `block`인 이벤트, `RayID`가 없는 이벤트
- 현재 노출 UI: RayID 검색, RayID 기준 CSV 다운로드
- 현재 생성 인덱스: `ray_id` 인덱스 1개

## 프로젝트 구조

| 파일 | 역할 |
| --- | --- |
| `log_ingester.py` | R2 로그 목록 조회, 다운로드, gzip/JSONL 파싱, SQLite 적재, 상태 기록, 오래된 DB 정리 |
| `api_server.py` | FastAPI 검색/통계/CSV/정리 API와 UI 렌더링 |
| `db_utils.py` | 일별 DB 경로 계산, 상태 DB 초기화, 보관 기간 기반 DB 파일 삭제 |
| `config.py` | `.env` 로드 및 R2/DB 환경변수 기본값 정의 |
| `templates/index.html` | Bootstrap/jQuery 기반 RayID 검색 UI |
| `log_ingestor.service` | FastAPI 검색 서버용 systemd 서비스 예시 |
| `check_db.py` | 단일 `logs.db` 확인용 스크립트 |
| `check_indexes.py` | 단일 `logs.db` 인덱스 확인용 스크립트 |
| `docs/handover.md` | 운영 인수인계 상세 문서 |

## 새 서버 설치

아래 예시는 Ubuntu 계열 서버에서 `/home/ubuntu/Projects/log_ingestor`에 설치하는 기준입니다. 다른 경로를 쓰면 `log_ingestor.service`의 `WorkingDirectory`와 `ExecStart` 경로도 함께 바꾸세요.

### 1. 시스템 패키지 준비

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git sqlite3
```

### 2. 프로젝트 배치

```bash
mkdir -p /home/ubuntu/Projects
cd /home/ubuntu/Projects
git clone <REPOSITORY_URL> log_ingestor
cd log_ingestor
```

이미 소스가 다른 방식으로 전달되었다면 프로젝트 디렉터리만 위 경로에 맞게 두면 됩니다.

### 3. Python 가상환경 및 의존성 설치

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### 4. 환경변수 설정

`.env.example`을 복사해 `.env`를 만들고 R2 인증 정보를 채웁니다.

```bash
cp .env.example .env
vi .env
```

필수 값:

```env
R2_ACCESS_KEY=...
R2_SECRET_KEY=...
R2_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
R2_BUCKET=logpush-gmarket
```

기본 DB 설정은 그대로 사용해도 일별 회전 모드로 동작합니다.

### 5. 수집기 단독 실행 확인

```bash
. .venv/bin/activate
python log_ingester.py
```

정상이라면 `R2 연결 성공`, `로그 수집 시작`, `로그 수집 완료` 로그가 출력됩니다. R2에 최근 12시간 이내 `.gz` 객체가 없으면 처리 건수는 0일 수 있습니다.

### 6. 검색 서버 실행 확인

```bash
. .venv/bin/activate
uvicorn api_server:app --host 0.0.0.0 --port 8000
```

다른 터미널에서 확인:

```bash
curl "http://localhost:8000/stats"
curl "http://localhost:8000/search?rayid=<RayID>"
```

### 7. systemd 서비스 등록

`log_ingestor.service`는 FastAPI 검색 서버용 예시입니다.

```bash
sudo cp log_ingestor.service /etc/systemd/system/log_ingestor.service
sudo systemctl daemon-reload
sudo systemctl enable --now log_ingestor
sudo systemctl status log_ingestor
```

서비스가 올라오면 `http://<server-ip>:8000`으로 접근할 수 있습니다. 운영 도메인/HTTPS는 별도 reverse proxy 또는 로드밸런서에서 연결합니다.

### 8. 수집기 스케줄 등록

수집기는 별도 daemon이 아니라 실행될 때마다 최근 R2 객체를 확인하고 종료합니다. cron 등으로 주기 실행합니다.

```cron
*/5 * * * * cd /home/ubuntu/Projects/log_ingestor && /home/ubuntu/Projects/log_ingestor/.venv/bin/python log_ingester.py >> /var/log/log_ingestor_ingest.log 2>&1
```

cron 등록 후 로그를 확인합니다.

```bash
tail -f /var/log/log_ingestor_ingest.log
```

## 환경변수

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `R2_ACCESS_KEY` | 없음 | Cloudflare R2 Access Key. 필수 |
| `R2_SECRET_KEY` | 없음 | Cloudflare R2 Secret Key. 필수 |
| `R2_ENDPOINT` | 코드 내 endpoint | R2 S3 호환 endpoint |
| `R2_BUCKET` | `logpush-gmarket` | R2 버킷 이름 |
| `R2_PREFIX` | 빈 문자열 | 조회할 객체 prefix |
| `LOG_DB_PATH` | `logs.db` | 단일 DB 경로이자 일별 DB prefix 계산 기준 |
| `LOG_DB_ROTATE_DAILY` | `1` | `1/true/yes/y`면 일별 DB 회전 |
| `LOG_DB_RETENTION_DAYS` | `5` | 최근 N일 DB 보관 |
| `LOG_DB_DIR` | `LOG_DB_PATH`의 디렉터리 또는 `.` | 일별 DB 생성 위치 |
| `LOG_DB_PREFIX` | `LOG_DB_PATH`의 파일명 stem | 일별 DB 파일 prefix |
| `LEGACY_DB_PATH` | `LOG_DB_PATH` | 회전 전 단일 DB 경로 |
| `STATE_DB_PATH` | `${LOG_DB_DIR}/${LOG_DB_PREFIX}_state.db` | 처리 이력/메타 DB 경로 |

## 데이터베이스

### 로그 DB

일별 회전 모드의 파일명 예:

```text
logs_20260528.db
logs_20260527.db
logs_state.db
```

단일 DB 모드로 사용하려면 `.env`에 `LOG_DB_ROTATE_DAILY=0`을 설정합니다.

### `firewall_events` 테이블

```sql
CREATE TABLE IF NOT EXISTS firewall_events (
    id INTEGER PRIMARY KEY,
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
    edge_response_status INTEGER,
    origin_response_status INTEGER,
    rule_id TEXT,
    description TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

현재 수집기가 생성하는 인덱스:

```sql
CREATE INDEX IF NOT EXISTS idx_ray_id ON firewall_events(ray_id);
```

쓰기 성능을 위해 `client_ip`, `datetime` 인덱스는 생성되어 있으면 제거합니다. IP, 날짜, Action, 국가 검색을 자주 운영에 노출할 경우 조회 패턴에 맞춰 인덱스를 추가하세요.

### 상태 DB

`STATE_DB_PATH`에는 다음 테이블이 생성됩니다.

- `processed_files`: 처리 완료 R2 key 저장
- `meta`: 일별 DB 전환 시점 등 운영 메타 저장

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

DB 확인:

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
  "RuleID": "0fbb72470d824c588497ccd2b0b5de39"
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
- 파일명 시작 시각이 현재 UTC 기준 최근 12시간 이내인지 확인
- key에 `test` 문자열이 포함되어 있지 않은지 확인
- 파일이 `.gz`로 끝나는지 확인
- 로그 라인에 `RayID`가 있는지 확인
- `Action`이 `skip`, `log`, `block`이라서 제외된 것은 아닌지 확인
- 상태 DB의 `processed_files`에 이미 처리 완료로 기록된 것은 아닌지 확인

### 검색이 느림

- 조회 대상 일별 DB 개수와 크기 확인
- 레거시 단일 DB가 같이 조회되고 있는지 확인
- 현재 기본 인덱스는 `ray_id`뿐이므로 자주 쓰는 조건에 맞는 추가 인덱스 검토

## 추가 문서

운영 인수인계용 상세 문서는 [`docs/handover.md`](docs/handover.md)를 참고하세요.

## 라이선스

MIT License
