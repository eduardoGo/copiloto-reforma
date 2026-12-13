"""Contrato central auditável do dossiê (dossie_state.json).

Separa claramente:
1. branding   -> identidade white-label do escritório contábil
2. inputs     -> premissas do cliente + itens brutos de OFX/XML/ST
3. calculated -> saída 100% determinística do motor tributário (somente leitura)
4. editorial  -> textos narrativos com limite de caracteres e toggles liga/desliga
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class OfficeBranding(BaseModel):
    office_name: str = Field(default="Vértice Contabilidade Consultiva", min_length=2, max_length=48)
    logo_initials: str = Field(default="VC", min_length=1, max_length=3)
    logo_data_url: Optional[str] = Field(default=None)
    primary_color: str = Field(default="#0F2942")
    accent_color: str = Field(default="#0D9488")
    header_subtitle: str = Field(default="Dossiê Reforma Tributária (2027–2033)", max_length=48)
    footer_left: str = Field(
        default="Vértice Contabilidade Consultiva · Análise de Viabilidade Tributária",
        max_length=90,
    )

    @field_validator("primary_color", "accent_color")
    @classmethod
    def validate_hex_color(cls, value: str) -> str:
        val = value.strip()
        if not HEX_COLOR_RE.match(val):
            raise ValueError("Cor deve estar no formato hexadecimal #RRGGBB")
        return val.upper()

    @field_validator("logo_data_url")
    @classmethod
    def validate_logo_data_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None or value == "":
            return None
        if not value.startswith("data:image/"):
            raise ValueError("Logo customizado deve ser uma Data URL de imagem válida")
        if len(value) > 512_000:
            raise ValueError("Logo excede o limite de 500 KB")
        return value


class OfxAuditItem(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:10])
    date: str = Field(default="2026-06-15")
    raw_description: str = Field(..., min_length=1, max_length=220)
    pattern_tag: str = Field(..., min_length=1, max_length=40)
    category: str = Field(..., min_length=1, max_length=50)
    group_label: str = Field(..., min_length=1, max_length=70)
    annual_amount: float = Field(..., ge=0.0)
    status: Literal["elegivel", "descartado", "revisao", "conciliado_xml"] = "elegivel"
    legal_reason: str = Field(..., min_length=2, max_length=220)
    active: bool = True
    credit_rate_factor: float = Field(default=1.0, ge=0.0, le=1.0)
    decision_source: Literal["auto", "contador"] = "auto"
    accountant_note: Optional[str] = Field(default=None, max_length=220)
    matched_xml_key: Optional[str] = None


class OfxClassificationSuggestion(BaseModel):
    item_id: str
    suggested_decision: Literal["confirmar", "descartar", "pendente"]
    suggested_label: str
    suggested_group_label: str = Field(..., max_length=70)
    legal_reason: str = Field(..., max_length=220)
    confidence: Literal["alta", "media", "baixa"]
    caveat: str
    estimated_credit_2027_delta: float
    ai_source: str


class IcmsStExceptionItem(BaseModel):
    xml_key: str
    issue_date: str
    ncm: str
    cfop: str
    cst: str
    product_desc: str
    value: float = Field(ge=0.0)
    icms_st_value: float = Field(ge=0.0)
    note: str


class SimplesSupplierItem(BaseModel):
    cnpj_masked: str
    supplier_name: str
    annual_purchases: float = Field(ge=0.0)
    xml_count: int = Field(ge=1)
    credit_rate_2027: float = Field(default=0.022, ge=0.0, le=0.30)
    credit_gap_2027: float = Field(default=0.0, ge=0.0)


class DossieInputs(BaseModel):
    client_name: str = Field(..., min_length=2, max_length=80)
    cnpj: str = Field(default="12.345.678/0001-90", max_length=24)
    sector: Literal["servicos", "comercio", "industria"] = "servicos"
    uf: str = Field(default="SP", min_length=2, max_length=2)
    b2b_share_pct: float = Field(default=85.0, ge=0.0, le=100.0)
    current_regime: Literal["simples_padrao", "lucro_presumido", "lucro_real"] = "simples_padrao"
    decision_window: str = Field(default="Março/2027 (Simples)", max_length=48)
    data_base_label: str = Field(default="12m (XMLs + PGDAS + OFX)", max_length=48)
    simples_anexo_override: Optional[Literal["I", "II", "III", "IV", "V"]] = None
    sector_reduction_pct: Literal[0, 30, 60] = 0
    is_demo_example: bool = False
    is_quick_simulation: bool = False
    partial_sample_note: str = Field(default="", max_length=220)

    annual_revenue: float = Field(..., gt=0.0)
    annual_payroll: float = Field(default=0.0, ge=0.0)
    cmv_total: float = Field(default=0.0, ge=0.0)
    cmv_simples_share: float = Field(default=0.0, ge=0.0, le=1.0)
    purchases_with_nf: float = Field(default=0.0, ge=0.0)
    icms_net_annual: float = Field(default=0.0, ge=0.0)
    iss_rate: float = Field(default=0.03, ge=0.0, le=0.05)
    inss_patronal_rate: float = Field(default=0.28, ge=0.0, le=0.35)
    lair_annual: float = Field(default=0.0, ge=0.0)
    simples_supplier_count: int = Field(default=0, ge=0)
    icms_st_sales_share: float = Field(default=0.0, ge=0.0, le=1.0)
    icms_st_context_note: str = Field(default="", max_length=120)

    cbs_rate_2027: float = Field(default=0.105, ge=0.0, le=0.25)
    ibs_rate_2029: float = Field(default=0.0165, ge=0.0, le=0.25)
    iva_rate_2033: float = Field(default=0.27, ge=0.05, le=0.35)
    b2b_reference_proposal: float = Field(default=10000.0, gt=0.0)
    b2b_price_pass_through_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    split_payment_float_days: int = Field(default=30, ge=0, le=90)
    include_inss_in_table: Optional[bool] = None

    ofx_items: list[OfxAuditItem] = Field(default_factory=list)
    icms_st_exceptions: list[IcmsStExceptionItem] = Field(default_factory=list)
    simples_suppliers: list[SimplesSupplierItem] = Field(default_factory=list)
    anonymization_active: bool = True

    @field_validator("uf")
    @classmethod
    def uppercase_uf(cls, value: str) -> str:
        return value.strip().upper()


class ActionStep(BaseModel):
    title: str = Field(..., min_length=3, max_length=95)
    body: str = Field(..., min_length=5, max_length=260)


class EditorialBlocksToggle(BaseModel):
    show_ofx_table: bool = True
    show_b2b_pricing: bool = True
    show_suppliers_and_split: bool = True
    show_icms_st_guardrail: bool = True


class EditorialConfig(BaseModel):
    verdict_eyebrow: str = Field(..., min_length=3, max_length=50)
    verdict_title: str = Field(..., min_length=5, max_length=110)
    verdict_desc: str = Field(..., min_length=10, max_length=420)
    table_note: str = Field(..., min_length=10, max_length=320)
    action_steps: list[ActionStep] = Field(..., min_length=3, max_length=3)
    audit_footer: str = Field(..., min_length=10, max_length=240)
    page2_badge: str = Field(..., min_length=3, max_length=45)
    blocks: EditorialBlocksToggle = Field(default_factory=EditorialBlocksToggle)


class KpiMetric(BaseModel):
    label: str
    value_formatted: str
    subtext: str
    tone: Literal["highlight", "gain", "alert", "neutral"] = "neutral"


class RegimeYearValue(BaseModel):
    amount: Optional[float] = None
    effective_pct: Optional[float] = None
    sublabel: Optional[str] = None


class RegimeRow(BaseModel):
    regime_key: str
    label: str
    is_recommended: bool = False
    is_ineligible: bool = False
    ineligible_reason: Optional[str] = None
    recommended_pill: str = "Recomendado"
    materiality_note: Optional[str] = None
    year_2026: RegimeYearValue
    year_2027: RegimeYearValue
    year_2029: RegimeYearValue
    year_2033: RegimeYearValue
    credit_to_b2b_label: Optional[str] = None
    chart_label: Optional[str] = None
    chart_sublabel: Optional[str] = None


class OfxGroupRow(BaseModel):
    category: str
    group_label: str
    pattern_tag: str
    item_ids: list[str]
    annual_amount: float
    credit_2027: float
    credit_2033: float
    active: bool = True


class OfxSummary(BaseModel):
    eligible_total_annual: float
    potential_total_annual: float
    credit_2027_annual: float
    credit_2033_annual: float
    eligible_item_count: int
    review_item_count: int
    discarded_total_annual: float
    pending_total_annual: float = 0.0
    pending_credit_2027_annual: float = 0.0
    pending_item_count: int = 0
    groups: list[OfxGroupRow]


class B2BPricingComparison(BaseModel):
    proposal_base: float
    competitor_cbs_value: float
    competitor_invoice_total: float
    competitor_client_credit: float
    competitor_net_cost: float
    simples_invoice_value: float
    simples_das_paid: float
    simples_credit_transfer_pct: float
    simples_client_credit: float
    simples_net_cost: float
    simples_das_rate: float


class SuppliersSummary(BaseModel):
    simples_share_pct: float
    simples_annual_purchases: float
    supplier_count: int
    credit_transfer_rate_2027: float
    credit_transfer_rate_2033: float
    renegotiation_potential_2027: float
    discount_needed_pct: float


class SplitPaymentAlert(BaseModel):
    float_days: int
    estimated_working_capital: float
    cbs_gross_annual: float


class SavingsDecomposition(BaseModel):
    irpj_csll_savings_annual: float
    ofx_savings_2027: float
    ofx_savings_2033: float
    total_savings_2027: float
    total_savings_2033: float
    margin_gain_pct_2027: float


class ReliabilityFactor(BaseModel):
    code: Literal["ofx_pending", "icms_st"]
    title: str
    points_deducted: int
    why_happens: str
    how_to_improve: str
    action_type: Literal["go_step2_pending", "check_excel_st"]


class MaterialityCheck(BaseModel):
    in_indifference_zone: bool = False
    alternative_regime_key: Optional[str] = None
    alternative_regime_label: Optional[str] = None
    marginal_savings_2027: float = 0.0
    marginal_savings_pct: float = 0.0
    min_pct_required: float = 1.0
    min_brl_required: float = 36_000.0


class CalculatedDossier(BaseModel):
    layout_variant: Literal["simples_b2b", "presumido_real"]
    simples_eligible: bool
    simples_anexo: str
    fator_r: float
    include_inss_in_table: bool
    reliability_score_pct: int
    reliability_note: str
    reliability_factors: list[ReliabilityFactor] = Field(default_factory=list)
    materiality: MaterialityCheck = Field(default_factory=MaterialityCheck)
    recommended_regime_key: str
    recommended_regime_label: str
    kpis: list[KpiMetric]
    regime_rows: list[RegimeRow]
    ofx_summary: OfxSummary
    b2b_pricing: B2BPricingComparison
    suppliers_summary: SuppliersSummary
    split_payment: SplitPaymentAlert
    discarded_summary: str
    savings_decomposition: SavingsDecomposition


class ChatMessage(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:10])
    role: Literal["user", "assistant"]
    content: str
    timestamp: str = Field(default_factory=now_iso)
    tools_used: list[str] = Field(default_factory=list)
    deterministic_badge: bool = True


class DossieState(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    case_template: Literal["simples_b2b", "presumido_real"]
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)
    branding: OfficeBranding
    inputs: DossieInputs
    calculated: CalculatedDossier
    editorial: EditorialConfig
    editorial_customized: bool = False
    chat_history: list[ChatMessage] = Field(default_factory=list)
