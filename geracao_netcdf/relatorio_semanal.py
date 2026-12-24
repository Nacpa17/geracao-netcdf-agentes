"""Relatório da semana do ATTO-Campina, em PDF de duas páginas.

    atto-campina --semana                 # a última semana completa (segunda a domingo, UTC)
    atto-campina --semana 2026-W50 --avisar

O grupo já guarda no FTP uma pasta por semana ISO (Relatorio/AAAA/Wnn/), com a chuva do RD-80
na semana e nas três últimas. Este junta os três aparelhos: situação de cada um, dias com
dado, chuva minuto a minuto e por dia, o espectro médio de gotas dos dois disdrômetros,
temperatura, umidade, pressão e vento, os alertas da semana e de onde veio cada número. Tudo
sai dos NetCDFs já gerados e do livro dos dias (estado.json).

Saída: <saida>/relatorios/semana_AAAA-Wnn.pdf e .png (a primeira página, para o painel).
"""
from __future__ import annotations

import json
import re
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

from geracao_netcdf import VERSAO, autoconferencia as AC, produto as P  # noqa: E402
from geracao_netcdf.estado import Estado  # noqa: E402
from geracao_netcdf.produto import CORES  # noqa: E402
from geracao_netcdf.validacao.investigacao import CAUSAS  # noqa: E402
from geracao_netcdf.validacao.parecer import ressalvas  # noqa: E402

TINTA, TINTA2, GRADE, EIXO = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
AZUIS = LinearSegmentedColormap.from_list("azuis", ["#cce3fd", "#6aabf1", "#257de0", "#0e3d7e"])
# situação de cada aparelho: a cor nunca vai sozinha, sempre com o texto
SITUACAO = {"ok": ("Funcionando", "#0aac23"), "falhas": ("Com falhas", "#fbb315"),
            "sem_dado": ("Sem dado", "#dc3c3d"), "espera": ("Dado a caminho", "#9c9c9c")}
NOME = {"rd80": "RD-80", "parsivel2": "Parsivel²", "met_campina": "Estação meteorológica"}
DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro"]
UM_DIA = pd.Timedelta(1, unit="D")


def num(x: float | None, casas: int = 1) -> str:
    """Número com vírgula decimal; travessão quando não há."""
    return "—" if x is None or not np.isfinite(x) else f"{x:.{casas}f}".replace(".", ",")


def semana(texto: str | None, hoje: pd.Timestamp) -> tuple[str, list[pd.Timestamp]]:
    """'2026-W50' (ou None: a última completa) -> ('2026-W50', os sete dias, de segunda a domingo)."""
    if texto:
        m = re.fullmatch(r"(\d{4})-?[Ww](\d{1,2})", texto.strip())
        if not m:
            raise ValueError(f"semana {texto!r}: use o formato 2026-W50")
        inicio = pd.Timestamp.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    else:
        inicio = hoje.normalize() - pd.Timedelta(hoje.weekday() + 7, unit="D")
    ano, n, _ = inicio.isocalendar()
    return f"{ano}-W{n:02d}", list(pd.date_range(inicio, periods=7, freq="D"))


def por_extenso(dias: list[pd.Timestamp]) -> str:
    a, b = dias[0], dias[-1]
    if a.month == b.month:
        return f"{a.day} a {b.day} de {MESES[b.month - 1]} de {b.year}"
    ano = f" de {a.year}" if a.year != b.year else ""
    return f"{a.day} de {MESES[a.month - 1]}{ano} a {b.day} de {MESES[b.month - 1]} de {b.year}"


# --------------------------------------------------------------------------
# os números da semana
# --------------------------------------------------------------------------

@dataclass
class Aparelho:
    nome: str
    situacao: str
    cobertura: list[float]                 # fração de cada dia com dado
    chuva_dia: list[float | None]
    chuva: float | None = None
    maxima: float | None = None
    quando: pd.Timestamp | None = None
    alertas: list[str] = field(default_factory=list)
    a_caminho: set[str] = field(default_factory=set)      # dias que ainda não chegaram ao FTP


