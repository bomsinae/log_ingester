import sqlite3
import boto3
import gzip
import json
from io import BytesIO
from config import (
    R2_ACCESS_KEY,
    R2_SECRET_KEY,
    R2_ENDPOINT,
    R2_BUCKET,
    R2_PREFIX,
    LOG_DB_PATH,
    LOG_DB_DIR,
    LOG_DB_PREFIX,
    LOG_DB_RETENTION_DAYS,
    LOG_DB_ROTATE_DAILY,
    LEGACY_DB_PATH,
    STATE_DB_PATH,
)
import os
from datetime import datetime, timedelta, UTC
import logging

from db_utils import (
    DbSettings,
    cleanup_old_daily_db_files,
    daily_db_path,
    open_state_db,
    prune_processed_files,
    set_meta_once,
    should_delete_legacy,
)

# 로깅 설정
logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

settings = DbSettings(
    rotate_daily=LOG_DB_ROTATE_DAILY,
    retention_days=LOG_DB_RETENTION_DAYS,
    db_dir=LOG_DB_DIR,
    db_prefix=LOG_DB_PREFIX,
    legacy_db_path=LEGACY_DB_PATH,
    state_db_path=STATE_DB_PATH,
)


def get_ingest_db_path(now_utc: datetime) -> str:
    if not settings.rotate_daily:
        return LOG_DB_PATH
    return daily_db_path(settings.db_dir, settings.db_prefix, now_utc.date())


db_path = get_ingest_db_path(datetime.now(UTC))
os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

# 데이터 저장용 DB 연결 (오늘 DB 또는 단일 DB)
con = sqlite3.connect(db_path)
con.execute("PRAGMA journal_mode=WAL;")
cur = con.cursor()

# 상태 DB 연결 (processed_files/meta)
state_con = open_state_db(settings.state_db_path)
state_cur = state_con.cursor()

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

# 인덱스 생성 (필수 인덱스 + 성능 최적화)
cur.execute("CREATE INDEX IF NOT EXISTS idx_ray_id ON firewall_events(ray_id)")
cur.execute(
    "CREATE INDEX IF NOT EXISTS idx_client_ip ON firewall_events(client_ip)")
cur.execute(
    "CREATE INDEX IF NOT EXISTS idx_datetime ON firewall_events(datetime)")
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
    state_cur.execute("SELECT 1 FROM processed_files WHERE key = ?", (key,))
    return state_cur.fetchone() is not None


def mark_processed(key):
    """파일을 처리됨으로 표시"""
    state_cur.execute(
        "INSERT OR IGNORE INTO processed_files (key) VALUES (?)", (key,))
    state_con.commit()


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
        # 처리 완료 표시 (성공 커밋 이후에만 기록)
        if not is_processed(key):
            mark_processed(key)
        logger.info(
            f"파일 처리 완료: {key}, 총 {line_count}라인, {len(firewall_entries)}건 저장, {filtered_count}건 필터링됨 (skip/log 제외)")

    except Exception as e:
        logger.error(f"파일 처리 실패: {key}, 오류: {e}")
        con.rollback()
        raise
    finally:
        pass


def cleanup_old_data(days=7):
    """오래된 데이터 정리: 날짜별 DB 파일 삭제 + 상태DB 정리 + (필요시) 레거시 DB 파일 삭제"""
    try:
        logger.info(f"{days}일 보관 정책으로 정리 시작")
        now_utc = datetime.now(UTC)

        deleted_db_files = []
        deleted_legacy = False

        if settings.rotate_daily:
            deleted_db_files = cleanup_old_daily_db_files(settings, now_utc)

            # 상태 DB의 processed_files도 너무 커지지 않게 정리
            pruned_processed = prune_processed_files(
                state_con, retention_days=days)

            # 회전 모드 전환 시점 기록 (레거시 DB가 있는 경우만)
            if os.path.exists(settings.legacy_db_path):
                set_meta_once(state_con, "migration_started_at_utc",
                              now_utc.isoformat().replace("+00:00", "Z"))

            # 전환 후 N일이 지나면 레거시 DB 파일 삭제
            if os.path.exists(settings.legacy_db_path) and should_delete_legacy(state_con, days, now_utc):
                try:
                    os.remove(settings.legacy_db_path)
                    deleted_legacy = True
                except FileNotFoundError:
                    deleted_legacy = False

            logger.info(
                f"정리 완료: 일별 DB {len(deleted_db_files)}개 삭제, processed_files {pruned_processed}건 정리, 레거시 삭제={deleted_legacy}")
        else:
            # 단일 DB 모드에서는 기존처럼 row 삭제 방식 유지
            logger.info("단일 DB 모드: row 기반 정리는 유지하지 않습니다(필요시 별도 실행).")

        return {
            "deleted_db_files": len(deleted_db_files),
            "deleted_legacy_db": deleted_legacy,
        }

    except Exception as e:
        logger.error(f"데이터 정리 실패: {e}")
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

        # 보관일수 기반 자동 정리 (기본 5일)
        try:
            cleanup_result = cleanup_old_data(days=LOG_DB_RETENTION_DAYS)
            logger.info(
                f"자동 정리 완료: 일별 DB {cleanup_result['deleted_db_files']}개, 레거시 삭제={cleanup_result['deleted_legacy_db']}")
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
        if state_con:
            state_con.close()


if __name__ == "__main__":
    run()
