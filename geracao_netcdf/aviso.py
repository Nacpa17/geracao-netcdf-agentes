"""Aviso por e-mail quando a rotina do ATTO-Campina dá alerta.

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

Quando a rotina roda no GitHub (implantacao/github.yml), não há conta de e-mail: com `github` no
lugar do caminho do JSON, cada aviso vira um comentário na issue "Avisos da rotina" do repositório,
e quem manda o e-mail é o GitHub.

Na rotina diária (--ontem), o e-mail é por OCORRÊNCIA: um problema que continua é um só,
com data de início. Quem recebe é avisado uma vez, lembrado a cada 7 dias enquanto durar e
avisado de novo quando voltar ao normal. Numa rodada de um período (--de/--ate), cada
alerta (aparelho, conferência e dia) vai uma vez em 24 h.
"""
from __future__ import annotations

import json
import os
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

from geracao_netcdf.autoconferencia import ALERTA, NOME, Achado, _e_dia

PADRAO = Path.home() / ".config" / "atto-campina" / "email.json"
GITHUB = "github"                # no lugar do caminho do JSON: os avisos vão para uma issue do repositório
ISSUE = "Avisos da rotina"
COMECO_DA_ISSUE = ("Aqui entram os avisos dos dois agentes, um por comentário: alerta novo, lembrete semanal do que continua, volta ao normal, "
                   "relatório da semana e validação do mês. O GitHub manda cada um por e-mail a quem acompanha esta issue.")
RELATORIOS = ("Relatório completo da conferência:", "Auditoria completa:")      # na issue, ficam dobrados
# com folga: a rotina roda todo dia no mesmo horário, e uns segundos a menos que 24 h (ou que
# 7 dias) não podem adiar o aviso para o dia seguinte
JANELA = timedelta(hours=20)
LEMBRETE = timedelta(days=7) - timedelta(hours=4)

# o que mostra que o problema acabou. Um dia seco não prova que o relógio voltou ao certo:
# só uma conferência de relógio aprovada prova. Vazio: basta não aparecer mais.
ACABOU = {"SEM_DADO_NOVO": {"DADO_EM_DIA"}, "FTP_FORA": {"FTP_NO_AR"}, "RELOGIO": {"RELOGIO"},
          "COERENCIA": {"COERENCIA"}, "FORA_DA_FAIXA": {"FAIXAS", "PICO"},
          "NETCDF_REPROVADO": {"NETCDF"}, "LEITURA": {"NETCDF"}, "ERRO_NA_GERACAO": {"NETCDF"},
          "STATUS_SENSOR": {"NETCDF"}, "CHUVA_PERDIDA": set()}
# acontecem num dia e pronto: avisa uma vez, sem lembrete nem "voltou ao normal"
EVENTOS = {"APARELHO_TROCADO", "SEM_DADO", "ESPECTRO_CORROMPIDO"}


class ErroDeConfiguracao(ValueError):
    pass


def carregar_config(caminho: str | Path | None = None) -> dict:
    caminho = caminho or os.environ.get("ATTO_EMAIL_CONFIG") or PADRAO
    if str(caminho) == GITHUB:
        repo = os.environ.get("GITHUB_REPOSITORY")
        if not repo or not os.environ.get("GITHUB_TOKEN"):
            raise ErroDeConfiguracao("para avisar pelo GitHub, a rodada precisa de GITHUB_REPOSITORY e GITHUB_TOKEN (ver implantacao/github.yml)")
        return {"servidor": GITHUB, "repositorio": repo, "de": "rotina", "para": [f"issue \"{ISSUE}\" de {repo}"]}
    p = Path(caminho)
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
    """Alertas que não foram mandados no último dia."""
    saida = []
    for a in achados:
        if a.nivel != ALERTA:
            continue
        quando = enviados.get(chave(a))
        if quando and agora - datetime.fromisoformat(quando) < JANELA:
            continue
        saida.append(a)
    return saida


def chave_ocorrencia(a: Achado) -> str:
    """O mesmo problema em dias seguidos é uma ocorrência só; um evento é de um dia."""
    return f"{a.aparelho}|{a.codigo}" + (f"|{a.dia}" if a.codigo in EVENTOS else "")


