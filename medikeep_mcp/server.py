"""MCP server exposing MediKeep medical records as LLM tools.

The server wraps the MediKeep REST API (see ``medikeep_mcp.client``) and
registers its endpoints as MCP tools. Read tools are always available; write
(mutating) tools are only registered when ``MCP_ALLOW_WRITE=true``.

Run standalone over HTTP (for Open WebUI or any remote MCP client):

    python -m medikeep_mcp.server --transport http

or over stdio for a local MCP client:

    python -m medikeep_mcp.server --transport stdio

Configuration is read from the environment (see ``medikeep_mcp.config``).
"""

from __future__ import annotations

import argparse
import logging
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from medikeep_mcp import __version__
from medikeep_mcp.client import MediKeepClient, MediKeepError
from medikeep_mcp.config import Config, load_config

logger = logging.getLogger("medikeep-mcp")

# Record types accepted by the /search/ endpoint (plural keys of
# SEARCH_TYPE_MODELS in app/api/v1/endpoints/search.py).
SEARCH_TYPES = (
    "medications",
    "conditions",
    "lab_results",
    "procedures",
    "immunizations",
    "treatments",
    "encounters",
    "allergies",
    "injuries",
    "symptoms",
    "medical_equipment",
    "blood_donations",
    "imaging_studies",
    "vitals",
)


