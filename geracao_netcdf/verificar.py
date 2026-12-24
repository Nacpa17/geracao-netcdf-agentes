"""Confere a máquina que vai rodar o agente: programas, disco, relógio, FTP, e-mail e
agendamento. Para rodar depois de instalar e sempre que algo parecer errado.

    atto-campina --verificar --dados /dados/atto --saida /dados/netcdf_atto

Não processa nada e não manda e-mail (o --testar-email manda). Código de saída 1 se algo
impede a rotina de funcionar.
"""
from __future__ import annotations

import importlib.metadata as md
import json
import os
import platform
import shutil
import smtplib
import ssl
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd

from geracao_netcdf import VERSAO, autoconferencia as AC, coleta as C

OK, AVISO, ERRO = "ok", "aviso", "erro"
MB_POR_DIA = 2.0               # brutos, NetCDFs e figuras dos três aparelhos (medido em 12/2026)
SINAL = {OK: "[ ok ]", AVISO: "[aviso]", ERRO: "[ERRO]"}


@dataclass
class Item:
    nivel: str
    nome: str
    texto: str


def _programas() -> list[Item]:
    v = sys.version_info
    itens = [Item(OK if v >= (3, 10) else ERRO, "Python", f"{platform.python_version()} em {sys.executable}")]
    versoes = []
    for pacote in ("numpy", "pandas", "netCDF4", "matplotlib", "requests"):
        try:
            versoes.append(f"{pacote} {md.version(pacote)}")
        except md.PackageNotFoundError:
            itens.append(Item(ERRO, pacote, "não está instalado"))
    itens.append(Item(OK, "Pacotes", f"{VERSAO}; {', '.join(versoes)}"))
    try:
        itens.append(Item(OK, "Painel", f"streamlit {md.version('streamlit')}"))
    except md.PackageNotFoundError:
        itens.append(Item(AVISO, "Painel", 'sem o streamlit: pip install "geracao-netcdf[painel]"'))
    return itens


def _pastas(dados: Path, saida: Path) -> list[Item]:
    itens = []
    for nome, p in (("Pasta dos brutos", dados), ("Pasta de saída", saida)):
        try:
            p.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=p):
                pass
        except OSError as e:
            itens.append(Item(ERRO, nome, f"{p}: não dá para gravar ({e})"))
            continue
        livre = shutil.disk_usage(p).free / 1e6
        anos = livre / (MB_POR_DIA * 365)
        nivel = ERRO if livre < 200 else AVISO if anos < 1 else OK
        espaco = f"{livre / 1000:.0f} GB livres" if livre >= 1000 else f"{livre:.0f} MB livres"
        itens.append(Item(nivel, nome, f"{p.resolve()}: {espaco}"
                          + (f", cerca de {anos:.1f} ano(s) de dado" if anos < 10 else "")))
    return itens


def _ftp(agora: pd.Timestamp) -> list[Item]:
    """O servidor, o último dado de cada aparelho e o relógio desta máquina contra o dele."""
    try:
        r = C._sessao().get(C.BASE, timeout=30)
        r.raise_for_status()
    except OSError as e:
        return [Item(ERRO, "FTP do LFA/USP", f"não respondeu: {e}")]
    itens = [Item(OK, "FTP do LFA/USP", f"{C.BASE} respondeu em {r.elapsed.total_seconds():.1f} s")]
    if r.headers.get("Date"):
        la = pd.Timestamp(parsedate_to_datetime(r.headers["Date"])).tz_convert("UTC").tz_localize(None)
        dif = (agora - la).total_seconds()
        itens.append(Item(OK if abs(dif) < 120 else ERRO, "Relógio",
                          f"{agora:%d/%m/%Y %H:%M} UTC" + (
                              ", certo com o do servidor" if abs(dif) < 120 else
                              f", {abs(dif) / 60:.0f} min {'adiantado' if dif > 0 else 'atrasado'} em relação ao "
                              "servidor: o --ontem erraria o dia; ligue o ajuste automático (NTP)")))
    for ap, pasta in (("rd80", C.INDICES["rd80"]), ("met_campina", C.INDICES["met_campina"]),
                      ("parsivel2", C.PASTA_BLOCOS)):
        try:
            entradas = C.listar(C.BASE + pasta)
        except OSError as e:
            itens.append(Item(ERRO, AC.NOME[ap], f"índice {pasta}: {e}"))
            continue
        if ap == "parsivel2":
            datas = [b.modificado for b in C.blocos_parsivel2(entradas) if b.modificado]
        else:
            datas = [e.modificado for e in entradas if e.modificado]
        itens.append(Item(OK if datas else ERRO, AC.NOME[ap],
                          f"{len(datas)} arquivo(s) em {pasta}, o último de "
                          f"{pd.Timestamp(max(datas)):%d/%m/%Y %H:%M} UTC" if datas else
                          f"nenhum arquivo reconhecido em {pasta}: o índice mudou de formato?"))
    return itens


