"""Daily export of the agent's decisions to the write-once bucket.

EventBridge Scheduler calls this at 00:15 Dubai time. It reads yesterday's rows
from agent.drafts and writes them to decisions/YYYY-MM-DD.jsonl. The bucket's
default Object Lock (compliance mode) and KMS key apply to the file.
To export a given day by hand, invoke with {"date": "2026-12-11"}.
"""
import datetime as dt
import json
import os
import ssl
from zoneinfo import ZoneInfo

import boto3
import pg8000.native

DUBAI = ZoneInfo("Asia/Dubai")
QUERY = """SELECT draft_id, alert_id, created_at, result FROM agent.drafts
           WHERE created_at >= :start AND created_at < :end ORDER BY draft_id"""


def handler(event, context):
    day = dt.date.fromisoformat(event["date"]) if event.get("date") else dt.datetime.now(DUBAI).date() - dt.timedelta(days=1)
    start = dt.datetime.combine(day, dt.time(), DUBAI)

    # IAM login: a 15-minute token instead of a stored password.
    host, user = os.environ["DB_HOST"], os.environ["DB_USER"]
    token = boto3.client("rds").generate_db_auth_token(host, 5432, user)
    tls = ssl.create_default_context(cafile=os.path.join(os.path.dirname(__file__), "rds-ca.pem"))
    conn = pg8000.native.Connection(user, host=host, database=os.environ["DB_NAME"], password=token, ssl_context=tls)
    try:
        rows = conn.run(QUERY, start=start, end=start + dt.timedelta(days=1))
    finally:
        conn.close()

    lines = [json.dumps({"draft_id": d, "alert_id": a, "created_at": c.isoformat(), "result": r},
                        ensure_ascii=False, sort_keys=True) for d, a, c, r in rows]
    key = f"decisions/{day}.jsonl"
    put = boto3.client("s3").put_object(
        Bucket=os.environ["BUCKET"], Key=key,
        Body="".join(line + "\n" for line in lines).encode(),
        ContentType="application/x-ndjson",
        ServerSideEncryption="aws:kms", SSEKMSKeyId=os.environ["KMS_KEY"],
        ChecksumAlgorithm="SHA256",
        IfNoneMatch="*",   # never replace a day that was already exported
    )
    return {"key": key, "rows": len(lines), "version_id": put["VersionId"]}