@dataclass
class Semana:
    rotulo: str
    dias: list[pd.Timestamp]
    aparelhos: dict[str, Aparelho]
    relogios: list[str]
    alertas: list[str]
    avisos: list[str]
    texto: str = ""
    validacao: list[str] = field(default_factory=list)        # o que o validador aponta nestes dias
    chuva_falsa: float = 0.0                                   # mm do padrão eletrônico no RD-80
    auditoria: str = ""                                        # o que o segundo agente achou nos arquivos da semana


def _aparelho(ap: str, dias, estado: Estado, saida: Path, achados: list[AC.Achado]) -> Aparelho:
    cobertura, chuva_dia = [], []
    maxima, quando = None, None
    for d in dias:
        r = estado.dia(ap, d) or {}
        cobertura.append(r.get("passos_com_dado", 0) / (r.get("passos") or 1440))
        s = P.chuva_do_dia(saida, ap, d)
        chuva_dia.append(None if s is None else float(s.sum()) / 60.0)
        if s is not None and s.max() > 0 and (maxima is None or s.max() > maxima):
            maxima, quando = float(s.max()), s.idxmax()
    chove = [c for c in chuva_dia if c is not None]
    alertas = [a.mensagem for a in achados if a.nivel == AC.ALERTA and a.aparelho == ap]
    a_caminho = {a.dia for a in achados if a.nivel == AC.ESPERA and a.aparelho == ap}
    if sum(cobertura) == 0:
        situacao = "espera" if a_caminho else "sem_dado"
    elif alertas or any(c < 0.9 and f"{d:%Y-%m-%d}" not in a_caminho for c, d in zip(cobertura, dias)):
        situacao = "falhas"
    else:
        situacao = "espera" if a_caminho else "ok"
    return Aparelho(ap, situacao, cobertura, chuva_dia, sum(chove) if chove else None, maxima, quando,
                    alertas, a_caminho)


def resumir(saida: Path, rotulo: str, dias, aparelhos, achados: list[AC.Achado]) -> Semana:
    estado = Estado(saida)
    aps = {a: _aparelho(a, dias, estado, saida, achados) for a in aparelhos}
    s = Semana(rotulo, dias, aps,
               relogios=[a.mensagem for a in achados if a.codigo == "RELOGIO"],
               alertas=AC.linhas_por_dia([a for a in achados if a.nivel == AC.ALERTA]),
               avisos=AC.linhas_por_dia([a for a in achados if a.nivel == AC.AVISO]))
    s.validacao = [f"{NOME.get(r['aparelho'], r['aparelho'])}, de {r['de'][8:10]}/{r['de'][5:7]} a {r['ate'][8:10]}/{r['ate'][5:7]}: {CAUSAS[r['causa']]}"
                   for r in ressalvas(saida, f"{dias[0]:%Y-%m-%d}", f"{dias[-1]:%Y-%m-%d}") if r["aparelho"] in aps]
    s.auditoria = _auditoria(saida, dias, aps)
    rd = [r for d in dias if (r := (estado.dia("rd80", d) or {}).get("resumo"))] if "rd80" in aps else []
    s.chuva_falsa = sum(r.get("chuva_falsa_mm") or 0.0 for r in rd)
    s.texto = _em_palavras(s)
    return s


