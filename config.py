# config.py
import os
from dotenv import load_dotenv

# .env 파일 로드
load_dotenv()

# R2 설정 - 환경변수에서 읽어오기 (보안 강화)
R2_ACCESS_KEY = os.getenv('R2_ACCESS_KEY')
R2_SECRET_KEY = os.getenv('R2_SECRET_KEY')
R2_ENDPOINT = os.getenv(
    'R2_ENDPOINT', 'https://f93c3cd804de9e26071e643f2fd57e74.r2.cloudflarestorage.com')
R2_BUCKET = os.getenv('R2_BUCKET', 'logpush-gmarket')
R2_PREFIX = os.getenv('R2_PREFIX', '')  # 경로: logs/2025-06-10/01/log-*.gz

# 데이터베이스 경로 통일 (logs.db로 통일)
LOG_DB_PATH = os.getenv('LOG_DB_PATH', 'logs.db')

# DB 파일 운영 방식
# - 기본값은 날짜별 DB로 회전(= VACUUM 없이 파일 삭제로 용량 관리)
# - 원하면 LOG_DB_ROTATE_DAILY=0 으로 단일 DB 모드로 되돌릴 수 있음
LOG_DB_ROTATE_DAILY = os.getenv('LOG_DB_ROTATE_DAILY', '1').strip().lower() in (
    '1', 'true', 'yes', 'y')

# 최근 N일 보관 (기본 5일)
LOG_DB_RETENTION_DAYS = int(os.getenv('LOG_DB_RETENTION_DAYS', '5'))

# 날짜별 DB 파일 생성 위치/이름
LOG_DB_DIR = os.getenv('LOG_DB_DIR', os.path.dirname(LOG_DB_PATH) or '.')
_default_prefix = os.path.splitext(os.path.basename(LOG_DB_PATH))[0]
LOG_DB_PREFIX = os.getenv('LOG_DB_PREFIX', _default_prefix)

# 레거시(단일) DB 파일 경로: 회전 모드로 전환 시 과거 데이터가 남아있는 기존 DB
LEGACY_DB_PATH = os.getenv('LEGACY_DB_PATH', LOG_DB_PATH)

# 처리 완료 파일 키/마이그레이션 메타를 저장할 상태 DB
STATE_DB_PATH = os.getenv('STATE_DB_PATH', os.path.join(
    LOG_DB_DIR, f"{LOG_DB_PREFIX}_state.db"))
