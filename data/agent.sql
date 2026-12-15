-- The agent's own tables. Kept apart from `bank`, which load.py drops and rebuilds.
-- Safe to run again: nothing here drops or changes existing rows.

CREATE SCHEMA IF NOT EXISTS agent;

-- One row per draft. Earlier drafts are kept.
CREATE TABLE IF NOT EXISTS agent.drafts (
    draft_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    result jsonb NOT NULL,
    investigator_id text);   -- who ran it; also kept inside `result`

CREATE TABLE IF NOT EXISTS agent.case_notes (
    note_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id text NOT NULL,
    draft_id bigint REFERENCES agent.drafts,
    investigator_id text NOT NULL,
    text text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS agent.escalations (
    escalation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id text NOT NULL,
    draft_id bigint REFERENCES agent.drafts,
    investigator_id text NOT NULL,
    target_queue text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now());

-- Status: pending_approval, approved, rejected or expired.
CREATE TABLE IF NOT EXISTS agent.close_requests (
    request_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id text NOT NULL,
    draft_id bigint REFERENCES agent.drafts,
    investigator_id text NOT NULL,
    reason text NOT NULL,
    status text NOT NULL DEFAULT 'pending_approval',
    created_at timestamptz NOT NULL DEFAULT now(),
    approval_id text,
    approver_id text,
    comment text,
    decided_at timestamptz);

-- Every tool call, allowed or denied: the decision log.
CREATE TABLE IF NOT EXISTS agent.tool_calls (
    call_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id text NOT NULL,
    draft_id bigint REFERENCES agent.drafts,
    investigator_id text,
    tool text NOT NULL,
    tier text NOT NULL,
    outcome text NOT NULL,
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS agent.kill_switch_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action text NOT NULL CHECK (action IN ('off', 'on')),
    by_user text NOT NULL,
    reason text NOT NULL,
    at timestamptz NOT NULL DEFAULT now(),
    workflows jsonb,     -- the workflows signalled, with their state
    timings jsonb);      -- seconds from the start of the command to each step
