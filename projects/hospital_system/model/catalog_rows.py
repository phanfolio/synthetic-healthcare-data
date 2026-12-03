"""Day-0 org construction (PLAN M3-1): facilities, departments, beds, workforce.

Everything here is reference/snapshot class: delivered on day 0 (and weekly
for snapshots per the catalog cadence, handled by the hooks).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from common.utilities.money import to_cents

UNIT_TYPE_BY_DEPT = {
    "Emergency": "ed",
    "ICU": "icu",
    "Stepdown": "stepdown",
    "General Medicine": "medsurg",
    "Cardiology": "telemetry",
    "Neurology": "medsurg",
    "Orthopedics": "medsurg",
    "Surgery": "periop",
}

BED_TYPE_BY_DEPT = {
    "Emergency": "ed",
    "ICU": "icu",
    "Stepdown": "stepdown",
    "General Medicine": "medsurg",
    "Cardiology": "telemetry",
    "Neurology": "medsurg",
    "Orthopedics": "medsurg",
    "Surgery": "periop",
}

SERVICE_LINE_BY_DEPT = {
    "Emergency": "HSRV_00000007",  # Emergency
    "ICU": "HSRV_00000006",  # Critical Care
    "Stepdown": "HSRV_00000001",  # Medicine
    "General Medicine": "HSRV_00000001",  # Medicine
    "Cardiology": "HSRV_00000003",  # Cardiovascular
    "Neurology": "HSRV_00000004",  # Neuro
    "Orthopedics": "HSRV_00000005",  # Ortho
    "Surgery": "HSRV_00000002",  # Surgery
}

SERVICE_LINES = [
    ("HSRV_00000001", "Medicine"),
    ("HSRV_00000002", "Surgery"),
    ("HSRV_00000003", "Cardiovascular"),
    ("HSRV_00000004", "Neuro"),
    ("HSRV_00000005", "Ortho"),
    ("HSRV_00000006", "Critical Care"),
    ("HSRV_00000007", "Emergency"),
]

#: patient class -> allowed bed types (rank 1 primary, 2+ overflow).
COMPATIBILITY = [
    ("icu", "icu", 1),
    ("icu", "stepdown", 2),
    ("stepdown", "stepdown", 1),
    ("stepdown", "medsurg", 2),
    ("medsurg", "medsurg", 1),
    ("medsurg", "telemetry", 2),
    ("medsurg", "stepdown", 3),
    ("telemetry", "telemetry", 1),
    ("telemetry", "medsurg", 2),
    ("ed_observation", "ed", 1),
    ("periop", "periop", 1),
    ("periop", "medsurg", 2),
]


#: US federal holidays (known in advance; drives arrival multipliers).
def _holidays() -> list[tuple[date, str]]:
    out: list[tuple[date, str]] = []
    for year in (2024, 2025, 2026, 2027):
        out += [
            (date(year, 1, 1), "New Year's Day"),
            (_nth_weekday(year, 1, 0, 3), "MLK Day"),
            (_nth_weekday(year, 2, 0, 3), "Presidents' Day"),
            (_last_weekday(year, 5, 0), "Memorial Day"),
            (date(year, 7, 4), "Independence Day"),
            (_nth_weekday(year, 9, 0, 1), "Labor Day"),
            (_nth_weekday(year, 11, 3, 4), "Thanksgiving"),
            (date(year, 12, 25), "Christmas Day"),
        ]
    return out


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    offset = (weekday - d.weekday()) % 7
    return d + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year, month + 1, 1) - timedelta(days=1)
    offset = (d.weekday() - weekday) % 7
    return d - timedelta(days=offset)


def build_day0_rows(
    config: dict[str, Any], day0: date | None = None
) -> dict[str, list[dict[str, Any]]]:
    """The complete day-0 organization from the model config.

    Snapshot-class rows carry ``source_created_at`` / ``source_updated_at``
    (landing contract): the hire instant (09:00 local) for employees, else
    the day-0 emission instant (08:00 local on ``day0``). Day 0 rows are
    unchanged since creation, so updated equals created.
    """
    rows: dict[str, list[dict[str, Any]]] = {}
    tz_name = config.get("home_timezone", "America/Chicago")
    tz = ZoneInfo(tz_name)
    day0 = day0 or date(2024, 12, 1)
    now = datetime(2024, 12, 1, 0, 0, tzinfo=UTC)
    day0_at = datetime.combine(day0, time(8), tzinfo=tz).astimezone(UTC)

    def _stamp(row: dict[str, Any], created: datetime | None = None) -> dict[str, Any]:
        # Never later than the day-0 emission instant (extraction cutoff is after it).
        created = min(created or day0_at, day0_at)
        row["source_created_at"] = created
        row["source_updated_at"] = created
        return row

    # -- org_system: facilities, service lines, departments, cost centers ----
    facilities: list[dict[str, Any]] = []
    departments: list[dict[str, Any]] = []
    beds: list[dict[str, Any]] = []
    cost_centers: list[dict[str, Any]] = []
    dept_specs = config["departments"]

    for f_idx, fac in enumerate(config["facilities"], start=1):
        facility_id = f"HFAC_{f_idx:08d}"
        n_dept_beds = sum(dept_specs[d]["mean_beds"] for d in fac["departments"])
        facilities.append(
            _stamp(
                {
                    "facility_id": facility_id,
                    "name": fac["name"],
                    "state": "IL",
                    "timezone": tz_name,
                    "licensed_beds": n_dept_beds,
                    "is_active": True,
                }
            )
        )
        for d_idx, dept_name in enumerate(fac["departments"], start=1):
            department_id = f"HDEP_{f_idx:02d}{d_idx:06d}"
            cost_center_id = f"HCST_{f_idx:02d}{d_idx:06d}"
            spec = dept_specs[dept_name]
            unit_type = UNIT_TYPE_BY_DEPT[dept_name]
            cost_centers.append(
                {
                    "cost_center_id": cost_center_id,
                    "name": f"{fac['name']} {dept_name}",
                    "parent_cost_center_id": f"HCST_{f_idx:08d}",
                }
            )
            departments.append(
                _stamp(
                    {
                        "department_id": department_id,
                        "facility_id": facility_id,
                        "service_line_id": SERVICE_LINE_BY_DEPT[dept_name],
                        "cost_center_id": cost_center_id,
                        "name": f"{fac['name']} {dept_name}",
                        "unit_type": unit_type,
                        "licensed_beds": spec["mean_beds"],
                    }
                )
            )
            n_beds = spec["mean_beds"]
            bed_type = BED_TYPE_BY_DEPT[dept_name]
            for b in range(1, n_beds + 1):
                isolation = b % 10 == 0  # every 10th bed isolation-capable
                beds.append(
                    _stamp(
                        {
                            "bed_id": f"HBED_{f_idx:02d}{d_idx:02d}{b:05d}",
                            "department_id": department_id,
                            "room_number": f"{100 + d_idx * 10 + b // 2:03d}",
                            "bed_type": bed_type,
                            "is_physical": True,
                            "is_licensed": True,
                            "isolation_capable": isolation,
                        }
                    )
                )
    # One root cost center per facility.
    for f_idx, fac in enumerate(config["facilities"], start=1):
        cost_centers.append(
            {
                "cost_center_id": f"HCST_{f_idx:08d}",
                "name": f"{fac['name']} root",
                "parent_cost_center_id": None,
            }
        )

    rows["facility"] = facilities
    rows["service_line"] = [
        {"service_line_id": sid, "name": name, "name_norm": name.lower().replace(" ", "_")}
        for sid, name in SERVICE_LINES
    ]
    rows["department"] = departments
    rows["cost_center"] = cost_centers
    rows["bed"] = beds

    # -- bed_management reference ------------------------------------------
    rows["bed_type_compatibility"] = [
        {
            "bed_type_compatibility_id": f"HBTC_{i + 1:08d}",
            "patient_class": patient_class,
            "bed_type": bed_type,
            "rank": rank,
        }
        for i, (patient_class, bed_type, rank) in enumerate(COMPATIBILITY)
    ]

    # -- workforce ---------------------------------------------------------
    rows["shift_template"] = [
        {
            "shift_template_id": "HSFT_00000001",
            "name": "Day 12h",
            "shift_type": "day",
            "role": "registered_nurse",
            "start_local": "07:00",
            "end_local": "19:00",
            "hours": 12.0,
        },
        {
            "shift_template_id": "HSFT_00000002",
            "name": "Night 12h",
            "shift_type": "night",
            "role": "registered_nurse",
            "start_local": "19:00",
            "end_local": "07:00",
            "hours": 12.0,
        },
        {
            "shift_template_id": "HSFT_00000003",
            "name": "EVS Day 8h",
            "shift_type": "day",
            "role": "evs",
            "start_local": "07:00",
            "end_local": "15:00",
            "hours": 8.0,
        },
    ]
    ratios = config["workforce"]["patients_per_rn"]
    rows["staffing_requirement"] = []
    idx = 0
    for unit_type, per_rn in ratios.items():
        for shift_type in ("day", "night"):
            idx += 1
            rows["staffing_requirement"].append(
                {
                    "staffing_requirement_id": f"HSTR_{idx:08d}",
                    "unit_type": unit_type,
                    "shift_type": shift_type,
                    "role": "registered_nurse",
                    "patients_per_staff": float(per_rn),
                    "min_staff": 1,
                }
            )

    employees: list[dict[str, Any]] = []
    qualifications: list[dict[str, Any]] = []
    config["workforce"]["wage_rates"]
    emp_idx = 0
    for dept in departments:
        unit_type = dept["unit_type"]
        n_beds = dept["licensed_beds"]
        per_rn = float(ratios[unit_type])
        n_rn = max(4, int(n_beds / per_rn * 2) + 2)  # 2 shifts of coverage + slack
        for k in range(n_rn):
            emp_idx += 1
            employee_id = f"HEMP_{emp_idx:08d}"
            employment_type = "float" if k % 7 == 6 else "staff"
            hire_date = date(2020, 1, 1) + timedelta(days=emp_idx * 3)
            employees.append(
                _stamp(
                    {
                        "employee_id": employee_id,
                        "name": f"Staff {emp_idx:05d}",
                        "role": "registered_nurse",
                        "home_department_id": dept["department_id"],
                        "employment_type": employment_type,
                        "fte": 1.0,
                        "hire_date": hire_date,
                        "term_date": None,
                    },
                    datetime.combine(hire_date, time(9), tzinfo=tz).astimezone(UTC),
                )
            )
            # Staff nurses are qualified for their home unit type; float pool
            # nurses pick up two adjacent competencies.
            quals = [unit_type]
            if employment_type == "float":
                quals.append("medsurg" if unit_type != "medsurg" else "telemetry")
            for qual in quals:
                qualifications.append(
                    _stamp(
                        {
                            "employee_qualification_id": f"HQUA_{emp_idx:08d}{qual[:2]}",
                            "employee_id": employee_id,
                            "unit_type": qual,
                        }
                    )
                )
    # EVS staff per facility.
    for f_idx in range(1, len(config["facilities"]) + 1):
        for _ in range(config["workforce"].get("evs_staff_per_facility", 4)):
            emp_idx += 1
            employee_id = f"HEMP_{emp_idx:08d}"
            employees.append(
                _stamp(
                    {
                        "employee_id": employee_id,
                        "name": f"EVS {emp_idx:05d}",
                        "role": "evs",
                        "home_department_id": f"HDEP_{f_idx:02d}000001",
                        "employment_type": "staff",
                        "fte": 1.0,
                        "hire_date": date(2020, 6, 1),
                        "term_date": None,
                    },
                    datetime.combine(date(2020, 6, 1), time(9), tzinfo=tz).astimezone(UTC),
                )
            )
    rows["employee"] = employees
    rows["employee_qualification"] = qualifications

    # -- finance reference --------------------------------------------------
    rows["department_budget"] = []
    idx = 0
    start = (
        date.fromisoformat(config["simulation"]["start_date"])
        if "simulation" in config
        else date(2024, 12, 1)
    )
    for dept in departments:
        per_bed = config["budget"]["monthly_labor_per_bed"]
        supplies = config["budget"]["monthly_supplies_per_bed"]
        for m in range(14):
            month = date(
                start.year + (start.month - 1 + m) // 12, (start.month - 1 + m) % 12 + 1, 1
            )
            idx += 1
            rows["department_budget"].append(
                {
                    "department_budget_id": f"HBDG_{idx:08d}",
                    "cost_center_id": dept["cost_center_id"],
                    "month": month,
                    "labor_budget": round(dept["licensed_beds"] * per_bed, 2),
                    "labor_budget_cents": to_cents(round(dept["licensed_beds"] * per_bed, 2)),
                    "supplies_budget": round(dept["licensed_beds"] * supplies, 2),
                    "supplies_budget_cents": to_cents(round(dept["licensed_beds"] * supplies, 2)),
                }
            )

    # -- reference: holidays -------------------------------------------------
    rows["holiday_calendar"] = [
        {"holiday_calendar_id": f"HHOL_{i + 1:08d}", "holiday_date": d, "name": name}
        for i, (d, name) in enumerate(_holidays())
    ]

    rows["_meta"] = {
        "employees": len(employees),
        "beds": len(beds),
        "departments": len(departments),
        "now": now,
    }
    return rows
