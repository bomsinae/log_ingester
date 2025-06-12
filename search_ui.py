import streamlit as st
import sqlite3

st.set_page_config(page_title="RayID 검색", layout="centered")

st.title("🔍 RayID 로그 검색")

rayid = st.text_input("RayID를 입력하세요")

if rayid:
    try:
        con = sqlite3.connect("logs.db", check_same_thread=False)
        con.execute("PRAGMA journal_mode=WAL;")
        cur = con.cursor()

        cur.execute(
            "SELECT ray_id, ip, ts FROM ray_logs WHERE ray_id = ?", (rayid,))
        results = cur.fetchall()

        if results:
            st.success(f"{len(results)}건의 결과를 찾았습니다.")
            st.dataframe(results, use_container_width=True)
        else:
            st.warning("결과 없음.")

    except Exception as e:
        st.error(f"오류: {e}")
