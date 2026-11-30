"""Append-only audit log so owners can see who did what."""


def log(conn, user_id, action: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log(user_id, action, detail) VALUES(?,?,?)",
        (user_id, action, detail),
    )


def recent(conn, limit: int = 200):
    return conn.execute(
        "SELECT a.created_at, COALESCE(u.username, '-') AS username, a.action, a.detail "
        "FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
        "ORDER BY a.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
