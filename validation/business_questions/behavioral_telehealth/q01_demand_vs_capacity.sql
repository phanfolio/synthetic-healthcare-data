-- Q1 (SPEC §6): state demand vs provider capacity mismatch.
-- Utilization = booked / published slots by provider home state.
SET TimeZone='UTC';
SELECT p.home_state AS state,
       count(*) FILTER (WHERE s.status = 'booked')::FLOAT
         / NULLIF(count(*) FILTER (WHERE s.status IN ('published', 'booked', 'released')), 0) AS utilization
FROM read_parquet('landing/scheduling_system/slot/batch_date=*/*.parquet') s
JOIN (SELECT provider_id, home_state FROM read_parquet('landing/credentialing_system/provider/batch_date=*/*.parquet')
      QUALIFY row_number() OVER (PARTITION BY provider_id ORDER BY source_updated_at DESC) = 1) p
  USING (provider_id)
GROUP BY 1 ORDER BY 2 DESC;
