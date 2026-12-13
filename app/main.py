"""API FastAPI principal do Copiloto Contábil da Reforma Tributária (MVP v0)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any, Literal, Optional

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.ai.copilot import get_ai_mode, handle_copilot_message
from app.ai.ofx_classifier import suggest_ofx_item_classification
from app.core.beta_auth import (
    COOKIE_NAME,
    BetaAuthError,
    BetaSession,
    decode_session_cookie,
    encode_session_cookie,
    is_beta_auth_enabled,
    verify_access_code,
)
from app.engine.demos import build_demo_caso1, build_demo_caso2
from app.engine.ofx_reconciler import reconcile_ofx_with_xmls
from app.engine.tax_engine import calculate_dossier, generate_default_editorial
from app.exporters.excel_exporter import export_dossier_excel
from app.exporters.html_renderer import render_dossier_html
from app.exporters.pdf_exporter import export_dossier_pdf_async
from app.models.dossie_state import (
    DossieInputs,
    DossieState,
    EditorialConfig,
    OfficeBranding,
    OfxClassificationSuggestion,
    SimplesSupplierItem,
    now_iso,
)
from app.parsers.ofx_parser import BankTransaction, parse_bank_csv, parse_ofx
from app.parsers.xml_nfe import NonFiscalXmlError, ParsedNfeDoc, parse_nfe_xml, summarize_parsed_nfe_docs
from app.services.cnpj_lookup import build_cached_cnpj_resolver
from app.storage import Storage

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
PUBLIC_SAMPLES_DIR = BASE_DIR / "public_samples"

app = FastAPI(title="Copiloto Contábil Reforma Tributária", version="0.1.0")
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


def _get_storage() -> Storage:
    return Storage()


def _session_payload(
    session: Optional[BetaSession],
    auth_required: bool,
    detail: Optional[str] = None,
) -> dict[str, Any]:
    expires_iso: Optional[str] = None
    remaining_hours: Optional[float] = None
    if session and session.expires_at is not None:
        expires_iso = datetime.fromtimestamp(session.expires_at, tz=timezone.utc).isoformat()
        remaining_hours = round(max(0.0, (session.expires_at - time.time()) / 3600.0), 1)

    payload: dict[str, Any] = {
        "auth_required": auth_required,
        "authenticated": session is not None,
        "label": session.label if session else None,
        "expires_at": expires_iso,
        "remaining_hours": remaining_hours,
    }
    if detail:
        payload["detail"] = detail
    return payload


def require_beta_session(request: Request) -> BetaSession:
    if not is_beta_auth_enabled():
        return BetaSession(owner_id="local", label="Local", expires_at=None, auth_required=False)

    cookie_val = request.cookies.get(COOKIE_NAME)
    if cookie_val:
        try:
            return decode_session_cookie(cookie_val)
        except BetaAuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    header_code = request.headers.get("X-Beta-Code")
    if header_code:
        try:
            return verify_access_code(header_code, _get_storage())
        except BetaAuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    raise HTTPException(status_code=401, detail="Informe seu código de acesso para entrar no beta fechado.")


class BetaLoginPayload(BaseModel):
    code: str = Field(..., min_length=1, max_length=120)


class BrandingUpdatePayload(OfficeBranding):
    save_as_default: bool = False


class OfxTogglePayload(BaseModel):
    active: Optional[bool] = None
    decision: Optional[Literal["confirmar", "descartar", "pendente"]] = None
    legal_reason: Optional[str] = Field(default=None, max_length=220)
    group_label: Optional[str] = Field(default=None, min_length=1, max_length=70)
    accountant_note: Optional[str] = Field(default=None, max_length=220)


class OfxSuggestPayload(BaseModel):
    accountant_description: str = Field(..., min_length=2, max_length=500)


class AnonymizationTogglePayload(BaseModel):
    anonymization_active: bool


class ChatRequestPayload(BaseModel):
    message: str = Field(..., min_length=1, max_length=1200)


class UploadMetadataPayload(BaseModel):
    client_name: str = Field(..., min_length=2, max_length=80)
    cnpj: str = Field(default="00.000.000/0001-00", max_length=24)
    sector: str = Field(default="servicos")
    uf: str = Field(default="SP", min_length=2, max_length=2)
    b2b_share_pct: float = Field(default=80.0, ge=0.0, le=100.0)
    current_regime: str = Field(default="simples_padrao")
    decision_window: str = Field(default="Janeiro/2027")
    annual_revenue: Optional[float] = Field(default=None, gt=0.0)
    annual_payroll: float = Field(default=360_000.0, ge=0.0)
    cmv_total: Optional[float] = Field(default=None, ge=0.0)
    purchases_with_nf: Optional[float] = Field(default=None, ge=0.0)
    icms_net_annual: float = Field(default=0.0, ge=0.0)
    iss_rate: float = Field(default=0.05, ge=0.0, le=0.05)
    lair_annual: float = Field(default=300_000.0, ge=0.0)
    annualize_ofx_factor: float = Field(default=1.0, gt=0.0, le=24.0)
    sector_reduction_pct: Literal[0, 30, 60] = 0
    is_demo_example: bool = False
    partial_sample_note: str = Field(default="", max_length=220)
    anonymization_active: bool = True


class PublicSamplesRunResponse(BaseModel):
    state: DossieState
    processed_xmls: list[str]
    processed_ofx: list[str]
    skipped_files: list[str]


def _require_dossier(dossier_id: str, owner_id: str = "local") -> DossieState:
    st = _get_storage().get_dossier(dossier_id, owner_id=owner_id)
    if st is None:
        raise HTTPException(status_code=404, detail=f"Dossiê '{dossier_id}' não encontrado.")
    return st


def _process_uploaded_batch(
    meta: UploadMetadataPayload,
    raw_files: list[tuple[str, bytes]],
    owner_id: str = "local",
) -> tuple[DossieState, list[str], list[str], list[str]]:
    xml_docs: list[ParsedNfeDoc] = []
    transactions: list[BankTransaction] = []
    processed_xmls: list[str] = []
    processed_ofx: list[str] = []
    skipped_files: list[str] = []

    for fname_orig, raw in raw_files:
        fname = (fname_orig or "").lower()
        if fname.endswith(".xml"):
            try:
                xml_docs.append(parse_nfe_xml(raw, company_cnpj=meta.cnpj, filename=fname_orig))
                processed_xmls.append(fname_orig)
            except NonFiscalXmlError:
                skipped_files.append(f"{fname_orig} (evento/protocolo)")
            except Exception as exc:
                raise HTTPException(status_code=422, detail=f"Erro ao ler XML '{fname_orig}': {exc}") from exc
        elif fname.endswith(".ofx"):
            transactions.extend(parse_ofx(raw, filename=fname_orig))
            processed_ofx.append(fname_orig)
        elif fname.endswith(".csv"):
            transactions.extend(parse_bank_csv(raw))
            processed_ofx.append(fname_orig)

    is_quick_sim = len(xml_docs) == 0 and len(transactions) == 0
    xml_summary = summarize_parsed_nfe_docs(xml_docs)
    factor = meta.annualize_ofx_factor

    annual_rev = meta.annual_revenue or max(xml_summary["sales_total"] * factor, 1_200_000.0)
    if meta.sector == "comercio":
        cmv_total = meta.cmv_total if meta.cmv_total is not None else round(xml_summary["purchases_total"] * factor, 2)
        purchases_nf = meta.purchases_with_nf if meta.purchases_with_nf is not None else 0.0
    else:
        cmv_total = meta.cmv_total if meta.cmv_total is not None else 0.0
        purchases_nf = (
            meta.purchases_with_nf
            if meta.purchases_with_nf is not None
            else round(xml_summary["purchases_total"] * factor, 2)
        )

    storage = _get_storage()
    cnpj_resolver = build_cached_cnpj_resolver(storage=storage, exclude_cnpj=meta.cnpj, max_lookups=15)
    audit_items = reconcile_ofx_with_xmls(
        transactions,
        xml_docs,
        annualize_factor=factor,
        company_cnpj=meta.cnpj,
        cnpj_resolver=cnpj_resolver,
    )

    suppliers_models = [
        SimplesSupplierItem(
            cnpj_masked=s["cnpj_masked"],
            supplier_name=s["supplier_name"],
            annual_purchases=round(s["annual_purchases"] * factor, 2),
            xml_count=s["xml_count"],
            credit_rate_2027=0.022,
            credit_gap_2027=round(s["annual_purchases"] * factor * (0.105 - 0.022), 2),
        )
        for s in xml_summary["simples_suppliers"]
    ]

    if is_quick_sim:
        base_label = "Simulação direcional (sem arquivos)"
    else:
        skip_suffix = f" ({len(skipped_files)} ev. ignorado)" if skipped_files else ""
        base_label = f"{len(xml_docs)} docs + {len(transactions)} lanç. OFX{skip_suffix}"[:48]

    inputs = DossieInputs(
        client_name=meta.client_name,
        cnpj=meta.cnpj,
        sector=meta.sector,  # type: ignore[arg-type]
        uf=meta.uf,
        b2b_share_pct=meta.b2b_share_pct,
        current_regime=meta.current_regime,  # type: ignore[arg-type]
        decision_window=meta.decision_window,
        data_base_label=base_label,
        sector_reduction_pct=meta.sector_reduction_pct,
        is_demo_example=meta.is_demo_example,
        is_quick_simulation=is_quick_sim,
        partial_sample_note=meta.partial_sample_note,
        annual_revenue=annual_rev,
        annual_payroll=meta.annual_payroll,
        cmv_total=cmv_total,
        cmv_simples_share=xml_summary["cmv_simples_share"],
        purchases_with_nf=purchases_nf,
        icms_net_annual=meta.icms_net_annual,
        iss_rate=meta.iss_rate,
        lair_annual=meta.lair_annual,
        simples_supplier_count=len(suppliers_models),
        icms_st_sales_share=xml_summary["icms_st_sales_share"],
        ofx_items=audit_items,
        icms_st_exceptions=xml_summary["icms_st_exceptions"],
        simples_suppliers=suppliers_models,
        anonymization_active=meta.anonymization_active,
    )

    calculated = calculate_dossier(inputs)
    editorial = generate_default_editorial(inputs, calculated)
    storage = _get_storage()
    branding = storage.get_default_branding(owner_id=owner_id) or OfficeBranding()

    state = DossieState(
        case_template="simples_b2b" if calculated.layout_variant == "simples_b2b" else "presumido_real",
        branding=branding,
        inputs=inputs,
        calculated=calculated,
        editorial=editorial,
    )
    saved = storage.save_dossier(state, owner_id=owner_id)
    return saved, processed_xmls, processed_ofx, skipped_files


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    index_path = WEB_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Interface web não encontrada.")
    return FileResponse(str(index_path), headers={"Cache-Control": "no-store"})


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "ai_mode": get_ai_mode(), "version": "0.1.0"}


@app.get("/api/auth/session")
def get_auth_session(request: Request) -> dict[str, Any]:
    if not is_beta_auth_enabled():
        local = BetaSession(owner_id="local", label="Local", expires_at=None, auth_required=False)
        return _session_payload(local, auth_required=False)

    cookie_val = request.cookies.get(COOKIE_NAME)
    if cookie_val:
        try:
            session = decode_session_cookie(cookie_val)
            return _session_payload(session, auth_required=True)
        except BetaAuthError as exc:
            return _session_payload(None, auth_required=True, detail=exc.message)

    header_code = request.headers.get("X-Beta-Code")
    if header_code:
        try:
            session = verify_access_code(header_code, _get_storage())
            return _session_payload(session, auth_required=True)
        except BetaAuthError as exc:
            return _session_payload(None, auth_required=True, detail=exc.message)

    return _session_payload(None, auth_required=True)


@app.post("/api/auth/login")
def login_beta(payload: BetaLoginPayload, request: Request, response: Response) -> dict[str, Any]:
    if not is_beta_auth_enabled():
        local = BetaSession(owner_id="local", label="Local", expires_at=None, auth_required=False)
        return _session_payload(local, auth_required=False)

    try:
        session = verify_access_code(payload.code, _get_storage())
    except BetaAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    cookie_val = encode_session_cookie(session)
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    is_https = proto == "https"
    max_age = max(60, int(session.expires_at - time.time())) if session.expires_at is not None else 48 * 3600

    response.set_cookie(
        key=COOKIE_NAME,
        value=cookie_val,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return _session_payload(session, auth_required=True)


@app.post("/api/auth/logout")
def logout_beta(response: Response) -> dict[str, bool]:
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"ok": True}


@app.delete("/api/session/data")
def purge_session_data(session: BetaSession = Depends(require_beta_session)) -> dict[str, Any]:
    deleted = _get_storage().purge_owner_data(owner_id=session.owner_id)
    return {"deleted_dossiers": deleted, "ok": True}


@app.get("/api/public-samples")
def list_public_samples(session: BetaSession = Depends(require_beta_session)) -> list[dict[str, Any]]:
    if not PUBLIC_SAMPLES_DIR.exists():
        return []
    out: list[dict[str, Any]] = []
    for cat in ("xml", "ofx"):
        sub = PUBLIC_SAMPLES_DIR / cat
        if sub.exists():
            for p in sorted(sub.iterdir()):
                if p.is_file():
                    out.append({"name": p.name, "category": cat, "size_bytes": p.stat().st_size})
    return out


@app.get("/api/public-samples/download.zip")
def download_public_samples_zip(session: BetaSession = Depends(require_beta_session)) -> FileResponse:
    zip_path = PUBLIC_SAMPLES_DIR / "pacote_arquivos_publicos_br.zip"
    if not zip_path.exists():
        raise HTTPException(status_code=404, detail="Pacote ZIP de amostras públicas não encontrado.")
    return FileResponse(
        str(zip_path),
        media_type="application/zip",
        filename="pacote_arquivos_publicos_br.zip",
    )


def _load_public_sample_files() -> list[tuple[str, bytes]]:
    if not PUBLIC_SAMPLES_DIR.exists():
        raise HTTPException(status_code=404, detail="Diretório public_samples não encontrado.")

    raw_files: list[tuple[str, bytes]] = []
    for cat in ("xml", "ofx"):
        sub = PUBLIC_SAMPLES_DIR / cat
        if sub.exists():
            for p in sorted(sub.iterdir()):
                if p.is_file():
                    raw_files.append((p.name, p.read_bytes()))

    if not raw_files:
        raise HTTPException(status_code=404, detail="Nenhuma amostra pública encontrada.")
    return raw_files


@app.post("/api/dossiers/from-public-samples", response_model=PublicSamplesRunResponse)
def run_from_public_samples(
    anonymization_active: bool = True,
    session: BetaSession = Depends(require_beta_session),
) -> PublicSamplesRunResponse:
    raw_files = _load_public_sample_files()
    meta = UploadMetadataPayload(
        client_name="Amostra Pública S/A (SEFAZ + OFX)",
        cnpj="99.999.999/0001-91",
        sector="comercio",
        uf="SP",
        b2b_share_pct=90.0,
        current_regime="lucro_presumido",
        decision_window="Janeiro/2027",
        annual_revenue=6_400_000.0,
        annual_payroll=780_000.0,
        icms_net_annual=396_800.0,
        iss_rate=0.0,
        lair_annual=384_000.0,
        annualize_ofx_factor=12.0,
        anonymization_active=anonymization_active,
    )
    saved, proc_xmls, proc_ofx, skipped = _process_uploaded_batch(meta, raw_files, owner_id=session.owner_id)
    return PublicSamplesRunResponse(
        state=saved,
        processed_xmls=proc_xmls,
        processed_ofx=proc_ofx,
        skipped_files=skipped,
    )


@app.post("/api/dossiers/demo/{case_id}", response_model=DossieState)
def create_or_reset_demo(
    case_id: str,
    use_saved_branding: bool = False,
    session: BetaSession = Depends(require_beta_session),
) -> DossieState:
    storage = _get_storage()
    branding = storage.get_default_branding(owner_id=session.owner_id) if use_saved_branding else None
    if case_id == "caso1":
        state = build_demo_caso1(branding_override=branding)
    elif case_id == "caso2":
        state = build_demo_caso2(branding_override=branding)
    elif case_id == "caso3":
        raw_files = _load_public_sample_files()
        meta = UploadMetadataPayload(
            client_name="Comércio Modelo S/A (Amostra Pública)",
            cnpj="99.999.999/0001-91",
            sector="comercio",
            uf="SP",
            b2b_share_pct=90.0,
            current_regime="lucro_presumido",
            decision_window="Janeiro/2027",
            annual_revenue=42_000.0,
            annual_payroll=6_000.0,
            icms_net_annual=2_520.0,
            iss_rate=0.0,
            lair_annual=2_520.0,
            annualize_ofx_factor=12.0,
            is_demo_example=True,
            partial_sample_note=(
                "Amostra parcial de 6 XMLs públicos SEFAZ + extrato anônimo de demonstração "
                "(faturamento escalado à amostra; datas históricas preservadas como fixtures anônimos)."
            ),
            anonymization_active=True,
        )
        state, _, _, _ = _process_uploaded_batch(meta, raw_files, owner_id=session.owner_id)
        storage.delete_dossier(state.id, owner_id=session.owner_id)
        state.id = "demo_caso3_publico"
        if branding is not None:
            state.branding = branding
    else:
        raise HTTPException(status_code=400, detail="case_id deve ser 'caso1', 'caso2' ou 'caso3'.")
    return storage.save_dossier(state, owner_id=session.owner_id)


@app.get("/api/dossiers")
def list_dossiers(session: BetaSession = Depends(require_beta_session)) -> list[dict[str, Any]]:
    return _get_storage().list_dossiers(owner_id=session.owner_id)


@app.get("/api/dossiers/{dossier_id}", response_model=DossieState)
def get_dossier(dossier_id: str, session: BetaSession = Depends(require_beta_session)) -> DossieState:
    return _require_dossier(dossier_id, owner_id=session.owner_id)


@app.delete("/api/dossiers/{dossier_id}")
def delete_dossier(dossier_id: str, session: BetaSession = Depends(require_beta_session)) -> dict[str, Any]:
    deleted = _get_storage().delete_dossier(dossier_id, owner_id=session.owner_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Dossiê '{dossier_id}' não encontrado.")
    return {"ok": True, "id": dossier_id}


@app.post("/api/dossiers/upload", response_model=DossieState)
async def upload_and_generate_dossier(
    metadata_json: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    session: BetaSession = Depends(require_beta_session),
) -> DossieState:
    try:
        meta = UploadMetadataPayload.model_validate_json(metadata_json)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Metadados inválidos: {exc}") from exc

    raw_files: list[tuple[str, bytes]] = []
    for f in files:
        raw_files.append((f.filename or "", await f.read()))

    saved, _, _, _ = _process_uploaded_batch(meta, raw_files, owner_id=session.owner_id)
    return saved


@app.patch("/api/dossiers/{dossier_id}/branding", response_model=DossieState)
def update_branding(
    dossier_id: str,
    payload: BrandingUpdatePayload,
    session: BetaSession = Depends(require_beta_session),
) -> DossieState:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    new_branding = OfficeBranding.model_validate(payload.model_dump(exclude={"save_as_default"}))
    state.branding = new_branding
    state.updated_at = now_iso()
    storage = _get_storage()
    if payload.save_as_default:
        storage.save_default_branding(new_branding, owner_id=session.owner_id)
    return storage.save_dossier(state, owner_id=session.owner_id)


@app.patch("/api/dossiers/{dossier_id}/editorial", response_model=DossieState)
def update_editorial(
    dossier_id: str,
    patch: dict[str, Any] = Body(...),
    session: BetaSession = Depends(require_beta_session),
) -> DossieState:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    merged = state.editorial.model_dump()
    for key, val in patch.items():
        if key == "blocks" and isinstance(val, dict):
            merged["blocks"] = {**merged["blocks"], **val}
        else:
            merged[key] = val
    try:
        validated = EditorialConfig.model_validate(merged)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    text_keys = {
        "verdict_eyebrow",
        "verdict_title",
        "verdict_desc",
        "table_note",
        "action_steps",
        "audit_footer",
        "page2_badge",
    }
    if any(k in text_keys for k in patch):
        state.editorial_customized = True
    state.editorial = validated
    state.updated_at = now_iso()
    return _get_storage().save_dossier(state, owner_id=session.owner_id)


@app.patch("/api/dossiers/{dossier_id}/inputs/anonymization", response_model=DossieState)
def toggle_anonymization(
    dossier_id: str,
    payload: AnonymizationTogglePayload,
    session: BetaSession = Depends(require_beta_session),
) -> DossieState:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    state.inputs.anonymization_active = payload.anonymization_active
    state.updated_at = now_iso()
    return _get_storage().save_dossier(state, owner_id=session.owner_id)


@app.patch("/api/dossiers/{dossier_id}/ofx/{item_id}", response_model=DossieState)
def toggle_ofx_item(
    dossier_id: str,
    item_id: str,
    payload: OfxTogglePayload,
    session: BetaSession = Depends(require_beta_session),
) -> DossieState:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    if payload.decision is None and payload.active is None:
        raise HTTPException(status_code=422, detail="Informe 'decision' ou 'active'.")

    found = False
    for item in state.inputs.ofx_items:
        if item.id == item_id:
            old_reason_low = item.legal_reason.lower()
            if payload.decision == "confirmar" or (payload.decision is None and payload.active is True):
                if item.status == "conciliado_xml":
                    raise HTTPException(
                        status_code=400,
                        detail="Despesa já vinculada a Nota Fiscal não pode ser incluída novamente no extrato.",
                    )
                item.active = True
                item.decision_source = "contador"
                if payload.legal_reason is None and (
                    item.status in ("revisao", "descartado")
                    or "aguardando confirmação" in old_reason_low
                    or "descartada pelo contador" in old_reason_low
                    or "retirada do cálculo" in old_reason_low
                    or "devolvida para revisão" in old_reason_low
                ):
                    item.legal_reason = (
                        "Confirmada pelo contador como despesa operacional com NF válida — gera crédito na apuração."
                    )
                if payload.group_label is None and (
                    item.group_label == "Pagamentos sem nota a confirmar"
                    or item.group_label.startswith("Descartada: ")
                ):
                    item.group_label = f"Confirmada: {item.raw_description[:42]}"[:70]
            elif payload.decision == "descartar":
                if item.status == "conciliado_xml":
                    raise HTTPException(
                        status_code=400,
                        detail="Despesa já vinculada a Nota Fiscal permanece bloqueada no extrato.",
                    )
                item.active = False
                item.status = "descartado"
                item.decision_source = "contador"
                if payload.legal_reason is None:
                    item.legal_reason = "Descartada pelo contador — fora do cálculo de créditos (R$ 0)."
                if payload.group_label is None and (
                    item.group_label == "Pagamentos sem nota a confirmar"
                    or item.group_label.startswith("Confirmada: ")
                ):
                    item.group_label = f"Descartada: {item.raw_description[:42]}"[:70]
            elif payload.decision == "pendente":
                if item.status == "conciliado_xml":
                    raise HTTPException(
                        status_code=400,
                        detail="Despesa já vinculada a Nota Fiscal não pode voltar para pendente.",
                    )
                item.active = False
                item.status = "revisao"
                item.decision_source = "contador"
                if payload.legal_reason is None:
                    item.legal_reason = "Devolvida para revisão — fora do cálculo (R$ 0) até nova confirmação."
                if payload.group_label is None and (
                    item.group_label.startswith("Confirmada: ") or item.group_label.startswith("Descartada: ")
                ):
                    item.group_label = "Pagamentos sem nota a confirmar"
            else:
                item.active = False
                item.decision_source = "contador"
                if payload.legal_reason is None and (
                    "confirmada pelo contador" in old_reason_low
                    or "aguardando confirmação" in old_reason_low
                ):
                    item.legal_reason = "Retirada do cálculo pelo contador (R$ 0 no relatório)."

            if payload.group_label is not None:
                item.group_label = payload.group_label.strip()[:70]
            if payload.legal_reason is not None:
                item.legal_reason = payload.legal_reason.strip()[:220]
            if payload.accountant_note is not None:
                item.accountant_note = payload.accountant_note.strip()[:220] or None
            found = True
            break
    if not found:
        raise HTTPException(status_code=404, detail=f"Item do extrato '{item_id}' não encontrado.")
    state.calculated = calculate_dossier(state.inputs)
    if not state.editorial_customized:
        prev_blocks = state.editorial.blocks.model_copy()
        new_ed = generate_default_editorial(state.inputs, state.calculated)
        new_ed.blocks = prev_blocks
        state.editorial = new_ed
    state.updated_at = now_iso()
    return _get_storage().save_dossier(state, owner_id=session.owner_id)


@app.post("/api/dossiers/{dossier_id}/ofx/{item_id}/suggest", response_model=OfxClassificationSuggestion)
def suggest_ofx_item(
    dossier_id: str,
    item_id: str,
    payload: OfxSuggestPayload,
    session: BetaSession = Depends(require_beta_session),
) -> OfxClassificationSuggestion:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    target = next((it for it in state.inputs.ofx_items if it.id == item_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Item do extrato '{item_id}' não encontrado.")
    if target.status == "conciliado_xml":
        raise HTTPException(
            status_code=400,
            detail="Despesa já vinculada a Nota Fiscal está bloqueada e não precisa de classificação.",
        )
    return suggest_ofx_item_classification(state, target, payload.accountant_description)


@app.post("/api/dossiers/{dossier_id}/chat")
def chat_with_dossier(
    dossier_id: str,
    payload: ChatRequestPayload,
    session: BetaSession = Depends(require_beta_session),
) -> dict[str, Any]:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    assistant_msg, state_updated = handle_copilot_message(payload.message, state)
    state.updated_at = now_iso()
    _get_storage().save_dossier(state, owner_id=session.owner_id)
    return {
        "reply": assistant_msg.model_dump(),
        "tools_used": assistant_msg.tools_used,
        "state_updated": state_updated,
        "state": state.model_dump(),
    }


def _ascii_slug(value: str) -> str:
    import unicodedata
    norm = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in norm).strip("_")
    return (cleaned or "Dossie")[:40]


@app.get("/api/dossiers/{dossier_id}/preview.html", response_class=HTMLResponse)
def preview_html(dossier_id: str, session: BetaSession = Depends(require_beta_session)) -> HTMLResponse:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    return HTMLResponse(content=render_dossier_html(state))


@app.get("/api/dossiers/{dossier_id}/export.pdf")
async def export_pdf(dossier_id: str, session: BetaSession = Depends(require_beta_session)) -> Response:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    res = await export_dossier_pdf_async(state)
    safe_name = _ascii_slug(state.inputs.client_name)
    return Response(
        content=res.pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Dossie_{safe_name}.pdf"'},
    )


@app.get("/api/dossiers/{dossier_id}/export.xlsx")
def export_xlsx(dossier_id: str, session: BetaSession = Depends(require_beta_session)) -> Response:
    state = _require_dossier(dossier_id, owner_id=session.owner_id)
    xlsx_bytes = export_dossier_excel(state)
    safe_name = _ascii_slug(state.inputs.client_name)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Auditoria_{safe_name}.xlsx"'},
    )
