# api_server.py
from fastapi import FastAPI, Request, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
import sqlite3
import io
import csv
from datetime import datetime, timedelta, UTC
from typing import Optional, List
import logging
import os
from pathlib import Path

from config import (
    LEGACY_DB_PATH,
    LOG_DB_DIR,
    LOG_DB_PREFIX,
    LOG_DB_RETENTION_DAYS,
    LOG_DB_ROTATE_DAILY,
    LOG_DB_PATH,
    STATE_DB_PATH,
)

from db_utils import (
    DbSettings,
    daily_db_path,
    list_existing_recent_db_paths,
    open_state_db,
    set_meta_once,
    should_delete_legacy,
)

# 로깅 설정
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Firewall Events Search API", version="2.0.0")
templates = Jinja2Templates(directory="templates")

settings = DbSettings(
    rotate_daily=LOG_DB_ROTATE_DAILY,
    retention_days=LOG_DB_RETENTION_DAYS,
    db_dir=LOG_DB_DIR,
    db_prefix=LOG_DB_PREFIX,
    legacy_db_path=LEGACY_DB_PATH,
    state_db_path=STATE_DB_PATH,
)

BASE_COLUMNS = [
    "ray_id",
    "datetime",
    "action",
    "client_ip",
    "client_country",
    "client_asn",
    "client_asn_description",
    "client_request_host",
    "client_request_method",
    "client_request_path",
    "client_request_query",
    "client_request_user_agent",
    "edge_response_status",
    "origin_response_status",
    "rule_id",
    "description",
]


def _normalize_iso_utc(ts: str) -> str:
    """입력된 날짜/시간을 DB에 저장된 ISO8601(UTC, Z) 문자열로 최대한 정규화."""
    s = (ts or "").strip()
    if not s:
        return s
    # datetime-local(YYYY-MM-DDTHH:MM) 형태를 UTC Z로 강제 변환할 수는 없으므로,
    # 최소한 문자열 비교가 가능한 형태로 맞춘다.
    s = s.replace(" ", "T")
    if s.endswith("Z"):
        return s
    # 초가 없으면 :00 추가
    if len(s) == 16:  # YYYY-MM-DDTHH:MM
        s = s + ":00"
    # timezone이 없으면 Z를 붙여 UTC로 간주
    if "+" not in s and "-" not in s[10:]:
        s = s + "Z"
    return s


def _readonly_db_uri(path: str) -> str:
    return Path(path).resolve().as_uri() + "?mode=ro"


def _attach_readonly_db(con: sqlite3.Connection, path: str, alias: str) -> bool:
    try:
        con.execute(f"ATTACH DATABASE ? AS {alias}", (_readonly_db_uri(path),))
        table_exists = con.execute(
            f"""
            SELECT 1
            FROM {alias}.sqlite_master
            WHERE type = 'table' AND name = 'firewall_events'
            LIMIT 1
            """
        ).fetchone() is not None

        if not table_exists:
            logger.warning("firewall_events 테이블이 없어 조회 대상에서 제외합니다: %s", path)
            con.execute(f"DETACH DATABASE {alias}")
            return False

        return True
    except sqlite3.OperationalError as e:
        logger.warning("DB attach 실패로 조회 대상에서 제외합니다: %s (%s)", path, e)
        return False


def _open_attached_connection(include_legacy: bool = True) -> tuple[sqlite3.Connection, list[str]]:
    """최근 DB들을 읽기 전용으로 ATTACH 한 연결과 alias 목록을 반환."""
    try:
        con = sqlite3.connect(
            ":memory:",
            check_same_thread=False,
            timeout=1.0,
            uri=True,
        )
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=1000;")
        con.execute("PRAGMA query_only=ON;")

        now_utc = datetime.now(UTC)
        aliases: list[str] = []

        if settings.rotate_daily:
            paths = list_existing_recent_db_paths(settings, now_utc)
            for idx, path in enumerate(paths):
                alias = f"d{idx}"
                if _attach_readonly_db(con, path, alias):
                    aliases.append(alias)
        else:
            # 단일 DB 모드
            path = LOG_DB_PATH
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            if _attach_readonly_db(con, path, "d0"):
                aliases.append("d0")

        # 레거시 DB가 존재하면 함께 조회(기본: 포함). 통계 같은 무거운 집계는 제외 가능.
        if include_legacy and settings.rotate_daily and os.path.exists(settings.legacy_db_path):
            legacy_paths = {str(Path(p).resolve()) for p in paths} if settings.rotate_daily else set()
            legacy_path = str(Path(settings.legacy_db_path).resolve())
            if legacy_path not in legacy_paths and _attach_readonly_db(con, settings.legacy_db_path, "legacy"):
                aliases.append("legacy")

            # 회전 전환 시점 기록(읽기 서버에서도 누락 방지)
            state_con = open_state_db(settings.state_db_path)
            try:
                set_meta_once(state_con, "migration_started_at_utc",
                              now_utc.isoformat().replace("+00:00", "Z"))
            finally:
                state_con.close()

        return con, aliases
    except Exception as e:
        logger.error(f"데이터베이스 연결/ATTACH 실패: {e}")
        raise HTTPException(status_code=500, detail="데이터베이스 연결 실패")