def _auditoria(saida: Path, dias, aparelhos) -> str:
    """Uma frase com o que o segundo agente achou nestes dias."""
    p = saida / "validacao" / "auditoria.json"
    if not p.exists():
        return ""
    livro = json.loads(p.read_text(encoding="utf-8")).get("dias", {})
    x = [livro[k] for a in aparelhos for d in dias if (k := f"{a}|{d:%Y-%m-%d}") in livro]
    vistos = [p for p in x if p["parecer"] in ("confere", "não confere", "sem NetCDF")]
    ruins = [f"{NOME.get(p['aparelho'], p['aparelho'])} em {p['dia'][8:10]}/{p['dia'][5:7]}" for p in vistos if p["parecer"] != "confere"]
    if not vistos:
        return ""
    return f"Auditoria do segundo agente: {len(vistos) - len(ruins)} de {len(vistos)} arquivos conferem com o bruto" + (
        f"; não fecharam {', '.join(ruins[:4])}" + (f" e mais {len(ruins) - 4}" if len(ruins) > 4 else "") if ruins else "") + "."


def _em_palavras(s: Semana) -> str:
    """Duas ou três frases com o que importa, para o topo do relatório e o corpo do e-mail."""
    frases = []
    # a referência: o primeiro disdrômetro com a semana (quase) inteira; senão, o mais completo
    inteira = 0.9 * len(s.dias)
    ordem = sorted(s.aparelhos.values(), key=lambda a: 0 if sum(a.cobertura) >= inteira else 7 - sum(a.cobertura))
    ref = next((a for a in ordem if a.chuva is not None), None)
    if ref is None:
        frases.append("Nenhum aparelho tem dado desta semana.")
    elif not ref.maxima or ref.chuva < 0.1:
        frases.append(f"Semana sem chuva, segundo {'a ' if ref.nome == 'met_campina' else 'o '}"
                      f"{NOME[ref.nome] if ref.nome != 'met_campina' else 'estação'}.")
    else:
        maior = int(np.argmax([c or 0 for c in ref.chuva_dia]))
        onde = "na estação" if ref.nome == "met_campina" else f"no {NOME[ref.nome]}"
        parte = (ref.chuva_dia[maior] or 0) / ref.chuva
        frases.append(f"Choveu {num(ref.chuva)} mm {onde}" +
                      (f", {parte:.0%} em {s.dias[maior]:%d/%m}" if parte >= 0.4 else "") +
                      f"; a maior intensidade foi {num(ref.maxima, 0)} mm/h, em {ref.quando:%d/%m às %H:%M} UTC.")
    if s.chuva_falsa >= 0.05:
        frases.append(f"Dos {num(s.aparelhos['rd80'].chuva)} mm do RD-80, {num(s.chuva_falsa)} mm são falsos, do padrão que ele grava "
                      "quando a energia oscila.")
    ruins = {k: [NOME[a.nome] for a in s.aparelhos.values() if a.situacao == k]
             for k in ("sem_dado", "falhas", "espera")}
    if ruins["sem_dado"]:
        frases.append(f"Sem dado: {', '.join(ruins['sem_dado'])}.")
    if ruins["falhas"]:
        frases.append(f"Com falhas: {', '.join(ruins['falhas'])}.")
    if ruins["espera"]:
        frases.append(f"Ainda por chegar ao FTP: {', '.join(ruins['espera'])}.")
    if not any(ruins.values()):
        frases.append("Todos os aparelhos funcionaram a semana inteira.")
    if s.relogios and not any("errado" in r for r in s.relogios):
        frases.append("Os relógios batem.")
    if s.auditoria:
        frases.append(s.auditoria)
    if s.validacao:
        frases.append(f"Na última validação: {'; '.join(s.validacao[:3])}.")
    return " ".join(frases)


# --------------------------------------------------------------------------
# desenho
# --------------------------------------------------------------------------

ESTILO = {
    "font.size": 8, "axes.edgecolor": EIXO, "axes.linewidth": 0.6, "axes.labelcolor": TINTA2,
    "axes.titlesize": 9, "axes.titlecolor": TINTA, "axes.titleweight": "bold", "axes.titlelocation": "left",
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "axes.grid.axis": "y",
    "axes.axisbelow": True, "grid.color": GRADE, "grid.linewidth": 0.6, "xtick.color": TINTA2,
    "ytick.color": TINTA2, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "xtick.major.size": 0,
    "ytick.major.size": 0, "text.color": TINTA, "legend.frameon": False, "legend.fontsize": 8,
    "figure.facecolor": "white",
}
VIRGULA = FuncFormatter(lambda v, _: f"{v:g}".replace(".", ","))


