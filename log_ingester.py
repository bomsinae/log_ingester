import sqlite3
import boto3
import gzip
import json
from io import BytesIO
from config import R2_ACCESS_KEY, R2_SECRET_KEY, R2_ENDPOINT, R2_BUCKET, R2_PREFIX, LOG_DB_PATH
import os
from datetime import datetime, timedelta, UTC
import logging

# 로깅 설정
logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

db_path = LOG_DB_PATH
os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

# DB 연결
con = sqlite3.connect(db_path)
con.execute("PRAGMA journal_mode=WAL;")
cur = con.cursor()

# Firewall Events 테이블 생성 (새로운 구조)
cur.execute("""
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
)
""")

# 인덱스 생성 (성능 최적화)
cur.execute("CREATE INDEX IF NOT EXISTS idx_ray_id ON firewall_events(ray_id)")
cur.execute(
    "CREATE INDEX IF NOT EXISTS idx_client_ip ON firewall_events(client_ip)")
cur.execute(
    "CREATE INDEX IF NOT EXISTS idx_datetime ON firewall_events(datetime)")
cur.execute("CREATE INDEX IF NOT EXISTS idx_action ON firewall_events(action)")
cur.execute(
    "CREATE INDEX IF NOT EXISTS idx_client_country ON firewall_events(client_country)")
cur.execute("CREATE INDEX IF NOT EXISTS idx_rule_id ON firewall_events(rule_id)")
cur.execute(
    "CREATE INDEX IF NOT EXISTS idx_client_request_host ON firewall_events(client_request_host)")

cur.execute("""
CREATE TABLE IF NOT EXISTS processed_files (
    key TEXT PRIMARY KEY,
    processed_at DATETIME DEFAULT CURRENT_TIMESTAMP
)
""")
con.commit()

# R2 연결
try:
    # 환경변수 확인
    if not R2_ACCESS_KEY or not R2_SECRET_KEY:
        raise ValueError("R2_ACCESS_KEY 또는 R2_SECRET_KEY가 설정되지 않았습니다.")

    s3 = boto3.client(
        's3',
        endpoint_url=R2_ENDPOINT,
        aws_access_key_id=R2_ACCESS_KEY,
        aws_secret_access_key=R2_SECRET_KEY,
        region_name='auto'  # Cloudflare R2에서 권장
    )

    # 연결 테스트
    s3.list_buckets()
    logger.info("R2 연결 성공")
except Exception as e:
    logger.error(f"R2 연결 실패: {e}")
    raise


