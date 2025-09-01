#!/usr/bin/env python3
import sqlite3


def check_database():
    con = sqlite3.connect('logs.db')
    cur = con.cursor()

    # 테이블 존재 확인
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = cur.fetchall()
    print("Available tables:")
    for table in tables:
        print(f"  {table[0]}")

    # firewall_events 테이블 레코드 수
    cur.execute('SELECT COUNT(*) FROM firewall_events')
    count = cur.fetchone()[0]
    print(f"\nTotal firewall events: {count}")

    # 테이블 스키마
    cur.execute('PRAGMA table_info(firewall_events)')
    print("\nFirewall events table schema:")
    for row in cur.fetchall():
        print(f"  {row[1]} ({row[2]})")

    # 최신 데이터 샘플
    cur.execute(
        'SELECT ray_id, datetime, action, client_ip FROM firewall_events ORDER BY datetime DESC LIMIT 3')
    print("\nLatest 3 records:")
    for row in cur.fetchall():
        print(f"  {row[0]} | {row[1]} | {row[2]} | {row[3]}")

    con.close()


if __name__ == "__main__":
    check_database()
