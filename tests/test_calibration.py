"""Tests for the named paper-pattern calibration continuation service.

The canonical exercise mirrors the handover brief:

* the continuation batch has a REAL old-generation morning zero receipt and
  no sample measurement -> resume at the old-generation measurement checkpoint;
* takeover service A (keep the calibrated old-line environment) is chosen and
  the old fixture is returned before the other class's demo;
* the new-generation order misses the two-stage zero capacity before the first
  measurement deadline (one free 档 of two) -> debt, then completes the same
  order in the later fully-provisioned window;
* a variant order whose morning zero was never really completed (action-only
  plus a back-filled paper claim) can never be signed as done;
* a variant with the morning evidence restored but the evening trainee's
  permission on the exact sample revoked cannot be signed pass.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from remediation_desk.calibration import (
    CP_MEASURE_OLD,
    CP_MEASURE_NEW,
    CP_ZERO_NEW_STAGE1,
    CP_ZERO_NEW_STAGE2,
    DENIAL_PERMISSION,
    EVIDENCE_ON_SITE,
    GEN_NEW,
    GEN_OLD,
    KEEP_OLD_LINE,
    REBUILD_NEW_LINE,
    SERVICE_ID,
    STEP_MEASURE,
    STEP_ZERO,
    VERDICT_NOT_STARTED,
    VERDICT_REDO,
    VERDICT_REUSABLE,
    CalibError,
    CalibStore,
    CapacityShort,
    EvidenceNotDone,
    FixtureBusy,
    PermissionDenied,
    SignoffBlocked,
    build_calibration_seed,
    checkout_fixture,
    decide_takeover,
    record_measurement,
    record_zero_stage,
    review_order,
    return_fixture,
    run_canonical,
    sign_step,
    slot_window_capacity,
    verify_ledger,
    permission_state,
    fixture_state,
    main as calib_main,
)
from remediation_desk.seed import build_seed


class CalibTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.desk_path = self.dir / "desk.json"
        build_seed(self.desk_path)
        self.calib_path = self.dir / "calibration.json"
        self.store = build_calibration_seed(self.calib_path, desk_path=self.desk_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def fresh_store(self) -> CalibStore:
        return build_calibration_seed(self.dir / f"calib-{len(self._testMethodName)}.json",
                                      desk_path=self.desk_path)

    def run_canonical(self, store: CalibStore | None = None) -> dict:
        report = run_canonical(store or self.store)
        (store or self.store).save()
        return report


class DeskGroundingTests(CalibTestCase):
    def test_grounding_reads_real_desk_counts_and_closures(self) -> None:
        g = self.store.data["desk_grounding"]
        self.assertTrue(g["old_components"]["all_old_pids_exited"])
        self.assertEqual({5101, 5102}, {p["pid"] for p in g["old_components"]["exited"]})
        self.assertTrue(g["current_generation"]["currently_runs_new_generation"])
        self.assertIn("2.0.1-fictional",
                      [p["running_version"] for p in g["current_generation"]["running_processes"]])
        self.assertTrue(g["formal_closure"]["effective_now"])
        self.assertEqual("CL-YI-FINAL", g["formal_closure"]["id"])
        self.assertTrue(g["valid_temporary_slip"]["effective_now"])
        self.assertEqual("SHIFT-2-FRI-PM", g["valid_temporary_slip"]["valid_through_shift"])
        # The BING paper closure is kept as history but no longer effective.
        self.assertTrue(g["historical_closure_kept_but_ineffective"]["record_valid"])
        self.assertFalse(g["historical_closure_kept_but_ineffective"]["effective_now"])


class HandoverVerdictTests(CalibTestCase):
    def test_contination_resumes_at_old_sample_measurement(self) -> None:
        review = review_order(self.store, "COURSE-CONT-01")
        verdicts = {(v["step"], v["generation"]): v for v in review["verdicts"]}
        zero = verdicts[(STEP_ZERO, GEN_OLD)]
        measure = verdicts[(STEP_MEASURE, GEN_OLD)]
        self.assertEqual(VERDICT_REUSABLE, zero["verdict"])
        self.assertIn("ZERO-OLD-AM-REAL", zero["evidence_ids"])
        self.assertEqual(VERDICT_NOT_STARTED, measure["verdict"])
        self.assertIsNone(self.store.find("calibration_receipts", id="MEAS-CONT-ALPHA-01"))
        self.assertEqual(CP_MEASURE_OLD, review["resume_checkpoint"]["checkpoint_id"])
        self.assertIn("测样板", review["resume_checkpoint"]["checkpoint_label"])

    def test_fake_morning_zero_is_redo_despite_action_and_backfill(self) -> None:
        review = review_order(self.store, "COURSE-FAKE-04")
        zero = next(v for v in review["verdicts"] if v["step"] == STEP_ZERO)
        self.assertEqual(VERDICT_REDO, zero["verdict"])
        self.assertIn("ZR-FAKE-ACTION", zero["evidence_ids"])
        self.assertIn("PAPER-FAKE-BACKFILL", zero["evidence_ids"])
        self.assertFalse(
            any(r.get("success") for r in self.store.data["calibration_receipts"]
                if r["order_id"] == "COURSE-FAKE-04" and r["step"] == STEP_ZERO)
        )

    def test_revoke_variant_keeps_real_morning_evidence(self) -> None:
        review = review_order(self.store, "COURSE-REVOKE-05")
        zero = next(v for v in review["verdicts"] if v["step"] == STEP_ZERO)
        self.assertEqual(VERDICT_REUSABLE, zero["verdict"])
        self.assertIn("ZERO-OLD-REVOKE-REAL", zero["evidence_ids"])

    def test_old_generation_result_does_not_transfer_to_new_chain(self) -> None:
        store = CalibStore()
        store.add("course_orders", {
            "id": "O-X", "title": "cross-gen", "sample_id": "S-B",
            "station_id": "ST-N", "fixture_id": "F-N", "actor_trainee_id": "T-N",
            "required_chain": [
                {"step": STEP_ZERO, "generation": GEN_NEW, "stages_required": 2,
                 "checkpoint_id": CP_ZERO_NEW_STAGE1},
                {"step": STEP_MEASURE, "generation": GEN_NEW, "stages_required": 1,
                 "checkpoint_id": CP_MEASURE_NEW},
            ],
        })
        store.add("calibration_receipts", {
            "id": "OLD-Z", "order_id": "O-X", "step": STEP_ZERO,
            "generation": GEN_OLD, "stage": 1, "stages_required": 1,
            "kind": EVIDENCE_ON_SITE, "result": "SUCCESS", "success": True,
        })
        review = review_order(store, "O-X")
        zero = next(v for v in review["verdicts"] if v["step"] == STEP_ZERO)
        self.assertEqual(VERDICT_REDO, zero["verdict"])
        self.assertIn("OLD-Z", zero["cross_generation_records"])
        self.assertIn("自动适用于", zero["reason"])


class TakeoverChoiceTests(CalibTestCase):
    def test_recommendation_is_keep_old_line_for_continuation(self) -> None:
        evaluation = decide_takeover(self.store, "COURSE-CONT-01", KEEP_OLD_LINE,
                                    decision_id="TAKEOVER-CONT-01")
        self.assertEqual(KEEP_OLD_LINE, evaluation["choice"])
        ev = evaluation["evaluation"]
        self.assertEqual(KEEP_OLD_LINE, ev["recommendation"])
        self.assertTrue(ev["options"]["KEEP_OLD_LINE"]["feasible"])
        self.assertFalse(ev["options"]["REBUILD_NEW_LINE"]["feasible_before_deadline"])
        self.assertEqual(1, ev["options"]["REBUILD_NEW_LINE"]["capacity"]["free_stages"])
        self.assertEqual(2, ev["options"]["REBUILD_NEW_LINE"]["capacity"]["required_stages"])

    def test_new_order_uses_rebuild_and_tight_window_short(self) -> None:
        cap = slot_window_capacity(self.store, "SLOTWIN-NEW-BEFORE-D2")
        self.assertFalse(cap["feasible"])
        self.assertEqual(1, cap["free_stages"])
        pm = slot_window_capacity(self.store, "SLOTWIN-NEW-PM-D2")
        self.assertTrue(pm["feasible"])
        self.assertEqual(2, pm["free_stages"])
        decision = decide_takeover(self.store, "COURSE-NEW-03", REBUILD_NEW_LINE,
                                   decision_id="TAKEOVER-NEW-03")
        self.assertEqual(REBUILD_NEW_LINE, decision["choice"])


class FixtureAndPermissionTests(CalibTestCase):
    def test_fixture_is_exclusive_and_return_unblocks_demo(self) -> None:
        checkout_fixture(self.store, "FIX-PP-OLD-01", "COURSE-CONT-01",
                         "TRAINEE-DAY-03", event_id="FXEV-CONT-CHECKOUT",
                         at_shift="CAL-SHIFT-AM-D2")
        self.assertEqual("OCCUPIED", fixture_state(self.store, "FIX-PP-OLD-01")["state"])
        with self.assertRaises(FixtureBusy):
            checkout_fixture(self.store, "FIX-PP-OLD-01", "COURSE-DEMO-02",
                             "TRAINEE-DEMO-04", event_id="FXEV-DEMO-CHECKOUT",
                             at_shift="CAL-SHIFT-AM-D2-LATE")
        self.assertIsNotNone(self.store.find("denials", id="DENY-FIX-FXEV-DEMO-CHECKOUT"))
        return_fixture(self.store, "FIX-PP-OLD-01", "COURSE-CONT-01",
                       event_id="FXEV-CONT-RETURN", return_ref="FR-TEST-1",
                       at_shift="CAL-SHIFT-AM-D2")
        self.assertEqual("FREE", fixture_state(self.store, "FIX-PP-OLD-01")["state"])
        checkout_fixture(self.store, "FIX-PP-OLD-01", "COURSE-DEMO-02",
                         "TRAINEE-DEMO-04", event_id="FXEV-DEMO-CHECKOUT",
                         at_shift="CAL-SHIFT-AM-D2-LATE")
        self.assertEqual("FXEV-DEMO-CHECKOUT",
                         fixture_state(self.store, "FIX-PP-OLD-01")["holder_event"]["id"])

    def test_return_by_wrong_order_rejected(self) -> None:
        checkout_fixture(self.store, "FIX-PP-OLD-01", "COURSE-CONT-01",
                         "TRAINEE-DAY-03", event_id="FXEV-C1")
        with self.assertRaises(CalibError):
            return_fixture(self.store, "FIX-PP-OLD-01", "COURSE-DEMO-02",
                           event_id="FXEV-RET-BAD", return_ref="X")

    def test_measurement_requires_active_fixture_checkout(self) -> None:
        with self.assertRaises(FixtureBusy):
            record_measurement(self.store, "COURSE-CONT-01",
                               receipt_id="MEAS-EARLY", operator="op",
                               trainee_id="TRAINEE-DAY-03")

    def test_revoked_sample_permission_blocks_measurement_and_is_isolated(self) -> None:
        self.assertFalse(permission_state(
            self.store, "TRAINEE-EVE-07", "SAMPLE", "SAMPLE-PP-ALPHA",
            STEP_MEASURE)["allowed"])
        # The revocation is isolated to the sample: fixture permission remains.
        self.assertTrue(permission_state(
            self.store, "TRAINEE-EVE-07", "FIXTURE", "FIX-PP-OLD-01", "CHECKOUT")["allowed"])
        with self.assertRaises(PermissionDenied):
            record_measurement(self.store, "COURSE-REVOKE-05",
                               receipt_id="MEAS-REVOKE-TRY", operator="op",
                               trainee_id="TRAINEE-EVE-07")
        self.assertIsNone(self.store.find("calibration_receipts", id="MEAS-REVOKE-TRY"))
        self.assertIsNotNone(self.store.find("denials", id="DENY-PERM-MEAS-REVOKE-TRY"))

    def test_sign_refused_when_permission_revoked_at_sign_time(self) -> None:
        # Morning evidence is real; suppose a measurement record exists but the
        # evening trainee's sample permission is already revoked.
        self.store.add("calibration_receipts", {
            "id": "MEAS-REVOKE-STATIC", "order_id": "COURSE-REVOKE-05",
            "step": STEP_MEASURE, "generation": GEN_OLD, "stage": 1,
            "kind": EVIDENCE_ON_SITE, "result": "SUCCESS", "success": True,
            "sample_id": "SAMPLE-PP-ALPHA", "trainee_id": "TRAINEE-EVE-07",
        })
        with self.assertRaises(SignoffBlocked):
            sign_step(self.store, "COURSE-REVOKE-05", STEP_MEASURE,
                      signoff_id="SIGN-REVOKE-STATIC")
        self.assertIsNone(self.store.find("signoffs", id="SIGN-REVOKE-STATIC"))
        self.assertIsNotNone(self.store.find("denials", id="DENY-SIGN-SIGN-REVOKE-STATIC"))


class EvidenceGateTests(CalibTestCase):
    def test_action_only_zero_cannot_be_signed_or_measured(self) -> None:
        with self.assertRaises(SignoffBlocked):
            sign_step(self.store, "COURSE-FAKE-04", STEP_ZERO, signoff_id="SIGN-FAKE")
        with self.assertRaises(EvidenceNotDone):
            record_measurement(self.store, "COURSE-FAKE-04",
                                 receipt_id="MEAS-FAKE-TRY", operator="op",
                                 trainee_id="TRAINEE-FAKE-05")
        self.assertIsNone(self.store.find("signoffs", id="SIGN-FAKE"))

    def test_new_order_cannot_measure_without_two_new_zero_stages(self) -> None:
        with self.assertRaises(EvidenceNotDone):
            record_measurement(self.store, "COURSE-NEW-03",
                                 receipt_id="MEAS-NEW-TOO-EARLY", operator="op",
                                 trainee_id="TRAINEE-NEW-02",
                                 at_shift="CAL-SHIFT-AM-D2")

    def test_tight_window_rejects_second_new_zero_stage(self) -> None:
        record_zero_stage(self.store, "COURSE-NEW-03", receipt_id="Z-AM-S1",
                          window_id="SLOTWIN-NEW-BEFORE-D2", stage=1,
                          operator="op", trainee_id="TRAINEE-NEW-02",
                          at_shift="CAL-SHIFT-AM-D2")
        with self.assertRaises(CapacityShort):
            record_zero_stage(self.store, "COURSE-NEW-03", receipt_id="Z-AM-S2",
                              window_id="SLOTWIN-NEW-BEFORE-D2", stage=2,
                              operator="op", trainee_id="TRAINEE-NEW-02",
                              at_shift="CAL-SHIFT-AM-D2")


class CanonicalReplayTests(CalibTestCase):
    def test_full_canonical_replay_passes_all_invariants(self) -> None:
        report = self.run_canonical()
        inv = report["invariants"]
        self.assertTrue(inv["all_ok"],
                         msg="\n".join(f"{c['name']}: {c['detail']}"
                                       for c in inv["checks"] if not c["ok"]))
        self.assertEqual(inv["total"], 25)
        self.assertEqual("CP-MEASURE-SAMPLE-OLD",
                         report["resume"]["checkpoint_id"])
        outcomes = {p["order_id"]: p["outcome"] for p in report["processed"]}
        self.assertEqual("COMPLETED", outcomes["COURSE-CONT-01"])
        self.assertEqual("COMPLETED_AFTER_CONT_RETURN", outcomes["COURSE-DEMO-02"])
        self.assertEqual("COMPLETED_LATE_AFTER_DEBT", outcomes["COURSE-NEW-03"])
        self.assertEqual("BLOCKED_EVIDENCE", outcomes["COURSE-FAKE-04"])
        self.assertEqual("BLOCKED_PERMISSION", outcomes["COURSE-REVOKE-05"])

    def test_continuation_and_demo_records_and_fixture_returns(self) -> None:
        self.run_canonical()
        self.assertIsNotNone(self.store.find("calibration_receipts", id="MEAS-CONT-ALPHA-01"))
        self.assertIsNotNone(self.store.find("signoffs", id="SIGN-CONT-MEAS"))
        self.assertEqual("COMPLETED",
                         self.store.get("course_orders", "COURSE-CONT-01")["status"])
        seq = [e["id"] for e in self.store.data["fixture_events"]
               if e["fixture_id"] == "FIX-PP-OLD-01"]
        self.assertEqual(
            ["FXEV-CONT-CHECKOUT", "FXEV-CONT-RETURN",
             "FXEV-DEMO-CHECKOUT", "FXEV-DEMO-RETURN"], seq)
        self.assertTrue(self.store.find("fixture_events", id="FXEV-CONT-RETURN")
                        .get("return_record_ref"))
        self.assertIsNotNone(self.store.find("calibration_receipts", id="MEAS-DEMO-GAMMA-01"))
        self.assertIsNotNone(self.store.find("signoffs", id="SIGN-DEMO-MEAS"))
        self.assertEqual("FREE", fixture_state(self.store, "FIX-PP-OLD-01")["state"])

    def test_new_order_debt_then_full_completion_same_order(self) -> None:
        self.run_canonical()
        debt = self.store.get("debts", "DEBT-NEW-03-AM")
        self.assertEqual("FULFILLED", debt["status"])
        self.assertEqual(["OPEN", "FULFILLED"], [h["status"] for h in debt["status_history"]])
        self.assertEqual([1, 2], [r["stage"] for r in (
            self.store.get("calibration_receipts", "ZERO-NEW-PM-S1"),
            self.store.get("calibration_receipts", "ZERO-NEW-PM-S2"))])
        self.assertIsNotNone(self.store.find("calibration_receipts", id="MEAS-NEW-BETA-01"))
        self.assertIsNotNone(self.store.find("signoffs", id="SIGN-NEW-MEAS"))
        cap = slot_window_capacity(self.store, "SLOTWIN-NEW-PM-D2")
        self.assertEqual([1, 2], cap["used_stages"])

    def test_negative_orders_leave_no_fake_signoffs(self) -> None:
        self.run_canonical()
        self.assertIsNone(self.store.find("signoffs", id="SIGN-FAKE-ZERO-ATTEMPT"))
        self.assertIsNone(self.store.find("signoffs", id="SIGN-REVOKE-MEAS-ATTEMPT"))
        self.assertIsNone(self.store.find("calibration_receipts", id="MEAS-REVOKE-ALPHA-ATTEMPT"))
        self.assertTrue(self.store.find("paper_records", id="PAPER-FAKE-BACKFILL")
                        .get("accepted_as_evidence") is False)
        denials = {d["id"]: d["code"] for d in self.store.data["denials"]}
        self.assertEqual("EVIDENCE_NOT_DONE", denials["DENY-FAKE-SIGN"])
        self.assertEqual(DENIAL_PERMISSION, denials["DENY-REVOKE-SIGN"])

    def test_replay_is_idempotent(self) -> None:
        report1 = run_canonical(self.store)
        report2 = run_canonical(self.store)
        self.assertTrue(report1["invariants"]["all_ok"])
        self.assertTrue(report2["invariants"]["all_ok"])
        ids = [r["id"] for r in self.store.data["fixture_events"]]
        self.assertEqual(len(ids), len(set(ids)))
        debt = self.store.get("debts", "DEBT-NEW-03-AM")
        self.assertEqual(2, len(debt["status_history"]))


class CliTests(CalibTestCase):
    def test_module_cli_seed_run_verify(self) -> None:
        path = self.dir / "cli.json"
        self.assertEqual(0, calib_main(["seed", "--data", str(path),
                                        "--desk-data", str(self.desk_path)]))
        self.assertEqual(0, calib_main(["run", "--data", str(path), "--json"]))
        self.assertEqual(0, calib_main(["verify", "--data", str(path)]))
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(SERVICE_ID, payload["service_id"])

    def test_verify_fails_on_unprocessed_seed(self) -> None:
        path = self.dir / "unprocessed.json"
        calib_main(["seed", "--data", str(path), "--desk-data", str(self.desk_path)])
        self.assertEqual(2, calib_main(["verify", "--data", str(path)]))

    def test_main_desk_cli_calib_verify(self) -> None:
        from remediation_desk.cli import main as desk_main
        path = self.dir / "deskcli.json"
        rc = desk_main(["calib-seed", "--data", str(path),
                        "--desk-data", str(self.desk_path)])
        self.assertEqual(0, rc)
        rc = desk_main(["calib-run", "--data", str(path)])
        self.assertEqual(0, rc)
        rc = desk_main(["calib-verify", "--data", str(path)])
        self.assertEqual(0, rc)


if __name__ == "__main__":
    unittest.main()
