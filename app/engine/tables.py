"""Tabelas oficiais do Simples Nacional (LC 123/2006) e parâmetros da LC 214/2025."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SimplesBracket:
    limit: float
    nominal_rate: float
    deduction: float
    irpj_share: float
    csll_share: float
    cofins_share: float
    pis_share: float
    cpp_share: float
    iss_or_icms_share: float
    local_tax_type: str  # "ICMS" ou "ISS"


# Anexo I - Comércio (LC 123/2006 / LC 155/2016)
ANEXO_I: tuple[SimplesBracket, ...] = (
    SimplesBracket(180_000.0, 0.040, 0.0, 0.0550, 0.0350, 0.1274, 0.0276, 0.4150, 0.3400, "ICMS"),
    SimplesBracket(360_000.0, 0.073, 5_940.0, 0.0550, 0.0350, 0.1274, 0.0276, 0.4150, 0.3400, "ICMS"),
    SimplesBracket(720_000.0, 0.095, 13_860.0, 0.0550, 0.0350, 0.1274, 0.0276, 0.4200, 0.3350, "ICMS"),
    SimplesBracket(1_800_000.0, 0.107, 22_500.0, 0.0550, 0.0350, 0.1274, 0.0276, 0.4200, 0.3350, "ICMS"),
    SimplesBracket(3_600_000.0, 0.143, 87_300.0, 0.0550, 0.0350, 0.1274, 0.0276, 0.4200, 0.3350, "ICMS"),
    SimplesBracket(4_800_000.0, 0.190, 378_000.0, 0.1350, 0.1000, 0.2827, 0.0613, 0.4210, 0.0000, "ICMS"),
)

# Anexo II - Indústria (LC 123/2006)
ANEXO_II: tuple[SimplesBracket, ...] = (
    SimplesBracket(180_000.0, 0.045, 0.0, 0.0550, 0.0350, 0.1151, 0.0249, 0.3750, 0.3200, "ICMS"),
    SimplesBracket(360_000.0, 0.078, 5_940.0, 0.0550, 0.0350, 0.1151, 0.0249, 0.3750, 0.3200, "ICMS"),
    SimplesBracket(720_000.0, 0.100, 13_860.0, 0.0550, 0.0350, 0.1151, 0.0249, 0.3750, 0.3200, "ICMS"),
    SimplesBracket(1_800_000.0, 0.112, 22_500.0, 0.0550, 0.0350, 0.1151, 0.0249, 0.3750, 0.3200, "ICMS"),
    SimplesBracket(3_600_000.0, 0.147, 85_500.0, 0.0550, 0.0350, 0.1151, 0.0249, 0.3750, 0.3200, "ICMS"),
    SimplesBracket(4_800_000.0, 0.300, 720_000.0, 0.0850, 0.0750, 0.2096, 0.0454, 0.2350, 0.3500, "ICMS"),
)

# Anexo III - Serviços (Fator R >= 28% ou atividades elegíveis)
ANEXO_III: tuple[SimplesBracket, ...] = (
    SimplesBracket(180_000.0, 0.060, 0.0, 0.0400, 0.0350, 0.1282, 0.0278, 0.4340, 0.3350, "ISS"),
    SimplesBracket(360_000.0, 0.112, 9_360.0, 0.0400, 0.0350, 0.1405, 0.0305, 0.4340, 0.3200, "ISS"),
    SimplesBracket(720_000.0, 0.135, 17_640.0, 0.0400, 0.0350, 0.1364, 0.0296, 0.4340, 0.3250, "ISS"),
    SimplesBracket(1_800_000.0, 0.160, 35_640.0, 0.0400, 0.0350, 0.1282, 0.0278, 0.4440, 0.3250, "ISS"),
    SimplesBracket(3_600_000.0, 0.210, 125_640.0, 0.0400, 0.0350, 0.1282, 0.0278, 0.4340, 0.3350, "ISS"),
    SimplesBracket(4_800_000.0, 0.330, 648_000.0, 0.3500, 0.1500, 0.1603, 0.0347, 0.3050, 0.0000, "ISS"),
)

# Anexo IV - Serviços sem CPP no DAS
ANEXO_IV: tuple[SimplesBracket, ...] = (
    SimplesBracket(180_000.0, 0.045, 0.0, 0.1880, 0.1520, 0.1767, 0.0383, 0.0, 0.4450, "ISS"),
    SimplesBracket(360_000.0, 0.090, 8_100.0, 0.1980, 0.1520, 0.2055, 0.0445, 0.0, 0.4000, "ISS"),
    SimplesBracket(720_000.0, 0.102, 12_420.0, 0.2080, 0.1520, 0.1973, 0.0427, 0.0, 0.4000, "ISS"),
    SimplesBracket(1_800_000.0, 0.140, 39_780.0, 0.1780, 0.1920, 0.1890, 0.0410, 0.0, 0.4000, "ISS"),
    SimplesBracket(3_600_000.0, 0.220, 183_780.0, 0.1880, 0.1920, 0.1808, 0.0392, 0.0, 0.4000, "ISS"),
    SimplesBracket(4_800_000.0, 0.330, 828_000.0, 0.5350, 0.2150, 0.2055, 0.0445, 0.0, 0.0000, "ISS"),
)

# Anexo V - Serviços (Fator R < 28%)
ANEXO_V: tuple[SimplesBracket, ...] = (
    SimplesBracket(180_000.0, 0.155, 0.0, 0.2500, 0.1500, 0.1410, 0.0305, 0.2885, 0.1400, "ISS"),
    SimplesBracket(360_000.0, 0.180, 4_500.0, 0.2300, 0.1500, 0.1410, 0.0305, 0.2785, 0.1700, "ISS"),
    SimplesBracket(720_000.0, 0.195, 9_900.0, 0.2400, 0.1500, 0.1492, 0.0323, 0.2385, 0.1900, "ISS"),
    SimplesBracket(1_800_000.0, 0.205, 17_100.0, 0.2100, 0.1500, 0.1574, 0.0341, 0.2385, 0.2100, "ISS"),
    SimplesBracket(3_600_000.0, 0.230, 62_100.0, 0.2300, 0.1250, 0.1410, 0.0305, 0.2385, 0.2350, "ISS"),
    SimplesBracket(4_800_000.0, 0.305, 540_000.0, 0.3500, 0.1550, 0.1644, 0.0356, 0.2950, 0.0000, "ISS"),
)

SIMPLES_ANEXOS: dict[str, tuple[SimplesBracket, ...]] = {
    "I": ANEXO_I,
    "II": ANEXO_II,
    "III": ANEXO_III,
    "IV": ANEXO_IV,
    "V": ANEXO_V,
}

SIMPLES_REVENUE_CEILING = 4_800_000.0
IRPJ_ADDITIONAL_THRESHOLD = 240_000.0

# Cronograma oficial de redução de ICMS/ISS na transição LC 214/2025
TRANSITION_LOCAL_TAX_FACTOR: dict[int, float] = {
    2026: 1.00,
    2027: 1.00,
    2029: 0.90,  # Redução de 10% do ICMS/ISS em 2029
    2033: 0.00,  # Extinção total em 2033
}

# Base de presunção por setor (IRPJ, CSLL)
PRESUMPTION_BASES: dict[str, tuple[float, float]] = {
    "comercio": (0.08, 0.12),
    "industria": (0.08, 0.12),
    "servicos": (0.32, 0.32),
}


def compute_simples_das(rbt12: float, anexo: str) -> tuple[float, float, SimplesBracket]:
    """Calcula DAS anual, alíquota efetiva e faixa aplicável na tabela do Simples Nacional."""
    brackets = SIMPLES_ANEXOS[anexo]
    chosen = brackets[-1]
    for br in brackets:
        if rbt12 <= br.limit:
            chosen = br
            break
    if rbt12 <= 0:
        return 0.0, 0.0, chosen
    effective_rate = max(0.0, (rbt12 * chosen.nominal_rate - chosen.deduction) / rbt12)
    das_annual = rbt12 * effective_rate
    return das_annual, effective_rate, chosen


def compute_irpj_csll_presumido(revenue: float, sector: str) -> float:
    irpj_base_pct, csll_base_pct = PRESUMPTION_BASES[sector]
    irpj_base = revenue * irpj_base_pct
    csll_base = revenue * csll_base_pct
    irpj = irpj_base * 0.15 + max(0.0, irpj_base - IRPJ_ADDITIONAL_THRESHOLD) * 0.10
    csll = csll_base * 0.09
    return irpj + csll


def compute_irpj_csll_real(lair_annual: float) -> float:
    if lair_annual <= 0:
        return 0.0
    irpj = lair_annual * 0.15 + max(0.0, lair_annual - IRPJ_ADDITIONAL_THRESHOLD) * 0.10
    csll = lair_annual * 0.09
    return irpj + csll