def _eixo_dos_dias(ax, dias, rotulos: bool) -> None:
    ax.set_xlim(dias[0], dias[-1] + UM_DIA)
    ax.xaxis.set_major_locator(mdates.HourLocator(byhour=12))
    for d in dias[1:]:
        ax.axvline(d, color=GRADE, lw=0.6, zorder=0)
    if rotulos:
        ax.set_xticks([d + UM_DIA / 2 for d in dias])
        ax.set_xticklabels([f"{DIAS[d.weekday()]} {d:%d/%m}" for d in dias])
    else:
        ax.set_xticks([d + UM_DIA / 2 for d in dias])
        ax.tick_params(labelbottom=False)


def _tabela(ax, s: Semana) -> None:
    ax.axis("off")
    ax.set_xlim(0, 1)
    ax.set_ylim(len(s.aparelhos) + 0.6, -0.6)
    colunas = [(0.0, "Aparelho", "left"), (0.27, "Situação", "left"), (0.60, "Dias com dado", "right"),
               (0.80, "Chuva na semana", "right"), (1.0, "Maior intensidade", "right")]
    for x, t, ha in colunas:
        ax.text(x, 0, t, color=TINTA2, fontsize=8, ha=ha, va="center")
    ax.plot([0, 1], [0.5, 0.5], color=EIXO, lw=0.6)
    for i, a in enumerate(s.aparelhos.values(), start=1):
        texto, cor = SITUACAO[a.situacao]
        dias = sum(c >= 0.9 for c in a.cobertura)
        ax.text(0.0, i, NOME[a.nome], fontsize=9.5, fontweight="bold", va="center")
        ax.plot([0.278], [i], "o", color=cor, ms=6.5)
        ax.text(0.297, i, texto, fontsize=9.5, va="center")
        ax.text(0.60, i, f"{dias} de 7", fontsize=9.5, ha="right", va="center")
        ax.text(0.80, i, f"{num(a.chuva)} mm" if a.chuva is not None else "—", fontsize=9.5, ha="right",
                va="center")
        ax.text(1.0, i, f"{num(a.maxima, 0)} mm/h" if a.maxima else "—", fontsize=9.5, ha="right", va="center")


def _disponibilidade(ax, s: Semana) -> None:
    ax.set_title("Dado em cada dia")
    for i, a in enumerate(s.aparelhos.values()):
        for j, c in enumerate(a.cobertura):
            cor = AZUIS(0.12 + 0.60 * c) if c > 0 else "#f3f3f3"
            vazio = "a caminho" if f"{s.dias[j]:%Y-%m-%d}" in a.a_caminho else "sem dado"
            ax.add_patch(plt.Rectangle((j + 0.02, i + 0.06), 0.96, 0.88, color=cor, lw=0))
            ax.text(j + 0.5, i + 0.5, vazio if c == 0 else f"{c:.0%}", ha="center", va="center",
                    fontsize=7.5, color="white" if c > 0.55 else TINTA2 if c == 0 else TINTA)
    ax.set_xlim(0, 7)
    ax.set_ylim(len(s.aparelhos), 0)
    ax.set_yticks([i + 0.5 for i in range(len(s.aparelhos))])
    ax.set_yticklabels([NOME[a].replace("Estação meteorológica", "Estação") for a in s.aparelhos], color=TINTA)
    ax.set_xticks([j + 0.5 for j in range(7)])
    ax.set_xticklabels([f"{DIAS[d.weekday()]} {d:%d/%m}" for d in s.dias])
    ax.grid(False)
    for lado in ax.spines.values():
        lado.set_visible(False)