def _union_query(
    aliases: list[str],
    columns: list[str],
    where_sql: str,
    where_params: list,
    order_by: str,
    limit: int,
    offset: int = 0,
) -> tuple[str, list]:
    col_sql = ", ".join(columns)
    parts: list[str] = []
    params: list = []
    for alias in aliases:
        parts.append(
            f"SELECT {col_sql} FROM {alias}.firewall_events WHERE {where_sql}")
        params.extend(where_params)

    if not parts:
        return f"SELECT {col_sql} FROM (SELECT 1 WHERE 0)", []

    sql = " UNION ALL ".join(parts)
    sql = f"SELECT * FROM ({sql}) ORDER BY {order_by} LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    return sql, params


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    """메인 페이지"""
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/search")
async def search(rayid: str, limit: int = Query(50, ge=1, le=1000), offset: int = Query(0, ge=0)):
    """RayID로 검색 (새로운 firewall_events 테이블 사용)"""
    con = None
    try:
        con, aliases = _open_attached_connection()
        cur = con.cursor()

        sql, params = _union_query(
            aliases=aliases,
            columns=BASE_COLUMNS,
            where_sql="ray_id = ?",
            where_params=[rayid],
            order_by="datetime DESC",
            limit=limit,
            offset=offset,
        )
        cur.execute(sql, params)
        rows = cur.fetchall()

        return {"count": len(rows), "results": [dict(r) for r in rows], "source": "firewall_events"}

    except Exception as e:
        logger.error(f"검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if con:
            con.close()


@app.get("/search_by_ip")
async def search_by_ip(ip: str):
    """IP 주소로 검색"""
    con = None
    try:
        con, aliases = _open_attached_connection()
        cur = con.cursor()

        columns = [
            "ray_id",
            "datetime",
            "action",
            "client_ip",
            "client_country",
            "client_request_host",
            "edge_response_status",
            "rule_id",
            "description",
        ]
        sql, params = _union_query(
            aliases=aliases,
            columns=columns,
            where_sql="client_ip = ?",
            where_params=[ip],
            order_by="datetime DESC",
            limit=100,
            offset=0,
        )
        cur.execute(sql, params)
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"IP 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if con:
            con.close()


@app.get("/search_by_ip_prefix")
async def search_by_ip_prefix(prefix: str):
    """IP 대역으로 검색"""
    con = None
    try:
        con, aliases = _open_attached_connection()
        cur = con.cursor()

        columns = [
            "ray_id",
            "datetime",
            "action",
            "client_ip",
            "client_country",
            "client_request_host",
            "edge_response_status",
            "rule_id",
            "description",
        ]
        sql, params = _union_query(
            aliases=aliases,
            columns=columns,
            where_sql="client_ip LIKE ?",
            where_params=[prefix + "%"],
            order_by="datetime DESC",
            limit=50,
            offset=0,
        )
        cur.execute(sql, params)
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"IP 대역 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if con:
            con.close()


@app.get("/search_by_action")
async def search_by_action(action: str, limit: int = Query(50, ge=1, le=500)):
    """Action으로 검색 (challenge, block, allow, skip 등)"""
    con = None
    try:
        con, aliases = _open_attached_connection()
        cur = con.cursor()

        columns = [
            "ray_id",
            "datetime",
            "action",
            "client_ip",
            "client_country",
            "client_request_host",
            "edge_response_status",
            "rule_id",
            "description",
        ]
        sql, params = _union_query(
            aliases=aliases,
            columns=columns,
            where_sql="action = ?",
            where_params=[action],
            order_by="datetime DESC",
            limit=limit,
            offset=0,
        )
        cur.execute(sql, params)
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"Action 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if con:
            con.close()


@app.get("/search_by_country")
async def search_by_country(country: str, limit: int = Query(50, ge=1, le=500)):
    """국가 코드로 검색"""
    con = None
    try:
        con, aliases = _open_attached_connection()
        cur = con.cursor()

        columns = [
            "ray_id",
            "datetime",
            "action",
            "client_ip",
            "client_country",
            "client_request_host",
            "edge_response_status",
            "rule_id",
            "description",
        ]
        sql, params = _union_query(
            aliases=aliases,
            columns=columns,
            where_sql="client_country = ?",
            where_params=[country],
            order_by="datetime DESC",
            limit=limit,
            offset=0,
        )
        cur.execute(sql, params)
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"국가 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if con:
            con.close()


@app.get("/search_by_date")
async def search_by_date(start: str, end: str, limit: int = Query(100, ge=1, le=1000)):
    """날짜 범위로 검색"""
    con = None
    try:
        start_iso = _normalize_iso_utc(start)
        end_iso = _normalize_iso_utc(end)

        con, aliases = _open_attached_connection()
        cur = con.cursor()

        columns = [
            "ray_id",
            "datetime",
            "action",
            "client_ip",
            "client_country",
            "client_request_host",
            "edge_response_status",
            "rule_id",
            "description",
        ]
        sql, params = _union_query(
            aliases=aliases,
            columns=columns,
            where_sql="datetime BETWEEN ? AND ?",
            where_params=[start_iso, end_iso],
            order_by="datetime DESC",
            limit=limit,
            offset=0,
        )
        cur.execute(sql, params)
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}

    except Exception as e:
        logger.error(f"날짜 검색 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if con:
            con.close()


@app.get("/export_csv")
async def export_csv(rayid: str):
    """RayID 검색 결과를 CSV로 내보내기"""
    con = None
    try:
        con, aliases = _open_attached_connection()
        cur = con.cursor()

        sql, params = _union_query(
            aliases=aliases,
            columns=BASE_COLUMNS,
            where_sql="ray_id = ?",
            where_params=[rayid],
            order_by="datetime DESC",
            limit=100000,
            offset=0,
        )
        cur.execute(sql, params)
        rows = cur.fetchall()

        output = io.StringIO()
        writer = csv.writer(output)

        # 헤더 작성
        writer.writerow([
            "ray_id", "datetime", "action", "client_ip", "client_country", "client_asn",
            "client_asn_description", "client_request_host", "client_request_method",
            "client_request_path", "client_request_query", "client_request_user_agent",
            "edge_response_status", "origin_response_status", "rule_id", "description"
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
    finally:
        if con:
            con.close()


@app.get("/stats")
async def stats():
    """통계 정보 조회"""
    con = None
    try:
        # 통계는 레거시(대용량) DB를 제외하고 최근 일별 DB만 집계해 응답 속도를 확보
        con, aliases = _open_attached_connection(include_legacy=False)
        cur = con.cursor()

        # NOTE: 일부 집계(특히 rule_id/description)는 대용량에서 느릴 수 있어
        # 최근 데이터 샘플로 계산해 타임아웃을 방지한다.
        sample_limit = 200_000

        # 일별 통계
        daily_parts = []
        daily_params = []
        for alias in aliases:
            daily_parts.append(
                f"SELECT substr(datetime, 1, 10) as date, COUNT(*) as count FROM {alias}.firewall_events GROUP BY date"
            )
        if daily_parts:
            daily_sql = " UNION ALL ".join(daily_parts)
            daily_sql = (
                "SELECT date, SUM(count) as count FROM (" + daily_sql +
                ") GROUP BY date ORDER BY date DESC LIMIT 30"
            )
            cur.execute(daily_sql, daily_params)
            daily = [dict(row) for row in cur.fetchall()]
        else:
            daily = []

        # Action별 통계
        action_parts = []
        for alias in aliases:
            action_parts.append(
                f"SELECT action as action, COUNT(*) as count FROM {alias}.firewall_events GROUP BY action"
            )
        if action_parts:
            action_sql = " UNION ALL ".join(action_parts)
            action_sql = (
                "SELECT action, SUM(count) as count FROM (" +
                action_sql + ") GROUP BY action ORDER BY count DESC"
            )
            cur.execute(action_sql)
            actions = [dict(row) for row in cur.fetchall()]
        else:
            actions = []

        # 상위 IP
        ip_parts = []
        for alias in aliases:
            ip_parts.append(
                f"SELECT client_ip as client_ip, COUNT(*) as count FROM {alias}.firewall_events GROUP BY client_ip"
            )
        if ip_parts:
            ip_sql = " UNION ALL ".join(ip_parts)
            ip_sql = (
                "SELECT client_ip, SUM(count) as count FROM (" + ip_sql +
                ") GROUP BY client_ip ORDER BY count DESC LIMIT 10"
            )
            cur.execute(ip_sql)
            top_ips = [dict(row) for row in cur.fetchall()]
        else:
            top_ips = []

        # 상위 국가
        country_parts = []
        for alias in aliases:
            country_parts.append(
                f"SELECT client_country as client_country, COUNT(*) as count FROM {alias}.firewall_events WHERE client_country IS NOT NULL AND client_country != '' GROUP BY client_country"
            )
        if country_parts:
            country_sql = " UNION ALL ".join(country_parts)
            country_sql = (
                "SELECT client_country, SUM(count) as count FROM (" + country_sql +
                ") GROUP BY client_country ORDER BY count DESC LIMIT 10"
            )
            cur.execute(country_sql)
            top_countries = [dict(row) for row in cur.fetchall()]
        else:
            top_countries = []

        # 상위 Rule (최근 샘플 기반)
        rule_parts = []
        rule_params = []
        for alias in aliases:
            rule_parts.append(
                "SELECT rule_id, description, COUNT(*) as count FROM ("
                f"  SELECT rule_id, description FROM {alias}.firewall_events "
                "  WHERE rule_id IS NOT NULL AND rule_id != '' "
                "  ORDER BY datetime DESC LIMIT ?"
                ") GROUP BY rule_id, description"
            )
            rule_params.append(sample_limit)

        if rule_parts:
            rule_sql = " UNION ALL ".join(rule_parts)
            rule_sql = (
                "SELECT rule_id, description, SUM(count) as count FROM (" +
                rule_sql + ") "
                "GROUP BY rule_id, description ORDER BY count DESC LIMIT 10"
            )
            cur.execute(rule_sql, rule_params)
            top_rules = [dict(row) for row in cur.fetchall()]
        else:
            top_rules = []

        return {"daily_counts": daily, "action_stats": actions, "top_ips": top_ips, "top_countries": top_countries, "top_rules": top_rules}

    except Exception as e:
        logger.error(f"통계 조회 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if con:
            con.close()


@app.get("/cleanup_old")
async def cleanup_old(days: int = Query(30, ge=1, le=365)):
    """오래된 로그 삭제"""
    try:
        # 날짜별 DB 모드에서는 파일 삭제로 정리 (VACUUM 불필요)
        if not settings.rotate_daily:
            return {"deleted_db_files": 0, "deleted_legacy_db": False, "note": "단일 DB 모드에서는 파일 정리가 비활성화됨"}

        now_utc = datetime.now(UTC)
        # days 파라미터는 요청 기반 보관일수로 해석
        temp_settings = DbSettings(
            rotate_daily=True,
            retention_days=days,
            db_dir=settings.db_dir,
            db_prefix=settings.db_prefix,
            legacy_db_path=settings.legacy_db_path,
            state_db_path=settings.state_db_path,
        )

        from db_utils import cleanup_old_daily_db_files  # local import to avoid cycles

        deleted_files = cleanup_old_daily_db_files(temp_settings, now_utc)

        deleted_legacy = False
        if os.path.exists(settings.legacy_db_path):
            state_con = open_state_db(settings.state_db_path)
            try:
                # 전환 시점이 충분히 지났으면 레거시 삭제
                if should_delete_legacy(state_con, days, now_utc):
                    try:
                        os.remove(settings.legacy_db_path)
                        deleted_legacy = True
                    except FileNotFoundError:
                        deleted_legacy = False
            finally:
                state_con.close()

        return {"deleted_db_files": len(deleted_files), "deleted_legacy_db": deleted_legacy}

    except Exception as e:
        logger.error(f"로그 삭제 오류: {e}")
        raise HTTPException(status_code=500, detail=str(e))
