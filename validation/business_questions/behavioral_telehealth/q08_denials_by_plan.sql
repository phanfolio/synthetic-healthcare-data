-- Q8 (SPEC §6): first-pass denial rates by plan; pass = max/min >= 2x.
-- NOTE (2026-11-29): requires the `claim` entity table, which is MUST-debt
-- deferred with the owner's sign-off (claims ship as claim_event rows only,
-- without a claim->plan link). Until those tables land, run the honest
-- overall proxy that scripts/calibrate_telehealth.py reports:
-- first_pass_denial_rate = denied claims / (denied + paid) claims.
SET TimeZone='UTC';
WITH denied AS (
  SELECT c.plan_id,
         count(*) FILTER (WHERE ce.event_type = 'denied')::FLOAT
           / NULLIF(count(DISTINCT c.claim_id), 0) AS denial_rate
  FROM read_parquet('landing/revenue_system/claim/batch_date=*/*.parquet') c
  LEFT JOIN read_parquet('landing/revenue_system/claim_event/batch_date=*/*.parquet') ce
    USING (claim_id)
  WHERE c.plan_id IS NOT NULL
  GROUP BY 1
)
SELECT max(denial_rate) AS worst_plan, min(denial_rate) AS best_plan,
       max(denial_rate) / NULLIF(min(denial_rate), 0) AS spread FROM denied;
