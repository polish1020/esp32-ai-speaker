"""Xiaodou's workspace-local, opt-in household notes. Run with python3 -I."""

from contextlib import closing
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from zoneinfo import ZoneInfo

HOME = Path("/var/lib/dsh-speaker/xiaodou")
ZONE = ZoneInfo("Asia/Shanghai")


def field(x, limit):
    if not isinstance(x, str) or not 0 < len(x.strip()) <= limit or not x.isprintable():
        raise ValueError("invalid field")
    return x.strip()


def notes(db, request, today):
    now = today.isoformat()
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA secure_delete=ON")
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT, who TEXT NOT NULL, topic TEXT NOT NULL,
        value TEXT NOT NULL, updated TEXT NOT NULL, until TEXT, UNIQUE(who,topic))""")
        db.execute("DELETE FROM notes WHERE until IS NOT NULL AND until<?", (now,))
        op = request.get("op")
        if op == "list":
            key = request.get("q", "")
            if key:
                key = field(key, 80)
            if not isinstance(key, str):
                raise ValueError
            rows = db.execute(
                """SELECT * FROM notes WHERE instr(lower(who||' '||topic||' '||value), lower(?))>0 ORDER BY id DESC""",
                (key,),
            )
            return {"records": [dict(r) for r in rows]}
        if op == "forget":
            i = request["id"]
            if type(i) is not int or i <= 0:
                raise ValueError
            n = db.execute("DELETE FROM notes WHERE id=?", (i,)).rowcount
            return {"deleted": n}
        if op != "put":
            raise ValueError
        who = field(request["who"], 32)
        topic = field(request["topic"], 64)
        value = field(request["value"], 400)
        if re.search(
            r"密码|口令码|验证码|密钥|身份证号|银行卡号|api[ _-]?key|(?:ark-|sk-)[a-z0-9-]{12,}",
            who + topic + value,
            re.I,
        ):
            return {"error": "请勿保存口令、密钥或身份及支付凭据"}
        until = request.get("until")
        if until is not None:
            end = date.fromisoformat(until)
            if end < today:
                return {"error": "已过期"}
            until = end.isoformat()
        old = db.execute(
            "SELECT id FROM notes WHERE who=? AND topic=?", (who, topic)
        ).fetchone()
        if old:
            db.execute("DELETE FROM notes WHERE id=?", (old["id"],))
        row = db.execute(
            "INSERT INTO notes(who,topic,value,updated,until) VALUES(?,?,?,?,?)",
            (who, topic, value, now, until),
        )
        return {
            "saved": True,
            "id": row.lastrowid,
            "replaced": bool(old),
            "until": until,
        }


def main():
    os.umask(0o077)
    folder = HOME / ".memory"
    if Path.cwd() != HOME or folder.resolve() != folder or not folder.is_dir():
        raise ValueError
    st = folder.stat()
    if st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise ValueError
    path = folder / "notes.sqlite3"
    if path.is_symlink():
        raise ValueError
    req = json.loads(sys.stdin.buffer.read(8192))
    with closing(sqlite3.connect(path, timeout=4)) as db:
        return notes(db, req, datetime.now(ZONE).date())


if __name__ == "__main__":
    try:
        result = main()
    except (
        ValueError,
        KeyError,
        AttributeError,
        TypeError,
        OverflowError,
        sqlite3.Error,
        OSError,
    ):
        result = {"error": "未完成，请检查请求字段、日期和小豆工作目录"}
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(int("error" in result))
