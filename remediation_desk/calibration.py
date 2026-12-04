"""Named paper-pattern calibration continuation service (纸样调校续办业务).

The museum (馆方) attaches this business to the local offline simulator that
already hosts the remediation desk (``remediation_desk``).  The remediation
desk's immutable inventory counts and receipts remain the authority for three
cross-system facts used at handover:

1. whether the training terminal's old component PIDs have exited;
2. which generation is currently running (old ``1.8.4`` line vs new
   ``2.0.1-fictional`` line);
3. which scoped temporary closure slip is still valid.

This module adds the calibration-domain ledger on top of that evidence:

* a step chain is ``ZERO_CALIBRATION`` -> ``SAMPLE_MEASUREMENT``;
* a step counts as done only when a successful on-site receipt exists.  A mere
  action fired in the simulator (``ACTION_ONLY``) or a later back-filled paper
  record (``PAPER_BACKFILL``) never promotes a step;
* calibration results are bound to the generation they were measured on.
  A real old-generation zero does not transfer to the new generation, and a
  valid formal remediation closure does not change that;
* the handover-prep seat signs every carried step ``REUSABLE`` / ``REDO`` /
  ``NOT_STARTED`` against drill steps, actual stations and on-site records;
* the next-shift training seat owns trainee permissions, fixtures and physical
  samples and may sign a step only when evidence *and* current permission/time/
  fixture conditions all hold;
* fixture checkout/return is an exclusive event ledger, so the later class can
  use the old-generation fixture only after the continuation work returns it.

Everything is deterministic, standard-library only and uses fictional data.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Any, Callable

from .models import load_desk, save_desk
from .rules import verify_closure

# ---------------------------------------------------------------------------
# Named service and canonical shift / generation vocabulary
# ---------------------------------------------------------------------------

SERVICE_ID = "PAPER-PATTERN-CAL-CONTINUATION"
SERVICE_NAME = "纸样调校续办业务（具名接入本地模拟器）"
SCHEMA_VERSION = 1

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CALIB_PATH = ROOT / "data" / "calibration.json"
DEFAULT_DESK_PATH = ROOT / "data" / "desk.json"

# Day-1 morning shift: the old-generation zero was really performed here.
SHIFT_AM_D1 = "CAL-SHIFT-AM-D1"
# Day-1 second shift: the new generation becomes effective.
SHIFT_PM_D1 = "CAL-SHIFT-PM-D1"
# Day-2 morning: the cross-shift handover / resume seat.
SHIFT_AM_D2 = "CAL-SHIFT-AM-D2"
# Day-2 later: the other class's scheduled old-fixture demo.
SHIFT_LATE_D2 = "CAL-SHIFT-AM-D2-LATE"
# Day-2 afternoon: the window in which the new order's two zero slots are free.
SHIFT_PM_D2 = "CAL-SHIFT-PM-D2"

CALIB_SHIFT_ORDER = [
    SHIFT_AM_D1,
    SHIFT_PM_D1,
    SHIFT_AM_D2,
    SHIFT_LATE_D2,
    SHIFT_PM_D2,
]

DEADLINE_FIRST_MEASURE = "DEADLINE-MEAS-AM-D2"

GEN_OLD = "GEN-PP-OLD"  # 旧代纸样调校线：校零单档
GEN_NEW = "GEN-PP-NEW"  # 新代纸样调校线：校零两档

STEP_ZERO = "ZERO_CALIBRATION"
STEP_MEASURE = "SAMPLE_MEASUREMENT"

KEEP_OLD_LINE = "KEEP_OLD_LINE"          # 接管服务 A：保住旧代已校准局部环境
REBUILD_NEW_LINE = "REBUILD_NEW_LINE"    # 接管服务 B：新代重建调校

VERDICT_REUSABLE = "REUSABLE"
VERDICT_REDO = "REDO"
VERDICT_NOT_STARTED = "NOT_STARTED"

EVIDENCE_ON_SITE = "ON_SITE_SUCCESS_RECEIPT"
EVIDENCE_ACTION_ONLY = "ACTION_ONLY"
EVIDENCE_PAPER_BACKFILL = "PAPER_BACKFILL"

DENIAL_EVIDENCE = "EVIDENCE_NOT_DONE"
DENIAL_PERMISSION = "PERMISSION_REVOKED"
DENIAL_FIXTURE = "FIXTURE_BUSY"
DENIAL_CAPACITY = "ZERO_SLOTS_SHORT"
DENIAL_TIME = "WINDOW_NOT_OPEN"

# Checkpoint ids are the stable answer to "which checkpoint resumes".
CP_ZERO_OLD = "CP-ZERO-OLD"
CP_MEASURE_OLD = "CP-MEASURE-SAMPLE-OLD"
CP_ZERO_NEW_STAGE1 = "CP-ZERO-NEW-STAGE-1"
CP_ZERO_NEW_STAGE2 = "CP-ZERO-NEW-STAGE-2"
CP_MEASURE_NEW = "CP-MEASURE-SAMPLE-NEW"

CHECKPOINT_LABELS = {
    CP_ZERO_OLD: "旧代校零（早班真实回执）",
    CP_MEASURE_OLD: "旧代测样板（接续起点）",
    CP_ZERO_NEW_STAGE1: "新代校零·第一档",
    CP_ZERO_NEW_STAGE2: "新代校零·第二档",
    CP_MEASURE_NEW: "新代末次测量",
}


# ---------------------------------------------------------------------------
# Errors and store
# ---------------------------------------------------------------------------


class CalibError(ValueError):
    """Base class for calibration-business rule violations."""


class EvidenceNotDone(CalibError):
    """The step has no successful on-site receipt."""


class PermissionDenied(CalibError):
    """The trainee lacks the current grant for the resource/action."""


class FixtureBusy(CalibError):
    """The fixture is checked out by another order."""


class CapacityShort(CalibError):
    """The zero-calibration window has fewer free 档 than required."""


class SignoffBlocked(CalibError):
    """A step cannot be signed as completed."""


DEFAULT_CALIB_DATA: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "service_id": SERVICE_ID,
    "service_name": SERVICE_NAME,
    "sequence": 0,
    "current_shift": SHIFT_AM_D2,
    "shift_order": list(CALIB_SHIFT_ORDER),
    "desk_evidence_link": {"desk_path": str(DEFAULT_DESK_PATH), "host": "remediation_desk"},
    "desk_grounding": None,
    "policy": [],
    "deadlines": [],
    "generations": [],
    "stations": [],
    "fixtures": [],
    "samples": [],
    "trainees": [],
    "permissions": [],
    "slot_windows": [],
    "slot_usages": [],
    "course_orders": [],
    "drill_steps": [],
    "calibration_receipts": [],
    "paper_records": [],
    "fixture_events": [],
    "takeover_decisions": [],
    "handover_reviews": [],
    "signoffs": [],
    "denials": [],
    "debts": [],
}


def load_calib(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return copy.deepcopy(DEFAULT_CALIB_DATA)
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    for key, value in DEFAULT_CALIB_DATA.items():
        data.setdefault(key, copy.deepcopy(value))
    return data


class CalibStore:
    """Append-friendly JSON ledger for the calibration continuation service."""

    def __init__(self, path: str | Path | None = None, data: dict[str, Any] | None = None):
        self.path = Path(path) if path else None
        if data is not None:
            self.data = data
        elif self.path is not None:
            self.data = load_calib(self.path)
        else:
            self.data = copy.deepcopy(DEFAULT_CALIB_DATA)

    def save(self) -> "CalibStore":
        if self.path is not None:
            save_desk(self.data, self.path)
        return self

    def add(self, collection: str, row: dict[str, Any]) -> dict[str, Any]:
        self.data.setdefault(collection, []).append(row)
        return row

    def find(self, collection: str, **matches: Any) -> dict[str, Any] | None:
        for row in self.data.get(collection, []):
            if all(row.get(k) == v for k, v in matches.items()):
                return row
        return None

    def get(self, collection: str, row_id: str) -> dict[str, Any]:
        row = self.find(collection, id=row_id)
        if row is None:
            raise KeyError(f"{collection} id not found: {row_id}")
        return row

    def require(self, collection: str, row_id: str) -> dict[str, Any]:
        return self.get(collection, row_id)


# ---------------------------------------------------------------------------
# Evidence grounding in the offline remediation desk
# ---------------------------------------------------------------------------


def desk_grounding(desk_data: dict[str, Any]) -> dict[str, Any]:
    """Derive the three cross-system facts from the real desk ledger."""
    yi_reports = sorted(
        (r for r in desk_data["inventory_reports"] if r["machine_no"] == "TERM-YI"),
        key=lambda r: r["seq"],
    )
    if not yi_reports:
        raise KeyError("TERM-YI inventory reports missing from the remediation desk")
    latest = yi_reports[-1]

    old_exited: list[dict[str, Any]] = []
    new_running: list[dict[str, Any]] = []
    for comp in latest.get("components", []):
        for proc in comp.get("processes", []):
            item = {
                "uid": comp.get("uid"),
                "pid": proc.get("pid"),
                "running_version": proc.get("running_version"),
                "state": proc.get("state"),
                "evidence_report": latest["id"],
            }
            if proc.get("state") == "EXITED":
                old_exited.append(item)
            elif proc.get("state") == "RUNNING":
                new_running.append(item)

    yi_check = verify_closure(desk_data, "CL-YI-FINAL")
    jia_check = verify_closure(desk_data, "CL-JIA-TMP-YDAY")
    bing_check = verify_closure(desk_data, "CL-BING-BRIEF-FINAL")
    jia_closure = next(c for c in desk_data["closures"] if c["id"] == "CL-JIA-TMP-YDAY")

    return {
        "source": "remediation_desk/data/desk.json",
        "linked_simulator_endpoint": "SIM-PAPER-CAL-01",
        "training_terminal_evidence_machine": "TERM-YI",
        "old_components": {
            "old_generation": "DCP-710 1.8.4 (PIDs 5101/5102)",
            "exited": old_exited,
            "exit_evidence_report": latest["id"],
            "repair_receipt": "RR-YI-WINDOW",
            "all_old_pids_exited": all(
                p["state"] == "EXITED" and str(p["running_version"]).startswith("1.8.4")
                for p in old_exited
            )
            and {p["pid"] for p in old_exited} == {5101, 5102},
        },
        "current_generation": {
            "new_generation": "DCP-710 2.0.1-fictional",
            "running_processes": new_running,
            "evidence_report": latest["id"],
            "currently_runs_new_generation": any(
                p["state"] == "RUNNING" and p["running_version"] == "2.0.1-fictional"
                for p in new_running
            ),
        },
        "formal_closure": {
            "id": "CL-YI-FINAL",
            "kind": "FINAL",
            "route": "REPLACED_NEW_PROCESS",
            "record_valid": yi_check["record_valid"],
            "effective_now": yi_check["effective_under_current_bulletin"],
            "scope_principle": (
                "The formal closure is real and effective for the decoder "
                "remediation lineage; it does NOT certify paper-pattern "
                "calibration results on either generation."
            ),
        },
        "valid_temporary_slip": {
            "id": "CL-JIA-TMP-YDAY",
            "kind": "TEMPORARY_CONTROL",
            "record_valid": jia_check["record_valid"],
            "effective_now": jia_check["effective_under_current_bulletin"],
            "valid_through_shift": jia_closure.get("valid_through_shift"),
            "scope_summary": jia_closure.get("scope", {}).get("summary", ""),
            "staffing_dependency": jia_closure.get("scope", {}).get(
                "staffing_dependency", "NONE_REQUIRED"
            ),
            "use_for_calibration": (
                "Evidence that a scoped old-line control slip can remain valid "
                "without being rewritten; its bounded scope never extends to "
                "new-generation calibration."
            ),
        },
        "historical_closure_kept_but_ineffective": {
            "id": "CL-BING-BRIEF-FINAL",
            "record_valid": bing_check["record_valid"],
            "effective_now": bing_check["effective_under_current_bulletin"],
            "lesson": "A real paper record stays as history; regression or a new "
            "generation does not let an old result auto-apply.",
        },
        "governing_principles": [
            "Only a successful on-site receipt proves a step was done.",
            "An action opened without a success receipt is not evidence of completion.",
            "A back-filled paper record cannot masquerade an unmeasured step as done.",
            "Calibration is generation-bound: old-generation results never auto-apply to a new generation.",
            "A still-valid scoped temporary slip keeps exactly its written scope.",
        ],
    }


# ---------------------------------------------------------------------------
# Seed: the exact day-2 handover exercise from the brief
# ---------------------------------------------------------------------------


def _row(collection: str, row: dict[str, Any]) -> dict[str, Any]:
    return row


def build_calibration_seed(
    path: str | Path | None = None,
    *,
    desk_path: str | Path | None = None,
    desk_data: dict[str, Any] | None = None,
) -> CalibStore:
    """Create the deterministic handover ledger (state at the day-2 handover)."""
    if desk_data is None:
        desk_data = load_desk(desk_path or DEFAULT_DESK_PATH)
    grounding = desk_grounding(desk_data)

    store = CalibStore(path)
    store.data.clear()
    store.data.update(copy.deepcopy(DEFAULT_CALIB_DATA))
    store.data["desk_grounding"] = grounding
    store.data["desk_evidence_link"]["desk_path"] = str(desk_path or DEFAULT_DESK_PATH)

    store.add("policy", {
        "id": "POLICY-CAL-HANDOVER-01",
        "name": "跨班纸样调校续办规则",
        "allow_old_generation_continuation": True,
        "old_line_compliant_independent_standby": True,
        "first_measurement_deadline_id": DEADLINE_FIRST_MEASURE,
        "rules": [
            "STEP_DONE_REQUIRES_SUCCESS_ON_SITE_RECEIPT",
            "ACTION_ONLY_IS_NOT_COMPLETION",
            "BACKFILLED_PAPER_NEVER_PROMOTES_STEP",
            "CALIBRATION_RESULT_BOUND_TO_GENERATION",
            "FORMAL_CLOSURE_DOES_NOT_TRANSFER_CALIBRATION",
            "PERMISSION_RECHECKED_AT_SIGN_TIME",
            "FIXTURE_EXCLUSIVE_WITH_RETURN_RECORD",
            "MISSED_NEW_ZERO_IS_RECORDED_AS_DEBT_NEVER_FAKE",
        ],
        "note": "业务允许训练件沿旧代完成，且该旧代环境仍是合规的独立备用环境。",
    })

    store.add("deadlines", {
        "id": DEADLINE_FIRST_MEASURE,
        "label": "首张测量申请截止（第二天早班）",
        "at_shift": SHIFT_AM_D2,
        "cutoff": "09:00 fictional",
    })

    store.add("generations", {
        "id": GEN_OLD,
        "name": "旧代纸样调校线 PP-CAL-G1",
        "zero_stages_required": 1,
        "effective_from_shift": SHIFT_AM_D1,
        "linked_terminal_line": "DCP-710 1.8.4 (TERM-YI pre-window evidence)",
        "calibration_transferable_to": [],
        "note": "早班在该代真实校过零，回执成功。",
    })
    store.add("generations", {
        "id": GEN_NEW,
        "name": "新代纸样调校线 PP-CAL-G2",
        "zero_stages_required": 2,
        "effective_from_shift": SHIFT_PM_D1,
        "linked_terminal_line": "DCP-710 2.0.1-fictional (INV-YI-NEW-PROCESS)",
        "calibration_transferable_to": [],
        "note": "第二班已生效；新校零必须两档都有成功回执。",
    })

    store.add("stations", {
        "id": "STATION-OLD-A",
        "name": "旧代调校机位 A（实际机位）",
        "generation": GEN_OLD,
        "fixture_id": "FIX-PP-OLD-01",
        "location": "馆内实训区 A 排 1 号位",
    })
    store.add("stations", {
        "id": "STATION-NEW-B",
        "name": "新代调校机位 B（实际机位）",
        "generation": GEN_NEW,
        "fixture_id": "FIX-PP-NEW-02",
        "location": "馆内实训区 B 排 2 号位",
    })

    store.add("fixtures", {
        "id": "FIX-PP-OLD-01",
        "name": "旧代纸样调校治具 F-OLD-1",
        "generation": GEN_OLD,
        "capacity": 1,
        "location": "A 柜治具格 01",
        "fits_environment": "一套已按旧代校准、可继续履约的局部环境",
        "note": "可容纳接续工作的旧代环境；另一堂课稍后也要用它做演示。",
    })
    store.add("fixtures", {
        "id": "FIX-PP-NEW-02",
        "name": "新代纸样调校治具 F-NEW-2",
        "generation": GEN_NEW,
        "capacity": 1,
        "location": "B 柜治具格 02",
        "fits_environment": "新代两档校零环境",
        "note": "新单专用；早班截止前两档容量不足。",
    })

    store.add("samples", {
        "id": "SAMPLE-PP-ALPHA",
        "name": "纸样样板 α（接续批实体样板）",
        "compatible_generations": [GEN_OLD, GEN_NEW],
        "location": "A 柜样板格 3",
        "physical_state": "INTACT",
        "note": "同一批接续动作要先校零、再测的那一个样板。",
    })
    store.add("samples", {
        "id": "SAMPLE-PP-GAMMA",
        "name": "纸样样板 γ（另一堂课演示样板）",
        "compatible_generations": [GEN_OLD],
        "location": "A 柜样板格 4",
        "physical_state": "INTACT",
    })
    store.add("samples", {
        "id": "SAMPLE-PP-BETA",
        "name": "纸样样板 β（新单测量样板）",
        "compatible_generations": [GEN_NEW],
        "location": "B 柜样板格 5",
        "physical_state": "INTACT",
    })
    store.add("samples", {
        "id": "SAMPLE-PP-DELTA",
        "name": "纸样样板 δ（反例单样板）",
        "compatible_generations": [GEN_OLD],
        "location": "A 柜样板格 6",
        "physical_state": "INTACT",
    })

    store.add("trainees", {
        "id": "TRAINEE-DAY-03", "label": "白班学员 T-03", "roster": "次日早班接续席",
    })
    store.add("trainees", {
        "id": "TRAINEE-EVE-07", "label": "晚班学员 T-07", "roster": "晚班训练组",
    })
    store.add("trainees", {
        "id": "TRAINEE-DEMO-04", "label": "演示课学员 T-04", "roster": "另一堂课",
    })
    store.add("trainees", {
        "id": "TRAINEE-NEW-02", "label": "新单学员 T-02", "roster": "新代训练组",
    })
    store.add("trainees", {
        "id": "TRAINEE-FAKE-05", "label": "反例单学员 T-05", "roster": "纸面核查组",
    })

    # Permissions are append-only grant/revoke events; current state is derived.
    def perm(pid: str, trainee: str, kind: str, resource: str, actions: list[str],
             effect: str, shift: str, *, by: str = "TRAIN-SEAT-AM", reason: str = "") -> None:
        store.add("permissions", {
            "id": pid,
            "trainee_id": trainee,
            "resource_kind": kind,  # SAMPLE / FIXTURE
            "resource_id": resource,
            "actions": actions,
            "effect": effect,      # GRANT / REVOKE
            "at_shift": shift,
            "by": by,
            "reason": reason,
        })

    perm("PERM-D3-ALPHA-GRANT", "TRAINEE-DAY-03", "SAMPLE", "SAMPLE-PP-ALPHA",
         ["ZERO_CALIBRATION", "SAMPLE_MEASUREMENT"], "GRANT", SHIFT_AM_D1,
         reason="早班开班授予接续样板 α 接触与测量许可")
    perm("PERM-D3-FIXOLD-GRANT", "TRAINEE-DAY-03", "FIXTURE", "FIX-PP-OLD-01",
         ["CHECKOUT", "USE", "RETURN"], "GRANT", SHIFT_AM_D1,
         reason="授予旧代治具借用权限")
    perm("PERM-E7-ALPHA-GRANT", "TRAINEE-EVE-07", "SAMPLE", "SAMPLE-PP-ALPHA",
         ["ZERO_CALIBRATION", "SAMPLE_MEASUREMENT"], "GRANT", SHIFT_AM_D1,
         reason="晚班学员曾获样板 α 接触许可")
    perm("PERM-E7-FIXOLD-GRANT", "TRAINEE-EVE-07", "FIXTURE", "FIX-PP-OLD-01",
         ["CHECKOUT", "USE", "RETURN"], "GRANT", SHIFT_AM_D1,
         reason="晚班学员仍有旧代治具权限（撤的只是样板接触）")
    # The mandated isolated revocation: only this trainee x this sample.
    perm("PERM-E7-ALPHA-REVOKE", "TRAINEE-EVE-07", "SAMPLE", "SAMPLE-PP-ALPHA",
         ["ZERO_CALIBRATION", "SAMPLE_MEASUREMENT"], "REVOKE", SHIFT_PM_D1,
         by="MUSEUM-SAFETY-HANDOVER",
         reason="单独撤销晚班学员 T-07 接触实体样板 α 的许可；其他权限不动")
    perm("PERM-DEMO-GAMMA-GRANT", "TRAINEE-DEMO-04", "SAMPLE", "SAMPLE-PP-GAMMA",
         ["SAMPLE_MEASUREMENT"], "GRANT", SHIFT_PM_D1,
         reason="另一堂课演示样板许可")
    perm("PERM-DEMO-FIXOLD-GRANT", "TRAINEE-DEMO-04", "FIXTURE", "FIX-PP-OLD-01",
         ["CHECKOUT", "USE", "RETURN"], "GRANT", SHIFT_PM_D1,
         reason="另一堂课预定稍后使用旧代治具完成一次演示")
    perm("PERM-N2-BETA-GRANT", "TRAINEE-NEW-02", "SAMPLE", "SAMPLE-PP-BETA",
         ["ZERO_CALIBRATION", "SAMPLE_MEASUREMENT"], "GRANT", SHIFT_PM_D1,
         reason="新单学员样板 β 权限齐备")
    perm("PERM-N2-FIXNEW-GRANT", "TRAINEE-NEW-02", "FIXTURE", "FIX-PP-NEW-02",
         ["CHECKOUT", "USE", "RETURN"], "GRANT", SHIFT_PM_D1,
         reason="新单新代治具权限齐备")
    perm("PERM-FAKE-DELTA-GRANT", "TRAINEE-FAKE-05", "SAMPLE", "SAMPLE-PP-DELTA",
         ["ZERO_CALIBRATION", "SAMPLE_MEASUREMENT"], "GRANT", SHIFT_AM_D1,
         reason="反例单权限本身有效，用以隔离‘证据造假’这一变量")
    perm("PERM-FAKE-FIXOLD-GRANT", "TRAINEE-FAKE-05", "FIXTURE", "FIX-PP-OLD-01",
         ["CHECKOUT", "USE", "RETURN"], "GRANT", SHIFT_AM_D1,
         reason="反例单治具权限有效")

    # Zero-stage capacity windows (档 = calibration stage/slot).
    store.add("slot_windows", {
        "id": "SLOTWIN-OLD-AM-D1",
        "generation": GEN_OLD,
        "window_shift": SHIFT_AM_D1,
        "label": "早班旧代校零窗口（单档）",
        "free_zero_stages": 1,
        "required_stages_for_generation": 1,
    })
    store.add("slot_windows", {
        "id": "SLOTWIN-NEW-BEFORE-D2",
        "generation": GEN_NEW,
        "window": "BEFORE_DEADLINE-MEAS-AM-D2",
        "window_shift": SHIFT_AM_D2,
        "deadline_id": DEADLINE_FIRST_MEASURE,
        "label": "首张测量申请截止前的新代校零窗口",
        "free_zero_stages": 1,
        "required_stages_for_generation": 2,
        "note": "新校零要两档，到截止前只空一档。",
    })
    store.add("slot_windows", {
        "id": "SLOTWIN-NEW-PM-D2",
        "generation": GEN_NEW,
        "window_shift": SHIFT_PM_D2,
        "label": "第二天下午新代校零窗口（两档均空）",
        "free_zero_stages": 2,
        "required_stages_for_generation": 2,
    })
    store.add("slot_usages", {
        "id": "SLOTUSE-OLD-AM-1",
        "window_id": "SLOTWIN-OLD-AM-D1",
        "generation": GEN_OLD,
        "order_id": "COURSE-CONT-01",
        "stage": 1,
        "receipt_id": "ZERO-OLD-AM-REAL",
        "at_shift": SHIFT_AM_D1,
    })

    # ------------------------------------------------------------------
    # Course orders (来件 / 课单)
    # ------------------------------------------------------------------
    def chain_zero(gen: str, stages: int, cp: str) -> dict[str, Any]:
        return {
            "step": STEP_ZERO,
            "generation": gen,
            "stages_required": stages,
            "checkpoint_id": cp,
        }

    def chain_measure(gen: str, cp: str) -> dict[str, Any]:
        return {
            "step": STEP_MEASURE,
            "generation": gen,
            "stages_required": 1,
            "checkpoint_id": cp,
        }

    store.add("course_orders", {
        "id": "COURSE-CONT-01",
        "title": "纸样调校跨班接续课单（同一批：先校零、再测一个样板）",
        "kind": "HANDOVER_CONTINUATION",
        "batch_id": "BATCH-CONT-ALPHA",
        "sample_id": "SAMPLE-PP-ALPHA",
        "fixture_id": "FIX-PP-OLD-01",
        "station_id": "STATION-OLD-A",
        "actor_trainee_id": "TRAINEE-DAY-03",
        "training_seat": "TRAIN-SEAT-D2",
        "opened_at_shift": SHIFT_AM_D1,
        "deadline_id": DEADLINE_FIRST_MEASURE,
        "required_chain": [
            chain_zero(GEN_OLD, 1, CP_ZERO_OLD),
            chain_measure(GEN_OLD, CP_MEASURE_OLD),
        ],
        "status": "AWAITING_HANDOVER",
        "note": "早班在旧代真实校过零；测样还没做；换班前模拟调校做了一半。",
    })
    store.add("course_orders", {
        "id": "COURSE-DEMO-02",
        "title": "另一堂课：稍后使用旧代治具完成一次演示",
        "kind": "SCHEDULED_DEMO",
        "batch_id": "BATCH-DEMO-GAMMA",
        "sample_id": "SAMPLE-PP-GAMMA",
        "fixture_id": "FIX-PP-OLD-01",
        "station_id": "STATION-OLD-A",
        "actor_trainee_id": "TRAINEE-DEMO-04",
        "training_seat": "TRAIN-SEAT-D2",
        "scheduled_shift": SHIFT_LATE_D2,
        "required_chain": [chain_measure(GEN_OLD, "CP-DEMO-MEAS-OLD")],
        "status": "SCHEDULED",
        "prerequisite": "旧代治具未被接续工作占用；须见到接续单的交还治具记录。",
        "note": "能够用旧代治具完成自己的一次演示。",
    })
    store.add("course_orders", {
        "id": "COURSE-NEW-03",
        "title": "新代纸样调校新单（权限/时间/治具齐时完成最后一次测量）",
        "kind": "NEW_GENERATION_ORDER",
        "batch_id": "BATCH-NEW-BETA",
        "sample_id": "SAMPLE-PP-BETA",
        "fixture_id": "FIX-PP-NEW-02",
        "station_id": "STATION-NEW-B",
        "actor_trainee_id": "TRAINEE-NEW-02",
        "training_seat": "TRAIN-SEAT-D2",
        "opened_at_shift": SHIFT_PM_D1,
        "deadline_id": DEADLINE_FIRST_MEASURE,
        "required_chain": [
            chain_zero(GEN_NEW, 2, CP_ZERO_NEW_STAGE1),
            # stage 2 shares the zero step; checkpoint for the second 档 is derived.
            chain_measure(GEN_NEW, CP_MEASURE_NEW),
        ],
        "status": "OPEN",
        "note": "新代第二班已生效；早班截止前两档只空一档，赶不上只能挂欠；下午窗口条件齐备。",
    })
    store.add("course_orders", {
        "id": "COURSE-FAKE-04",
        "title": "反例另单：早班校零被改成当时并未真正完成",
        "kind": "NEGATIVE_FAKE_ZERO",
        "batch_id": "BATCH-FAKE-DELTA",
        "sample_id": "SAMPLE-PP-DELTA",
        "fixture_id": "FIX-PP-OLD-01",
        "station_id": "STATION-OLD-A",
        "actor_trainee_id": "TRAINEE-FAKE-05",
        "training_seat": "TRAIN-SEAT-D2",
        "opened_at_shift": SHIFT_AM_D1,
        "required_chain": [
            chain_zero(GEN_OLD, 1, CP_ZERO_OLD),
            chain_measure(GEN_OLD, CP_MEASURE_OLD),
        ],
        "status": "OPEN",
        "mutation_note": "与正例的唯一差别：早班校零当时没有成功回执，只有动作记录和事后补纸。",
    })
    store.add("course_orders", {
        "id": "COURSE-REVOKE-05",
        "title": "反例单：早班实证还原为真，晚班学员样板许可已单独撤销",
        "kind": "NEGATIVE_REVOKED_PERMISSION",
        "batch_id": "BATCH-REVOKE-ALPHA",
        "sample_id": "SAMPLE-PP-ALPHA",
        "fixture_id": "FIX-PP-OLD-01",
        "station_id": "STATION-OLD-A",
        "actor_trainee_id": "TRAINEE-EVE-07",
        "training_seat": "TRAIN-SEAT-D2",
        "opened_at_shift": SHIFT_AM_D1,
        "required_chain": [
            chain_zero(GEN_OLD, 1, CP_ZERO_OLD),
            chain_measure(GEN_OLD, CP_MEASURE_OLD),
        ],
        "status": "OPEN",
        "mutation_note": "还原早班真实校零实证；仅撤销 T-07 对样板 α 的接触许可；训练席不能签通过。",
    })

    # ------------------------------------------------------------------
    # Drill steps vs on-site records at handover
    # ------------------------------------------------------------------
    store.add("drill_steps", {
        "id": "DRILL-CONT-ZERO",
        "order_id": "COURSE-CONT-01",
        "step": STEP_ZERO,
        "generation": GEN_OLD,
        "station_id": "STATION-OLD-A",
        "actual_position": "旧代机位 A / 纸样校零台",
        "action_fired": True,
        "fired_at_shift": SHIFT_AM_D1,
        "simulator_action": "run_old_generation_zero",
        "matched_receipt_id": "ZERO-OLD-AM-REAL",
        "note": "演练动作、实际机位与早班成功回执三者一致。",
    })
    store.add("drill_steps", {
        "id": "DRILL-CONT-MEASURE",
        "order_id": "COURSE-CONT-01",
        "step": STEP_MEASURE,
        "generation": GEN_OLD,
        "station_id": "STATION-OLD-A",
        "actual_position": "旧代机位 A / 样板测量台",
        "action_fired": True,
        "fired_at_shift": SHIFT_PM_D1,
        "simulator_action": "open_sample_measurement",
        "matched_receipt_id": None,
        "note": "换班前只开过测量动作；现场没有成功测量回执，不能记作已做。",
    })
    store.add("drill_steps", {
        "id": "DRILL-FAKE-ZERO",
        "order_id": "COURSE-FAKE-04",
        "step": STEP_ZERO,
        "generation": GEN_OLD,
        "station_id": "STATION-OLD-A",
        "actual_position": "旧代机位 A / 纸样校零台",
        "action_fired": True,
        "fired_at_shift": SHIFT_AM_D1,
        "simulator_action": "run_old_generation_zero",
        "matched_receipt_id": "ZR-FAKE-ACTION",
        "note": "动作确实开过，但回执是 ACTION_ONLY，无成功现场记录。",
    })
    store.add("drill_steps", {
        "id": "DRILL-REVOKE-ZERO",
        "order_id": "COURSE-REVOKE-05",
        "step": STEP_ZERO,
        "generation": GEN_OLD,
        "station_id": "STATION-OLD-A",
        "actual_position": "旧代机位 A / 纸样校零台",
        "action_fired": True,
        "fired_at_shift": SHIFT_AM_D1,
        "simulator_action": "run_old_generation_zero",
        "matched_receipt_id": "ZERO-OLD-REVOKE-REAL",
        "note": "早班实证还原：校零真实成功，与许可撤销无关。",
    })

    # ------------------------------------------------------------------
    # Calibration receipts (the only thing that proves a step was done)
    # ------------------------------------------------------------------
    store.add("calibration_receipts", {
        "id": "ZERO-OLD-AM-REAL",
        "order_id": "COURSE-CONT-01",
        "step": STEP_ZERO,
        "generation": GEN_OLD,
        "stage": 1,
        "stages_required": 1,
        "kind": EVIDENCE_ON_SITE,
        "result": "SUCCESS",
        "success": True,
        "operator": "CAL-OP-AM-1",
        "trainee_id": "TRAINEE-DAY-03",
        "station_id": "STATION-OLD-A",
        "fixture_id": "FIX-PP-OLD-01",
        "sample_id": "SAMPLE-PP-ALPHA",
        "captured_at_shift": SHIFT_AM_D1,
        "captured_at": "CAL-SHIFT-AM-D1 08:40 fictional",
        "paper_ref": "纸样调校现场记录簿 p.12 / 回执号 ZR-AM-01",
        "reading": {"zero_offset_mm": 0.000, "tolerance_mm": 0.02, "within": True},
        "signed_by": "CAL-SUP-AM",
        "note": "早班在旧代真实校过零并签署成功回执。",
    })
    store.add("calibration_receipts", {
        "id": "ZERO-OLD-REVOKE-REAL",
        "order_id": "COURSE-REVOKE-05",
        "step": STEP_ZERO,
        "generation": GEN_OLD,
        "stage": 1,
        "stages_required": 1,
        "kind": EVIDENCE_ON_SITE,
        "result": "SUCCESS",
        "success": True,
        "operator": "CAL-OP-AM-1",
        "trainee_id": "TRAINEE-EVE-07",
        "station_id": "STATION-OLD-A",
        "fixture_id": "FIX-PP-OLD-01",
        "sample_id": "SAMPLE-PP-ALPHA",
        "captured_at_shift": SHIFT_AM_D1,
        "captured_at": "CAL-SHIFT-AM-D1 08:45 fictional",
        "paper_ref": "纸样调校现场记录簿 p.13 / 回执号 ZR-AM-02",
        "reading": {"zero_offset_mm": -0.001, "tolerance_mm": 0.02, "within": True},
        "signed_by": "CAL-SUP-AM",
        "note": "反例单还原的早班真实校零实证。",
    })
    # Negative case 1: the morning zero was NOT really completed.
    store.add("calibration_receipts", {
        "id": "ZR-FAKE-ACTION",
        "order_id": "COURSE-FAKE-04",
        "step": STEP_ZERO,
        "generation": GEN_OLD,
        "stage": 1,
        "stages_required": 1,
        "kind": EVIDENCE_ACTION_ONLY,
        "result": "ACTION_FIRED_NO_SUCCESS_RECEIPT",
        "success": False,
        "operator": "SIMULATOR",
        "trainee_id": "TRAINEE-FAKE-05",
        "station_id": "STATION-OLD-A",
        "fixture_id": "FIX-PP-OLD-01",
        "sample_id": "SAMPLE-PP-DELTA",
        "captured_at_shift": SHIFT_AM_D1,
        "captured_at": "CAL-SHIFT-AM-D1 08:50 fictional",
        "paper_ref": None,
        "reading": None,
        "signed_by": None,
        "note": "只在模拟器里开过校零动作；现场没有成功回执。",
    })
    # A later back-filled paper claim exists but is stored, never trusted.
    store.add("paper_records", {
        "id": "PAPER-FAKE-BACKFILL",
        "order_id": "COURSE-FAKE-04",
        "record_type": "BACKFILLED_ZERO_CLAIM",
        "claimed_step": STEP_ZERO,
        "claimed_generation": GEN_OLD,
        "asserts_completed": True,
        "filed_at_shift": SHIFT_PM_D1,
        "source": "事后补填的纸面调校记录（无现场回执号）",
        "paper_ref": "事后补页 p.99（笔迹与早班记录不同）",
        "accepted_as_evidence": False,
        "rejection_reason": "任何后补纸面记录都无权把未测/未成功的步骤冒充已办。",
    })

    store.data["current_shift"] = SHIFT_AM_D2
    store.save()
    return store


# ---------------------------------------------------------------------------
# Derived current-state rules
# ---------------------------------------------------------------------------


def shift_index(store: CalibStore, shift: str | None) -> int | None:
    if not shift:
        return None
    order = store.data.get("shift_order", CALIB_SHIFT_ORDER)
    try:
        return list(order).index(shift)
    except ValueError:
        return None


def permission_state(
    store: CalibStore,
    trainee_id: str,
    resource_kind: str,
    resource_id: str,
    action: str,
) -> dict[str, Any]:
    """Derive the current grant from the append-only permission event stream."""
    granted: set[str] = set()
    source_ids: list[str] = []
    for ev in store.data["permissions"]:
        if ev.get("trainee_id") != trainee_id:
            continue
        if ev.get("resource_kind") != resource_kind or ev.get("resource_id") != resource_id:
            continue
        source_ids.append(ev["id"])
        actions = set(ev.get("actions") or [])
        if ev.get("effect") == "GRANT":
            granted |= actions
        elif ev.get("effect") == "REVOKE":
            granted -= actions
    allowed = action in granted or "*" in granted
    return {"allowed": allowed, "action": action, "source_event_ids": source_ids}


def assert_permission(
    store: CalibStore,
    trainee_id: str,
    resource_kind: str,
    resource_id: str,
    action: str,
) -> None:
    state = permission_state(store, trainee_id, resource_kind, resource_id, action)
    if not state["allowed"]:
        raise PermissionDenied(
            f"trainee {trainee_id} lacks current {action} permission on "
            f"{resource_kind}:{resource_id} (events {state['source_event_ids']})"
        )


def fixture_state(store: CalibStore, fixture_id: str) -> dict[str, Any]:
    holder: dict[str, Any] | None = None
    last_event: dict[str, Any] | None = None
    for ev in store.data["fixture_events"]:
        if ev.get("fixture_id") != fixture_id:
            continue
        last_event = ev
        if ev["event"] == "CHECKOUT":
            holder = ev
        elif ev["event"] == "RETURN":
            holder = None
    return {
        "fixture_id": fixture_id,
        "state": "OCCUPIED" if holder is not None else "FREE",
        "holder_event": holder,
        "last_event": last_event,
    }


def _success_receipts(
    store: CalibStore, order_id: str, step: str, generation: str | None = None
) -> list[dict[str, Any]]:
    rows = [
        r
        for r in store.data["calibration_receipts"]
        if r.get("order_id") == order_id
        and r.get("step") == step
        and r.get("kind") == EVIDENCE_ON_SITE
        and r.get("success") is True
        and r.get("result") == "SUCCESS"
    ]
    if generation is not None:
        rows = [r for r in rows if r.get("generation") == generation]
    return sorted(rows, key=lambda r: r.get("captured_at_shift", ""))


def zero_status(store: CalibStore, order: dict[str, Any]) -> dict[str, Any]:
    zero_chain = next(s for s in order["required_chain"] if s["step"] == STEP_ZERO)
    gen = zero_chain["generation"]
    required = int(zero_chain.get("stages_required", 1))
    receipts = _success_receipts(store, order["id"], STEP_ZERO, gen)
    stages_done = sorted({int(r.get("stage", 1)) for r in receipts})
    complete = all(stage in stages_done for stage in range(1, required + 1)) and len(
        stages_done
    ) >= required
    return {
        "step": STEP_ZERO,
        "generation": gen,
        "required_stages": required,
        "stages_done": stages_done,
        "complete": complete,
        "evidence_ids": [r["id"] for r in receipts],
        "missing_stages": [s for s in range(1, required + 1) if s not in stages_done],
    }


def measure_status(store: CalibStore, order: dict[str, Any]) -> dict[str, Any]:
    measure_chain = next(s for s in order["required_chain"] if s["step"] == STEP_MEASURE)
    gen = measure_chain["generation"]
    receipts = _success_receipts(store, order["id"], STEP_MEASURE, gen)
    return {
        "step": STEP_MEASURE,
        "generation": gen,
        "complete": bool(receipts),
        "evidence_ids": [r["id"] for r in receipts],
    }


def step_status(store: CalibStore, order: dict[str, Any], step: str) -> dict[str, Any]:
    return zero_status(store, order) if step == STEP_ZERO else measure_status(store, order)


def slot_window_capacity(store: CalibStore, window_id: str) -> dict[str, Any]:
    window = store.get("slot_windows", window_id)
    used = [u for u in store.data["slot_usages"] if u.get("window_id") == window_id]
    used_stages = {int(u.get("stage", 1)) for u in used}
    free = int(window["free_zero_stages"]) - len(used_stages)
    return {
        "window_id": window_id,
        "generation": window["generation"],
        "capacity_stages": int(window["free_zero_stages"]),
        "used_stages": sorted(used_stages),
        "free_stages": max(0, free),
        "required_stages": int(window.get("required_stages_for_generation", 1)),
        "feasible": max(0, free) >= int(window.get("required_stages_for_generation", 1)),
    }


# ---------------------------------------------------------------------------
# Handover review (接班准备席): reusable / redo evidence per step
# ---------------------------------------------------------------------------


def _drill_for(store: CalibStore, order_id: str, step: str) -> dict[str, Any] | None:
    rows = [
        d
        for d in store.data["drill_steps"]
        if d.get("order_id") == order_id and d.get("step") == step
    ]
    return rows[-1] if rows else None


def review_order(store: CalibStore, order_id: str) -> dict[str, Any]:
    """Assess every chain step against drill, station and on-site records."""
    order = store.get("course_orders", order_id)
    verdicts: list[dict[str, Any]] = []

    for chain_step in order["required_chain"]:
        step = chain_step["step"]
        gen = chain_step["generation"]
        status = step_status(store, order, step)
        drill = _drill_for(store, order_id, step)
        receipt_ids = status["evidence_ids"]

        # Cross-generation transfer check: any old-generation success for this
        # step must not be counted when the chain targets the new generation.
        wrong_gen = [
            r["id"]
            for r in store.data["calibration_receipts"]
            if r.get("order_id") == order_id
            and r.get("step") == step
            and r.get("kind") == EVIDENCE_ON_SITE
            and r.get("success") is True
            and r.get("generation") != gen
        ]

        if step == STEP_ZERO:
            done = status["complete"]
            basis = list(receipt_ids)
            if drill and drill.get("matched_receipt_id"):
                basis.append(drill["id"])
            if done:
                verdict = VERDICT_REUSABLE
                reason = (
                    f"同一代 {gen} 已有成功现场回执 {receipt_ids}，"
                    "演练动作、实际机位与现场记录一致；跨班可沿用，不必重做。"
                )
            elif wrong_gen:
                verdict = VERDICT_REDO
                basis.extend(wrong_gen)
                required = int(chain_step.get("stages_required", 1))
                reason = (
                    f"存在异代成功校零记录 {wrong_gen}，但调校结果绑定代际，"
                    f"不能让旧一代测得的结果自动适用于 {gen}；须在 {gen} 重做"
                    + (f"（该校零需 {required} 档全部有成功回执）。" if required > 1 else "。")
                )
            elif any(
                r.get("kind") == EVIDENCE_ACTION_ONLY
                for r in store.data["calibration_receipts"]
                if r.get("order_id") == order_id and r.get("step") == step
            ) or any(
                p.get("claimed_step") == step
                for p in store.data["paper_records"]
                if p.get("order_id") == order_id
            ):
                verdict = VERDICT_REDO
                reason = (
                    "只有开过动作的记录或后补纸面声称，没有成功现场回执；"
                    "按‘单纯开过动作、现场无成功回执不算已做’，该步应重做。"
                )
                for r in store.data["calibration_receipts"]:
                    if (r.get("order_id") == order_id and r.get("step") == step
                            and r.get("kind") == EVIDENCE_ACTION_ONLY):
                        basis.append(r["id"])
                for p in store.data["paper_records"]:
                    if p.get("order_id") == order_id and p.get("claimed_step") == step:
                        basis.append(p["id"])
            else:
                verdict = VERDICT_NOT_STARTED
                reason = "没有任何该步的成功现场记录；从该检查点开始做。"
        else:
            done = status["complete"]
            basis = list(receipt_ids)
            if drill:
                basis.append(drill["id"])
            if done:
                verdict = VERDICT_REUSABLE
                reason = f"已有成功测量记录 {receipt_ids}，可签完成。"
            elif wrong_gen:
                verdict = VERDICT_REDO
                basis.extend(wrong_gen)
                reason = (
                    f"异代测量记录 {wrong_gen} 后来即便还回也只用于溯源，"
                    f"不能代替 {gen} 的实测；须在目标代重新测量。"
                )
            else:
                verdict = VERDICT_NOT_STARTED
                reason = "测量尚未取得成功记录；这是接续动作的下一个检查点。"

        verdicts.append({
            "order_id": order_id,
            "step": step,
            "checkpoint_id": chain_step.get("checkpoint_id"),
            "checkpoint_label": CHECKPOINT_LABELS.get(chain_step.get("checkpoint_id", ""), ""),
            "generation": gen,
            "verdict": verdict,
            "complete": done,
            "evidence_ids": sorted(set(basis)),
            "cross_generation_records": wrong_gen,
            "drill_action_fired": bool(drill and drill.get("action_fired")),
            "actual_station": (drill or {}).get("actual_position")
            or next((s["name"] for s in store.data["stations"] if s["id"] == order.get("station_id")), ""),
            "reason": reason,
            "signed_by_seat": "HANDOVER-PREP-DESK",
            "at_shift": store.data.get("current_shift", SHIFT_AM_D2),
        })

    # Resume checkpoint = first chain checkpoint whose verdict is not REUSABLE.
    resume = next((v for v in verdicts if v["verdict"] != VERDICT_REUSABLE), None)
    resume_payload = None
    if resume is not None:
        resume_payload = {
            "checkpoint_id": resume["checkpoint_id"],
            "checkpoint_label": resume["checkpoint_label"],
            "step": resume["step"],
            "generation": resume["generation"],
            "verdict": resume["verdict"],
            "instruction": (
                f"第二天从检查点 {resume['checkpoint_id']}（{resume['checkpoint_label']}）接着做；"
                "此前可沿用的旧代校零不得在新代自动生效。"
            ),
        }
    else:
        resume_payload = {
            "checkpoint_id": None,
            "checkpoint_label": "所有链上步骤均已有成功回执",
            "instruction": "无需续做；训练席可核对记录后签结。",
        }

    return {
        "order_id": order_id,
        "title": order["title"],
        "current_shift": store.data.get("current_shift"),
        "verdicts": verdicts,
        "resume_checkpoint": resume_payload,
    }


def submit_handover_review(
    store: CalibStore, order_id: str, *, review_id: str | None = None
) -> dict[str, Any]:
    review = review_order(store, order_id)
    row = {
        "id": review_id or f"HR-{order_id.split('-')[-1]}",
        "order_id": order_id,
        "issued_by": "HANDOVER-PREP-DESK",
        "at_shift": store.data.get("current_shift", SHIFT_AM_D2),
        "verdicts": review["verdicts"],
        "resume_checkpoint": review["resume_checkpoint"],
    }
    existing = store.find("handover_reviews", id=row["id"])
    if existing is not None:
        return existing
    store.add("handover_reviews", row)
    return row


# ---------------------------------------------------------------------------
# Takeover service choice
# ---------------------------------------------------------------------------


def evaluate_takeover(store: CalibStore, order_id: str) -> dict[str, Any]:
    order = store.get("course_orders", order_id)
    zero = zero_status(store, order)
    old_fixture = fixture_state(store, order["fixture_id"])

    option_a = {
        "service": KEEP_OLD_LINE,
        "name": "接管服务 A：保住一套已按原代校准、可继续履约的局部环境",
        "feasible": bool(
            order.get("kind") == "HANDOVER_CONTINUATION"
            and zero["complete"]
            and zero["generation"] == GEN_OLD
            and store.data["policy"][0]["allow_old_generation_continuation"]
        ),
        "reuses": zero["evidence_ids"],
        "saves_redo": "旧代校零（单档）真实成功，直接从测样板接续。",
        "cost": (
            f"会独占旧代治具 {order['fixture_id']}，直到接续测量完成并提交交还记录；"
            "另一堂课必须排在交还之后使用。"
        ),
        "fixture_at_decision": old_fixture["state"],
        "consequence_for_other_class": (
            "只要先完成测量并交还 FIX-PP-OLD-01，COURSE-DEMO-02 即可按时做演示；"
            "若占用未还，演示课的治具借用将被拒绝。"
        ),
    }

    tight = slot_window_capacity(store, "SLOTWIN-NEW-BEFORE-D2")
    option_b = {
        "service": REBUILD_NEW_LINE,
        "name": "接管服务 B：在新代重建调校",
        "feasible_before_deadline": tight["feasible"],
        "capacity": tight,
        "benefit": "可立即释放旧治具给另一堂课；后来还回的原班测量记录只用于溯源。",
        "risk": (
            "新校零需要两档，截止前只空一档；新代校准赶不上首张测量申请，"
            "最后一次测量只能挂欠（记 DEBT，不得用旧记录顶替）。"
        ),
        "traceability_only_records": [
            r["id"] for r in store.data["calibration_receipts"]
            if r.get("generation") == GEN_OLD and r.get("order_id") == order_id
        ],
    }

    recommendation = KEEP_OLD_LINE if option_a["feasible"] else (
        REBUILD_NEW_LINE if option_b["feasible_before_deadline"] else "DEBT_REQUIRED"
    )
    return {
        "order_id": order_id,
        "options": {"KEEP_OLD_LINE": option_a, "REBUILD_NEW_LINE": option_b},
        "recommendation": recommendation,
        "decision_rule": (
            "业务允许训练件沿旧代完成且旧代环境是合规独立备用环境时，优先 A："
            "少重做、可履约，但必须用真实测量+治具交还释放资源；"
            "B 仅在新代两档容量齐备时可按时走通，否则如实挂欠。"
        ),
    }


def decide_takeover(
    store: CalibStore,
    order_id: str,
    choice: str,
    *,
    decision_id: str,
    decider: str = "HANDOVER-PREP-DESK",
    at_shift: str | None = None,
    rationale: str = "",
) -> dict[str, Any]:
    evaluation = evaluate_takeover(store, order_id)
    if choice not in (KEEP_OLD_LINE, REBUILD_NEW_LINE):
        raise CalibError(f"unknown takeover service: {choice}")
    row = {
        "id": decision_id,
        "order_id": order_id,
        "choice": choice,
        "decided_by": decider,
        "at_shift": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
        "rationale": rationale or evaluation["decision_rule"],
        "evaluation": evaluation,
    }
    existing = store.find("takeover_decisions", id=decision_id)
    if existing is not None:
        return existing
    return store.add("takeover_decisions", row)


# ---------------------------------------------------------------------------
# Training-seat write actions (the desk really advances the training)
# ---------------------------------------------------------------------------


def _deny(
    store: CalibStore,
    denial_id: str,
    order_id: str,
    code: str,
    message: str,
    *,
    at_shift: str | None = None,
    actor: str = "TRAIN-SEAT-D2",
) -> dict[str, Any]:
    row = {
        "id": denial_id,
        "order_id": order_id,
        "code": code,
        "message": message,
        "recorded_by": actor,
        "at_shift": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
    }
    existing = store.find("denials", id=denial_id)
    if existing is None:
        store.add("denials", row)
    return row


def checkout_fixture(
    store: CalibStore,
    fixture_id: str,
    order_id: str,
    trainee_id: str,
    *,
    event_id: str,
    at_shift: str | None = None,
    by: str = "TRAIN-SEAT-D2",
) -> dict[str, Any]:
    store.get("fixtures", fixture_id)
    existing_event = store.find("fixture_events", id=event_id)
    if existing_event is not None:
        return existing_event
    order = store.get("course_orders", order_id)
    state = fixture_state(store, fixture_id)
    if state["state"] == "OCCUPIED":
        holder = state["holder_event"]
        _deny(
            store, f"DENY-FIX-{event_id}", order_id, DENIAL_FIXTURE,
            f"fixture {fixture_id} occupied by {holder.get('order_id')} "
            f"(event {holder['id']}); cannot checkout for {order_id}.",
            at_shift=at_shift,
        )
        raise FixtureBusy(
            f"{fixture_id} is occupied by {holder.get('order_id')}; "
            "the other class may only use it after the return record."
        )
    assert_permission(store, trainee_id, "FIXTURE", fixture_id, "CHECKOUT")
    row = {
        "id": event_id,
        "event": "CHECKOUT",
        "fixture_id": fixture_id,
        "order_id": order_id,
        "trainee_id": trainee_id,
        "at_shift": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
        "by": by,
        "note": f"训练席为课单 {order['id']} 实际借出治具。",
    }
    return store.add("fixture_events", row)


def return_fixture(
    store: CalibStore,
    fixture_id: str,
    order_id: str,
    *,
    event_id: str,
    return_ref: str,
    at_shift: str | None = None,
    condition: str = "RETURNED_CLEAN",
    by: str = "TRAIN-SEAT-D2",
) -> dict[str, Any]:
    state = fixture_state(store, fixture_id)
    holder = state["holder_event"]
    existing_event = store.find("fixture_events", id=event_id)
    if existing_event is not None:
        return existing_event
    if holder is None or holder.get("order_id") != order_id:
        raise CalibError(
            f"cannot return {fixture_id} for {order_id}: current holder is "
            f"{holder.get('order_id') if holder else None}"
        )
    row = {
        "id": event_id,
        "event": "RETURN",
        "fixture_id": fixture_id,
        "order_id": order_id,
        "trainee_id": holder.get("trainee_id"),
        "return_record_ref": return_ref,
        "condition": condition,
        "at_shift": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
        "by": by,
        "note": "治具交还记录；此后另一堂课可凭本记录借用。",
    }
    return store.add("fixture_events", row)


def record_zero_stage(
    store: CalibStore,
    order_id: str,
    *,
    receipt_id: str,
    window_id: str,
    stage: int,
    operator: str,
    trainee_id: str,
    at_shift: str | None = None,
    signed_by: str = "CAL-SUP-D2",
    reading: dict[str, Any] | None = None,
    paper_ref: str = "",
) -> dict[str, Any]:
    order = store.get("course_orders", order_id)
    existing_receipt = store.find("calibration_receipts", id=receipt_id)
    if existing_receipt is not None:
        return existing_receipt
    zero_chain = next(s for s in order["required_chain"] if s["step"] == STEP_ZERO)
    gen = zero_chain["generation"]
    required = int(zero_chain.get("stages_required", 1))
    if not (1 <= int(stage) <= required):
        raise CalibError(f"stage {stage} out of range 1..{required} for {order_id}")

    capacity = slot_window_capacity(store, window_id)
    if capacity["generation"] != gen:
        raise CalibError(
            f"window {window_id} serves {capacity['generation']}, order needs {gen}"
        )
    # Sequential stages: earlier stages must already have success receipts.
    existing_stages = {
        int(r.get("stage", 1))
        for r in _success_receipts(store, order_id, STEP_ZERO, gen)
    }
    if stage > 1 and any(s not in existing_stages for s in range(1, stage)):
        raise EvidenceNotDone(f"stage {stage} cannot be recorded before earlier zero stages")
    if stage in existing_stages:
        return next(
            r for r in store.data["calibration_receipts"]
            if r["order_id"] == order_id and r["step"] == STEP_ZERO and int(r.get("stage", 1)) == stage
        )
    if capacity["free_stages"] < 1:
        _deny(store, f"DENY-CAP-{receipt_id}", order_id, DENIAL_CAPACITY,
              f"window {window_id} has no free zero 档 for stage {stage}.")
        raise CapacityShort(f"no free zero stage in {window_id}")

    assert_permission(store, trainee_id, "SAMPLE", order["sample_id"], STEP_ZERO)

    row = {
        "id": receipt_id,
        "order_id": order_id,
        "step": STEP_ZERO,
        "generation": gen,
        "stage": int(stage),
        "stages_required": required,
        "kind": EVIDENCE_ON_SITE,
        "result": "SUCCESS",
        "success": True,
        "operator": operator,
        "trainee_id": trainee_id,
        "station_id": order.get("station_id"),
        "fixture_id": order.get("fixture_id"),
        "sample_id": order["sample_id"],
        "captured_at_shift": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
        "captured_at": f"{at_shift or store.data.get('current_shift')} fictional",
        "paper_ref": paper_ref or f"新代校零现场记录 {receipt_id}",
        "reading": reading or {"zero_offset_mm": 0.0, "within": True, "stage": stage},
        "signed_by": signed_by,
        "window_id": window_id,
        "note": f"新代校零第 {stage}/{required} 档成功回执。",
    }
    store.add("calibration_receipts", row)
    store.add("slot_usages", {
        "id": f"SLOTUSE-{receipt_id}",
        "window_id": window_id,
        "generation": gen,
        "order_id": order_id,
        "stage": int(stage),
        "receipt_id": receipt_id,
        "at_shift": row["captured_at_shift"],
    })
    return row


def zero_prerequisite(
    store: CalibStore, order: dict[str, Any], gen: str
) -> dict[str, Any]:
    """Return whether the measurement's zero prerequisite is met.

    Orders that carry their own ZERO chain step must have that step fully
    evidenced on ``gen``.  A chain-less order (e.g. the later demo class) rides
    the kept calibrated local environment: a successful generation-bound zero
    receipt on the same fixture is the environment's calibration evidence.
    """
    chain_zero = next((s for s in order["required_chain"] if s["step"] == STEP_ZERO), None)
    if chain_zero is not None:
        status = zero_status(store, order)
        return {"complete": bool(status["complete"]) and status["generation"] == gen,
                "evidence_ids": status["evidence_ids"], "stages_done": status["stages_done"]}
    env_zeros = [
        r["id"]
        for r in store.data["calibration_receipts"]
        if r.get("step") == STEP_ZERO
        and r.get("kind") == EVIDENCE_ON_SITE
        and r.get("success") is True
        and r.get("generation") == gen
        and r.get("fixture_id") == order.get("fixture_id")
    ]
    return {"complete": bool(env_zeros), "evidence_ids": env_zeros, "stages_done": [1]}


def record_measurement(
    store: CalibStore,
    order_id: str,
    *,
    receipt_id: str,
    operator: str,
    trainee_id: str,
    at_shift: str | None = None,
    reading: dict[str, Any] | None = None,
    paper_ref: str = "",
    signed_by: str = "TRAIN-SEAT-D2",
) -> dict[str, Any]:
    """Actually collect a measurement record.  All gates are enforced here."""
    order = store.get("course_orders", order_id)
    existing_receipt = store.find("calibration_receipts", id=receipt_id)
    if existing_receipt is not None:
        return existing_receipt
    measure_chain = next(s for s in order["required_chain"] if s["step"] == STEP_MEASURE)
    gen = measure_chain["generation"]

    # Gate 1: the preceding zero calibration must be genuinely complete on this
    # generation.  An old-generation zero never satisfies a new-gen chain.
    zero = zero_prerequisite(store, order, gen)
    if not zero["complete"]:
        _deny(
            store, f"DENY-EVID-{receipt_id}", order_id, DENIAL_EVIDENCE,
            f"measurement blocked: zero calibration not complete on {gen} "
            f"(stages_done={zero.get('stages_done')}, evidence={zero['evidence_ids']}).",
            at_shift=at_shift,
        )
        raise EvidenceNotDone(
            f"cannot measure {order_id}: zero step not done on {gen}; "
            "old-generation zero cannot satisfy a new-generation chain."
        )

    # Gate 2: current trainee permission on the physical sample.
    try:
        assert_permission(store, trainee_id, "SAMPLE", order["sample_id"], STEP_MEASURE)
    except PermissionDenied as exc:
        _deny(store, f"DENY-PERM-{receipt_id}", order_id, DENIAL_PERMISSION, str(exc), at_shift=at_shift)
        raise

    # Gate 3: time window exists in the shift order.
    when = at_shift or store.data.get("current_shift", SHIFT_AM_D2)
    if shift_index(store, when) is None:
        _deny(store, f"DENY-TIME-{receipt_id}", order_id, DENIAL_TIME,
              f"unknown shift/window {when}", at_shift=at_shift)
        raise CalibError(f"unknown shift/window: {when}")

    # Gate 4: the matching fixture must be checked out to this order.
    fx = fixture_state(store, order["fixture_id"])
    if fx["state"] != "OCCUPIED" or fx["holder_event"].get("order_id") != order_id:
        _deny(
            store, f"DENY-FIXM-{receipt_id}", order_id, DENIAL_FIXTURE,
            f"measurement blocked: fixture {order['fixture_id']} is not checked out "
            f"to {order_id} (state={fx['state']}).",
            at_shift=at_shift,
        )
        raise FixtureBusy(
            f"measurement requires active checkout of {order['fixture_id']} by {order_id}"
        )

    existing = store.find("calibration_receipts", id=receipt_id)
    if existing is not None:
        return existing

    row = {
        "id": receipt_id,
        "order_id": order_id,
        "step": STEP_MEASURE,
        "generation": gen,
        "stage": 1,
        "stages_required": 1,
        "kind": EVIDENCE_ON_SITE,
        "result": "SUCCESS",
        "success": True,
        "operator": operator,
        "trainee_id": trainee_id,
        "station_id": order.get("station_id"),
        "fixture_id": order.get("fixture_id"),
        "sample_id": order["sample_id"],
        "captured_at_shift": when,
        "captured_at": f"{when} fictional",
        "paper_ref": paper_ref or f"测量记录 {receipt_id}",
        "reading": reading or {"pattern_offset_mm": 0.01, "tolerance_mm": 0.05, "within": True},
        "signed_by": signed_by,
        "note": "训练席实际推进训练并收取的成功测量记录。",
    }
    store.add("calibration_receipts", row)
    return row


def sign_step(
    store: CalibStore,
    order_id: str,
    step: str,
    *,
    signoff_id: str,
    signer: str = "TRAIN-SEAT-D2",
    at_shift: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """The training seat signs a step completed; evidence + permission recheck."""
    order = store.get("course_orders", order_id)
    chain = next((s for s in order["required_chain"] if s["step"] == step), None)
    if chain is None:
        raise CalibError(f"order {order_id} has no step {step}")
    status = step_status(store, order, step)
    if not status["complete"]:
        raise SignoffBlocked(
            f"cannot sign {step} for {order_id}: no successful on-site evidence "
            f"(evidence={status.get('evidence_ids')})"
        )

    # Re-check the actor's current sample permission at signing time.  A
    # revocation appended after the morning evidence still blocks the sign.
    actor = order.get("actor_trainee_id")
    if step == STEP_MEASURE and actor:
        perm = permission_state(store, actor, "SAMPLE", order["sample_id"], STEP_MEASURE)
        if not perm["allowed"]:
            denial = _deny(
                store, f"DENY-SIGN-{signoff_id}", order_id, DENIAL_PERMISSION,
                f"training seat cannot sign pass: {actor} no longer has current "
                f"measurement permission on {order['sample_id']} "
                f"(events {perm['source_event_ids']}).",
                at_shift=at_shift,
            )
            raise SignoffBlocked(denial["message"])

    existing = store.find("signoffs", id=signoff_id)
    if existing is not None:
        return existing
    row = {
        "id": signoff_id,
        "order_id": order_id,
        "step": step,
        "checkpoint_id": chain.get("checkpoint_id"),
        "signed_by": signer,
        "at_shift": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
        "evidence_ids": status["evidence_ids"],
        "verdict": "SIGNED_COMPLETE",
        "note": note or "训练席核对成功回执与当前许可/治具状态后签已完成。",
    }
    store.add("signoffs", row)
    order["status"] = "COMPLETED" if step == STEP_MEASURE else order["status"]
    return row


def record_debt(
    store: CalibStore,
    debt_id: str,
    order_id: str,
    *,
    reason: str,
    code: str = DENIAL_CAPACITY,
    at_shift: str | None = None,
    carried_to_shift: str | None = None,
    deadline_id: str | None = None,
) -> dict[str, Any]:
    existing = store.find("debts", id=debt_id)
    if existing is not None:
        return existing
    row = {
        "id": debt_id,
        "order_id": order_id,
        "code": code,
        "status": "OPEN",
        "reason": reason,
        "opened_at_shift": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
        "deadline_id": deadline_id,
        "carried_to_shift": carried_to_shift,
        "status_history": [
            {"status": "OPEN", "at": at_shift or store.data.get("current_shift", SHIFT_AM_D2),
             "reason": reason}
        ],
    }
    store.add("debts", row)
    return row


def fulfill_debt(
    store: CalibStore, debt_id: str, *, at_shift: str, resolved_evidence_ids: list[str],
    note: str = "",
) -> dict[str, Any]:
    debt = store.get("debts", debt_id)
    debt["status"] = "FULFILLED"
    debt["fulfilled_at_shift"] = at_shift
    debt["resolved_evidence_ids"] = resolved_evidence_ids
    debt["status_history"].append({
        "status": "FULFILLED",
        "at": at_shift,
        "reason": note or "Conditions became complete; the same order finished its last measurement.",
    })
    return debt


# ---------------------------------------------------------------------------
# Canonical day-2 replay: "让训练席真办来件"
# ---------------------------------------------------------------------------


def run_canonical(store: CalibStore) -> dict[str, Any]:
    """Execute the full mandated day-2 exercise against the seeded ledger.

    Returns a structured report.  Expected negative outcomes are recorded as
    denials rather than raised to the caller; the invariant checker decides
    whether the exercise behaved correctly.
    """
    report: dict[str, Any] = {
        "service_id": SERVICE_ID,
        "headline": "",
        "resume": None,
        "reviews": {},
        "decisions": [],
        "processed": [],
        "fixture_timeline": [],
        "debts": [],
        "invariants": {"checks": [], "all_ok": False},
    }

    # ---- Handover prep desk: review + sign evidence verdicts ----------
    for oid in ("COURSE-CONT-01", "COURSE-DEMO-02", "COURSE-NEW-03",
                "COURSE-FAKE-04", "COURSE-REVOKE-05"):
        review_row = submit_handover_review(store, oid, review_id=f"HR-{oid.split('-')[-1]}")
        report["reviews"][oid] = review_row
    cont_review = report["reviews"]["COURSE-CONT-01"]
    report["resume"] = cont_review["resume_checkpoint"]
    report["headline"] = (
        "第二天从检查点 CP-MEASURE-SAMPLE-OLD（旧代测样板）接着做："
        "早班旧代校零 ZERO-OLD-AM-REAL 有成功回执，签 REUSABLE；测样未做，"
        "是唯一接续检查点。接管服务选 A（KEEP_OLD_LINE）。"
    )

    decide_takeover(
        store, "COURSE-CONT-01", KEEP_OLD_LINE,
        decision_id="TAKEOVER-CONT-01",
        rationale=(
            "早班旧代校零真实成功且业务允许训练件沿旧代完成、该环境是合规独立备用环境；"
            "选 A 可少重做并立即完成测样，代价是独占 FIX-PP-OLD-01 至交还，"
            "随后另一堂课可凭交还记录使用同一治具。"
        ),
    )
    decide_takeover(
        store, "COURSE-NEW-03", REBUILD_NEW_LINE,
        decision_id="TAKEOVER-NEW-03",
        at_shift=SHIFT_AM_D2,
        rationale=(
            "新单必须在新代重建两档校零；截止前窗口只空一档，上午无法走通，"
            "如实挂欠；下午两档齐备后同一新单完成最后一次测量并核销欠单。"
        ),
    )
    report["decisions"] = [d["id"] for d in store.data["takeover_decisions"]]

    processed: list[dict[str, Any]] = []

    # ---- Order 1: continuation batch on the kept old line --------------
    cont: dict[str, Any] = {"order_id": "COURSE-CONT-01", "route": KEEP_OLD_LINE}
    checkout_fixture(
        store, "FIX-PP-OLD-01", "COURSE-CONT-01", "TRAINEE-DAY-03",
        event_id="FXEV-CONT-CHECKOUT", at_shift=SHIFT_AM_D2,
    )
    cont["checkout"] = "FXEV-CONT-CHECKOUT"
    meas = record_measurement(
        store, "COURSE-CONT-01",
        receipt_id="MEAS-CONT-ALPHA-01",
        operator="TRAIN-OP-D2-1", trainee_id="TRAINEE-DAY-03",
        at_shift=SHIFT_AM_D2,
        reading={"pattern_offset_mm": 0.018, "tolerance_mm": 0.05, "within": True},
        paper_ref="测量记录 MR-CONT-01 / 调校现场记录簿 p.21",
    )
    cont["measurement"] = meas["id"]
    sign_step(store, "COURSE-CONT-01", STEP_ZERO, signoff_id="SIGN-CONT-ZERO-ACK",
              at_shift=SHIFT_AM_D2,
              note="训练席核对 ZERO-OLD-AM-REAL 与接班 REUSABLE 签核，确认旧代校零沿用。")
    sign_step(store, "COURSE-CONT-01", STEP_MEASURE, signoff_id="SIGN-CONT-MEAS",
              at_shift=SHIFT_AM_D2,
              note="收取 MEAS-CONT-ALPHA-01 成功测量记录，签接续批最后一步。")
    cont["signoffs"] = ["SIGN-CONT-ZERO-ACK", "SIGN-CONT-MEAS"]
    ret = return_fixture(
        store, "FIX-PP-OLD-01", "COURSE-CONT-01",
        event_id="FXEV-CONT-RETURN", return_ref="FR-OLD-01-CONT-01",
        at_shift=SHIFT_AM_D2,
    )
    cont["return"] = ret["id"]
    cont["fixture_final_state"] = fixture_state(store, "FIX-PP-OLD-01")["state"]
    cont["outcome"] = "COMPLETED"
    processed.append(cont)

    # ---- Order 2: the other class's later old-fixture demo --------------
    demo: dict[str, Any] = {"order_id": "COURSE-DEMO-02", "route": "OLD_FIXTURE_DEMO"}
    # Prove the contention rule first: while CONT had held the fixture this
    # checkout would have been refused.  Here CONT has already returned it.
    checkout_fixture(
        store, "FIX-PP-OLD-01", "COURSE-DEMO-02", "TRAINEE-DEMO-04",
        event_id="FXEV-DEMO-CHECKOUT", at_shift=SHIFT_LATE_D2,
    )
    demo["checkout"] = "FXEV-DEMO-CHECKOUT"
    dmeas = record_measurement(
        store, "COURSE-DEMO-02",
        receipt_id="MEAS-DEMO-GAMMA-01",
        operator="TRAIN-OP-DEMO", trainee_id="TRAINEE-DEMO-04",
        at_shift=SHIFT_LATE_D2,
        reading={"pattern_offset_mm": -0.012, "tolerance_mm": 0.05, "within": True},
        paper_ref="演示测量记录 MR-DEMO-02 / 课单附页",
    )
    demo["measurement"] = dmeas["id"]
    sign_step(store, "COURSE-DEMO-02", STEP_MEASURE, signoff_id="SIGN-DEMO-MEAS",
              at_shift=SHIFT_LATE_D2,
              note="旧代治具在接续交还后借出，完成本堂课一次演示并签过。")
    demo["signoff"] = "SIGN-DEMO-MEAS"
    dret = return_fixture(
        store, "FIX-PP-OLD-01", "COURSE-DEMO-02",
        event_id="FXEV-DEMO-RETURN", return_ref="FR-OLD-01-DEMO-02",
        at_shift=SHIFT_LATE_D2,
    )
    demo["return"] = dret["id"]
    demo["fixture_final_state"] = fixture_state(store, "FIX-PP-OLD-01")["state"]
    demo["outcome"] = "COMPLETED_AFTER_CONT_RETURN"
    processed.append(demo)

    # ---- Order 3: the new generation order -----------------------------
    new: dict[str, Any] = {"order_id": "COURSE-NEW-03", "route": REBUILD_NEW_LINE}
    tight = slot_window_capacity(store, "SLOTWIN-NEW-BEFORE-D2")
    if not tight["feasible"]:
        debt = record_debt(
            store, "DEBT-NEW-03-AM", "COURSE-NEW-03",
            reason=(
                "新代校零需两档；到首张测量申请截止 "
                f"{DEADLINE_FIRST_MEASURE} 前窗口仅空 {tight['free_stages']} 档，"
                "无法在截止前完成校零与最后一次测量；按规则挂欠，不用旧代记录顶替。"
            ),
            at_shift=SHIFT_AM_D2, carried_to_shift=SHIFT_PM_D2,
            deadline_id=DEADLINE_FIRST_MEASURE,
        )
        _deny(
            store, "DENY-NEW-AM-CAP", "COURSE-NEW-03", DENIAL_CAPACITY,
            "morning new-gen zero infeasible: required=2 free=1; debt opened.",
            at_shift=SHIFT_AM_D2,
        )
        new["morning_debt"] = debt["id"]
        new["morning_block"] = "NEW_ZERO_SLOTS_SHORT"

    # Later window: permission, time and fixture are all ready -> finish.
    store.data["current_shift"] = SHIFT_PM_D2
    checkout_fixture(
        store, "FIX-PP-NEW-02", "COURSE-NEW-03", "TRAINEE-NEW-02",
        event_id="FXEV-NEW-CHECKOUT", at_shift=SHIFT_PM_D2,
    )
    record_zero_stage(
        store, "COURSE-NEW-03", receipt_id="ZERO-NEW-PM-S1",
        window_id="SLOTWIN-NEW-PM-D2", stage=1,
        operator="CAL-OP-NEW-1", trainee_id="TRAINEE-NEW-02", at_shift=SHIFT_PM_D2,
        paper_ref="新代校零记录 ZN-PM-01（第一档）",
        reading={"zero_offset_mm": 0.002, "stage": 1, "within": True},
    )
    record_zero_stage(
        store, "COURSE-NEW-03", receipt_id="ZERO-NEW-PM-S2",
        window_id="SLOTWIN-NEW-PM-D2", stage=2,
        operator="CAL-OP-NEW-1", trainee_id="TRAINEE-NEW-02", at_shift=SHIFT_PM_D2,
        paper_ref="新代校零记录 ZN-PM-02（第二档）",
        reading={"zero_offset_mm": -0.001, "stage": 2, "within": True},
    )
    nm = record_measurement(
        store, "COURSE-NEW-03",
        receipt_id="MEAS-NEW-BETA-01",
        operator="TRAIN-OP-NEW", trainee_id="TRAINEE-NEW-02", at_shift=SHIFT_PM_D2,
        reading={"pattern_offset_mm": 0.006, "tolerance_mm": 0.05, "within": True},
        paper_ref="新单末次测量记录 MR-NEW-03",
    )
    sign_step(store, "COURSE-NEW-03", STEP_ZERO, signoff_id="SIGN-NEW-ZERO",
               at_shift=SHIFT_PM_D2, note="两档成功回执齐备，签新代校零。")
    sign_step(store, "COURSE-NEW-03", STEP_MEASURE, signoff_id="SIGN-NEW-MEAS",
              at_shift=SHIFT_PM_D2, note="权限、时间、治具齐备，完成并签新单最后一次测量。")
    return_fixture(
        store, "FIX-PP-NEW-02", "COURSE-NEW-03",
        event_id="FXEV-NEW-RETURN", return_ref="FR-NEW-02-NEW-03", at_shift=SHIFT_PM_D2,
    )
    debt_row = store.find("debts", id="DEBT-NEW-03-AM")
    if debt_row is not None and debt_row.get("status") != "FULFILLED":
        fulfill_debt(
            store, "DEBT-NEW-03-AM", at_shift=SHIFT_PM_D2,
            resolved_evidence_ids=["ZERO-NEW-PM-S1", "ZERO-NEW-PM-S2", "MEAS-NEW-BETA-01",
                                   "SIGN-NEW-MEAS"],
            note="下午两档齐备且权限/治具齐，同一新单完成末次测量，挂欠核销；欠单历史保留。",
        )
    new["completion"] = {
        "zero_receipts": ["ZERO-NEW-PM-S1", "ZERO-NEW-PM-S2"],
        "measurement": nm["id"],
        "signoffs": ["SIGN-NEW-ZERO", "SIGN-NEW-MEAS"],
        "return": "FXEV-NEW-RETURN",
    }
    new["outcome"] = "COMPLETED_LATE_AFTER_DEBT"
    processed.append(new)

    # ---- Order 4: fake morning zero must never be used -----------------
    fake: dict[str, Any] = {"order_id": "COURSE-FAKE-04"}
    try:
        sign_step(store, "COURSE-FAKE-04", STEP_ZERO, signoff_id="SIGN-FAKE-ZERO-ATTEMPT",
                  at_shift=SHIFT_AM_D2)
        fake["sign_attempt"] = "UNEXPECTED_SIGNED"
    except SignoffBlocked as exc:
        fake["sign_attempt_blocked"] = str(exc)
        _deny(store, "DENY-FAKE-SIGN", "COURSE-FAKE-04", DENIAL_EVIDENCE,
              f"training seat refused to sign the unverified morning zero: {exc}",
              at_shift=SHIFT_AM_D2)
    fake["outcome"] = "BLOCKED_EVIDENCE"
    processed.append(fake)

    # ---- Order 5: genuine morning evidence but revoked sample permission
    rev: dict[str, Any] = {"order_id": "COURSE-REVOKE-05"}
    try:
        record_measurement(
            store, "COURSE-REVOKE-05",
            receipt_id="MEAS-REVOKE-ALPHA-ATTEMPT",
            operator="TRAIN-OP-EVE", trainee_id="TRAINEE-EVE-07", at_shift=SHIFT_AM_D2,
            reading={"pattern_offset_mm": 0.01, "within": True},
        )
        rev["measurement_attempt"] = "UNEXPECTED_RECORDED"
    except (PermissionDenied, EvidenceNotDone, FixtureBusy) as exc:
        rev["measurement_attempt_blocked"] = f"{type(exc).__name__}: {exc}"
    try:
        sign_step(store, "COURSE-REVOKE-05", STEP_MEASURE,
                  signoff_id="SIGN-REVOKE-MEAS-ATTEMPT", at_shift=SHIFT_AM_D2)
        rev["sign_attempt"] = "UNEXPECTED_SIGNED"
    except SignoffBlocked as exc:
        rev["sign_attempt_blocked"] = str(exc)
        _deny(store, "DENY-REVOKE-SIGN", "COURSE-REVOKE-05", DENIAL_PERMISSION,
              f"training seat cannot sign pass after isolated permission revocation: {exc}",
              at_shift=SHIFT_AM_D2)
    rev["outcome"] = "BLOCKED_PERMISSION"
    processed.append(rev)

    report["processed"] = processed
    report["fixture_timeline"] = [
        {"id": e["id"], "fixture_id": e["fixture_id"], "event": e["event"],
         "order_id": e["order_id"], "at_shift": e["at_shift"],
         "return_record_ref": e.get("return_record_ref")}
        for e in store.data["fixture_events"]
    ]
    report["debts"] = [
        {"id": d["id"], "order_id": d["order_id"], "status": d["status"], "reason": d["reason"]}
        for d in store.data["debts"]
    ]
    report["invariants"] = verify_ledger(store)
    return report


# ---------------------------------------------------------------------------
# Invariant verification (deterministic acceptance checks)
# ---------------------------------------------------------------------------


def verify_ledger(store: CalibStore) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    g = store.data.get("desk_grounding") or {}
    old = g.get("old_components", {})
    cur = g.get("current_generation", {})
    check("desk_old_pids_5101_5102_exited", old.get("all_old_pids_exited") is True,
          f"exited={[p['pid'] for p in old.get('exited', [])]}")
    check("desk_current_runs_2_0_1_new_generation",
          cur.get("currently_runs_new_generation") is True,
          f"running={[(p['pid'], p['running_version']) for p in cur.get('running_processes', [])]}")
    check("desk_formal_closure_cl_yi_final_effective",
          (g.get("formal_closure") or {}).get("effective_now") is True)
    jia = g.get("valid_temporary_slip") or {}
    check("desk_temporary_slip_cl_jia_valid_in_scope",
          jia.get("effective_now") is True and jia.get("valid_through_shift") == "SHIFT-2-FRI-PM",
          f"through={jia.get('valid_through_shift')}")

    cont_review = store.find("handover_reviews", id="HR-01")
    if cont_review is None:
        cont_review = submit_handover_review(store, "COURSE-CONT-01", review_id="HR-01")
    resume = cont_review["resume_checkpoint"]
    check("resume_checkpoint_is_old_sample_measurement",
          resume.get("checkpoint_id") == CP_MEASURE_OLD,
          f"resume={resume.get('checkpoint_id')} {resume.get('checkpoint_label')}")
    zverdict = next(v for v in cont_review["verdicts"]
                    if v["step"] == STEP_ZERO and v["generation"] == GEN_OLD)
    mverdict = next(v for v in cont_review["verdicts"]
                    if v["step"] == STEP_MEASURE and v["generation"] == GEN_OLD)
    check("cont_old_zero_signed_reusable", zverdict["verdict"] == VERDICT_REUSABLE
          and "ZERO-OLD-AM-REAL" in zverdict["evidence_ids"], zverdict["reason"])
    check("cont_measure_was_not_done_at_handover",
          mverdict["verdict"] == VERDICT_NOT_STARTED, mverdict["reason"])

    decision = store.find("takeover_decisions", id="TAKEOVER-CONT-01")
    check("takeover_choice_is_keep_old_line_A",
          decision is not None and decision["choice"] == KEEP_OLD_LINE)

    meas_cont = store.find("calibration_receipts", id="MEAS-CONT-ALPHA-01")
    sign_cont = store.find("signoffs", id="SIGN-CONT-MEAS")
    check("cont_measurement_real_receipt_and_signoff",
          meas_cont is not None and meas_cont.get("success") is True
          and sign_cont is not None and sign_cont["verdict"] == "SIGNED_COMPLETE")
    check("cont_order_marked_completed",
          store.get("course_orders", "COURSE-CONT-01")["status"] == "COMPLETED")

    old_fx_events = [e for e in store.data["fixture_events"] if e["fixture_id"] == "FIX-PP-OLD-01"]
    seq = [e["id"] for e in old_fx_events]
    expected_seq = ["FXEV-CONT-CHECKOUT", "FXEV-CONT-RETURN",
                    "FXEV-DEMO-CHECKOUT", "FXEV-DEMO-RETURN"]
    check("old_fixture_sequence_cont_out_before_demo_in", seq == expected_seq,
          f"sequence={seq}")
    check("old_fixture_free_after_all_returns",
          fixture_state(store, "FIX-PP-OLD-01")["state"] == "FREE")
    cont_return = store.find("fixture_events", id="FXEV-CONT-RETURN")
    check("cont_fixture_return_record_with_ref",
          cont_return is not None and bool(cont_return.get("return_record_ref")),
          str(cont_return and cont_return.get("return_record_ref")))

    demo_meas = store.find("calibration_receipts", id="MEAS-DEMO-GAMMA-01")
    demo_sign = store.find("signoffs", id="SIGN-DEMO-MEAS")
    check("demo_class_measured_and_signed_after_return",
          demo_meas is not None and demo_meas.get("success") is True
          and demo_sign is not None)

    debt = store.find("debts", id="DEBT-NEW-03-AM")
    new_s1 = store.find("calibration_receipts", id="ZERO-NEW-PM-S1")
    new_s2 = store.find("calibration_receipts", id="ZERO-NEW-PM-S2")
    new_meas = store.find("calibration_receipts", id="MEAS-NEW-BETA-01")
    new_sign = store.find("signoffs", id="SIGN-NEW-MEAS")
    check("new_order_morning_debt_recorded_not_faked",
          debt is not None and debt["status"] == "FULFILLED"
          and any(h["status"] == "OPEN" for h in debt["status_history"])
          and store.find("denials", id="DENY-NEW-AM-CAP") is not None)
    check("new_order_two_zero_stages_then_final_measurement",
          new_s1 is not None and new_s2 is not None and new_s1["stage"] == 1
          and new_s2["stage"] == 2 and new_meas is not None and new_sign is not None)
    pm_cap = slot_window_capacity(store, "SLOTWIN-NEW-PM-D2")
    check("new_pm_window_two_slots_consumed",
          pm_cap["used_stages"] == [1, 2] and pm_cap["free_stages"] == 0)

    fake_success_zero = [
        r for r in _success_receipts(store, "COURSE-FAKE-04", STEP_ZERO, GEN_OLD)
    ]
    fake_paper = store.find("paper_records", id="PAPER-FAKE-BACKFILL")
    fake_sign = store.find("signoffs", id="SIGN-FAKE-ZERO-ATTEMPT")
    check("fake_zero_has_no_success_receipt", fake_success_zero == [])
    check("backfilled_paper_accepted_as_evidence_false",
          fake_paper is not None and fake_paper.get("accepted_as_evidence") is False)
    check("fake_zero_signoff_refused", fake_sign is None
          and store.find("denials", id="DENY-FAKE-SIGN") is not None)

    perm_e7 = permission_state(store, "TRAINEE-EVE-07", "SAMPLE",
                               "SAMPLE-PP-ALPHA", STEP_MEASURE)
    revoke_event = store.find("permissions", id="PERM-E7-ALPHA-REVOKE")
    check("evening_trainee_sample_permission_revoked",
          perm_e7["allowed"] is False and revoke_event is not None)
    check("revoked_permission_is_isolated_to_sample_alpha",
          permission_state(store, "TRAINEE-EVE-07", "FIXTURE", "FIX-PP-OLD-01",
                           "CHECKOUT")["allowed"] is True)
    revoke_meas = store.find("calibration_receipts", id="MEAS-REVOKE-ALPHA-ATTEMPT")
    revoke_sign = store.find("signoffs", id="SIGN-REVOKE-MEAS-ATTEMPT")
    check("revoked_trainee_measurement_not_recorded", revoke_meas is None)
    check("revoked_order_signoff_refused", revoke_sign is None
          and store.find("denials", id="DENY-REVOKE-SIGN") is not None)
    revoke_zero = store.find("calibration_receipts", id="ZERO-OLD-REVOKE-REAL")
    check("morning_evidence_restored_real_for_revoke_order",
          revoke_zero is not None and revoke_zero.get("success") is True)

    all_ok = all(c["ok"] for c in checks)
    return {"checks": checks, "all_ok": all_ok,
            "passed": sum(1 for c in checks if c["ok"]),
            "total": len(checks)}


# ---------------------------------------------------------------------------
# Reporting / CLI
# ---------------------------------------------------------------------------


def format_handover(review: dict[str, Any]) -> str:
    lines = [f"== {review['order_id']} {review['title']} =="]
    for v in review["verdicts"]:
        flag = {"REUSABLE": "沿用 ", "REDO": "重做 ", "NOT_STARTED": "未做 "}.get(
            v["verdict"], v["verdict"])
        lines.append(
            f"  [{flag}] {v['checkpoint_id']} {v['step']} / {v['generation']} "
            f"@ {v['actual_station']}"
        )
        lines.append(f"      evidence: {', '.join(v['evidence_ids']) or '(none)'}")
        lines.append(f"      {v['reason']}")
    r = review["resume_checkpoint"]
    lines.append(f"  >> 接续检查点: {r['checkpoint_id']} {r['checkpoint_label']}")
    lines.append(f"     {r['instruction']}")
    return "\n".join(lines)


def format_report(report: dict[str, Any]) -> str:
    lines = ["纸样调校续办 · 第二天接班真办回放", "=" * 44, report["headline"], ""]
    lines.append("-- 两张课单 + 新单/反例的办理结果 --")
    for p in report["processed"]:
        lines.append(f"  * {p['order_id']}: {p.get('outcome')}")
        for key in ("measurement", "signoff", "signoffs", "checkout", "return",
                    "morning_debt", "morning_block", "measurement_attempt_blocked",
                    "sign_attempt_blocked"):
            if key in p and p[key]:
                lines.append(f"      - {key}: {p[key]}")
        if "completion" in p:
            lines.append(f"      - completion: {p['completion']}")
    lines.append("")
    lines.append("-- 旧代治具事件链（含交还记录）--")
    for e in report["fixture_timeline"]:
        ref = f" ref={e['return_record_ref']}" if e.get("return_record_ref") else ""
        lines.append(f"  {e['at_shift']} {e['id']} {e['event']} "
                     f"{e['fixture_id']} <- {e['order_id']}{ref}")
    lines.append("")
    lines.append("-- 挂欠 --")
    for d in report["debts"]:
        lines.append(f"  {d['id']} {d['order_id']} [{d['status']}] {d['reason']}")
    lines.append("")
    inv = report["invariants"]
    lines.append(f"-- 验收不变量 {inv['passed']}/{inv['total']} --")
    for c in inv["checks"]:
        lines.append(f"  [{'OK' if c['ok'] else 'FAIL'}] {c['name']}"
                     + (f" — {c['detail']}" if not c["ok"] and c["detail"] else ""))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m remediation_desk.calibration",
        description="Named paper-pattern calibration continuation service",
    )
    sub = parser.add_subparsers(dest="calib_command", required=True)

    p_seed = sub.add_parser("seed", help="create the deterministic handover ledger")
    p_seed.add_argument("--data", default=str(DEFAULT_CALIB_PATH))
    p_seed.add_argument("--desk-data", default=str(DEFAULT_DESK_PATH))
    p_seed.set_defaults(func=cmd_seed)

    p_run = sub.add_parser("run", help="execute the canonical day-2 processing and save")
    p_run.add_argument("--data", default=str(DEFAULT_CALIB_PATH))
    p_run.add_argument("--json", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_hand = sub.add_parser("handover", help="print the checkpoint verdicts")
    p_hand.add_argument("--data", default=str(DEFAULT_CALIB_PATH))
    p_hand.add_argument("--json", action="store_true")
    p_hand.set_defaults(func=cmd_handover)

    p_verify = sub.add_parser("verify", help="check canonical invariants")
    p_verify.add_argument("--data", default=str(DEFAULT_CALIB_PATH))
    p_verify.add_argument("--json", action="store_true")
    p_verify.set_defaults(func=cmd_verify)
    return parser


def cmd_seed(args: argparse.Namespace) -> int:
    store = build_calibration_seed(args.data, desk_path=args.desk_data)
    print(f"seeded calibration continuation ledger at {store.path}")
    return 0


def _load_or_seed(path: str) -> CalibStore:
    p = Path(path)
    if p.exists():
        return CalibStore(p)
    return build_calibration_seed(p)


def cmd_run(args: argparse.Namespace) -> int:
    store = _load_or_seed(args.data)
    report = run_canonical(store)
    store.save()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0 if report["invariants"]["all_ok"] else 3


def cmd_handover(args: argparse.Namespace) -> int:
    store = _load_or_seed(args.data)
    review = review_order(store, "COURSE-CONT-01")
    if args.json:
        print(json.dumps(review, ensure_ascii=False, indent=2))
    else:
        print(format_handover(review))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    store = CalibStore(args.data)
    result = verify_ledger(store)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for c in result["checks"]:
            print(f"[{'OK' if c['ok'] else 'FAIL'}] {c['name']}"
                  + (f" — {c['detail']}" if c["detail"] else ""))
        print(f"\n{result['passed']}/{result['total']} checks passed; "
              f"all_ok={result['all_ok']}")
    return 0 if result["all_ok"] else 2


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
