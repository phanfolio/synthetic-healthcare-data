-- H-Q8 (SPEC §12): 30-day all-cause readmission rate by department.
SET TimeZone='UTC';
WITH stays AS (
  SELECT patient_id, encounter_id,
         min(occurred_at) FILTER (WHERE event_type = 'admitted') AS admitted_at,
         max(occurred_at) FILTER (WHERE event_type = 'discharged') AS discharged_at
  FROM read_parquet('landing/adt_system/adt_event/batch_date=*/*.parquet')
  GROUP BY 1, 2
  HAVING min(occurred_at) FILTER (WHERE event_type = 'admitted') IS NOT NULL
     AND max(occurred_at) FILTER (WHERE event_type = 'discharged') IS NOT NULL
)
SELECT count(DISTINCT s2.patient_id)::FLOAT
         / NULLIF(count(DISTINCT s1.patient_id), 0) AS readmit_30d
FROM stays s1
LEFT JOIN stays s2
  ON s1.patient_id = s2.patient_id
 AND s2.admitted_at > s1.discharged_at
 AND s2.admitted_at <= s1.discharged_at + INTERVAL 30 DAY;
