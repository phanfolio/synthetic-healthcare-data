-- H-Q1 (SPEC §12): throughput bottlenecks: boarding hours by department.
SET TimeZone='UTC';
WITH adm AS (
  SELECT encounter_id,
         min(occurred_at) AS admitted_at,
         any_value(to_department_id) AS dept
  FROM read_parquet('landing/adt_system/adt_event/batch_date=*/*.parquet')
  WHERE event_type = 'admitted' GROUP BY 1
), dec AS (
  SELECT encounter_id, min(occurred_at) AS decided_at
  FROM read_parquet('landing/adt_system/adt_event/batch_date=*/*.parquet')
  WHERE event_type = 'admit_decision'
  GROUP BY 1
)
SELECT adm.dept, date_diff('minute', dec.decided_at, adm.admitted_at) / 60.0 AS boarding_hours
FROM dec JOIN adm USING (encounter_id) WHERE adm.admitted_at > dec.decided_at;
