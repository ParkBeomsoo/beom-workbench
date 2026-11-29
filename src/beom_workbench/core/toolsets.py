"""Which toolkit tools an automatic run's agent sees — by mode.

The tool server registers every tool for a person using the toolkit directly (repository analysis sessions). An automatic run
only needs the tools of its own flow: showing all 72 made agents call tools of another flow (a reference run called the
request-mode requirements tool and failed twice) and spend round trips loading tool definitions. Hiding is by flow, not by
guessing: every tool a mode's rules or a tool's next step names stays visible (the test suite checks this).
"""
from __future__ import annotations

# Tools of the repository analysis session (unit-by-unit review, findings, reports, setup) — no automatic run uses them.
ANALYSIS_SESSION = frozenset({
    "wb_unit_next", "wb_unit_context", "wb_unit_complete", "wb_unit_renew", "wb_units_list", "wb_inventory_build", "wb_file_classify",
    "wb_capabilities", "wb_finding_record", "wb_symbols_mark", "wb_unknown_record", "wb_unknown_update", "wb_unknowns_list",
    "wb_claim_review", "wb_claim_withdraw", "wb_claims_pending", "wb_evidence_get", "wb_report_coverage", "wb_report_export",
    "wb_doctor", "wb_setup_plan", "wb_repo_open", "wb_repo_close", "wb_repo_list", "wb_repo_status", "wb_customization_list",
    "wb_customization_record", "wb_customization_update", "wb_compare_versions", "wb_runtime_ingest", "wb_runtime_run",
})
# The person's own decisions — agents propose, people approve in the app (also blocked by the agent's settings).
HUMAN_ONLY = frozenset({"wb_port_approve"})

PORTING = frozenset({"wb_port_create", "wb_port_slice", "wb_report_features", "wb_license_scan"})   # reference runs
MAKING = frozenset({"wb_make_create", "wb_make_requirements"})                                        # request runs
LEDGER = frozenset({"wb_port_capture", "wb_port_verify", "wb_port_map", "wb_port_status", "wb_port_accept", "wb_port_finish"})
BRIEF = frozenset({"wb_brief_check", "wb_brief_screens"})                                             # plan runs
BUILD_FLOW = frozenset({"wb_plan_set", "wb_plan_progress", "wb_handoff", "wb_review", "wb_dictionary_add"})

_HIDDEN = {
    "request": ANALYSIS_SESSION | HUMAN_ONLY | PORTING | BRIEF | {"wb_make_create"},
    "reference": ANALYSIS_SESSION | HUMAN_ONLY | MAKING | BRIEF,
    "plan": ANALYSIS_SESSION | HUMAN_ONLY | PORTING | MAKING | LEDGER | {"wb_plan_set", "wb_plan_progress", "wb_dictionary_add",
                                                                        "wb_design_check", "wb_deps"},
    "free": ANALYSIS_SESSION | HUMAN_ONLY | PORTING | MAKING | LEDGER | BRIEF | BUILD_FLOW | {"wb_scope"},
}


def hidden(mode: str | None) -> frozenset:
    """이 모드의 실행에서 감출 도구 — 모르는 모드(또는 실행 밖)는 아무것도 감추지 않는다."""
    return frozenset(_HIDDEN.get(str(mode or ""), ()))