def _chuva(eixos, s: Semana, saida: Path) -> None:
    """Um painel por aparelho, na mesma escala: sobrepostas, as linhas se escondem."""
    teto = max([a.maxima or 0 for a in s.aparelhos.values()] + [5.0]) * 1.12
    for i, (ax, a) in enumerate(zip(eixos, s.aparelhos.values())):
        algum = False
        for d in s.dias:
            x = P.chuva_do_dia(saida, a.nome, d)
            if x is not None:
                algum = True
                x = x.reindex(pd.date_range(d, periods=1440, freq="min"))
                ax.fill_between(x.index, 0, x.to_numpy(), color=CORES[a.nome], alpha=0.25, lw=0)
                ax.plot(x.index, x.to_numpy(), color=CORES[a.nome], lw=1.1)
        ax.set_ylim(0, teto)
        ax.yaxis.set_major_locator(MaxNLocator(3, integer=True))
        _eixo_dos_dias(ax, s.dias, rotulos=i == len(eixos) - 1)
        # o nome fica acima do painel: dentro, a linha da chuva passaria por cima dele
        ax.text(0.0, 1.05, NOME[a.nome] + ("" if algum else ": sem dado"), transform=ax.transAxes,
                fontsize=8, color=TINTA2)
        if a.maxima:
            perto_do_fim = a.quando > s.dias[-1]
            ax.annotate(num(a.maxima, 0), (a.quando, a.maxima), textcoords="offset points",
                        xytext=(-4 if perto_do_fim else 4, -1), ha="right" if perto_do_fim else "left",
                        va="center", fontsize=8)


def _por_dia(ax, s: Semana) -> None:
    ax.set_title("Chuva por dia (mm)")
    n = len(s.aparelhos)
    largura = 0.24
    teto = max([c or 0 for a in s.aparelhos.values() for c in a.chuva_dia] + [1.0])
    for i, a in enumerate(s.aparelhos.values()):
        x = np.arange(7) + (i - (n - 1) / 2) * (largura + 0.02)
        y = [c if c is not None else 0 for c in a.chuva_dia]
        ax.bar(x, y, width=largura, color=CORES[a.nome], label=NOME[a.nome], lw=0)
    # um número por dia: o da maior barra, em cima dela
    for j in range(7):
        valores = [a.chuva_dia[j] or 0 for a in s.aparelhos.values()]
        i, maior = int(np.argmax(valores)), max(valores)
        if maior >= max(0.1, 0.02 * teto):
            ax.text(j + (i - (n - 1) / 2) * (largura + 0.02), maior + 0.02 * teto, num(maior), ha="center",
                    va="bottom", fontsize=7.5)
    ax.set_ylim(0, teto * 1.18)
    ax.yaxis.set_major_locator(MaxNLocator(4))
    ax.yaxis.set_major_formatter(VIRGULA)
    ax.set_xlim(-0.5, 6.5)
    ax.set_xticks(range(7))
    ax.set_xticklabels([f"{DIAS[d.weekday()]} {d:%d/%m}" for d in s.dias])
    ax.legend(loc="lower right", bbox_to_anchor=(1.0, 1.0), ncols=n, handlelength=1.0, handleheight=0.8,
              borderaxespad=0.1, columnspacing=1.2)


