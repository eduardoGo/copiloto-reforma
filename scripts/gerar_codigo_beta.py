#!/usr/bin/env python3
"""Gera códigos exclusivos de acesso válidos por 48h (sem precisar refazer deploy)."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.beta_auth import generate_signed_beta_code


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Gera código de acesso exclusivo (48h por padrão) para enviar no LinkedIn."
    )
    parser.add_argument("rotulo", help="Identificação curta do escritório/pessoa (ex.: MARINA, ECAC, PRIME)")
    parser.add_argument("--hours", type=float, default=48.0, help="Validade em horas (padrão: 48)")
    parser.add_argument(
        "--secret",
        default="",
        help="Segredo BETA_TOKEN_SECRET (se omitido, lê da variável de ambiente BETA_TOKEN_SECRET)",
    )
    parser.add_argument(
        "--url",
        default="https://SEU-SERVICO.run.app",
        help="URL pública do serviço no Cloud Run para incluir na mensagem pronta",
    )
    args = parser.parse_args()

    secret = (args.secret or os.getenv("BETA_TOKEN_SECRET") or "").strip()
    if not secret:
        print(
            "Erro: informe --secret SEU_SEGREDO ou defina BETA_TOKEN_SECRET no ambiente.",
            file=sys.stderr,
        )
        return 1

    code, exp_ts = generate_signed_beta_code(args.rotulo, secret=secret, ttl_hours=args.hours)
    brt = timezone(timedelta(hours=-3))
    exp_str = datetime.fromtimestamp(exp_ts, tz=brt).strftime("%d/%m/%Y às %H:%M (Brasília)")
    hours_label = int(args.hours) if float(args.hours).is_integer() else args.hours

    print("=== Código Beta Gerado ===")
    print(f"Código   : {code}")
    print(f"Validade : {hours_label}h (até {exp_str})")
    print("\n=== Mensagem pronta para enviar no LinkedIn ===")
    print(
        f"Combinado! Aqui está o acesso exclusivo do seu escritório:\n\n"
        f"Link: {args.url}\n"
        f"Código (válido por {hours_label}h): {code}\n\n"
        f"Você pode experimentar primeiro nos exemplos e arquivos públicos que já deixei carregados lá dentro "
        f"(sem precisar subir nada sigiloso), mas também pode avaliar junto com seus contadores usando dados reais — "
        f"o ambiente é isolado pelo seu código, vem com anonimização ligada por padrão e tem botão para apagar todos os dados na hora.\n\n"
        f"Depois me conta o que achou e o que faria sentido melhorar para a rotina de vocês!"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
