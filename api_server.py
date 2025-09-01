# api_server.py
from fastapi import FastAPI, Request, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
import sqlite3
import io
import csv
from datetime import datetime
from typing import Optional, List
import logging

# 로깅 설정
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Firewall Events Search API", version="2.0.0")
templates = Jinja2Templates(directory="templates")

DB_PATH = "logs.db"


def get_db_connection():
    """데이터베이스 연결 생성"""
    try:
        con = sqlite3.connect(DB_PATH, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL;")
        return con
    except Exception as e:
        logger.error(f"데이터베이스 연결 실패: {e}")
        raise HTTPException(status_code=500, detail="데이터베이스 연결 실패")


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    """메인 페이지"""
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/search")
async def search(rayid: str, limit: int = Query(50, ge=1, le=1000), offset: int = Query(0, ge=0)):
    """RayID로 검색 (새로운 firewall_events 테이블 사용)"""
    try:
        con = get_db_connection()
        cur = con.cursor()

        # 새로운 테이블에서 검색
        cur.execute("""
            SELECT ray_id, datetime, action, client_ip, client_country, client_asn,
                   client_asn_description, client_request_host, client_request_method,
                   client_request_path, client_request_query, client_request_user_agent,
                   client_referer_host, client_referer_path, client_referer_query,
                   edge_response_status, origin_response_status, rule_id, description, 
                   source, kind, edge_colo_code
            FROM firewall_events
            WHERE ray_id = ?
            ORDER BY datetime DESC
            LIMIT ? OFFSET ?
        """, (rayid, limit, offset))

        rows = cur.fetchall()

        return {
            "count": len(rows),
            "results": [dict(r) for r in rows],
            "source": "firewall_events"
        }

    except Exception as e:
        logger.error(f"검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/search_by_ip")
async def search_by_ip(ip: str):
    """IP 주소로 검색"""
    try:
        con = get_db_connection()
        cur = con.cursor()

        cur.execute("""
            SELECT ray_id, datetime, action, client_ip, client_country, client_asn,
                   client_asn_description, client_request_host, client_request_method,
                   client_request_path, client_request_query, client_request_user_agent,
                   client_referer_host, client_referer_path, client_referer_query,
                   edge_response_status, origin_response_status, rule_id, description,
                   source, kind, edge_colo_code
            FROM firewall_events 
            WHERE client_ip = ?
            ORDER BY datetime DESC
            LIMIT 100
        """, (ip,))

        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"IP 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/search_by_ip_prefix")
async def search_by_ip_prefix(prefix: str):
    """IP 대역으로 검색"""
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute("""
            SELECT ray_id, datetime, action, client_ip, client_country, client_asn,
                   client_asn_description, client_request_host, client_request_method,
                   client_request_path, client_request_query, client_request_user_agent,
                   client_referer_host, client_referer_path, client_referer_query,
                   edge_response_status, origin_response_status, rule_id, description,
                   source, kind, edge_colo_code
            FROM firewall_events 
            WHERE client_ip LIKE ?
            ORDER BY datetime DESC
            LIMIT 100
        """, (prefix + '%',))

        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"IP 대역 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/search_by_action")
async def search_by_action(action: str, limit: int = Query(100, ge=1, le=1000)):
    """Action으로 검색 (challenge, block, allow, skip 등)"""
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute("""
            SELECT ray_id, datetime, action, client_ip, client_country, client_asn,
                   client_asn_description, client_request_host, client_request_method,
                   client_request_path, client_request_query, client_request_user_agent,
                   client_referer_host, client_referer_path, client_referer_query,
                   edge_response_status, origin_response_status, rule_id, description,
                   source, kind, edge_colo_code
            FROM firewall_events 
            WHERE action = ?
            ORDER BY datetime DESC
            LIMIT ?
        """, (action, limit))

        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"Action 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/search_by_country")
async def search_by_country(country: str, limit: int = Query(100, ge=1, le=1000)):
    """국가 코드로 검색"""
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute("""
            SELECT ray_id, datetime, action, client_ip, client_country, client_asn,
                   client_asn_description, client_request_host, client_request_method,
                   client_request_path, client_request_query, client_request_user_agent,
                   client_referer_host, client_referer_path, client_referer_query,
                   edge_response_status, origin_response_status, rule_id, description,
                   source, kind, edge_colo_code
            FROM firewall_events 
            WHERE client_country = ?
            ORDER BY datetime DESC
            LIMIT ?
        """, (country, limit))

        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"국가 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/search_by_date")
