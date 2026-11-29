-- Q2 (SPEC §6): intake funnel friction by step and referral source.
SET TimeZone='UTC';
SELECT i.step, r.referral_source,
       count(*) FILTER (WHERE i.event_type = 'abandoned')::FLOAT / NULLIF(count(*), 0) AS abandonment
FROM read_parquet('landing/intake_system/intake_event/batch_date=*/*.parquet') i
JOIN read_parquet('landing/intake_system/intake/batch_date=*/*.parquet') k ON k.intake_id = i.intake_id
LEFT JOIN read_parquet('landing/intake_system/referral/batch_date=*/*.parquet') r
  ON r.patient_id = k.patient_id
GROUP BY 1, 2 ORDER BY 3 DESC;
