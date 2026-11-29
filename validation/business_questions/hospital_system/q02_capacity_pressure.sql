-- H-Q2 (SPEC §12): department-days above 0.95 staffed occupancy.
SET TimeZone='UTC';
SELECT department_id, shift_date,
       occupied_beds::FLOAT / NULLIF(staffed_beds, 0) AS occupancy
FROM read_parquet('landing/bed_management/capacity_snapshot/batch_date=*/*.parquet')
WHERE occupied_beds::FLOAT / NULLIF(staffed_beds, 0) > 0.95;
