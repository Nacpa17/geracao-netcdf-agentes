"""A rotina do dia numa chamada só: os dois agentes e, na vez deles, o relatório da semana e a validação do mês.

    atto-campina-rotina                                     # todo dia
    atto-campina-rotina --de 2026-12-01 --ate 2026-12-23    # antes, gera e audita também estes dias
    atto-campina-rotina --pagina README.md                  # e escreve uma página com a situação dos últimos dias

É para quem não tem uma máquina Linux sempre ligada, com o instalador (implantacao/instalar.sh): o GitHub roda isto todo
dia num repositório privado, que guarda os dados (implantacao/github.yml; docs/atto.md, "Rodar no GitHub").

Cada agente é um processo à parte, como no instalador. O segundo não recebe nada do primeiro, e roda mesmo que ele falhe.
Códigos de saída: 0 se tudo rodou, 2 se algum passo não terminou. Um alerta no dado não é falha da rotina: ele vai para os
avisos e para a página.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from geracao_netcdf import VERSAO, aviso, relatorio_semanal as RS
from geracao_netcdf.atto import APARELHOS, conhecidos
from geracao_netcdf.autoconferencia import ESPERA, NOME, _e_dia

GERADOR, AUDITOR = "geracao_netcdf.atto", "geracao_netcdf.validacao.agente"
UM_DIA = pd.Timedelta(1, unit="D")
BRASILIA = timezone(timedelta(hours=-3))
SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
CURTO = {"met_campina": "Estação"}
DIAS_NA_PAGINA = 14
FONTE = "https://github.com/Nacpa17/geracao-netcdf-agentes"


@dataclass
class Passo:
    nome: str
    modulo: str
    opcoes: list[str]


# --------------------------------------------------------------------------
# o que é a vez de rodar
# --------------------------------------------------------------------------

def falta_a_semana(saida: Path, hoje: pd.Timestamp) -> str | None:
    """A última semana completa, se ainda não tem relatório. Assim, uma segunda-feira que o GitHub pulou se recupera na terça."""
    rotulo, _ = RS.semana(None, hoje)
    return None if (saida / "relatorios" / f"semana_{rotulo}.pdf").exists() else rotulo


def falta_a_validacao(saida: Path, hoje: pd.Timestamp) -> bool:
    """Do dia 2 em diante, se há dado do mês passado e a última validação não chega ao fim dele."""
    fim = hoje.normalize().replace(day=1) - UM_DIA
    dias = [d for ap in APARELHOS for d in _livro(saida).get(ap, {})]
    if hoje.day < 2 or not dias or min(dias) > f"{fim:%Y-%m-%d}":
        return False
    feita = _json(saida / "validacao" / "validacao.json").get("periodo")
    return not feita or feita[1] < f"{fim:%Y-%m-%d}"


def primeiros_passos(a, avisar: list[str]) -> list[Passo]:
    comum = ["--dados", a.dados, "--saida", a.saida]
    quais = ["--aparelhos", *a.aparelhos] if a.aparelhos else []
    proposta = ["--proposta"] if a.proposta else []
    fora = []
    if a.de:
        datas = ["--de", a.de, "--ate", a.ate or a.de]
        fora += [Passo("o primeiro agente, nos dias pedidos", GERADOR, [*datas, *quais, *proposta, *comum]),
                 Passo("o segundo agente, nos dias pedidos", AUDITOR, ["--auditar", *datas, *quais, *comum])]
    return [*fora, Passo("o primeiro agente", GERADOR, ["--ontem", *avisar, *quais, *proposta, *comum]),
            Passo("o segundo agente", AUDITOR, ["--ontem", *avisar, *quais, *comum])]


def ultimos_passos(a, avisar: list[str], hoje: pd.Timestamp) -> list[Passo]:
    """Depois dos primeiros, que já terminaram os dias da semana e do mês."""
    saida, comum = Path(a.saida), ["--dados", a.dados, "--saida", a.saida]
    fora = []
    if rotulo := falta_a_semana(saida, hoje):
        fora.append(Passo(f"o relatório da semana {rotulo}", GERADOR, ["--semana", rotulo, *avisar, *(["--proposta"] if a.proposta else []), *comum]))
    if falta_a_validacao(saida, hoje):
        fora.append(Passo("a validação dos instrumentos", AUDITOR, [*avisar, *comum]))
    return fora


def rodar(passos: list[Passo], log=print) -> list[str]:
    """Um processo por passo. Devolve os que não terminaram: 1 quer dizer que há alerta, e não que falhou."""
    no_github = os.environ.get("GITHUB_ACTIONS") == "true"         # lá, cada passo fica dobrado no registro
    falhas = []
    for p in passos:
        log(f"::group::{p.nome}" if no_github else f"\n===== {p.nome} =====")
        sys.stdout.flush()
        # sem isto, o registro da rodada só mostra o que o agente disse depois que ele acaba
        codigo = subprocess.run([sys.executable, "-m", p.modulo, *p.opcoes], env={**os.environ, "PYTHONUNBUFFERED": "1"}).returncode
        if no_github:
            log("::endgroup::")
        if codigo not in (0, 1):
            falhas.append(p.nome)
            log(f"[rotina] {p.nome} não terminou (código {codigo})")
    return falhas


# --------------------------------------------------------------------------
# a página com a situação
# --------------------------------------------------------------------------

def _json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _livro(saida: Path) -> dict[str, dict[str, dict]]:
    return _json(saida / "estado.json").get("dias", {})


def _nome(ap: str) -> str:
    n = CURTO.get(ap) or NOME.get(ap, ap)
    return n[0].upper() + n[1:]


def _celula(r: dict | None, esperando: bool) -> str:
    if not r or not r.get("passos_com_dado"):
        return "falta chegar" if esperando else "sem dado"
    mm = (r.get("resumo") or {}).get("chuva_mm")
    return (f"{100 * r['passos_com_dado'] / r['passos']:.0f}%" + (f", {mm:.1f} mm".replace(".", ",") if mm is not None else "")
            + ("" if r.get("netcdf") else " (reprovado)"))


def _parecer(auditados: dict[str, dict], dia: str, aparelhos: list[str]) -> str:
    """O que o segundo agente disse dos arquivos do dia."""
    do_dia = {ap: auditados.get(f"{ap}|{dia}", {}).get("parecer") for ap in aparelhos}
    ruins = {ap: x for ap, x in do_dia.items() if x and x not in ("confere", "sem dado")}
    if ruins:
        return "; ".join(f"**{_nome(ap)}: {x}**" for ap, x in ruins.items())
    return "confere" if "confere" in do_dia.values() else ""


def _da_auditoria(auditoria: dict) -> str:
    """O que o segundo agente diz de tudo o que está guardado, e não só da última rodada, em que pode não haver nada novo."""
    pareceres = [p["parecer"] for p in auditoria.get("dias", {}).values() if p["parecer"] != "sem dado"]
    if not pareceres:
        return "O segundo agente ainda não conferiu nenhum arquivo"
    certos = pareceres.count("confere")
    return (f"O segundo agente conferiu os {certos} arquivos guardados, e todos são iguais ao bruto" if certos == len(pareceres) > 1 else
            f"Dos {len(pareceres)} arquivos, {certos} conferem com o bruto, segundo o outro agente")


def pagina(saida: str | Path, dados: str | Path = "dados_atto", onde: str | Path = "README.md", agora: datetime | None = None, falhas=()) -> str:
    """A situação de hoje, os últimos dias e onde está cada coisa, em Markdown."""
    saida, onde = Path(saida), Path(onde)
    agora = (agora or datetime.now(timezone.utc)).astimezone(BRASILIA)
    conferencia, livro = _json(saida / "conferencia.json"), _livro(saida)
    auditoria = _json(saida / "validacao" / "auditoria.json")
    abertos = sorted(_json(saida / "estado.json").get("ocorrencias", {}).values(), key=lambda o: (o["desde"], o["aparelho"]))
    aparelhos = [ap for ap in conhecidos() if ap in livro]
    esperando = {(a["aparelho"], a["dia"]) for a in conferencia.get("achados", []) if a["nivel"] == ESPERA}
    dias = sorted({d for ap in aparelhos for d in livro[ap]}, reverse=True)[:DIAS_NA_PAGINA]

    def link(p: Path, texto: str) -> str:
        return f"[{texto}]({quote(Path(os.path.relpath(p, onde.parent)).as_posix())})"

    quantos = {0: "Nenhum alerta aberto", 1: "1 alerta aberto"}.get(len(abertos), f"{len(abertos)} alertas abertos")
    linhas = ["# ATTO-Campina, todo dia", "",
              f"**{SEMANA[agora.weekday()].capitalize()}, {agora:%d/%m/%Y, %H:%M} de Brasília.** {quantos}. {_da_auditoria(auditoria)}.", ""]
    if falhas:
        linhas += [f"**Não terminou: {', '.join(falhas)}.** O motivo está no registro da rodada, na aba Actions.", ""]
    if abertos:
        linhas += ["## Alertas abertos", "",
                   *[f"- **{_nome(o['aparelho'])}**, desde {pd.Timestamp(o['desde']):%d/%m/%Y}: {o['mensagem']}" for o in abertos], ""]
    if dias:
        linhas += ["## Últimos dias", "", "| Dia (UTC) | " + " | ".join(map(_nome, aparelhos)) + " | Segundo agente |", "|---" * (len(aparelhos) + 2) + "|",
                   *["| " + " | ".join([f"{pd.Timestamp(d):%d/%m}", *(_celula(livro[ap].get(d), (ap, d) in esperando) for ap in aparelhos),
                                        _parecer(auditoria.get("dias", {}), d, aparelhos)]) + " |" for d in dias], "",
                   "A porcentagem é quanto do dia tem dado, e os milímetros, a chuva que aquele aparelho mediu. \"Falta chegar\" não é problema: o servidor "
                   "recebe o dado em lotes, e a rotina completa o dia quando ele chega.", ""]
        if (p := saida / "figuras" / "ultimos_dias.png").exists():
            linhas += ["!" + link(p, "A chuva dos últimos 10 dias em cada aparelho"), ""]
        if p := next((p for d in dias if (p := saida / "figuras" / f"dia_{d.replace('-', '')}.png").exists()), None):
            quando = pd.Timestamp(p.stem[4:])
            linhas += [f"## {quando:%d/%m/%Y}", "", "!" + link(p, f"Os aparelhos em {quando:%d/%m/%Y}"), ""]
    semanas = sorted((saida / "relatorios").glob("semana_*.pdf"), reverse=True)[:5]
    papeis = [(saida / "CONFERENCIA.md", "O que o primeiro agente conferiu hoje"), (saida / "validacao" / "AUDITORIA.md", "A auditoria do segundo agente"),
              *[(p, f"Semana {p.stem[7:]}") for p in semanas], (saida / "validacao" / "validacao.pdf", "Validação dos instrumentos")]
    if papeis := [f"- {link(p, t)}" for p, t in papeis if p.exists()]:
        linhas += ["## Relatórios", "", *papeis, ""]
    netcdfs = ", ".join(link(saida / ap, _nome(ap)) for ap in aparelhos if (saida / ap).is_dir())
    linhas += ["## Onde está cada coisa", "", *([f"- **NetCDFs, um por dia:** {netcdfs}."] if netcdfs else []),
               *([f"- **Figuras:** {link(saida / 'figuras', 'uma por dia')}."] if (saida / "figuras").is_dir() else []),
               *([f"- **Arquivos brutos:** {link(Path(dados), 'os que deram origem aos NetCDFs')}, com a URL e o SHA-256 de cada um em `manifesto.jsonl`."] if Path(dados).is_dir() else []),
               f"- **Avisos:** na issue \"{aviso.ISSUE}\". O GitHub manda cada um por e-mail.",
               "- **Rodar agora ou refazer dias:** aba Actions, *rotina*, *Run workflow*. As datas são opcionais.",
               "- **Ver no painel, no seu computador:** clone este repositório, instale com "
               f"`pip install \"geracao-netcdf[painel] @ {FONTE}/archive/main.zip\"` e rode `atto-campina-painel` dentro da pasta.", "",
               f"Página escrita pela rotina, versão {VERSAO.removeprefix('geracao-')}. O programa está em [{FONTE.split('/', 3)[-1]}]({FONTE}).", ""]
    return "\n".join(linhas)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="atto-campina-rotina", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--de", help="gera e audita também a partir deste dia (AAAA-MM-DD, UTC)")
    ap.add_argument("--ate", help="último dia (padrão: o mesmo de --de)")
    ap.add_argument("--aparelhos", nargs="+", choices=conhecidos(), help=f"padrão: {' '.join(APARELHOS)}")
    ap.add_argument("--dados", default="dados_atto", help="espelho dos brutos (padrão: dados_atto)")
    ap.add_argument("--saida", default="netcdf_atto", help="NetCDFs, figuras e relatórios (padrão: netcdf_atto)")
    ap.add_argument("--proposta", action="store_true", help="NetCDF do RD-80 com o esquema que espera a aprovação do grupo")
    ap.add_argument("--avisar", nargs="?", const=str(aviso.PADRAO), metavar="CONFIG", help="manda os avisos: \"github\" ou o JSON do e-mail")
    ap.add_argument("--pagina", metavar="ARQUIVO", help="escreve aqui a página com a situação (troca o que houver)")
    a = ap.parse_args(argv)
    for d in (a.de, a.ate):
        if d and not (_e_dia(d) and len(d) == 10):
            print(f"Data inválida: {d}. Use AAAA-MM-DD.", file=sys.stderr)
            return 2
    if a.ate and (not a.de or a.ate < a.de):
        print("--ate precisa de um --de igual ou anterior", file=sys.stderr)
        return 2
    avisar = ["--avisar", "--config-email", a.avisar] if a.avisar else []
    falhas = rodar(primeiros_passos(a, avisar))
    falhas += rodar(ultimos_passos(a, avisar, pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)))
    if a.pagina:
        Path(a.pagina).write_text(pagina(a.saida, a.dados, a.pagina, falhas=falhas), encoding="utf-8")
    print(f"\n[rotina] {'não terminou: ' + ', '.join(falhas) if falhas else 'tudo rodou'}")
    return 2 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())