def _tres_semanas(ax, s: Semana, saida: Path) -> bool:
    """A chuva das três últimas semanas no aparelho de referência, como a figura do grupo."""
    ref = next((a for a in ("rd80", "parsivel2") if a in s.aparelhos and sum(s.aparelhos[a].cobertura)), None)
    if ref is None:
        return False
    dias = list(pd.date_range(s.dias[0] - 14 * UM_DIA, s.dias[-1], freq="D"))
    n = 0
    for d in dias:
        x = P.chuva_do_dia(saida, ref, d)
        if x is not None:
            n += d < s.dias[0]
            ax.plot(x.index, x.to_numpy(), color=CORES[ref] if d >= s.dias[0] else "#9dc8f7", lw=1.0)
    if not n:                                       # só há a própria semana: seria repetir
        return False
    ax.set_title(f"As três últimas semanas no {NOME[ref]} (mm/h)")
    ax.set_xlim(dias[0], dias[-1] + UM_DIA)
    ax.set_ylim(bottom=0)
    ax.yaxis.set_major_locator(MaxNLocator(3, integer=True))
    ax.set_xticks([dias[i] for i in range(0, 22, 7) if i < 21])
    ax.set_xticklabels([f"{dias[i]:%d/%m}" for i in range(0, 21, 7)], ha="left")
    return True


def _espectro(ax, s: Semana, saida: Path) -> None:
    """N(D) médio de cada disdrômetro. Com os dois, só nos minutos em que os dois viram chuva:
    assim a diferença é dos aparelhos, e não do que cada um deixou de medir."""
    campos = {"rd80": ("num_drop_density", "drop_avg_class"),
              "parsivel2": ("number_density_drops", "particle_size")}
    ax.set_title("Espectro médio de gotas")
    soma, n = {}, 0
    diam = {}
    quais = [a for a in campos if a in s.aparelhos and sum(s.aparelhos[a].cobertura)]
    for d in s.dias:
        arqs = {a: P.arquivo_do_dia(saida, a, d) for a in quais}
        if not arqs or None in arqs.values():
            continue
        v = {a: P.ler(nc, [P.CHUVA[a], *campos[a]]) for a, nc in arqs.items()}
        chove = np.all([np.nan_to_num(v[a][P.CHUVA[a]]) > 0.1 for a in quais], axis=0)
        n += int(chove.sum())
        for a in quais:
            diam[a] = v[a][campos[a][1]]
            soma[a] = soma.get(a, 0) + np.nansum(v[a][campos[a][0]][chove], axis=0)
    if not n:
        ax.text(0.5, 0.5, "sem chuva para comparar", transform=ax.transAxes, ha="center", color=TINTA2)
        ax.set_xticks([])
        ax.set_yticks([])
        return
    for a in quais:
        media = np.where(soma[a] > 0, soma[a] / n, np.nan)
        ax.plot(diam[a], media, color=CORES[a], lw=1.8, label=NOME[a])
    ax.set_yscale("log")
    ax.set_xlim(0, 6)
    ax.set_ylim(1e-2, None)
    ax.set_xlabel("diâmetro (mm)")
    ax.set_ylabel("gotas por m³ e mm")
    ax.legend(loc="upper right")
    ax.text(0.0, -0.27, f"Média de {n} min com chuva" + (" nos dois aparelhos" if len(quais) > 1 else ""),
            transform=ax.transAxes, fontsize=7.5, color=TINTA2)


def _velocidade(fig, ax, s: Semana, saida: Path) -> None:
    ax.set_title("Velocidade × diâmetro, Parsivel²")
    total = D = V = None
    for d in s.dias if "parsivel2" in s.aparelhos else []:
        nc = P.arquivo_do_dia(saida, "parsivel2", d)
        if nc is not None:
            v = P.ler(nc, ["raw_spectrum", "particle_size", "raw_fall_velocity"])
            c = np.nansum(np.clip(v["raw_spectrum"], 0, None), axis=0)
            total = c if total is None else total + c
            D, V = v["particle_size"], v["raw_fall_velocity"]
    if total is None or total.sum() == 0:
        ax.text(0.5, 0.5, "sem gotas na semana" if total is not None else "sem dado",
                transform=ax.transAxes, ha="center", color=TINTA2)
        ax.set_xticks([])
        ax.set_yticks([])
        return
    with np.errstate(divide="ignore"):
        im = ax.pcolormesh(D, V, np.where(total > 0, np.log10(total), np.nan), shading="nearest", cmap=AZUIS,
                           vmin=0, rasterized=True)
    dd = np.linspace(0.3, 6, 60)
    ax.plot(dd, 9.65 - 10.3 * np.exp(-0.6 * dd), color=TINTA, lw=1.2, label="curva de queda (Atlas, 1973)")
    ax.set_xlim(0, 6)
    ax.set_ylim(0, 12)
    ax.set_xlabel("diâmetro (mm)")
    ax.set_ylabel("velocidade (m/s)")
    ax.legend(loc="lower right", fontsize=7.5)
    pos = ax.get_position()
    barra = fig.colorbar(im, cax=fig.add_axes([pos.x1 + 0.008, pos.y0, 0.010, pos.height]),
                         ticks=range(0, int(np.log10(total.max())) + 1))
    barra.ax.set_yticklabels([f"{10**int(x):d}" for x in barra.get_ticks()])
    barra.ax.set_title("gotas", fontsize=7, color=TINTA2, loc="left", fontweight="normal", pad=4)
    barra.outline.set_visible(False)


