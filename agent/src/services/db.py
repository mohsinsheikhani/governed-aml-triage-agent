"""The Postgres connection. Times are shown in the bank's time zone."""
import psycopg

from src.config import Settings


def connect():
    return psycopg.connect(Settings.DATABASE_URL, options="-c timezone=Asia/Dubai")