def atualizar_ocorrencias(ocorrencias: dict[str, dict], achados: list[Achado], aparelhos,
                          agora: datetime) -> list[dict]:
    """Abre as ocorrências novas, atualiza as que continuam e fecha as que acabaram. Devolve
    as fechadas que já tinham sido avisadas (quem recebeu o alerta precisa saber do fim)."""
    atuais: dict[str, list[Achado]] = {}
    for a in achados:
        if a.nivel == ALERTA:
            atuais.setdefault(chave_ocorrencia(a), []).append(a)
    for k, lista in atuais.items():
        dias = sorted(a.dia for a in lista if _e_dia(a.dia))
        o = ocorrencias.setdefault(k, {
            "aparelho": lista[0].aparelho, "codigo": lista[0].codigo,
            "desde": dias[0] if dias else f"{agora:%Y-%m-%d}", "avisado_em": None})
        o.update(mensagem=lista[-1].mensagem, dia=dias[-1] if dias else "",
                 vista_em=agora.isoformat(timespec="seconds"))
    fechadas = []
    for k in [k for k in ocorrencias if k not in atuais]:
        o = ocorrencias[k]
        conferidos = {*aparelhos, "ftp"}
        if not set(o["aparelho"].split("+")) <= conferidos:
            continue                                  # este aparelho não foi olhado agora
        provas = ACABOU.get(o["codigo"], set())
        if o["codigo"] not in EVENTOS and provas and not any(
                a.aparelho == o["aparelho"] and a.codigo in provas and a.nivel != ALERTA for a in achados):
            continue
        ocorrencias.pop(k)
        if o["avisado_em"] and o["codigo"] not in EVENTOS:
            fechadas.append(o)
    return fechadas


def _nome(aparelho: str) -> str:
    return NOME.get(aparelho, aparelho)


def _linha(o: dict, desde: bool = False) -> str:
    dia = f" {datetime.fromisoformat(o['dia']):%d/%m/%Y}" if o.get("dia") else ""
    fim = f" (desde {datetime.fromisoformat(o['desde']):%d/%m/%Y})" if desde else ""
    return f"- {_nome(o['aparelho'])}{dia}: {o['mensagem']}{fim}"


def _texto(partes: list[tuple[str, list[str]]], titulo: str, relatorio_md: str) -> str:
    linhas = [titulo]
    for secao, itens in partes:
        if itens:
            linhas += ["", f"{secao}:", *itens]
    linhas += ["", "Relatório completo da conferência:", "", relatorio_md,
               "", "-- ", "Mensagem automática do geracao_netcdf (atto-campina)."]
    return "\n".join(linhas)


def montar(assunto: str, corpo: str, cfg: dict, anexos=()) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"[ATTO-Campina] {assunto}"
    msg["From"] = cfg["de"]
    msg["To"] = ", ".join(cfg["para"])
    if cfg["servidor"] == GITHUB:                  # a issue não aceita anexo, e os arquivos já estão no repositório
        corpo, anexos = corpo + _links(cfg, anexos), ()
    msg.set_content(corpo)
    tipos = {".json": ("application", "json"), ".pdf": ("application", "pdf"), ".png": ("image", "png")}
    for anexo in anexos:
        p = Path(anexo)
        if p.exists():
            tipo, sub = tipos.get(p.suffix.lower(), ("application", "octet-stream"))
            msg.add_attachment(p.read_bytes(), maintype=tipo, subtype=sub, filename=p.name)
    return msg


def _links(cfg: dict, arquivos) -> str:
    """Os arquivos como links para o repositório, onde vão estar quando a rodada acabar."""
    raiz = Path(os.environ.get("GITHUB_WORKSPACE") or ".").resolve()
    base = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{cfg['repositorio']}/blob/{os.environ.get('GITHUB_REF_NAME') or 'main'}/"
    dentro = [p.resolve().relative_to(raiz).as_posix() for p in map(Path, arquivos) if p.exists() and p.resolve().is_relative_to(raiz)]
    return "\n\nArquivos: " + ", ".join(f"[{x.rsplit('/', 1)[-1]}]({base}{quote(x)})" for x in dentro) if dentro else ""


def _github(metodo: str, caminho: str, **kw):
    """Um pedido à API do GitHub, com o token que ele mesmo dá à rodada."""
    import requests
    r = requests.request(metodo, f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/{caminho}", timeout=60,
                         headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}, **kw)
    if not r.ok:                                   # um OSError, como os do smtplib
        raise OSError(f"o GitHub respondeu {r.status_code}: {r.text[:200]}")
    return r.json()


def _na_issue(msg: EmailMessage, cfg: dict) -> None:
    """Um comentário na issue de avisos. Se alguém a fechou, o próximo aviso abre outra."""
    corpo = msg.get_content().strip()
    for marca in RELATORIOS:
        if marca in corpo:
            antes, depois = corpo.split(marca, 1)
            corpo = f"{antes}<details><summary>{marca[:-1]}</summary>\n\n{depois.strip()[:50_000]}\n\n</details>"
    assunto = msg["Subject"].replace("[ATTO-Campina] ", "", 1)
    corpo = f"### {assunto[:1].upper()}{assunto[1:]}\n\n{corpo}"
    issues = f"repos/{cfg['repositorio']}/issues"
    abertas = _github("GET", issues, params={"state": "open", "per_page": 100})
    numero = next((x["number"] for x in abertas if x["title"] == ISSUE and "pull_request" not in x), None)
    if numero is None:                             # com o dono como responsável, ele recebe o e-mail
        numero = _github("POST", issues, json={"title": ISSUE, "body": COMECO_DA_ISSUE, "assignees": [cfg["repositorio"].split("/")[0]]})["number"]
    _github("POST", f"{issues}/{numero}/comments", json={"body": corpo[:65_000]})