def _estacao(eixos, s: Semana, saida: Path) -> None:
    paineis = [("temp_mean", "Temperatura (°C)", 1.0), ("rh_mean", "Umidade relativa (%)", 1.0),
               ("atmos_pressure", "Pressão (hPa)", 10.0), ("wspd_mean", "Vento (m/s)", 1.0)]
    for i, (ax, (var, titulo, fator)) in enumerate(zip(eixos, paineis)):
        ax.set_title(titulo)
        partes = []
        for d in s.dias:
            nc = P.arquivo_do_dia(saida, "met_campina", d)
            if nc is not None:
                v = P.ler(nc, [var])
                if var in v:
                    partes.append(pd.Series(v[var] * fator, index=v["tempo"]))
        if partes:
            x = pd.concat(partes).reindex(pd.date_range(s.dias[0], periods=7 * 1440, freq="min"))
            media = x.rolling(10, center=True, min_periods=3).mean()       # 10 min: sem o ruído do minuto
            ax.plot(media.index, media.to_numpy(), color=CORES["met_campina"], lw=1.0)
        else:
            ax.text(0.5, 0.5, "sem dado", transform=ax.transAxes, ha="center", color=TINTA2)
        ax.yaxis.set_major_locator(MaxNLocator(3))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}".replace(".", ",")))
        _eixo_dos_dias(ax, s.dias, rotulos=i == len(eixos) - 1)


def _paragrafos(fig, y: float, blocos: list[tuple[str, list[str]]], largura: int = 122) -> None:
    for titulo, linhas in blocos:
        fig.text(0.07, y, titulo, fontsize=9, fontweight="bold", va="top")
        y -= 0.017
        for linha in linhas:
            for j, parte in enumerate(textwrap.wrap(linha, largura) or [""]):
                if y < 0.045:                       # o resto está no CONFERENCIA.md
                    return
                fig.text(0.07 if j == 0 else 0.082, y, ("• " if j == 0 else "") + parte, fontsize=8, va="top")
                y -= 0.0142
        y -= 0.009


def _virgulas(linhas: list[str]) -> list[str]:
    return [re.sub(r"(\d)\.(\d)", r"\1,\2", x) for x in linhas]


def _rodape(fig, s: Semana, pagina: int) -> None:
    fig.text(0.07, 0.022, f"geracao_netcdf ({VERSAO}), gerado em {pd.Timestamp.now('UTC'):%d/%m/%Y %H:%M} UTC. "
             "Horários em UTC.", fontsize=7, color=TINTA2)
    fig.text(0.95, 0.022, f"{s.rotulo}, página {pagina} de 2", fontsize=7, color=TINTA2, ha="right")


