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
