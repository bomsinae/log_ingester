#!/usr/bin/env python3
import sqlite3


def check_indexes():
    con = sqlite3.connect('logs.db')
    cur = con.cursor()

    # 기존 인덱스 확인
    cur.execute("PRAGMA index_list(firewall_events)")
    indexes = cur.fetchall()
    print("Existing indexes:")
    for index in indexes:
        print(f"  {index[1]} (unique: {index[2]})")

    # 테이블 스키마 확인
    cur.execute("PRAGMA table_info(firewall_events)")
    columns = cur.fetchall()
    print("\nTable columns:")
    for col in columns:
        print(f"  {col[1]} ({col[2]})")

    # 데이터 수 확인
    cur.execute("SELECT COUNT(*) FROM firewall_events")
    count = cur.fetchone()[0]
    print(f"\nTotal records: {count:,}")

    con.close()


if __name__ == "__main__":
    check_indexes()