def parse_file_start_utc(filename):
    """파일명에서 시작 시간 파싱"""
    try:
        ts_str = filename.split("_")[0]
        file_start = datetime.strptime(
            ts_str, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        return file_start
    except (ValueError, IndexError) as e:
        logger.error(f"파일명 파싱 실패: {filename}, 오류: {e}")
        raise


def get_recent_keys():
    """최근 1시간 이내의 로그 파일 키 반환"""
    now = datetime.now(UTC)
    threshold = now - timedelta(hours=1)

    try:
        for key in list_r2_objects():
            if 'test' in key:
                continue
            try:
                file_start = parse_file_start_utc(key.split("/")[-1])
                if file_start >= threshold:
                    yield key
            except Exception as e:
                logger.warning(f"키 처리 중 오류: {key}, {e}")
                continue
    except Exception as e:
        logger.error(f"최근 키 조회 실패: {e}")
        raise


def list_r2_objects():
    """R2 버킷의 객체 목록 반환"""
    try:
        paginator = s3.get_paginator('list_objects_v2')
        pages = paginator.paginate(Bucket=R2_BUCKET, Prefix=R2_PREFIX)
        for page in pages:
            for obj in page.get('Contents', []):
                yield obj['Key']
    except Exception as e:
        logger.error(f"R2 객체 목록 조회 실패: {e}")
        raise


def is_processed(key):
    """파일이 이미 처리되었는지 확인"""
    cur.execute("SELECT 1 FROM processed_files WHERE key = ?", (key,))
    return cur.fetchone() is not None


def mark_processed(key):
    """파일을 처리됨으로 표시"""
    cur.execute("INSERT INTO processed_files (key) VALUES (?)", (key,))
    con.commit()


def is_gzip(data):
    """데이터가 gzip 압축되었는지 확인"""
    return data[:2] == b'\x1f\x8b'


def extract_firewall_data(log_entry):
    """로그 엔트리에서 필요한 데이터 추출"""
    try:
        action = log_entry.get('Action', '')

        # skip과 log action은 제외
        if action.lower() in ['skip', 'log']:
            return None

        return {
            'ray_id': log_entry.get('RayID', ''),
            'datetime': log_entry.get('Datetime', ''),
            'action': action,
            'client_ip': log_entry.get('ClientIP', ''),
            'client_country': log_entry.get('ClientCountry', ''),
            'client_asn': log_entry.get('ClientASN'),
            'client_asn_description': log_entry.get('ClientASNDescription', ''),
            'client_request_host': log_entry.get('ClientRequestHost', ''),
            'client_request_method': log_entry.get('ClientRequestMethod', ''),
            'client_request_path': log_entry.get('ClientRequestPath', ''),
            'client_request_query': log_entry.get('ClientRequestQuery', ''),
            'client_request_user_agent': log_entry.get('ClientRequestUserAgent', ''),
            'client_referer_host': log_entry.get('ClientRefererHost', ''),
            'client_referer_path': log_entry.get('ClientRefererPath', ''),
            'client_referer_query': log_entry.get('ClientRefererQuery', ''),
            'edge_response_status': log_entry.get('EdgeResponseStatus'),
            'origin_response_status': log_entry.get('OriginResponseStatus'),
            'rule_id': log_entry.get('RuleID', ''),
            'description': log_entry.get('Description', ''),
            'source': log_entry.get('Source', ''),
            'kind': log_entry.get('Kind', ''),
            'edge_colo_code': log_entry.get('EdgeColoCode', '')
        }
    except Exception as e:
        logger.error(f"데이터 추출 실패: {e}")
        return None


def process_log_file(key):
    """로그 파일 처리 - Firewall Events 로그"""
    logger.info(f"Processing: {key}")

    try:
        # R2에서 파일 다운로드
        obj = s3.get_object(Bucket=R2_BUCKET, Key=key)
        raw_data = obj['Body'].read()

        # gzip 압축 해제
        if is_gzip(raw_data):
            stream = gzip.GzipFile(fileobj=BytesIO(raw_data))
        else:
            stream = BytesIO(raw_data)

        firewall_entries = []
        line_count = 0
        filtered_count = 0  # 필터링된 건수 추적

        for line in stream:
            try:
                line_count += 1

                # 바이트를 문자열로 변환
                if isinstance(line, bytes):
                    line = line.decode('utf-8')

                # 빈 줄 건너뛰기
                line = line.strip()
                if not line:
                    continue

                # JSON 파싱
                data = json.loads(line)

                # Firewall Events 데이터 추출
                firewall_data = extract_firewall_data(data)
                if firewall_data is None:
                    # skip 또는 log action으로 필터링된 경우
                    filtered_count += 1
                    continue

                if firewall_data and firewall_data['ray_id']:
                    firewall_entries.append((
                        firewall_data['ray_id'],
                        firewall_data['datetime'],
                        firewall_data['action'],
                        firewall_data['client_ip'],
                        firewall_data['client_country'],
                        firewall_data['client_asn'],
                        firewall_data['client_asn_description'],
                        firewall_data['client_request_host'],
                        firewall_data['client_request_method'],
                        firewall_data['client_request_path'],
                        firewall_data['client_request_query'],
                        firewall_data['client_request_user_agent'],
                        firewall_data['client_referer_host'],
                        firewall_data['client_referer_path'],
                        firewall_data['client_referer_query'],
                        firewall_data['edge_response_status'],
                        firewall_data['origin_response_status'],
                        firewall_data['rule_id'],
                        firewall_data['description'],
                        firewall_data['source'],
                        firewall_data['kind'],
                        firewall_data['edge_colo_code']
                    ))

            except json.JSONDecodeError as e:
                logger.warning(f"JSON 파싱 실패 (라인 {line_count}): {e}")
                continue
            except Exception as e:
                logger.warning(f"라인 처리 실패 (라인 {line_count}): {e}")
                continue

        # 데이터베이스에 저장
        if firewall_entries:
            cur.executemany("""
                INSERT INTO firewall_events (
                    ray_id, datetime, action, client_ip, client_country, client_asn,
                    client_asn_description, client_request_host, client_request_method,
                    client_request_path, client_request_query, client_request_user_agent,
                    client_referer_host, client_referer_path, client_referer_query,
                    edge_response_status, origin_response_status, rule_id, description,
                    source, kind, edge_colo_code
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, firewall_entries)

            logger.info(f"Firewall events 저장: {len(firewall_entries)}건")

        con.commit()
        logger.info(
            f"파일 처리 완료: {key}, 총 {line_count}라인, {len(firewall_entries)}건 저장, {filtered_count}건 필터링됨 (skip/log 제외)")

    except Exception as e:
        logger.error(f"파일 처리 실패: {key}, 오류: {e}")
        con.rollback()
        raise
    finally:
        # 처리 완료 표시
        mark_processed(key)


def cleanup_old_data(days=7):
    """오래된 데이터 삭제"""
    try:
        logger.info(f"{days}일 이전 데이터 정리 시작")

        # 기준 날짜 계산 (UTC)
        cutoff_date = datetime.now(UTC) - timedelta(days=days)
        cutoff_str = cutoff_date.strftime('%Y-%m-%dT%H:%M:%SZ')

        # firewall_events 테이블에서 오래된 데이터 삭제
        cur.execute(
            "DELETE FROM firewall_events WHERE datetime < ?",
            (cutoff_str,)
        )
        deleted_firewall = cur.rowcount

        # processed_files 테이블 구조 확인
        cur.execute("PRAGMA table_info(processed_files)")
        columns = [row[1] for row in cur.fetchall()]

        deleted_processed = 0
        if 'processed_at' in columns:
            # processed_at 컬럼이 있는 경우
            cur.execute(
                "DELETE FROM processed_files WHERE processed_at < datetime('now', '-{} days')".format(
                    days)
            )
            deleted_processed = cur.rowcount
        else:
            # processed_at 컬럼이 없는 경우, 7일보다 오래된 키를 추정하여 삭제
            # 파일명의 타임스탬프를 기준으로 삭제 (예: 20250902T000856Z 형식)
            cutoff_timestamp = cutoff_date.strftime('%Y%m%dT%H%M%SZ')
            cur.execute(
                "DELETE FROM processed_files WHERE key < ?",
                (cutoff_timestamp,)
            )
            deleted_processed = cur.rowcount

        con.commit()

        logger.info(
            f"데이터 정리 완료: firewall_events {deleted_firewall}건, processed_files {deleted_processed}건 삭제")

        return {
            "deleted_firewall_events": deleted_firewall,
            "deleted_processed_files": deleted_processed,
            "total_deleted": deleted_firewall + deleted_processed
        }

    except Exception as e:
        logger.error(f"데이터 정리 실패: {e}")
        con.rollback()
        raise


def run():
    """메인 실행 함수"""
    try:
        logger.info("로그 수집 시작")
        processed_count = 0

        for key in get_recent_keys():
            if key.endswith(".gz") and not is_processed(key):
                try:
                    process_log_file(key)
                    processed_count += 1
                except Exception as e:
                    logger.error(f"파일 처리 실패: {key}, 오류: {e}")
                    continue

        logger.info(f"로그 수집 완료. 처리된 파일: {processed_count}개")

        # 7일 이전 데이터 자동 정리
        try:
            cleanup_result = cleanup_old_data(days=7)
            logger.info(f"자동 정리 완료: 총 {cleanup_result['total_deleted']}건 삭제")
        except Exception as e:
            logger.error(f"자동 정리 실패: {e}")
            # 정리 실패해도 메인 프로세스는 계속 진행

    except Exception as e:
        logger.error(f"로그 수집 중 오류 발생: {e}")
        raise
    finally:
        # 데이터베이스 연결 정리
        if con:
            con.close()


if __name__ == "__main__":
    run()
