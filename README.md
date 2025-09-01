# Firewall Events Log Ingestor

Cloudflare R2에서 Firewall Events 로그를 수집하여 SQLite 데이터베이스에 저장하고 검색할 수 있는 시스템입니다.

## 📋 주요 기능

### 로그 수집 (`log_ingester.py`)
- Cloudflare R2에서 gzip 압축된 로그 파일 자동 다운로드
- Firewall Events 로그 파싱 및 구조화된 데이터 저장
- 중복 처리 방지 및 에러 처리
- 최근 1시간 이내 파일만 처리

### 웹 API (`api_server.py`)
- **RayID 검색**: 특정 RayID의 상세 정보 조회
- **IP 검색**: IP 주소 또는 IP 대역별 검색
- **액션별 검색**: challenge, block, allow, skip 등
- **국가별 검색**: 국가 코드별 이벤트 조회
- **날짜 범위 검색**: 시간 범위별 로그 검색
- **통계 조회**: 일별/액션별/국가별 통계
- **CSV 내보내기**: 검색 결과를 CSV로 다운로드
- **로그 정리**: 오래된 로그 자동 삭제

### 검색 UI
**웹 인터페이스** (`templates/index.html`): Bootstrap 기반 반응형 웹 UI
- 카드 뷰와 테이블 뷰 지원
- RayID, IP, Action별 검색
- 실시간 통계 대시보드

## 🗃️ 데이터베이스 구조

### firewall_events 테이블 (메인)
```sql
CREATE TABLE firewall_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ray_id TEXT NOT NULL,
    datetime TEXT NOT NULL,
    action TEXT,                        -- challenge, block, allow, skip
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

### 인덱스 (성능 최적화)
- `idx_ray_id`: RayID 검색 최적화
- `idx_client_ip`: IP 검색 최적화
- `idx_datetime`: 날짜 검색 최적화
- `idx_action`: 액션별 검색 최적화
- `idx_client_country`: 국가별 검색 최적화

## 🚀 설치 및 실행

### 1. 의존성 설치
```bash
pip install -r requirements.txt
```

### 2. 환경변수 설정
```bash
cp .env.example .env
# .env 파일을 편집하여 실제 값으로 설정
```

### 3. 로그 수집 실행
```bash
python log_ingester.py
```

### 4. 웹 서버 실행 및 접속
```bash
uvicorn api_server:app --host 0.0.0.0 --port 8000
```

웹 브라우저에서 `http://localhost:8000`으로 접속하여 검색 UI 사용

## 📊 API 엔드포인트

### 검색 API
- `GET /search?rayid={rayid}`: RayID로 검색
- `GET /search_by_ip?ip={ip}`: IP 주소로 검색
- `GET /search_by_ip_prefix?prefix={prefix}`: IP 대역으로 검색
- `GET /search_by_action?action={action}`: 액션별 검색
- `GET /search_by_country?country={country}`: 국가별 검색
- `GET /search_by_date?start={start}&end={end}`: 날짜 범위 검색

### 관리 API
- `GET /stats`: 통계 정보 조회
- `GET /export_csv?rayid={rayid}`: CSV 내보내기
- `GET /cleanup_old?days={days}`: 오래된 로그 삭제

## 🔧 설정

### 환경변수
- `R2_ACCESS_KEY`: Cloudflare R2 액세스 키
- `R2_SECRET_KEY`: Cloudflare R2 시크릿 키  
- `R2_ENDPOINT`: Cloudflare R2 엔드포인트 URL
- `R2_BUCKET`: R2 버킷 이름
- `R2_PREFIX`: 로그 파일 경로 접두사
- `LOG_DB_PATH`: SQLite 데이터베이스 파일 경로

### Cron 설정 예시
```bash
# 매 5분마다 로그 수집 실행
*/5 * * * * cd /path/to/log_ingestor && python log_ingester.py >> /var/log/log_ingestor.log 2>&1
```

## 🔒 보안 개선사항

1. **환경변수 사용**: 하드코딩된 크레덴셜 제거
2. **입력값 검증**: SQL 인젝션 방지
3. **에러 처리**: 구체적인 예외 처리 및 로깅
4. **접근 제한**: API 요청 제한 및 인증 (필요시 추가)

## 📈 성능 최적화

1. **데이터베이스 인덱스**: 주요 검색 필드에 인덱스 추가
2. **배치 처리**: executemany를 사용한 대량 데이터 삽입
3. **WAL 모드**: SQLite WAL 모드로 동시성 향상
4. **페이지네이션**: 대량 결과에 대한 페이지 처리

## 🏗️ 아키텍처

```
┌─────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│   Cloudflare    │    │   Log Ingestor   │    │     SQLite       │
│   R2 Storage    ├────┤  (log_ingester)  ├────┤    Database      │
│                 │    │                  │    │                  │
└─────────────────┘    └──────────────────┘    └─────────┬────────┘
                                                         │
                       ┌──────────────────┐              │
                       │   FastAPI        ├──────────────┘
                       │   Web Server     │
                       │                  │
                       └─────────┬────────┘
                                 │
        ┌────────────────────────┼────────────────────────┐
        │                                                 │
┌───────▼────────┐                              ┌─────────▼────────┐
│   Web UI       │                              │   API Clients    │
│  (Bootstrap)   │                              │  (External)      │
│                │                              │                  │
└────────────────┘                              └──────────────────┘
```

## 📝 로그 형식 예시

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

## 🚨 문제 해결

### 일반적인 문제
1. **R2 연결 실패**: 크레덴셜 및 엔드포인트 확인
2. **데이터베이스 권한**: 쓰기 권한 확인
3. **메모리 부족**: 대량 파일 처리 시 배치 크기 조정

### 로그 확인
```bash
# 로그 수집 상태 확인
tail -f /var/log/log_ingestor.log

# 데이터베이스 상태 확인
sqlite3 logs.db "SELECT COUNT(*) FROM firewall_events;"
```

## 📄 라이선스

MIT License
