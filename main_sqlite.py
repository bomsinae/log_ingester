import sqlite3
import boto3
import gzip
import json
from io import BytesIO
from config import R2_ACCESS_KEY, R2_SECRET_KEY, R2_ENDPOINT, R2_BUCKET, R2_PREFIX
import os
from datetime import datetime, timedelta, UTC

db_path = "logs.db"
os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

# DB 연결
con = sqlite3.connect(db_path)
con.execute("PRAGMA journal_mode=WAL;")
cur = con.cursor()

# 테이블 생성
cur.execute("""
CREATE TABLE IF NOT EXISTS ray_logs (
    ray_id TEXT,
    ip TEXT,
    ts TEXT
)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS processed_files (
    key TEXT PRIMARY KEY
)
""")
con.commit()

# R2 연결
s3 = boto3.client(
    's3',
    endpoint_url=R2_ENDPOINT,
    aws_access_key_id=R2_ACCESS_KEY,
    aws_secret_access_key=R2_SECRET_KEY
)


def parse_file_start_utc(filename):
    ts_str = filename.split("_")[0]
    file_start = datetime.strptime(
        ts_str, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    return file_start


def get_recent_keys():
    now = datetime.now(UTC)
    threshold = now - timedelta(hours=1)
    for key in list_r2_objects():
        if 'test' in key:
            continue
        try:
            file_start = parse_file_start_utc(key.split("/")[-1])
            if file_start >= threshold:
                yield key
        except Exception as e:
            print(e)
            continue


def list_r2_objects():
    paginator = s3.get_paginator('list_objects_v2')
    pages = paginator.paginate(Bucket=R2_BUCKET, Prefix=R2_PREFIX)
    for page in pages:
        for obj in page.get('Contents', []):
            yield obj['Key']


def is_processed(key):
    cur.execute("SELECT 1 FROM processed_files WHERE key = ?", (key,))
    return cur.fetchone() is not None


def mark_processed(key):
    cur.execute("INSERT INTO processed_files (key) VALUES (?)", (key,))
    con.commit()


def is_gzip(data):
    return data[:2] == b'\x1f\x8b'


def process_log_file(key):
    print(f"Processing: {key}")
    obj = s3.get_object(Bucket=R2_BUCKET, Key=key)
    raw_data = obj['Body'].read()
    stream = gzip.GzipFile(fileobj=BytesIO(raw_data)) if is_gzip(
        raw_data) else BytesIO(raw_data)

    entries = []
    for line in stream:
        try:
            line = line.decode() if isinstance(line, bytes) else line
            data = json.loads(line)
            if "RayID" in data and "ClientIP" in data and "EdgeStartTimestamp" in data:
                ts = data.get("EdgeStartTimestamp").replace("Z", "")
                entries.append((data["RayID"], data["ClientIP"], ts))
        except:
            continue

    if entries:
        cur.executemany(
            "INSERT INTO ray_logs (ray_id, ip, ts) VALUES (?, ?, ?)", entries)
        con.commit()

    mark_processed(key)


def run():
    for key in get_recent_keys():
        if key.endswith(".gz") and not is_processed(key):
            process_log_file(key)


if __name__ == "__main__":
    run()