def desenhar(s: Semana, saida: Path) -> Path:
    pasta = Path(saida) / "relatorios"
    pasta.mkdir(parents=True, exist_ok=True)
    pdf = pasta / f"semana_{s.rotulo}.pdf"
    n = len(s.aparelhos)
    ano, numero = s.rotulo.split("-W")
    with plt.rc_context(ESTILO), PdfPages(pdf, metadata={
            "Title": f"ATTO-Campina, semana {int(numero)} de {ano}", "Creator": f"geracao_netcdf ({VERSAO})"}) as f:
        # ---------------------------------------------------------------- página 1
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.07, 0.966, f"ATTO-Campina, semana {int(numero)}", fontsize=18, fontweight="bold", va="top")
        fig.text(0.07, 0.939, por_extenso(s.dias), fontsize=10, color=TINTA2, va="top")
        for j, linha in enumerate(textwrap.wrap(s.texto, 104)[:3]):
            fig.text(0.07, 0.915 - 0.0165 * j, linha, fontsize=9.5, va="top")
        x, larg = 0.13, 0.82
        y = 0.866
        alt = 0.026 * (n + 1)
        _tabela(fig.add_axes([0.07, y - alt, 0.88, alt]), s)
        y -= alt + 0.034
        alt = 0.022 * n
        _disponibilidade(fig.add_axes([x, y - alt, larg, alt]), s)
        y -= alt + 0.056
        fig.text(x, y + 0.017, "Intensidade de chuva (mm/h)", fontsize=9, fontweight="bold")
        alt, vao = 0.070, 0.019
        eixos = [fig.add_axes([x, y - alt * (i + 1) - vao * i, larg, alt]) for i in range(n)]
        _chuva(eixos, s, saida)
        y -= alt * n + vao * (n - 1) + 0.054
        alt = 0.092
        _por_dia(fig.add_axes([x, y - alt, larg, alt]), s)
        y -= alt + 0.050
        ax = fig.add_axes([x, y - 0.068, larg, 0.068])
        if not _tres_semanas(ax, s, saida):
            ax.remove()
        _rodape(fig, s, 1)
        f.savefig(fig)
        fig.savefig(pdf.with_suffix(".png"), dpi=110)
        plt.close(fig)

        # ---------------------------------------------------------------- página 2
        fig = plt.figure(figsize=(8.27, 11.69))
        _espectro(fig.add_axes([x, 0.755, 0.33, 0.185]), s, saida)
        _velocidade(fig, fig.add_axes([0.575, 0.755, 0.33, 0.185]), s, saida)
        y = 0.672
        if "met_campina" in s.aparelhos:
            alt, vao = 0.064, 0.027
            eixos = [fig.add_axes([x, y - alt * (i + 1) - vao * i, larg, alt]) for i in range(4)]
            _estacao(eixos, s, saida)
            y -= alt * 4 + vao * 3 + 0.044
        avisos = s.avisos[:6] + ([f"e mais {len(s.avisos) - 6}, no CONFERENCIA.md"] if len(s.avisos) > 6 else [])
        blocos = [("Alertas", _virgulas(s.alertas) or ["Nenhum."])]
        blocos += [("Avisos", _virgulas(avisos))] if avisos else []
        blocos += [("Relógios", _virgulas(s.relogios))] if s.relogios else []
        blocos.append(("De onde vêm os números", [
            "NetCDFs diários no padrão ARM, gerados dos arquivos brutos do FTP do LFA/USP. Cada um traz o SHA-256 "
            "dos brutos: atto-campina --rastrear <arquivo.nc> mostra a URL de origem."]))
        _paragrafos(fig, y, blocos)
        _rodape(fig, s, 2)
        f.savefig(fig)
        plt.close(fig)
    return pdf


def gerar(saida: str | Path, rotulo: str, dias, aparelhos, achados: list[AC.Achado]) -> tuple[Path, Semana]:
    """O PDF da semana, dos NetCDFs e achados que a rodada desses dias deixou."""
    s = resumir(Path(saida), rotulo, dias, aparelhos, achados)
    return desenhar(s, Path(saida)), s