def enviar(msg: EmailMessage, cfg: dict, smtp=None) -> None:
    """`smtp`: fábrica do cliente SMTP (para testes); padrão smtplib."""
    if cfg["servidor"] == GITHUB:
        return _na_issue(msg, cfg)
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


def avisar_ocorrencias(ocorrencias: dict[str, dict], fechadas: list[dict], titulo: str,
                       relatorio_md: str, cfg: dict, anexos=(), agora: datetime | None = None,
                       smtp=None, log=print) -> int:
    """Rotina diária: manda o que é novo, o lembrete semanal do que continua e o que voltou
    ao normal. Uma ocorrência só conta como avisada depois que o e-mail saiu."""
    agora = agora or datetime.now(timezone.utc)
    novas = [o for o in ocorrencias.values() if not o["avisado_em"]]
    lembrar = [o for o in ocorrencias.values() if o["avisado_em"] and o["codigo"] not in EVENTOS
               and agora - datetime.fromisoformat(o["avisado_em"]) >= LEMBRETE]
    if not (novas or lembrar or fechadas):
        log("[aviso] nada novo para mandar" + (f"; {len(ocorrencias)} alerta(s) já avisado(s)"
                                               if ocorrencias else ""))
        return 0
    partes = []
    if novas:
        quais = ", ".join(sorted({_nome(o["aparelho"]) for o in novas}))
        partes.append(f"{len(novas)} alerta(s): {quais}")
    if lembrar:
        partes.append("continua: " + ", ".join(sorted({_nome(o["aparelho"]) for o in lembrar})))
    if fechadas:
        partes.append("voltou ao normal: " + ", ".join(sorted({_nome(o["aparelho"]) for o in fechadas})))
    corpo = _texto([("Alertas novos", [_linha(o) for o in novas]),
                    ("Continuam (lembrete semanal)", [_linha(o, desde=True) for o in lembrar]),
                    ("Voltaram ao normal", [f"- {_nome(o['aparelho'])}: acabou o alerta de "
                                            f"{datetime.fromisoformat(o['desde']):%d/%m/%Y} ({o['mensagem']})"
                                            for o in fechadas])], titulo, relatorio_md)
    enviar(montar("; ".join(partes), corpo, cfg, anexos), cfg, smtp=smtp)
    for o in novas + lembrar:
        o["avisado_em"] = agora.isoformat(timespec="seconds")
    log(f"[aviso] e-mail para {', '.join(cfg['para'])}: {'; '.join(partes)}")
    return len(novas) + len(lembrar) + len(fechadas)


def avisar(achados: list[Achado], titulo: str, relatorio_md: str, estado: dict, cfg: dict,
           anexos=(), agora: datetime | None = None, smtp=None, log=print) -> int:
    """Rodada de um período: manda os alertas que não foram mandados nas últimas 24 h e anota
    no estado. Devolve quantos foram mandados."""
    agora = agora or datetime.now(timezone.utc)
    enviados = estado.setdefault("avisos_enviados", {})
    alertas = novos(achados, enviados, agora)
    if not alertas:
        log("[aviso] nenhum alerta novo para mandar")
        return 0
    quais = ", ".join(sorted({_nome(a.aparelho) for a in alertas}))
    corpo = _texto([("Alertas novos", [f"- {_nome(a.aparelho)}{' ' + a.dia if a.dia else ''}: {a.mensagem}"
                                       for a in alertas])], titulo, relatorio_md)
    enviar(montar(f"{len(alertas)} alerta(s): {quais}", corpo, cfg, anexos), cfg, smtp=smtp)
    for a in alertas:
        enviados[chave(a)] = agora.isoformat()
    # o histórico não cresce para sempre: só os últimos 30 dias
    limite = agora - timedelta(days=30)
    estado["avisos_enviados"] = {k: v for k, v in enviados.items()
                                 if datetime.fromisoformat(v) >= limite}
    log(f"[aviso] e-mail com {len(alertas)} alerta(s) para {', '.join(cfg['para'])}")
    return len(alertas)


def testar(cfg: dict, smtp=None) -> None:
    enviar(montar("teste do aviso por e-mail", "Teste do aviso por e-mail do geracao_netcdf "
                  "(atto-campina). Se esta mensagem chegou, os alertas também vão chegar.",
                  cfg), cfg, smtp=smtp)
