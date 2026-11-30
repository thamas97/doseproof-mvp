-- Performance indexes for hot run/step/verdict/conflict queries without altering the 6-table contract.
CREATE INDEX IF NOT EXISTS normalized_events_run_step
    ON normalized_events(run_id, json_extract(event_json, '$.sim_step'), source_id);

CREATE INDEX IF NOT EXISTS normalized_events_run_type_step
    ON normalized_events(run_id, json_extract(event_json, '$.event_type'), json_extract(event_json, '$.sim_step'));

CREATE INDEX IF NOT EXISTS normalized_events_run_source_time
    ON normalized_events(run_id, source_id, source_timestamp_utc);

CREATE INDEX IF NOT EXISTS verdicts_run_rule_recorded
    ON verdicts(run_id, rule_id, recorded_at_utc);

CREATE INDEX IF NOT EXISTS verdicts_pending_status
    ON verdicts(rule_id, status) WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS validation_errors_code_recorded
    ON validation_errors(code, recorded_at_utc);

CREATE INDEX IF NOT EXISTS source_health_run_source
    ON source_health(run_id, source_id);