def _email(caminho: str | None) -> Item:
    from geracao_netcdf import aviso
    try:
        cfg = aviso.carregar_config(caminho)
    except (aviso.ErroDeConfiguracao, OSError, json.JSONDecodeError) as e:
        return Item(AVISO, "E-mail", f"{e}; sem isso, os alertas ficam só no relatório")
    senha = os.environ.get(cfg["senha_env"])
    if cfg.get("usuario") and not senha:
        return Item(AVISO, "E-mail", f"falta a variável de ambiente {cfg['senha_env']} (no agendamento, ela "
                    "vem do senha.env)")
    try:                                      # entra e sai, sem mandar nada
        classe = smtplib.SMTP_SSL if cfg["seguranca"] == "ssl" else smtplib.SMTP
        with classe(cfg["servidor"], int(cfg["porta"]), timeout=20) as s:
            if cfg["seguranca"] == "starttls":
                s.starttls(context=ssl.create_default_context())
            if cfg.get("usuario"):
                s.login(cfg["usuario"], senha)
    except (OSError, smtplib.SMTPException) as e:
        return Item(ERRO, "E-mail", f"{cfg['servidor']}: {type(e).__name__}: {e}")
    return Item(OK, "E-mail", f"{cfg['servidor']} aceitou a conta; destino: {', '.join(cfg['para'])}")


def _saida_de(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _agendamento() -> Item:
    if platform.system() != "Linux":
        return Item(AVISO, "Agendamento", f"não sei conferir no {platform.system()}")
    if "atto-campina.timer" in _saida_de(["systemctl", "--user", "list-timers", "--all"]):
        return Item(OK, "Agendamento", "systemd: atto-campina.timer")
    if "atto-campina" in _saida_de(["crontab", "-l"]):
        return Item(OK, "Agendamento", "cron")
    return Item(AVISO, "Agendamento", "a rotina diária não está agendada (implantacao/instalar.sh agenda)")


def _ultima_rodada(saida: Path, agora: pd.Timestamp) -> Item:
    p = saida / "conferencia.json"
    if not p.exists():
        return Item(AVISO, "Última rodada", "nenhuma ainda nesta pasta")
    aud = json.loads(p.read_text(encoding="utf-8"))
    quando = pd.Timestamp(aud["quando_utc"])
    horas = (agora - quando).total_seconds() / 3600
    return Item(OK if horas < 30 else AVISO, "Última rodada",
                f"{quando:%d/%m/%Y %H:%M} UTC, {aud['alertas']} alerta(s)"
                + ("" if horas < 30 else f"; há {AC._ha(horas)}: a rotina diária parou?"))


def _ultima_auditoria(saida: Path, agora: pd.Timestamp) -> Item:
    """O segundo agente: rodou depois do primeiro, e o que ele achou."""
    p = saida / "validacao" / "auditoria.json"
    if not p.exists():
        return Item(AVISO, "Auditoria", "o segundo agente ainda não rodou nesta pasta")
    aud = json.loads(p.read_text(encoding="utf-8"))
    quando = pd.Timestamp(aud["quando_utc"])
    horas = (agora - quando).total_seconds() / 3600
    ruins = sum(x["parecer"] in ("não confere", "sem NetCDF") for x in aud["dias"].values())
    return Item(OK if horas < 30 and not ruins else AVISO, "Auditoria", f"{quando:%d/%m/%Y %H:%M} UTC, " + (
        f"{ruins} arquivo(s) sem fechar" if ruins else "tudo confere com o bruto") + ("" if horas < 30 else f"; há {AC._ha(horas)}: o auditor parou?"))


def verificar(dados: str | Path, saida: str | Path, config_email: str | None = None,
              agora: pd.Timestamp | None = None) -> list[Item]:
    agora = agora if agora is not None else pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    return [*_programas(), *_pastas(Path(dados), Path(saida)), *_ftp(agora), _email(config_email),
            _agendamento(), _ultima_rodada(Path(saida), agora), _ultima_auditoria(Path(saida), agora)]


def texto(itens: list[Item]) -> str:
    largura = max(len(i.nome) for i in itens)
    linhas = [f"{SINAL[i.nivel]:8s}{i.nome:<{largura}}  {i.texto}" for i in itens]
    erros, avisos = (sum(i.nivel == n for i in itens) for n in (ERRO, AVISO))
    linhas += ["", "Tudo certo." if not (erros or avisos) else
               f"{erros} erro(s) e {avisos} aviso(s)." + (" Com erro, a rotina não funciona." if erros else "")]
    return "\n".join(linhas)