async def search_by_date(start: str, end: str, limit: int = Query(1000, ge=1, le=5000)):
    """날짜 범위로 검색"""
    try:
        # ISO 8601 형식으로 변환
        start = start.replace("T", " ")
        end = end.replace("T", " ")

        con = get_db_connection()
        cur = con.cursor()
        cur.execute("""
            SELECT ray_id, datetime, action, client_ip, client_country, client_asn,
                   client_asn_description, client_request_host, client_request_method,
                   client_request_path, client_request_query, client_request_user_agent,
                   client_referer_host, client_referer_path, client_referer_query,
                   edge_response_status, origin_response_status, rule_id, description,
                   source, kind, edge_colo_code
            FROM firewall_events
            WHERE datetime BETWEEN ? AND ?
            ORDER BY datetime DESC
            LIMIT ?
        """, (start, end, limit))

        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"날짜 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/export_csv")
async def export_csv(rayid: str):
    """RayID 검색 결과를 CSV로 내보내기"""
    try:
        con = get_db_connection()
        cur = con.cursor()

        # 새로운 테이블에서 검색
        cur.execute("""
            SELECT ray_id, datetime, action, client_ip, client_country, client_asn,
                   client_asn_description, client_request_host, client_request_method,
                   client_request_path, client_request_query, client_request_user_agent,
                   client_referer_host, client_referer_path, client_referer_query,
                   edge_response_status, origin_response_status, rule_id, description, 
                   source, kind, edge_colo_code
            FROM firewall_events
            WHERE ray_id = ?
        """, (rayid,))

        rows = cur.fetchall()

        output = io.StringIO()
        writer = csv.writer(output)

        # 헤더 작성
        writer.writerow([
            "ray_id", "datetime", "action", "client_ip", "client_country", "client_asn",
            "client_asn_description", "client_request_host", "client_request_method",
            "client_request_path", "client_request_query", "client_request_user_agent",
            "client_referer_host", "client_referer_path", "client_referer_query",
            "edge_response_status", "origin_response_status", "rule_id", "description",
            "source", "kind", "edge_colo_code"
        ])

        # 데이터 작성
        for row in rows:
            writer.writerow(list(row))

        output.seek(0)
        return StreamingResponse(
            io.BytesIO(output.getvalue().encode('utf-8')),
            media_type="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename=rayid_{rayid}.csv"}
        )

    except Exception as e:
        logger.error(f"CSV 내보내기 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/stats")
async def stats():
    """통계 정보 조회"""
    try:
        con = get_db_connection()
        cur = con.cursor()

        # 일별 통계 (새로운 테이블)
        cur.execute("""
            SELECT substr(datetime, 1, 10) as date, COUNT(*) as count
            FROM firewall_events
            GROUP BY date
            ORDER BY date DESC
            LIMIT 30
        """)
        daily = [dict(row) for row in cur.fetchall()]

        # Action별 통계
        cur.execute("""
            SELECT action, COUNT(*) as count
            FROM firewall_events
            GROUP BY action
            ORDER BY count DESC
        """)
        actions = [dict(row) for row in cur.fetchall()]

        # 상위 IP 주소
        cur.execute("""
            SELECT client_ip, COUNT(*) as count
            FROM firewall_events
            GROUP BY client_ip
            ORDER BY count DESC
            LIMIT 10
        """)
        top_ips = [dict(row) for row in cur.fetchall()]

        # 상위 국가
        cur.execute("""
            SELECT client_country, COUNT(*) as count
            FROM firewall_events
            WHERE client_country IS NOT NULL AND client_country != ''
            GROUP BY client_country
            ORDER BY count DESC
            LIMIT 10
        """)
        top_countries = [dict(row) for row in cur.fetchall()]

        # 상위 Rule ID
        cur.execute("""
            SELECT rule_id, description, COUNT(*) as count
            FROM firewall_events
            WHERE rule_id IS NOT NULL AND rule_id != ''
            GROUP BY rule_id, description
            ORDER BY count DESC
            LIMIT 10
        """)
        top_rules = [dict(row) for row in cur.fetchall()]

        return {
            "daily_counts": daily,
            "action_stats": actions,
            "top_ips": top_ips,
            "top_countries": top_countries,
            "top_rules": top_rules
        }

    except Exception as e:
        logger.error(f"통계 조회 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/cleanup_old")
async def cleanup_old(days: int = Query(30, ge=1, le=365)):
    """오래된 로그 삭제"""
    try:
        con = get_db_connection()
        cur = con.cursor()

        # 새로운 테이블에서 삭제
        cur.execute(
            "DELETE FROM firewall_events WHERE datetime < datetime('now', '-{} days')".format(
                days)
        )
        deleted_firewall = cur.rowcount

        con.commit()

        return {
            "deleted_firewall_events": deleted_firewall,
            "total_deleted": deleted_firewall
        }

    except Exception as e:
        logger.error(f"로그 삭제 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