def build_server(cfg: Config, client: Optional[MediKeepClient] = None) -> MCPServer:
    """Create the MCPServer with all tools registered against ``client``.

    ``client`` may be injected by tests; a default client using ``cfg`` is
    created otherwise.
    """
    client = client or MediKeepClient(
        cfg.base_url,
        username=cfg.username,
        password=cfg.password,
        totp_secret=cfg.totp_secret,
        api_token=cfg.api_token,
        timeout=cfg.request_timeout,
    )

    server = MCPServer(
        name="medikeep",
        description="MediKeep medical records (read, and write when enabled)",
        instructions=(
            "Tools for the user's medical records stored in MediKeep. "
            "Use search_records to find records across types, or the list_* "
            "tools for one record type. List tools return {items, count, "
            "has_more}: when has_more is true the list was truncated, so "
            "call the tool again with a larger skip (and/or limit) to get "
            "the next page. Measured lab values are components, not lab "
            "results: use get_lab_components for one result's values or "
            "search_lab_components to find a measurement by name. "
            "Read tools default to the ACTIVE patient's records. "
            "get_patient_profile returns the active patient and its "
            "patient_id; use list_accessible_patients to see the other "
            "patients the user manages and pass one of their ids as the "
            "patient_id argument of a read tool to fetch that patient's "
            "records instead (e.g. family members). Write tools (add_*) "
            "are only present when the server was started with "
            "MCP_ALLOW_WRITE=true. Dates use ISO format (YYYY-MM-DD)."
        ),
    )

    def api(method: str, path: str, **kwargs: Any) -> Any:
        """Call the MediKeep API, surfacing API errors as ToolErrors.

        MediKeep's list endpoints return bare JSON arrays, but the MCP SDK
        renders list/tuple tool results as a sequence of content blocks — an
        empty array would produce *no* content at all. Array bodies are
        wrapped in an object so every tool returns structured JSON.

        The list endpoints paginate with skip/limit and report no total
        count, so a full page silently hides any remaining records. The
        wrapper therefore adds a ``has_more`` flag: when as many records
        came back as the requested limit, the list may continue past this
        window and a ``hint`` tells the caller how to fetch the next page.
        """
        try:
            result = getattr(client, method)(path, **kwargs)
        except MediKeepError as exc:
            raise ToolError(str(exc)) from exc
        if isinstance(result, list):
            payload: dict[str, Any] = {"items": result, "count": len(result)}
            limit = kwargs.get("limit")
            if isinstance(limit, int) and limit > 0:
                if len(result) >= limit:
                    next_skip = int(kwargs.get("skip") or 0) + len(result)
                    payload["has_more"] = True
                    payload["hint"] = (
                        f"Results were truncated at limit={limit}; more records "
                        f"may exist. Call the same tool again with skip={next_skip} "
                        "(and/or a larger limit) to fetch the next page."
                    )
                else:
                    payload["has_more"] = False
            return payload
        return result

    # ------------------------------------------------------------------ #
    # Read tools (always available)
    # ------------------------------------------------------------------ #

    @server.tool()
    def search_records(
        q: Optional[str] = None,
        types: Optional[list[str]] = None,
        sort: str = "relevance",
        limit: int = 20,
        skip: int = 0,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        patient_id: Optional[int] = None,
    ):
        """Search medical records across all record types in one call.

        Omit q to list recent records instead of searching.

        Args:
            q: Free-text search query (e.g. a drug name, symptom, or lab test).
            types: Restrict to specific record types, e.g. ["medications", "lab_results"].
                Valid types: medications, conditions, lab_results, procedures,
                immunizations, treatments, encounters, allergies, injuries,
                symptoms, medical_equipment, blood_donations, imaging_studies, vitals.
            sort: "relevance" (default), "date_desc", "date_asc" or "title".
            limit: Max results per type (1-100).
            skip: Pagination offset.
            date_from: Only records from this date onwards (YYYY-MM-DD).
            date_to: Only records up to this date (YYYY-MM-DD).
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "search/",
            q=q,
            types=types,
            sort=sort,
            limit=limit,
            skip=skip,
            date_from=date_from,
            date_to=date_to,
            patient_id=patient_id,
        )

    @server.tool()
    def get_patient_profile():
        """Get the user's active patient profile (demographics, contact details).

        Returns the patient the user is currently viewing (their "active"
        patient), which is the same patient whose records the read tools
        return — so the patient_id here matches the data. Use
        list_accessible_patients to see other patients the user manages.
        The returned patient_id is needed as an argument for write tools.
        """
        try:
            profile = api("get", "patient-management/active/current")
        except ToolError:
            # Endpoint unavailable (older MediKeep) — fall back to the
            # user's own record.
            profile = None
        if profile is None:
            # No active patient is set: fall back to the user's own record.
            return api("get", "patients/me")
        return profile

    @server.tool()
    def list_accessible_patients():
        """List all patients the user can view (self, family, shared).

        Returns each accessible patient's id, name, relationship and
        permission level. Use it to find the patient_id to pass to the write
        tools when the user manages more than one person's records.
        """
        return api("get", "patient-management/")

    @server.tool()
    def get_dashboard_stats():
        """Get summary dashboard statistics for the user's records
        (counts of active medications, conditions, upcoming appointments, etc.)."""
        return api("get", "patients/me/dashboard-stats")

    @server.tool()
    def get_recent_activity(limit: int = 15, patient_id: Optional[int] = None):
        """Get recent medical activity (medication updates, lab results,
        immunizations, conditions, procedures, treatments, encounters,
        insurance, ...), newest first.

        Args:
            limit: Max activities to return (1-50).
            patient_id: Only this patient's activity (see
                list_accessible_patients); default: the active patient.
        """
        # Without an explicit patient, scope the feed to the active
        # patient — the same patient whose records the read tools return
        # (see get_patient_profile). The endpoint's own default would pick
        # the user's highest-ID patient record, which may belong to a
        # different person.
        if patient_id is None:
            try:
                profile = api("get", "patient-management/active/current")
            except ToolError:
                profile = None
            if isinstance(profile, dict):
                patient_id = profile.get("id")
        # The endpoint caps limit at 50; clamp instead of erroring.
        params: dict[str, Any] = {"limit": min(max(limit, 1), 50)}
        if patient_id is not None:
            params["patient_id"] = patient_id
        return api("get", "patients/recent-activity/", **params)

    @server.tool()
    def list_medications(
        name: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List medications.

        Args:
            name: Filter by medication name (partial match).
            status: Filter by status: active, stopped, on-hold, completed, cancelled.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "medications/",
            name=name,
            status=status,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def get_medication(medication_id: int):
        """Get one medication by its ID (with related details).

        Args:
            medication_id: The medication's ID (see list_medications).
        """
        return api("get", f"medications/{medication_id}")

    @server.tool()
    def list_conditions(
        status: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List diagnosed conditions.

        Args:
            status: Filter by status: active, inactive, resolved, chronic, recurrence, relapse.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "conditions/",
            status=status,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_allergies(
        allergen: Optional[str] = None,
        severity: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List known allergies.

        Args:
            allergen: Filter by allergen name (e.g. "peanut").
            severity: Filter by severity (none, mild, moderate, severe, life-threatening).
            status: Filter by status: active, inactive, resolved, unconfirmed.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "allergies/",
            allergen=allergen,
            severity=severity,
            status=status,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_immunizations(
        vaccine_name: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List immunizations (vaccines received).

        Args:
            vaccine_name: Filter by vaccine name (partial match).
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "immunizations/",
            vaccine_name=vaccine_name,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_procedures(
        status: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List medical procedures.

        Args:
            status: Filter by status: scheduled, in_progress, completed, cancelled, postponed.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "procedures/",
            status=status,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_treatments(
        condition_id: Optional[int] = None,
        status: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List treatments (therapy plans, e.g. physiotherapy, medication plans).

        Args:
            condition_id: Only treatments linked to this condition (see list_conditions).
            status: Filter by status: planned, active, in_progress, completed, cancelled, on_hold.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "treatments/",
            condition_id=condition_id,
            status=status,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_encounters(
        practitioner_id: Optional[int] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List clinical encounters (visits to practitioners).

        Args:
            practitioner_id: Only encounters with this practitioner.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "encounters/",
            practitioner_id=practitioner_id,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_practitioners(
        specialty_id: Optional[int] = None,
        practice_id: Optional[int] = None,
        limit: int = 50,
        skip: int = 0,
    ):
        """List the user's practitioners (doctors, specialists, clinics) —
        the contacts referenced by lab results, encounters and treatments.

        User-level data (the account's contact list), not per-patient, so
        it takes no patient_id.

        Args:
            specialty_id: Only practitioners in this medical specialty.
            practice_id: Only practitioners at this practice/clinic.
            limit: Max records to return.
            skip: Pagination offset.
        """
        return api(
            "get",
            "practitioners/",
            specialty_id=specialty_id,
            practice_id=practice_id,
            limit=limit,
            skip=skip,
        )

    @server.tool()
    def list_lab_results(
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List lab results (individual tests and panels, newest first).

        Args:
            limit: Max records to return (1-1000).
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "lab-results/",
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def get_lab_result(lab_result_id: int):
        """Get one lab result by its ID, including its attached files.

        Use it to inspect a test or panel in full — the list tool omits
        attached files and returns only summary fields. The measured
        values themselves live in the result's components: call
        get_lab_components for them.

        Args:
            lab_result_id: The lab result's ID (see list_lab_results).
        """
        return api("get", f"lab-results/{lab_result_id}")

    @server.tool()
    def get_lab_components(lab_result_id: int, limit: int = 200, skip: int = 0):
        """Get the individual measured values of a lab result (its components).

        This is where the actual numbers live: each lab result (e.g. a
        "Complete blood count" panel) holds components such as Hemoglobin,
        Glucose, or serum iron, each with its value, unit, and reference
        range. The lab result record itself usually has value=null.

        Args:
            lab_result_id: The lab result's ID (see list_lab_results).
            limit: Max components to return (1-1000).
            skip: Pagination offset.
        """
        return api(
            "get",
            f"lab-test-components/lab-result/{lab_result_id}/components",
            limit=limit,
            skip=skip,
        )

    @server.tool()
    def search_lab_components(
        query: str,
        category: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """Search measured lab values by test name, abbreviation, or code.

        Use it to find specific measurements (e.g. "iron", "ferrytyna",
        "HbA1c") across all of the patient's lab results. Matching ignores
        case and diacritics, so "zelazo" finds "Żelazo w surowicy". Each
        match includes the value, unit, reference range, and the parent
        lab_result_id for context.

        Args:
            query: Search text (test name, abbreviation, or test code);
                diacritics optional ("zelazo" = "żelazo").
            category: Only components in this category.
            status: Only components with this status (e.g. "abnormal").
            limit: Max components to return (1-1000).
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "lab-test-components/components/search",
            q=query,
            category=category,
            status=status,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_vitals(
        vital_type: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        days: Optional[int] = None,
        glucose_context: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List vitals readings (blood pressure, heart rate, temperature,
        weight, oxygen saturation, blood glucose, ...).

        Args:
            vital_type: Filter by type: blood_pressure, heart_rate, temperature,
                weight, oxygen_saturation, blood_glucose.
            start_date: Readings from this date onwards (YYYY-MM-DD).
            end_date: Readings up to this date (YYYY-MM-DD).
            days: Readings from the last N days (alternative to the date range).
            glucose_context: For blood glucose: fasting, before_meal, after_meal, random.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "vitals/",
            vital_type=vital_type,
            start_date=start_date,
            end_date=end_date,
            days=days,
            glucose_context=glucose_context,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_symptoms(
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List symptom definitions (each symptom has individual occurrences).

        Args:
            status: Filter by status: active, resolved, recurring.
            search: Filter by symptom name (partial match).
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "symptoms/",
            status=status,
            search=search,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_symptom_occurrences(
        symptom_id: int,
        limit: int = 100,
        skip: int = 0,
    ):
        """List the episodes (occurrences) of one symptom: when it flared
        up, severity, duration, and triggers.

        list_symptoms returns the symptom definitions; the actual episode
        history — what a medical review usually needs — lives here.

        Args:
            symptom_id: The symptom's ID (see list_symptoms).
            limit: Max records to return.
            skip: Pagination offset.
        """
        return api(
            "get",
            f"symptoms/{symptom_id}/occurrences",
            limit=limit,
            skip=skip,
        )

    @server.tool()
    def list_injuries(
        status: Optional[str] = None,
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List injuries.

        Args:
            status: Filter by status: active, healing, resolved, chronic.
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "injuries/",
            status=status,
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    @server.tool()
    def list_imaging_studies(
        limit: int = 50,
        skip: int = 0,
        patient_id: Optional[int] = None,
    ):
        """List imaging studies (X-ray, CT, MRI, ultrasound reports), newest first.

        Args:
            limit: Max records to return.
            skip: Pagination offset.
            patient_id: Only this patient's records (see
                list_accessible_patients); default: the active patient.
        """
        return api(
            "get",
            "imaging-studies/",
            limit=limit,
            skip=skip,
            patient_id=patient_id,
        )

    # ------------------------------------------------------------------ #
    # Write tools (only when MCP_ALLOW_WRITE=true)
    # ------------------------------------------------------------------ #
    if cfg.allow_write:
        logger.info("MCP_ALLOW_WRITE is enabled: registering write tools")

        @server.tool()
        def add_medication(
            medication_name: str,
            patient_id: int,
            medication_type: str = "prescription",
            dosage: Optional[str] = None,
            frequency: Optional[str] = None,
            route: Optional[str] = None,
            indication: Optional[str] = None,
            status: str = "active",
            effective_period_start: Optional[str] = None,
            effective_period_end: Optional[str] = None,
            notes: Optional[str] = None,
            side_effects: Optional[str] = None,
            practitioner_id: Optional[int] = None,
        ):
            """Add a new medication to the record.

            Args:
                medication_name: Name of the medication (e.g. "Aspirin 81mg").
                patient_id: Target patient ID (from get_patient_profile).
                medication_type: prescription, otc, supplement or herbal.
                dosage: Dose per administration (e.g. "200mg").
                frequency: How often it is taken (e.g. "twice daily").
                route: How it is taken (e.g. "oral", "topical").
                indication: What it is prescribed for.
                status: active (default), stopped, on-hold, completed or cancelled.
                effective_period_start: First day taken (YYYY-MM-DD).
                effective_period_end: Last day taken (YYYY-MM-DD).
                notes: Free-form notes.
                side_effects: Known/experienced side effects.
                practitioner_id: Prescribing practitioner ID, if any.
            """
            return api(
                "post",
                "medications/",
                medication_name=medication_name,
                patient_id=patient_id,
                medication_type=medication_type,
                dosage=dosage,
                frequency=frequency,
                route=route,
                indication=indication,
                status=status,
                effective_period_start=effective_period_start,
                effective_period_end=effective_period_end,
                notes=notes,
                side_effects=side_effects,
                practitioner_id=practitioner_id,
            )

        @server.tool()
        def add_vital(
            patient_id: int,
            recorded_date: str,
            systolic_bp: Optional[int] = None,
            diastolic_bp: Optional[int] = None,
            heart_rate: Optional[int] = None,
            temperature: Optional[float] = None,
            weight: Optional[float] = None,
            height: Optional[float] = None,
            oxygen_saturation: Optional[float] = None,
            respiratory_rate: Optional[int] = None,
            blood_glucose: Optional[float] = None,
            a1c: Optional[float] = None,
            glucose_context: Optional[str] = None,
            bmi: Optional[float] = None,
            pain_scale: Optional[int] = None,
            notes: Optional[str] = None,
            location: Optional[str] = None,
        ):
            """Record a vitals measurement (provide at least one reading).

            Args:
                patient_id: Target patient ID (from get_patient_profile).
                recorded_date: When the measurement was taken (YYYY-MM-DD or ISO datetime).
                systolic_bp: Systolic blood pressure (mmHg).
                diastolic_bp: Diastolic blood pressure (mmHg).
                heart_rate: Heart rate (beats/min).
                temperature: Body temperature (Celsius).
                weight: Body weight (kg).
                height: Height (cm).
                oxygen_saturation: SpO2 (%).
                respiratory_rate: Breaths per minute.
                blood_glucose: Blood glucose (mg/dL).
                a1c: HbA1c (%).
                glucose_context: For blood_glucose only: fasting, before_meal, after_meal, random.
                bmi: Body mass index.
                pain_scale: Pain level 0-10.
                notes: Free-form notes.
                location: Where it was measured (e.g. "home", "clinic").
            """
            return api(
                "post",
                "vitals/",
                patient_id=patient_id,
                recorded_date=recorded_date,
                systolic_bp=systolic_bp,
                diastolic_bp=diastolic_bp,
                heart_rate=heart_rate,
                temperature=temperature,
                weight=weight,
                height=height,
                oxygen_saturation=oxygen_saturation,
                respiratory_rate=respiratory_rate,
                blood_glucose=blood_glucose,
                a1c=a1c,
                glucose_context=glucose_context,
                bmi=bmi,
                pain_scale=pain_scale,
                notes=notes,
                location=location,
            )

        @server.tool()
        def add_symptom(
            symptom_name: str,
            patient_id: int,
            first_occurrence_date: str,
            category: Optional[str] = None,
            status: str = "active",
            is_chronic: bool = False,
            resolved_date: Optional[str] = None,
            typical_triggers: Optional[list[str]] = None,
            general_notes: Optional[str] = None,
        ):
            """Add a new symptom definition to the record. Individual episodes
            are then logged with log_symptom_occurrence.

            Args:
                symptom_name: Name of the symptom (e.g. "migraine").
                patient_id: Target patient ID (from get_patient_profile).
                first_occurrence_date: Date of the first occurrence (YYYY-MM-DD).
                category: Optional category (e.g. "neurological").
                status: active (default), resolved or recurring.
                is_chronic: True for a chronic, long-standing symptom.
                resolved_date: When the symptom was resolved (YYYY-MM-DD), if it is.
                typical_triggers: List of known triggers.
                general_notes: Free-form notes.
            """
            return api(
                "post",
                "symptoms/",
                symptom_name=symptom_name,
                patient_id=patient_id,
                first_occurrence_date=first_occurrence_date,
                category=category,
                status=status,
                is_chronic=is_chronic,
                resolved_date=resolved_date,
                typical_triggers=typical_triggers,
                general_notes=general_notes,
            )

        @server.tool()
        def log_symptom_occurrence(
            symptom_id: int,
            occurrence_date: str,
            severity: str,
            pain_scale: Optional[int] = None,
            duration: Optional[str] = None,
            time_of_day: Optional[str] = None,
            location: Optional[str] = None,
            triggers: Optional[list[str]] = None,
            relief_methods: Optional[list[str]] = None,
            associated_symptoms: Optional[list[str]] = None,
            impact_level: Optional[str] = None,
            notes: Optional[str] = None,
        ):
            """Log an individual occurrence/episode of an existing symptom.

            Args:
                symptom_id: The symptom to log against (see list_symptoms).
                occurrence_date: Date of this episode (YYYY-MM-DD).
                severity: none, mild, moderate, severe or critical.
                pain_scale: Pain level 0-10.
                duration: How long it lasted (e.g. "4 hours").
                time_of_day: morning, afternoon, evening or night.
                location: Where it happened.
                triggers: What triggered the episode.
                relief_methods: What helped.
                associated_symptoms: Other symptoms present during the episode.
                impact_level: no_impact, mild, moderate, severe or debilitating.
                notes: Free-form notes.
            """
            return api(
                "post",
                f"symptoms/{symptom_id}/occurrences",
                occurrence_date=occurrence_date,
                severity=severity,
                pain_scale=pain_scale,
                duration=duration,
                time_of_day=time_of_day,
                location=location,
                triggers=triggers,
                relief_methods=relief_methods,
                associated_symptoms=associated_symptoms,
                impact_level=impact_level,
                notes=notes,
            )

        @server.tool()
        def add_condition(
            diagnosis: str,
            patient_id: int,
            condition_name: Optional[str] = None,
            onset_date: Optional[str] = None,
            end_date: Optional[str] = None,
            status: str = "active",
            severity: Optional[str] = None,
            icd10_code: Optional[str] = None,
            snomed_code: Optional[str] = None,
            notes: Optional[str] = None,
        ):
            """Add a new diagnosed condition to the record.

            Args:
                diagnosis: The diagnosis (e.g. "Type 2 diabetes").
                patient_id: Target patient ID (from get_patient_profile).
                condition_name: Short display name (defaults to the diagnosis).
                onset_date: When the condition started (YYYY-MM-DD).
                end_date: When it ended (YYYY-MM-DD), if it did.
                status: active (default), inactive, resolved, chronic, recurrence or relapse.
                severity: none, mild, moderate, severe or life-threatening.
                icd10_code: ICD-10 code, if known.
                snomed_code: SNOMED CT code, if known.
                notes: Free-form notes.
            """
            return api(
                "post",
                "conditions/",
                diagnosis=diagnosis,
                patient_id=patient_id,
                condition_name=condition_name,
                onset_date=onset_date,
                end_date=end_date,
                status=status,
                severity=severity,
                icd10_code=icd10_code,
                snomed_code=snomed_code,
                notes=notes,
            )

        @server.tool()
        def add_allergy(
            allergen: str,
            severity: str,
            patient_id: int,
            status: str = "active",
            reaction: Optional[str] = None,
            onset_date: Optional[str] = None,
            notes: Optional[str] = None,
        ):
            """Add a new allergy to the record.

            Args:
                allergen: What the patient is allergic to (e.g. "penicillin").
                severity: none, mild, moderate, severe or life-threatening.
                patient_id: Target patient ID (from get_patient_profile).
                status: active (default), inactive, resolved or unconfirmed.
                reaction: Typical reaction (e.g. "hives, difficulty breathing").
                onset_date: When the allergy was identified (YYYY-MM-DD).
                notes: Free-form notes.
            """
            return api(
                "post",
                "allergies/",
                allergen=allergen,
                severity=severity,
                patient_id=patient_id,
                status=status,
                reaction=reaction,
                onset_date=onset_date,
                notes=notes,
            )

        @server.tool()
        def add_immunization(
            vaccine_name: str,
            date_administered: str,
            patient_id: int,
            vaccine_trade_name: Optional[str] = None,
            dose_number: Optional[int] = None,
            lot_number: Optional[str] = None,
            ndc_number: Optional[str] = None,
            manufacturer: Optional[str] = None,
            site: Optional[str] = None,
            route: Optional[str] = None,
            expiration_date: Optional[str] = None,
            location: Optional[str] = None,
            notes: Optional[str] = None,
        ):
            """Record a vaccination (immunization) that was administered.

            Args:
                vaccine_name: Name of the vaccine (e.g. "influenza").
                date_administered: Date the vaccine was given (YYYY-MM-DD).
                patient_id: Target patient ID (from get_patient_profile).
                vaccine_trade_name: Brand name of the vaccine, if any.
                dose_number: Dose number in the series (1, 2, ...).
                lot_number: Lot/batch number, if known.
                ndc_number: NDC number, if known.
                manufacturer: Vaccine manufacturer.
                site: Injection site (e.g. "left arm").
                route: Administration route (e.g. "intramuscular").
                expiration_date: Vaccine expiration date (YYYY-MM-DD), if known.
                location: Where it was administered.
                notes: Free-form notes.
            """
            return api(
                "post",
                "immunizations/",
                vaccine_name=vaccine_name,
                date_administered=date_administered,
                patient_id=patient_id,
                vaccine_trade_name=vaccine_trade_name,
                dose_number=dose_number,
                lot_number=lot_number,
                ndc_number=ndc_number,
                manufacturer=manufacturer,
                site=site,
                route=route,
                expiration_date=expiration_date,
                location=location,
                notes=notes,
            )

        @server.tool()
        def add_lab_result(
            test_name: str,
            patient_id: int,
            is_panel: bool = False,
            value: Optional[float] = None,
            unit: Optional[str] = None,
            ref_range_min: Optional[float] = None,
            ref_range_max: Optional[float] = None,
            ref_range_text: Optional[str] = None,
            test_code: Optional[str] = None,
            test_category: Optional[str] = None,
            facility: Optional[str] = None,
            status: str = "ordered",
            labs_result: Optional[str] = None,
            ordered_date: Optional[str] = None,
            completed_date: Optional[str] = None,
            notes: Optional[str] = None,
        ):
            """Record a lab test result (a single test, or a panel).

            Args:
                test_name: Name of the test (e.g. "Hemoglobin A1c").
                patient_id: Target patient ID (from get_patient_profile).
                is_panel: True when this is a panel of multiple tests rather
                    than a single quantitative test.
                value: Numeric result (for a single quantitative test).
                unit: Unit of the value (e.g. "g/dL").
                ref_range_min: Lower bound of the reference range.
                ref_range_max: Upper bound of the reference range.
                ref_range_text: Reference range as text (e.g. "3.8 - 5.4").
                test_code: LOINC/CPT test code, if known.
                test_category: Category (e.g. "metabolic").
                facility: Lab/facility that ran the test.
                status: ordered (default), in_progress, completed or cancelled.
                labs_result: Result as reported text (e.g. "negative").
                ordered_date: When the test was ordered (YYYY-MM-DD).
                completed_date: When the test was completed (YYYY-MM-DD).
                notes: Free-form notes.
            """
            return api(
                "post",
                "lab-results/",
                test_name=test_name,
                patient_id=patient_id,
                is_panel=is_panel,
                value=value,
                unit=unit,
                ref_range_min=ref_range_min,
                ref_range_max=ref_range_max,
                ref_range_text=ref_range_text,
                test_code=test_code,
                test_category=test_category,
                facility=facility,
                status=status,
                labs_result=labs_result,
                ordered_date=ordered_date,
                completed_date=completed_date,
                notes=notes,
            )

        @server.tool()
        def add_encounter(
            reason: str,
            date: str,
            patient_id: int,
            practitioner_id: Optional[int] = None,
            visit_type: Optional[str] = None,
            chief_complaint: Optional[str] = None,
            diagnosis: Optional[str] = None,
            treatment_plan: Optional[str] = None,
            follow_up_instructions: Optional[str] = None,
            duration_minutes: Optional[int] = None,
            location: Optional[str] = None,
            priority: Optional[str] = None,
            notes: Optional[str] = None,
        ):
            """Record a clinical encounter (a visit to a practitioner).

            Args:
                reason: Why the visit happened (e.g. "annual checkup").
                date: Date of the visit (YYYY-MM-DD).
                patient_id: Target patient ID (from get_patient_profile).
                practitioner_id: The practitioner seen, if known.
                visit_type: Type of visit (e.g. "in-person", "telehealth").
                chief_complaint: Chief complaint.
                diagnosis: Diagnosis from the visit, if any.
                treatment_plan: Agreed treatment plan.
                follow_up_instructions: Given follow-up instructions.
                duration_minutes: Length of the visit in minutes.
                location: Where the visit took place.
                priority: routine (default), urgent or emergency.
                notes: Free-form notes.
            """
            return api(
                "post",
                "encounters/",
                reason=reason,
                date=date,
                patient_id=patient_id,
                practitioner_id=practitioner_id,
                visit_type=visit_type,
                chief_complaint=chief_complaint,
                diagnosis=diagnosis,
                treatment_plan=treatment_plan,
                follow_up_instructions=follow_up_instructions,
                duration_minutes=duration_minutes,
                location=location,
                priority=priority,
                notes=notes,
            )

        @server.tool()
        def add_treatment(
            treatment_name: str,
            patient_id: int,
            mode: str = "simple",
            treatment_type: Optional[str] = None,
            description: Optional[str] = None,
            start_date: Optional[str] = None,
            end_date: Optional[str] = None,
            frequency: Optional[str] = None,
            treatment_category: Optional[str] = None,
            outcome: Optional[str] = None,
            location: Optional[str] = None,
            dosage: Optional[str] = None,
            status: Optional[str] = None,
            practitioner_id: Optional[int] = None,
            condition_id: Optional[int] = None,
            notes: Optional[str] = None,
        ):
            """Add a treatment plan to the record.

            Args:
                treatment_name: Name of the treatment (e.g. "physiotherapy").
                patient_id: Target patient ID (from get_patient_profile).
                mode: simple (default) or advanced.
                treatment_type: Type (e.g. "physical therapy", "medication").
                description: What the treatment involves.
                start_date: Start date (YYYY-MM-DD).
                end_date: End date (YYYY-MM-DD).
                frequency: How often (e.g. "3x per week").
                treatment_category: Category.
                outcome: Outcome (e.g. "recovered"), if known.
                location: Where the treatment takes place.
                dosage: Dosage, when applicable.
                status: planned, active, in_progress, completed, cancelled or on_hold.
                practitioner_id: Treating practitioner, if any.
                condition_id: Related condition ID (see list_conditions), if any.
                notes: Free-form notes.
            """
            return api(
                "post",
                "treatments/",
                treatment_name=treatment_name,
                patient_id=patient_id,
                mode=mode,
                treatment_type=treatment_type,
                description=description,
                start_date=start_date,
                end_date=end_date,
                frequency=frequency,
                treatment_category=treatment_category,
                outcome=outcome,
                location=location,
                dosage=dosage,
                status=status,
                practitioner_id=practitioner_id,
                condition_id=condition_id,
                notes=notes,
            )

        @server.tool()
        def add_procedure(
            procedure_name: str,
            date: str,
            status: str,
            patient_id: int,
            procedure_type: Optional[str] = None,
            procedure_code: Optional[str] = None,
            description: Optional[str] = None,
            outcome: Optional[str] = None,
            facility: Optional[str] = None,
            procedure_setting: Optional[str] = None,
            procedure_complications: Optional[str] = None,
            procedure_duration: Optional[int] = None,
            practitioner_id: Optional[int] = None,
            anesthesia_type: Optional[str] = None,
            notes: Optional[str] = None,
        ):
            """Record a medical procedure (scheduled or already performed).

            Args:
                procedure_name: Name of the procedure (e.g. "appendectomy").
                date: Date (or scheduled date) of the procedure (YYYY-MM-DD).
                status: scheduled, in_progress, completed, cancelled or postponed.
                patient_id: Target patient ID (from get_patient_profile).
                procedure_type: Type (e.g. "surgical").
                procedure_code: CPT/ICD procedure code, if known.
                description: What was done.
                outcome: successful, abnormal, complications, inconclusive or pending.
                facility: Hospital/facility where it took place.
                procedure_setting: Setting (e.g. "outpatient").
                procedure_complications: Complications, if any.
                procedure_duration: Duration in minutes.
                practitioner_id: Performing practitioner, if any.
                anesthesia_type: Anesthesia used (e.g. "general").
                notes: Free-form notes.
            """
            return api(
                "post",
                "procedures/",
                procedure_name=procedure_name,
                date=date,
                status=status,
                patient_id=patient_id,
                procedure_type=procedure_type,
                procedure_code=procedure_code,
                description=description,
                outcome=outcome,
                facility=facility,
                procedure_setting=procedure_setting,
                procedure_complications=procedure_complications,
                procedure_duration=procedure_duration,
                practitioner_id=practitioner_id,
                anesthesia_type=anesthesia_type,
                notes=notes,
            )

    else:
        logger.info("MCP_ALLOW_WRITE is not set: write tools disabled (read-only server)")

    return server


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="medikeep-mcp",
        description="MCP server exposing MediKeep medical records as LLM tools.",
    )
    parser.add_argument(
        "--transport",
        choices=("http", "stdio"),
        default="http",
        help="MCP transport (default: http, i.e. streamable HTTP on /mcp)",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Bind host for the http transport (default: $MCP_HOST or 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Bind port for the http transport (default: $MCP_PORT or 8080)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"medikeep-mcp {__version__}",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    cfg = load_config()
    host = args.host or cfg.host
    port = args.port if args.port is not None else cfg.port

    if not cfg.username and not cfg.api_token:
        logger.warning(
            "Neither MEDIKEEP_USERNAME/MEDIKEEP_PASSWORD nor MEDIKEEP_API_TOKEN "
            "is set; tool calls will fail until credentials are configured"
        )

    server = build_server(cfg)

    if args.transport == "stdio":
        # Logging goes to stderr, which is safe for the stdio MCP transport.
        logger.info("Starting MediKeep MCP server over stdio")
        server.run(transport="stdio")
    else:
        logger.info(
            "Starting MediKeep MCP server at http://%s:%s/mcp (writes: %s)",
            host,
            port,
            "enabled" if cfg.allow_write else "disabled",
        )
        server.run(transport="streamable-http", host=host, port=port)


if __name__ == "__main__":
    main()
