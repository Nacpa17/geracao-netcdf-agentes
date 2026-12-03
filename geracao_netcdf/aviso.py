"""Aviso por e-mail quando a auditoria do ATTO-Campina dá alerta.

A configuração fica FORA do repositório, num JSON (padrão
~/.config/atto-campina/email.json, ou o caminho em ATTO_EMAIL_CONFIG):

    {
      "servidor": "smtp.gmail.com",
      "porta": 587,
      "seguranca": "starttls",          # "starttls" (587), "ssl" (465) ou "nenhuma"
      "usuario": "conta.do.robo@exemplo.com",
      "de": "ATTO-Campina <conta.do.robo@exemplo.com>",
      "para": ["professor@exemplo.br"],
      "senha_env": "ATTO_SMTP_SENHA"    # nome da variável de ambiente com a senha
    }

A senha nunca vai para o arquivo nem para o repositório: vem da variável de
ambiente (no cron ou num EnvironmentFile do systemd, com permissão só do dono).
No Gmail, use uma "senha de app".

O mesmo alerta (aparelho, conferência e dia) não é mandado de novo dentro de 24 h:
quem recebe o e-mail não fica com dez mensagens iguais de um aparelho parado.
"""
from __future__ import annotations

import json
import os
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from geracao_netcdf.auditoria import ALERTA, NOME, Achado

PADRAO = Path.home() / ".config" / "atto-campina" / "email.json"
JANELA = timedelta(hours=24)


class ErroDeConfiguracao(ValueError):
    pass


def carregar_config(caminho: str | Path | None = None) -> dict:
    p = Path(caminho or os.environ.get("ATTO_EMAIL_CONFIG") or PADRAO)
    if not p.exists():
        raise ErroDeConfiguracao(f"configuração de e-mail não encontrada: {p} (ver geracao_netcdf/aviso.py)")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    faltam = [k for k in ("servidor", "de", "para") if not cfg.get(k)]
    if faltam:
        raise ErroDeConfiguracao(f"{p}: faltam {', '.join(faltam)}")
    if "senha" in cfg:
        raise ErroDeConfiguracao(f"{p}: não guarde a senha no arquivo; use 'senha_env' com o nome "
                                 "de uma variável de ambiente")
    if isinstance(cfg["para"], str):
        cfg["para"] = [cfg["para"]]
    cfg.setdefault("porta", 587)
    cfg.setdefault("seguranca", "starttls")
    cfg.setdefault("senha_env", "ATTO_SMTP_SENHA")
    return cfg


def chave(a: Achado) -> str:
    return f"{a.aparelho}|{a.codigo}|{a.dia}"


def novos(achados: list[Achado], enviados: dict[str, str], agora: datetime) -> list[Achado]:
    """Alertas que não foram mandados nas últimas 24 h."""
    saida = []
    for a in achados:
        if a.nivel != ALERTA:
            continue
        quando = enviados.get(chave(a))
        if quando and agora - datetime.fromisoformat(quando) < JANELA:
            continue
        saida.append(a)
    return saida


def montar(alertas: list[Achado], titulo: str, relatorio_md: str, cfg: dict,
           anexo_json: Path | None = None) -> EmailMessage:
    msg = EmailMessage()
    aparelhos = sorted({NOME.get(a.aparelho, a.aparelho) for a in alertas})
    msg["Subject"] = f"[ATTO-Campina] {len(alertas)} alerta(s): {', '.join(aparelhos)}"
    msg["From"] = cfg["de"]
    msg["To"] = ", ".join(cfg["para"])
    linhas = [f"{titulo}", "", "Alertas novos:"]
    linhas += [f"- {NOME.get(a.aparelho, a.aparelho)}{' ' + a.dia if a.dia else ''}: {a.mensagem}"
               for a in alertas]
    linhas += ["", "Relatório completo da auditoria:", "", relatorio_md,
               "", "-- ", "Mensagem automática do geracao_netcdf (atto-campina)."]
    msg.set_content("\n".join(linhas))
    if anexo_json and Path(anexo_json).exists():
        msg.add_attachment(Path(anexo_json).read_bytes(), maintype="application",
                           subtype="json", filename=Path(anexo_json).name)
    return msg


def enviar(msg: EmailMessage, cfg: dict, smtp=None) -> None:
    """`smtp`: fábrica do cliente SMTP (para testes); padrão smtplib."""
    senha = os.environ.get(cfg["senha_env"]) if cfg.get("usuario") else None
    if cfg.get("usuario") and not senha:
        raise ErroDeConfiguracao(f"defina a variável de ambiente {cfg['senha_env']} com a senha do e-mail")
    seg = cfg["seguranca"]
    if smtp is None:
        smtp = smtplib.SMTP_SSL if seg == "ssl" else smtplib.SMTP
    kwargs = {"context": ssl.create_default_context()} if seg == "ssl" and smtp is smtplib.SMTP_SSL else {}
    with smtp(cfg["servidor"], int(cfg["porta"]), timeout=60, **kwargs) as s:
        if seg == "starttls":
            s.starttls(context=ssl.create_default_context())
        if cfg.get("usuario"):
            s.login(cfg["usuario"], senha)
        s.send_message(msg)


def avisar(achados: list[Achado], titulo: str, relatorio_md: str, estado: dict, cfg: dict,
           anexo_json: Path | None = None, agora: datetime | None = None, smtp=None, log=print) -> int:
    """Manda os alertas novos e anota no estado. Devolve quantos alertas foram mandados."""
    agora = agora or datetime.now(timezone.utc)
    enviados = estado.setdefault("avisos_enviados", {})
    alertas = novos(achados, enviados, agora)
    if not alertas:
        log("[aviso] nenhum alerta novo para mandar")
        return 0
    enviar(montar(alertas, titulo, relatorio_md, cfg, anexo_json), cfg, smtp=smtp)
    for a in alertas:
        enviados[chave(a)] = agora.isoformat()
    # o histórico não cresce para sempre: só os últimos 30 dias
    limite = agora - timedelta(days=30)
    estado["avisos_enviados"] = {k: v for k, v in enviados.items()
                                 if datetime.fromisoformat(v) >= limite}
    log(f"[aviso] e-mail com {len(alertas)} alerta(s) para {', '.join(cfg['para'])}")
    return len(alertas)


def testar(cfg: dict, smtp=None) -> None:
    msg = EmailMessage()
    msg["Subject"] = "[ATTO-Campina] teste do aviso por e-mail"
    msg["From"] = cfg["de"]
    msg["To"] = ", ".join(cfg["para"])
    msg.set_content("Teste do aviso por e-mail do geracao_netcdf (atto-campina). "
                    "Se esta mensagem chegou, os alertas da auditoria também vão chegar.")
    enviar(msg, cfg, smtp=smtp)
