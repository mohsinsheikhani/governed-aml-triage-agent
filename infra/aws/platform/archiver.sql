-- Read-only database user for the daily export Lambda. It logs in with an
-- IAM token (rds_iam), so no password is stored anywhere.
-- Run once as the master user, after the data is loaded.
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'archiver') THEN
    CREATE USER archiver;
  END IF;
END $$;
GRANT rds_iam TO archiver;
GRANT USAGE ON SCHEMA agent TO archiver;
GRANT SELECT ON agent.drafts TO archiver;
