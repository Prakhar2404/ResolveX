from contextlib import contextmanager
import ssl
from urllib.parse import urlparse, unquote
import mysql.connector
from mysql.connector import Error as MySQLError
import config


class _PgDictCursor:
    """Thin wrapper around pg8000 cursor to support dictionary=True like mysql.connector."""

    def __init__(self, cursor, dictionary=True):
        self._cur = cursor
        self._dict = dictionary

    def execute(self, query, params=None):
        return self._cur.execute(query, params or ())

    def _to_dict(self, row):
        if row is None or not self._dict or not self._cur.description:
            return row
        cols = [col[0] for col in self._cur.description]
        return dict(zip(cols, row))

    def fetchone(self):
        return self._to_dict(self._cur.fetchone())

    def fetchall(self):
        rows = self._cur.fetchall()
        if not self._dict or not self._cur.description:
            return rows
        cols = [col[0] for col in self._cur.description]
        return [dict(zip(cols, r)) for r in rows]

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        self._cur.close()


def _connect_postgres():
    import pg8000.dbapi

    parsed = urlparse(config.DATABASE_URL)
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE

    conn = pg8000.dbapi.connect(
        host=parsed.hostname,
        port=parsed.port or 5432,
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        database=(parsed.path or "/postgres").lstrip("/"),
        ssl_context=ssl_ctx,
    )
    cur = conn.cursor()
    cur.execute("SET search_path TO resolvex, public")
    cur.close()
    conn.commit()
    return conn


def get_connection():
    """Return an active Postgres (Supabase) or MySQL connection, or None on failure."""
    try:
        if config.DATABASE_URL:
            return _connect_postgres()
        conn = mysql.connector.connect(
            host=config.DB_HOST, user=config.DB_USER,
            password=config.DB_PASSWORD, database=config.DB_NAME,
        )
        return conn if conn.is_connected() else None
    except (MySQLError, Exception) as error:
        print("Database connection error:", error)
        return None


@contextmanager
def db_cursor(dictionary=True, commit=False):
    """Safely yield a DB cursor (MySQL or Supabase Postgres) and handle commit/rollback/cleanup."""
    conn = get_connection()
    if conn is None:
        raise ConnectionError("Database connection failed.")
    cursor = None
    try:
        if config.DATABASE_URL:
            cursor = _PgDictCursor(conn.cursor(), dictionary=dictionary)
        else:
            cursor = conn.cursor(dictionary=dictionary)
        yield cursor
        if commit:
            conn.commit()
    except Exception:
        if commit:
            conn.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()
        conn.close()


if __name__ == "__main__":
    conn = get_connection()
    if conn:
        print("ResolveX database connected successfully!")
        conn.close()
    else:
        print("Unable to connect to ResolveX database.")
