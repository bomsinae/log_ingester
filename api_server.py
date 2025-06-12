# api_server.py
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
import sqlite3
import io
import csv
from datetime import datetime

app = FastAPI()
templates = Jinja2Templates(directory="templates")

DB_PATH = "logs.db"


def get_db_connection():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL;")
    return con


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/search")
async def search(rayid: str, limit: int = 50, offset: int = 0):
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute("""
            SELECT ray_id, ip, ts FROM ray_logs
            WHERE ray_id = ?
            ORDER BY ts DESC
            LIMIT ? OFFSET ?
        """, (rayid, limit, offset))
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/search_by_ip")
async def search_by_ip(ip: str):
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute("SELECT ray_id, ip, ts FROM ray_logs WHERE ip = ?", (ip,))
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/search_by_ip_prefix")
async def search_by_ip_prefix(prefix: str):
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute(
            "SELECT ray_id, ip, ts FROM ray_logs WHERE ip LIKE ?", (prefix + '%',))
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/search_by_date")
async def search_by_date(start: str, end: str):
    try:
        start = start.replace("T", " ")
        end = end.replace("T", " ")
        con = get_db_connection()
        cur = con.cursor()
        cur.execute("""
            SELECT ray_id, ip, ts FROM ray_logs
            WHERE datetime(ts) BETWEEN ? AND ?
        """, (start, end))
        rows = cur.fetchall()
        return {"count": len(rows), "results": [dict(r) for r in rows]}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/export_csv")
async def export_csv(rayid: str):
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute(
            "SELECT ray_id, ip, ts FROM ray_logs WHERE ray_id = ?", (rayid,))
        rows = cur.fetchall()

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ray_id", "ip", "ts"])
        for row in rows:
            writer.writerow([row["ray_id"], row["ip"], row["ts"]])

        output.seek(0)
        return StreamingResponse(output, media_type="text/csv", headers={
            "Content-Disposition": f"attachment; filename=rayid_{rayid}.csv"
        })

    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/stats")
async def stats():
    try:
        con = get_db_connection()
        cur = con.cursor()

        cur.execute("""
            SELECT substr(ts, 1, 10) as date, COUNT(*) as count
            FROM ray_logs
            GROUP BY date
            ORDER BY date DESC
        """)
        daily = [dict(row) for row in cur.fetchall()]

        cur.execute("""
            SELECT ip, COUNT(*) as count
            FROM ray_logs
            GROUP BY ip
            ORDER BY count DESC
            LIMIT 10
        """)
        top_ips = [dict(row) for row in cur.fetchall()]

        return {"daily_counts": daily, "top_ips": top_ips}

    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/cleanup_old")
async def cleanup_old():
    try:
        con = get_db_connection()
        cur = con.cursor()
        cur.execute(
            "DELETE FROM ray_logs WHERE datetime(ts) < datetime('now', '-30 days')")
        deleted = cur.rowcount
        con.commit()
        return {"deleted_rows": deleted}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
