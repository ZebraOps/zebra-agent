import os

import psycopg2

DSN = os.environ["ZEBRA_DSN"]


def test_tables_exist():
    with psycopg2.connect(DSN) as c, c.cursor() as cur:
        cur.execute("select table_name from information_schema.tables where table_schema='public'")
        names = {r[0] for r in cur.fetchall()}
    for t in ("agent_model", "agent_llm_call", "agent_session", "agent_message"):
        assert t in names, f"缺表 {t}"
