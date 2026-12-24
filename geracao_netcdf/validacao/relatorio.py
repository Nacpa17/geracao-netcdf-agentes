"""O relatório da validação, em PDF e em Markdown, com os itens que o manual exige: inventário,
versões, catálogo de eventos, regras, chuva sincronizada, espectros, vento, estatísticas dos pares,
exclusões, limitações e o registro da revisão, para uma pessoa preencher.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.font_manager import FontProperties  # noqa: E402
from matplotlib.textpath import TextPath  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from geracao_netcdf import VERSAO  # noqa: E402
from geracao_netcdf.validacao import parecer as PC  # noqa: E402
from geracao_netcdf.validacao.dados import tempo  # noqa: E402
from geracao_netcdf.validacao.investigacao import CAUSAS  # noqa: E402
from geracao_netcdf.validacao.redacao import fatos, n, pct  # noqa: E402

TINTA, TINTA2, GRADE, EIXO = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
CORES = {"rd80": "#257de0", "parsivel2": "#f47230", "met_campina": "#00b894"}
NOME = {"rd80": "RD-80", "parsivel2": "Parsivel²", "met_campina": "Pluviômetro"}
# a cor nunca vai sozinha: cada parecer tem também uma letra
PARECER = {PC.APTO: ("A", "#0aac23", "white"), PC.RESSALVA: ("R", "#fbb315", TINTA), PC.NAO_USAR: ("N", "#dc3c3d", "white"),
           PC.SEM_EVIDENCIA: ("?", "#dcdcdc", TINTA2), PC.SEM_DADO: ("", "#f6f6f6", TINTA2)}
ESTILO = {
    "font.size": 8, "axes.edgecolor": EIXO, "axes.linewidth": 0.6, "axes.labelcolor": TINTA2, "axes.titlesize": 9,
    "axes.titlecolor": TINTA, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "axes.axisbelow": True, "grid.color": GRADE, "grid.linewidth": 0.6,
    "xtick.color": TINTA2, "ytick.color": TINTA2, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "xtick.major.size": 0,
    "ytick.major.size": 0, "xtick.minor.size": 0, "ytick.minor.size": 0, "text.color": TINTA, "legend.frameon": False,
    "legend.fontsize": 8, "figure.facecolor": "white"}
FONTE = FontProperties(family="DejaVu Sans")
VIRGULA = FuncFormatter(lambda v, _: f"{v:g}".replace(".", ","))
X0, X1 = 0.07, 0.95
CONT = " (continuação)"


_MEDIDAS: dict[str, float] = {}


def _largura(palavra: str) -> float:
    """Largura da palavra em pontos, no tamanho 1."""
    if palavra not in _MEDIDAS:
        _MEDIDAS[palavra] = TextPath((0, 0), palavra.replace("$", r"\$"), size=100, prop=FONTE).get_extents().x1 / 100 if palavra.strip() else 0.32
    return _MEDIDAS[palavra]


def quebrar(t: str, pontos: float, tam: float) -> list[str]:
    linhas, atual, usado = [], [], 0.0
    for palavra in t.split():
        w = _largura(palavra) * tam
        if atual and usado + 0.32 * tam + w > pontos:
            linhas.append(" ".join(atual))
            atual, usado = [], 0.0
        usado += w + (0.32 * tam if atual else 0)
        atual.append(palavra)
    return linhas + [" ".join(atual)]


def _data(t, hora: bool = False) -> str:
    return f"{pd.Timestamp(t):{'%d/%m/%Y %H:%M' if hora else '%d/%m/%Y'}}"


class Pdf:
    """Uma página por vez, com um cursor que desce."""

    def __init__(self, agente, arquivo):
        self.a, self.r, self.arquivo, self.pagina = agente, agente.r, arquivo, 0
        self.fig = None

    def nova(self, titulo: str, sub: str = "") -> None:
        self.fecha()
        self.pagina, self.nome = self.pagina + 1, titulo.removesuffix(CONT)
        self.fig = plt.figure(figsize=(8.27, 11.69))
        self.fig.text(X0, 0.962, titulo, fontsize=15, fontweight="bold", va="top")
        self.y = 0.934
        if sub:
            self.texto(sub, cor=TINTA2)
        de, ate = self.r["periodo"]
        self.fig.text(X0, 0.022, f"Validação do ATTO-Campina, {_data(de)} a {_data(ate)}. geracao_netcdf {VERSAO.split('-')[-1]}, "
                      f"protocolo {self.r['protocolo']['versao']} ({self.r['protocolo']['sha256'][:8]}). Horários em UTC.", fontsize=7, color=TINTA2)
        self.fig.text(X1, 0.022, f"página {self.pagina}", fontsize=7, color=TINTA2, ha="right")

    def fecha(self) -> None:
        if self.fig is not None:
            self.arquivo.savefig(self.fig)
            if self.pagina == 1:
                self.fig.savefig(self.a.pasta / "validacao.png", dpi=110)
            plt.close(self.fig)
            self.fig = None

    def cabe(self, altura: float) -> None:
        """Passa para outra página se não couber nesta."""
        if self.y - altura < 0.045:
            self.nova(self.nome + CONT)

    def titulo(self, t: str) -> None:
        self.cabe(0.11)                                       # o título e o começo do que vem depois dele
        self.y -= 0.012
        self.fig.text(X0, self.y, t, fontsize=10, fontweight="bold", va="top")
        self.y -= 0.022

    def texto(self, t: str, tam: float = 8.5, cor: str = TINTA, marca: str = "") -> None:
        recuo = 0.013 if marca else 0.0
        linhas = quebrar(t, (X1 - X0 - recuo) * 8.27 * 72 * 0.975, tam)        # a conta da largura é aproximada
        self.cabe(0.0152 * tam / 8.5 * len(linhas))
        for i, linha in enumerate(linhas):
            if marca and i == 0:
                self.fig.text(X0, self.y, marca.strip(), fontsize=tam, color=cor, va="top")
            self.fig.text(X0 + recuo, self.y, linha, fontsize=tam, color=cor, va="top")
            self.y -= 0.0152 * tam / 8.5
        self.y -= 0.004

    def eixo(self, altura: float, x: float = X0 + 0.05, larg: float = X1 - X0 - 0.05, abaixo: float = 0.045):
        ax = self.fig.add_axes([x, self.y - altura, larg, altura])
        self.y -= altura + abaixo
        return ax

    def tabela(self, colunas: list[tuple[str, float, str]], linhas: list[list], passo: float = 0.0165, tam: float = 8) -> None:
        """`colunas`: (título, posição de 0 a 1, alinhamento)."""
        def x(p):
            return X0 + p * (X1 - X0)
        self.cabe(passo * (min(len(linhas), 4) + 1))
        for t, p, ha in colunas:
            self.fig.text(x(p), self.y, t, fontsize=tam, color=TINTA2, ha=ha, va="top")
        self.y -= passo
        self.fig.add_artist(plt.Line2D([X0, X1], [self.y + 0.003] * 2, color=EIXO, lw=0.6))
        self.y -= 0.002
        for linha in linhas:
            for (_, p, ha), v in zip(colunas, linha):
                cor, peso = TINTA, "normal"
                if isinstance(v, tuple):
                    v, cor = v
                    peso = "bold"
                self.fig.text(x(p), self.y, str(v), fontsize=tam, ha=ha, va="top", color=cor, fontweight=peso)
            self.y -= passo
        self.y -= 0.008


# --------------------------------------------------------------------------
# figuras
# --------------------------------------------------------------------------

def _calendario(ax, r: dict) -> None:
    t = pd.DataFrame(r["parecer"]["meses"])
    meses = sorted(t["mes"].unique())
    aps = [a for a in NOME if a in set(t["aparelho"])]
    for _, x in t.iterrows():
        i, j = aps.index(x["aparelho"]), meses.index(x["mes"])
        letra, cor, tinta = PARECER[x["parecer"]]
        ax.add_patch(plt.Rectangle((j + 0.04, i + 0.08), 0.92, 0.84, color=cor, lw=0))
        ax.text(j + 0.5, i + 0.5, letra, ha="center", va="center", fontsize=6.5 if len(meses) > 30 else 8, color=tinta, fontweight="bold")
    ax.set_xlim(0, len(meses))
    ax.set_ylim(len(aps), 0)
    ax.set_yticks([i + 0.5 for i in range(len(aps))], [NOME[a] for a in aps], color=TINTA)
    ax.grid(False)
    for lado in ax.spines.values():
        lado.set_visible(False)
    passo = max(1, len(meses) // 14)
    marcas = [j for j, m in enumerate(meses) if (int(m[5:]) - 1) % 3 == 0] if len(meses) > 14 else list(range(0, len(meses), passo))
    ax.set_xticks([j + 0.5 for j in marcas], [f"{meses[j][5:]}/{meses[j][2:4]}" for j in marcas])


def _dispersao(ax, a, b: str, nome: str) -> int:
    """Total do RD-80 contra o do outro, por evento. Os suspeitos ficam à parte, com outro sinal."""
    e = a.e
    s = e[e["ok_rd80"] & e[f"ok_{b}"]]
    susp = np.array([a.casos[i].suspeito for i in s.index], dtype=object)
    x, y = np.maximum(s[f"mm_{b}"].to_numpy(float), 0.1), np.maximum(s["mm_rd80"].to_numpy(float), 0.1)
    lim = [0.09, max(x.max(initial=10), y.max(initial=10)) * 1.4]
    d = np.array(lim)
    ax.fill_between(d, d * 0.85, d * 1.15, color="#efefef", lw=0, zorder=0)
    ax.plot(d, d, color=EIXO, lw=0.9, zorder=1)
    bons = pd.isna(susp)
    ax.plot(x[bons], y[bons], "o", ms=3.4, color=CORES["rd80"], alpha=0.65, mew=0, label="sem suspeito")
    for quem, sinal in ((b, "x"), ("rd80", "^"), (next(k for k in NOME if k not in ("rd80", b)), "s")):
        q = susp == quem
        if q.any():
            ax.plot(x[q], y[q], sinal, ms=4.2, color=CORES[quem], mew=1.1 if sinal == "x" else 0, alpha=0.9, label=f"suspeito: {NOME[quem]}")
    ax.set(xscale="log", yscale="log", xlim=lim, ylim=lim, xlabel=f"{nome} (mm)", ylabel="RD-80 (mm)")
    for eixo in (ax.xaxis, ax.yaxis):
        eixo.set_major_formatter(VIRGULA)
        eixo.set_minor_formatter(FuncFormatter(lambda v, _: ""))
    if len(s):
        ax.legend(loc="lower right", bbox_to_anchor=(1.0, 0.07), handletextpad=0.2, borderaxespad=0.2, labelspacing=0.2, fontsize=7.5)
    else:
        ax.text(0.5, 0.5, "nenhum evento inteiro nos dois", transform=ax.transAxes, ha="center", color=TINTA2)
    ax.set_title(f"RD-80 e {nome}, por evento")
    return len(s)


def _linhas_do_par(r: dict) -> list[list]:
    def linha(nome, m, casas=2):
        if not m or m.get("n", 0) < 2:
            return None
        ic = m.get("ic_razao") or [None, None]
        return [nome, m["n"], n(m["razao"], 2), f"{n(ic[0], 2)} a {n(ic[1], 2)}", n(m["vies"], casas), n(m["mae"], casas), n(m["rmse"], casas), n(m["r"], 3),
                pct(m["dentro_15"]) if "dentro_15" in m else ""]
    p = r["pares"]
    linhas = []
    for chave, nome in (("rd80 x met_campina", "RD-80 e pluviômetro"), ("rd80 x parsivel2", "RD-80 e Parsivel²"), ("parsivel2 x met_campina", "Parsivel² e pluviômetro")):
        d = p.get(chave)
        if not d:
            continue
        linhas += [linha(f"{nome}, todos os eventos", d["todos"]), linha(f"{nome}, referência confirmada", d["referencia_confirmada"]),
                   linha(f"{nome}, confirmada, dados novos", d["confirmada_novos"]) if (d["confirmada_ja_vistos"] or {}).get("n") else None,
                   *[linha(f"{nome}, báscula de {n(x['mm'], 3)} mm", x["metricas"]) for x in d.get("confirmada_por_bascula") or []],
                   *([linha(f"{nome}, Parsivel² {x['serial']}", x["metricas"]) for x in d.get("confirmada_por_serie") or []] if chave == "rd80 x parsivel2" else []),
                   linha(f"{nome}, janelas de 10 min", d["janelas"].get("10")), linha(f"{nome}, janelas de 60 min", d["janelas"].get("60"))]
    linhas.append(linha("RD-80 e Parsivel², 5 min (mm/h)", p.get("disdrometros_5min")))
    return [x for x in linhas if x]


COLUNAS_DO_PAR = [("Comparação", 0.0, "left"), ("N", 0.44, "right"), ("Razão", 0.52, "right"), ("Intervalo de 95%", 0.66, "right"), ("Viés", 0.73, "right"),
                  ("EMA", 0.79, "right"), ("REQM", 0.86, "right"), ("r", 0.92, "right"), ("Até 15%", 1.0, "right")]


def _tendencia(ax, r: dict, fig_y_dir) -> None:
    t = r["tendencia"]
    rot = [x["trimestre"] for x in t]

    def serve(m):
        return m and m["razao"] is not None and None not in m["ic_razao"]
    for par, cor, sinal, nome in (("rd80 x parsivel2", CORES["parsivel2"], "o-", "RD-80 / Parsivel²"), ("rd80 x met_campina", CORES["met_campina"], "s--", "RD-80 / pluviômetro")):
        if not any(serve(x["pares"].get(par)) for x in t):
            continue
        v = np.array([[q["razao"], *q["ic_razao"]] if serve(q := x["pares"].get(par)) else [np.nan] * 3 for x in t], dtype=float)
        ax.errorbar(range(len(t)), v[:, 0], yerr=[v[:, 0] - v[:, 1], v[:, 2] - v[:, 0]], fmt=sinal, color=cor, ms=4.5, lw=1.4, elinewidth=0.9, capsize=0, label=nome)
    ax.axhline(1, color=EIXO, lw=0.9, zorder=0)
    ax.set_yscale("log")
    ax.set_yticks([0.5, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 2, 3, 5])
    ax.yaxis.set_major_formatter(VIRGULA)
    ax.yaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
    ax.set_ylim(*fig_y_dir)
    ax.set_xticks(range(len(rot)), [f"T{x[5:]}\n{x[:4]}" if x.endswith("Q1") or k == 0 else f"T{x[5:]}" for k, x in enumerate(rot)])
    ax.set_xlim(-0.5, len(rot) - 0.5)
    ax.set_title("Razão entre os totais, por trimestre")
    ax.legend(loc="lower right", bbox_to_anchor=(1, 1), ncols=2, borderaxespad=0.1)


def _acumulada(ax, a) -> None:
    """Chuva somada evento a evento no RD-80 e no pluviômetro, só nos eventos que os dois mediram inteiros,
    sem o padrão eletrônico. Onde a curva do pluviômetro fica plana, ele não estava medindo."""
    e = a.e[a.e["ok_rd80"] & a.e["ok_met_campina"]]
    falsa = np.zeros(len(a.series["rd80"]))
    m = np.concatenate(list(a.inv.falsas.values()))
    falsa[m] = np.nan_to_num(a.series["rd80"].v["mm"][m])
    soma = np.r_[0.0, np.cumsum(falsa)]
    rd = e["mm_rd80"].to_numpy(float) - (soma[e["b"].to_numpy()] - soma[e["a"].to_numpy()])
    t = e["fim"].to_numpy()
    ax.step(t, np.cumsum(rd), where="post", color=CORES["rd80"], lw=1.7, label=f"RD-80 ({n(float(rd.sum()), 0)} mm)")
    ax.step(t, np.cumsum(e["mm_met_campina"].to_numpy(float)), where="post", color=CORES["met_campina"], lw=1.7, ls="-.",
            label=f"Pluviômetro ({n(float(e['mm_met_campina'].sum()), 0)} mm)")
    ax.set_ylim(0)
    ax.set_xlim(a.de, a.ate + pd.Timedelta(1, unit="D"))
    k = 0
    for x in a.recs:
        if x["aparelho"] == "met_campina" and x["causa"] == "entupido":
            ax.axvspan(pd.Timestamp(x["de"]), pd.Timestamp(x["ate"]), color="#f1f1f1", lw=0, zorder=0, label=None if k else "pluviômetro entupido")
            k += 1
    limpezas = [pd.Timestamp(x["de"]) for x in a.recs if x["causa"] == "basculadas_sem_chuva"]
    if limpezas:
        ax.plot(limpezas, [0] * len(limpezas), "^", color=TINTA, ms=5, clip_on=False, zorder=5, label="basculadas sem chuva")
    ax.set_ylabel("mm")
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=10))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%y"))
    ax.set_title("Chuva acumulada nos eventos que os dois mediram")
    ax.legend(loc="upper left", borderaxespad=0.2)


def _padrao(ax, a) -> np.ndarray:
    """As contagens de um minuto com o padrão eletrônico, ao lado das de um minuto de chuva com a mesma água.
    Devolve as do padrão."""
    rd = a.series["rd80"]
    m = a.inv.falsas["surto"]
    cont = rd.n[np.searchsorted(rd.onde, m)].astype(float)
    um = np.median(cont[cont[:, 19] < 40], axis=0) if (cont[:, 19] < 40).any() else np.median(cont, axis=0)
    r = np.nan_to_num(rd.v["r"][rd.onde])
    chuva = rd.n[(r > 26) & (r < 33) & ~np.isin(rd.onde, m)].astype(float)
    x = np.arange(1, 21)
    ax.bar(x - 0.21, um, 0.38, color=CORES["rd80"], label="minuto com o padrão eletrônico")
    if len(chuva):
        ax.bar(x + 0.21, np.median(chuva, axis=0), 0.38, color="#b9b9b9", label="minuto de chuva com a mesma água (mediana)")
    ax.set_ylim(0)
    ax.set_xticks(x)
    ax.set_xlabel("classe de tamanho do RD-80")
    ax.set_ylabel("gotas no minuto")
    ax.grid(axis="x", visible=False)
    ax.set_title("O padrão eletrônico não se parece com chuva")
    ax.legend(loc="upper right", borderaxespad=0.2)
    return um


def _espectros(fig, y: float, r: dict, alto: float = 0.20) -> float:
    s = r["espectros"]
    faixas = s["faixas"]
    d = np.array(s["diametro_mm"])
    k = len(faixas)
    larg = (X1 - X0 - 0.05 - 0.03 * (k - 1)) / k
    for i, f in enumerate(faixas):
        x = X0 + 0.05 + i * (larg + 0.03)
        ax = fig.add_axes([x, y - alto, larg, alto])
        for a, sinal, chave in (("rd80", "-o", "n_rd80"), ("parsivel2", "--s", "n_parsivel2")):
            v = np.array(f[chave], dtype=float)
            ax.semilogy(d, np.where(v > 0, v, np.nan), sinal, color=CORES[a], ms=3, lw=1.3, mec="white", mew=0.4, label=NOME[a])
        ate = f" a {f['ate']:g}" if f["ate"] else ""
        ax.set_title((f"{f['de']:g}{ate} mm/h" if ate else f"acima de {f['de']:g} mm/h").replace(".", ","))
        ax.set(xlim=(0, 5), ylim=(1e-3, 1e4))
        ax.tick_params(labelbottom=False)
        if i:
            ax.tick_params(labelleft=False)
        else:
            ax.set_ylabel("gotas por m³ e mm")
            ax.legend(loc="lower left", fontsize=7.5, handlelength=2.2, borderaxespad=0.1)
        ax2 = fig.add_axes([x, y - alto - 0.135, larg, 0.115])
        q, ic = np.array(f["razao"], dtype=float), np.array(f["ic_razao"], dtype=float)
        ax2.axhline(1, color=EIXO, lw=0.9)
        tem = np.isfinite(ic).all(axis=0)
        ax2.fill_between(d[tem], ic[0][tem], ic[1][tem], color="#cfe3fb", lw=0)
        ax2.plot(d, q, "-o", color=CORES["rd80"], ms=3, lw=1.3)
        ax2.set_yscale("log")
        ax2.set(xlim=(0, 5), ylim=(0.25, 4), xlabel="diâmetro (mm)")
        ax2.set_yticks([0.25, 0.5, 1, 2, 4])
        ax2.yaxis.set_major_formatter(VIRGULA)
        ax2.yaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
        if i:
            ax2.tick_params(labelleft=False)
        else:
            ax2.set_ylabel("RD-80 / Parsivel²")
    return y - alto - 0.135 - 0.05


def _exemplos(a, quantos: int = 4) -> list[int]:
    """Um evento por causa, o de maior diferença, para as figuras de chuva sincronizada."""
    melhores: dict[tuple, tuple[float, int]] = {}
    for i, c in enumerate(a.casos):
        if c.suspeito:
            outros = [v for k, v in c.mm.items() if k != c.suspeito]
            d = abs(c.mm[c.suspeito] - float(np.median(outros)))
            k = (c.suspeito, c.causa)
            if k not in melhores or d > melhores[k][0]:
                melhores[k] = (d, i)
    return [i for _, i in sorted(melhores.values(), reverse=True)[:quantos]]


def _maior_concordante(a) -> int | None:
    """O maior evento em que os três mediram tudo e concordaram."""
    quais = [i for i, c in enumerate(a.casos) if c.situacao == "concordam" and len(c.mm) == len(a.series)]
    return max(quais, key=lambda i: float(np.median(list(a.casos[i].mm.values())))) if quais else None


def figura_do_evento(saida, pasta: Path, caso: dict, prot) -> Path:
    """Intensidade e acumulado de um evento, minuto a minuto, nos três instrumentos."""
    from geracao_netcdf.validacao import dados as DA
    a, b = (pd.Timestamp(caso[k]) for k in ("inicio", "fim"))
    de = (a - pd.Timedelta(30, unit="min")).normalize()
    ate = (b + pd.Timedelta(30, unit="min")).normalize()
    i0, i1 = (int((t - de).total_seconds() // 60) for t in (a - pd.Timedelta(20, unit="min"), b + pd.Timedelta(20, unit="min")))
    alvo = Path(pasta) / "eventos" / f"{caso['id']}.png"
    alvo.parent.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(ESTILO):
        fig, (ax, ax2) = plt.subplots(2, 1, figsize=(8.2, 5.4), sharex=True, height_ratios=[3, 2], layout="constrained")
        for k, ap in enumerate(NOME):
            s = DA.ler(saida, ap, de, ate, prot)
            v = s.v["mm"][max(0, i0): i1]
            if not np.isfinite(v).any():
                continue
            t = de + pd.to_timedelta(np.arange(max(0, i0), max(0, i0) + len(v)), unit="min")
            if ap == "met_campina":                              # a báscula vem aos saltos: média de 5 minutos
                ax.plot(t, pd.Series(v * 60).rolling(5, center=True, min_periods=3).mean(), color=CORES[ap], lw=1.4, ls="-.", label=NOME[ap] + " (média de 5 min)")
            else:
                ax.plot(t, v * 60, color=CORES[ap], lw=1.4, ls=("-", "--")[k], label=NOME[ap])
            soma = np.cumsum(np.nan_to_num(v))
            ax2.plot(t, soma, color=CORES[ap], lw=1.6, ls=("-", "--", "-.")[k], label=f"{NOME[ap]}, {n(float(soma[-1]))} mm")
        ax.set_ylabel("mm/h")
        ax2.set_ylabel("acumulado (mm)")
        ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Hh%M"))
        for eixo in (ax, ax2):
            eixo.set_ylim(0)
            eixo.legend(loc="upper left" if eixo is ax2 else "upper right", fontsize=8)
        fim = f": {NOME[caso['suspeito']]}, {CAUSAS[caso['causa']]}" if caso["suspeito"] else ""
        ax.set_title(f"{caso['id']}, {_data(caso['inicio'], True)} UTC{fim}")
        fig.savefig(alvo, dpi=130)
        plt.close(fig)
    return alvo


def _sincronizada(ax, a, i: int) -> None:
    x, c = a.e.iloc[i], a.casos[i]
    folga = 20
    p, q = max(0, x["a"] - folga), min(len(a.series["rd80"]) if "rd80" in a.series else x["b"], x["b"] + folga)
    passo = 5 if q - p <= 600 else 10
    ini = tempo(a.de, p)
    for k, (ap, s) in enumerate(a.series.items()):
        v = s.v["mm"][p:q]
        v = v[: len(v) // passo * passo].reshape(-1, passo)
        with np.errstate(invalid="ignore"):
            taxa = np.where(np.isfinite(v).mean(axis=1) > 0.5, np.nansum(v, axis=1) * 60 / passo, np.nan)
        t = ini + pd.to_timedelta(np.arange(len(taxa)) * passo + passo / 2, unit="min")
        ax.plot(t, taxa, color=CORES[ap], lw=1.4, ls=("-", "--", "-.")[k], label=f"{NOME[ap]} ({n(c.mm[ap])} mm)" if ap in c.mm else f"{NOME[ap]} (incompleto)")
    ax.set_ylim(0)
    ax.set_xlim(tempo(a.de, p), tempo(a.de, q))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Hh%M" if q - p < 240 else "%Hh"))
    ax.set_ylabel("mm/h")
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper right", fontsize=7, handlelength=2.0, borderaxespad=0.1)
    ax.set_title(f"{c.id}, {_data(x['inicio'])}: " + (f"{NOME[c.suspeito]}, {CAUSAS[c.causa]}" if c.suspeito else "todos concordam"))


# --------------------------------------------------------------------------
# o PDF
# --------------------------------------------------------------------------

def desenhar(a) -> Path:
    r = a.r
    alvo = a.pasta / "validacao.pdf"
    a.pasta.mkdir(parents=True, exist_ok=True)
    de, ate = r["periodo"]
    with plt.rc_context(ESTILO), PdfPages(alvo, metadata={"Title": f"Validação do ATTO-Campina, {_data(de)} a {_data(ate)}", "Creator": f"geracao_netcdf ({VERSAO})"}) as f:
        p = Pdf(a, f)
        _pagina_resumo(p, a)
        if len(a.e):
            _pagina_pares(p, a)
            _pagina_espectros(p, a)
            _pagina_tempo(p, a)
            _pagina_contexto(p, a)
            _pagina_divergencias(p, a)
        _pagina_registro(p, a)
        p.fecha()
    return alvo


def _pagina_resumo(p: Pdf, a) -> None:
    r = a.r
    de, ate = r["periodo"]
    p.nova("Validação dos dados do ATTO-Campina", f"{_data(de)} a {_data(ate)}, pelo protocolo do manual de gestão de dados do RD-80 (versão 5).")
    if r["resumo"]["autor"] == "regras":
        for x in fatos(r):
            p.texto(x, tam=9, marca="• ")
    else:
        p.texto(r["resumo"]["texto"], tam=9.5)
    p.titulo("Parecer por mês")
    ax = p.eixo(0.030 * len(r["parecer"]["contagem"]), x=X0 + 0.10, larg=X1 - X0 - 0.10, abaixo=0.022)
    _calendario(ax, r)
    x = X0 + 0.10
    for nome, (letra, cor, tinta) in PARECER.items():
        p.fig.patches.append(plt.Rectangle((x, p.y - 0.012), 0.016, 0.0115, color=cor, lw=0, transform=p.fig.transFigure, figure=p.fig))
        p.fig.text(x + 0.008, p.y - 0.0063, letra, fontsize=6.5, color=tinta, ha="center", va="center", fontweight="bold")
        p.fig.text(x + 0.021, p.y - 0.0063, nome, fontsize=7.5, color=TINTA2, va="center")
        x += 0.035 + 0.0098 * len(nome)
    p.y -= 0.034
    linhas = []
    for ap, d in r["parecer"]["contagem"].items():
        s = r["investigacao"]["suspeitos"].get(ap, {})
        maior = max(s.items(), key=lambda t: t[1])[0] if s else ""
        linhas.append([(NOME[ap], TINTA), d.get(PC.APTO, 0), d.get(PC.RESSALVA, 0), d.get(PC.NAO_USAR, 0), d.get(PC.SEM_EVIDENCIA, 0), sum(s.values()),
                       CAUSAS.get(maior, "")])
    p.tabela([("Instrumento", 0.0, "left"), ("Apto", 0.22, "right"), ("Ressalva", 0.31, "right"), ("Não usar", 0.40, "right"), ("Sem evidência", 0.52, "right"),
              ("Suspeito em", 0.64, "right"), ("Causa mais comum", 0.68, "left")], linhas)
    p.titulo("O que fazer")
    recs = sorted(r["recomendacoes"], key=lambda x: -abs(x["mm_dos_outros"] - x["mm"]))
    if not recs:
        p.texto("Nenhuma recomendação neste período.")
    else:
        def linha(x):
            um_dia = x["de"][:10] == x["ate"][:10]
            quando = _data(x["de"], True) if um_dia else f"{_data(x['de'])} a {_data(x['ate'])}"
            quanto = f"{x['minutos']} min" if x.get("minutos") else f"{x['eventos']} evento{'s' if x['eventos'] > 1 else ''}"
            d = x.get("decisao")
            return [x["id"], NOME[x["aparelho"]], quando, CAUSAS[x["causa"]].split(" (")[0].split(",")[0], quanto, n(x["mm"]), n(x["mm_dos_outros"]), f"{d['resposta']}, {d['por']}" if d else PC.CURTO.get(x["causa"], "examinar")]
        cabem = max(3, int((p.y - 0.115) / 0.0155))
        p.tabela([("Código", 0.0, "left"), ("Instrumento", 0.095, "left"), ("Quando", 0.205, "left"), ("O que se viu", 0.415, "left"), ("Tamanho", 0.690, "right"), ("mm", 0.750, "right"),
                  ("Outros", 0.820, "right"), ("O que fazer", 0.840, "left")], [linha(x) for x in recs[:cabem]], passo=0.0155, tam=7.4)
        if len(recs) > cabem:
            p.texto(f"E mais {len(recs) - cabem}, em recomendacoes.json.", cor=TINTA2, tam=8)
    p.texto("O agente só recomenda. Para registrar uma decisão: atto-campina-validar --decidir <código> --resposta aceita --por \"Nome\" --nota \"motivo\".", cor=TINTA2, tam=8)


def _pagina_pares(p: Pdf, a) -> None:
    r = a.r
    p.nova("O RD-80 contra os outros instrumentos")
    y, alt, larg = p.y - 0.026, 0.190, 0.375
    if "met_campina" in a.series:
        _dispersao(p.fig.add_axes([X0 + 0.05, y - alt, larg, alt]), a, "met_campina", "Pluviômetro")
    if "parsivel2" in a.series:
        _dispersao(p.fig.add_axes([X0 + 0.50, y - alt, larg, alt]), a, "parsivel2", "Parsivel²")
    p.y = y - alt - 0.045
    p.texto("Um ponto por evento. A faixa cinza é de 15% para mais e para menos. Totais abaixo de 0,1 mm aparecem em 0,1.", cor=TINTA2, tam=8)
    p.titulo("Estatísticas dos pares")
    p.tabela(COLUNAS_DO_PAR, _linhas_do_par(r), tam=7.8, passo=0.0150)
    p.texto("Razão: total do primeiro sobre o do segundo. Viés: média do primeiro menos o segundo. EMA: erro médio absoluto. REQM: raiz do erro quadrático médio. Em mm por "
            "evento ou janela, salvo indicação. Intervalo por reamostragem dos eventos (ou dos dias, nas janelas). Referência confirmada: só os eventos em que o segundo instrumento "
            "concorda com o terceiro, o que tira da conta os defeitos da referência sem olhar para o primeiro. Dados novos: sem os períodos já vistos antes do protocolo. "
            "Báscula: os confirmados com cada pluviômetro.", cor=TINTA2, tam=7.6)
    f = r["fabricante"]
    p.titulo("Teste de campo do fabricante")
    if not f["total"]:
        p.texto("Nenhum evento do período serve: o teste pede chuva contínua de 1 a 10 mm/h por 2 horas ou mais, 5 mm no pluviômetro e pouco vento.")
        return
    p.texto(f"{f['total']} eventos servem para o teste (chuva contínua de 1 a 10 mm/h por 2 h ou mais, 5 mm no pluviômetro, vento médio até 3 m/s). "
            f"Em {f['total_confirmado']} deles o Parsivel² confirma o pluviômetro, e {f['passam_confirmado']} ficam dentro dos 15% do fabricante"
            + (f"; a diferença mediana é de {pct(f['diferenca_mediana'])}." if f.get("diferenca_mediana") is not None else "."))
    ev = sorted(f["eventos"], key=lambda x: (not x["pluviometro_confirmado"], x["inicio"]))
    cabem = max(0, int((p.y - 0.095) / 0.0150))
    p.tabela([("Evento", 0.0, "left"), ("Início", 0.10, "left"), ("Horas", 0.36, "right"), ("RD-80", 0.47, "right"), ("Pluviômetro", 0.60, "right"), ("Vento", 0.69, "right"),
              ("Diferença", 0.80, "right"), ("Pluviômetro confirmado", 1.0, "right")],
             [[x["id"], _data(x["inicio"], True), n(x["horas"]), n(x["mm_rd80"]), n(x["mm_met_campina"]), n(x["vento"]), pct(x["diferenca"]), "sim" if x["pluviometro_confirmado"] else "não"]
              for x in ev[:cabem]], tam=7.8, passo=0.0150)
    if len(ev) > cabem:
        p.texto(f"E mais {len(ev) - cabem}, em validacao.json.", cor=TINTA2, tam=8)


def _pagina_espectros(p: Pdf, a) -> None:
    r = a.r
    s = r.get("espectros")
    if not s or not s["faixas"]:
        return
    p.nova("Os espectros de gotas dos dois disdrômetros",
           "Média dos minutos com chuva nos dois, pela intensidade média dos dois. Contagens do RD-80 repartidas nas classes do Parsivel², cada uma dividida pela área do seu instrumento.")
    por = [x for x in s.get("por_serie") or [] if x["faixas"]]
    a_parte = len(por) > 1 or any((x["menores"] or {}).get("nao_ve") for x in por)
    p.y = _espectros(p.fig, p.y - 0.022, r, 0.14 if a_parte else 0.20)
    p.texto("Em cima, a concentração. Embaixo, a razão, com o intervalo de 95% em azul-claro.", cor=TINTA2, tam=8)
    p.tabela([("Intensidade (mm/h)", 0.0, "left"), ("Minutos", 0.30, "right"), ("Dias", 0.38, "right"), ("Número de gotas", 0.55, "right"), ("Água", 0.67, "right"),
              ("Refletividade", 0.82, "right")],
             [[(f"{f['de']:g} a {f['ate']:g}" if f["ate"] else f"acima de {f['de']:g}").replace(".", ","), f["minutos"], f["dias"], n(f["momentos"]["gotas"], 2),
               n(f["momentos"]["agua"], 2), n(f["momentos"]["refletividade"], 2)] for f in s["faixas"]])
    p.texto("RD-80 / Parsivel² na faixa de 0,5 a 5 mm. O número de gotas é decidido pelas pequenas, e a refletividade, pelas grandes.", cor=TINTA2, tam=8)
    m = s.get("tempo_morto") or {}
    if m.get("aparece") is not None:
        p.titulo("Gotas pequenas na chuva forte")
        p.texto("Parcela que o RD-80 conta, em relação ao Parsivel², das gotas de 0,5 a 1 mm: " + "; ".join(
            f"{x['de']:g}".replace(".", ",") + (f" a {x['ate']:g}" if x["ate"] else " ou mais").replace(".", ",") + f" mm/h, {pct(x['pequenas'])}" for x in m["faixas"])
            + ". Das de 1,5 a 4 mm: " + ", ".join(pct(x["grandes"]) for x in m["faixas"]) + ".")
        p.texto("A falta das pequenas cresce com a chuva, e a das grandes não. É o que o tempo morto do RD-80 faz: depois de cada gota o cone ainda balança, e as pequenas que "
                "chegam nesse instante não são contadas. O NetCDF guarda as contagens sem essa correção. Vale avaliar a correção antes de usar N(D) abaixo de 1 mm em chuva forte."
                if m["aparece"] else "A falta das gotas pequenas não cresce com a chuva neste período.")
    if a_parte:
        p.titulo("Cada Parsivel² à parte")
        faixas = [(f"{x['de']:g} a {x['ate']:g}" if x["ate"] else f"acima de {x['de']:g}").replace(".", ",") for x in max(por, key=lambda x: len(x["faixas"]))["faixas"]]
        p.tabela([("Série", 0.0, "left"), ("Período", 0.13, "left"), *[(f, 0.50 + 0.115 * i, "right") for i, f in enumerate(faixas)], ("0,375 a 0,5 mm", 1.0, "right")],
                 [[x["serial"], f"{_data(x['de'])} a {_data(x['ate'])}", *[next((pct(z["pequenas"]) for z in x["faixas"] if z["de"] == f["de"]), "") for f in max(por, key=lambda x: len(x["faixas"]))["faixas"]],
                   pct(x["menores"]["razao"]) if x["menores"] else ""] for x in por], tam=7.8)
        p.texto("Colunas do meio: a parcela das gotas de 0,5 a 1 mm que o RD-80 conta, por intensidade em mm/h. Última coluna: quantas gotas de 0,375 a 0,5 mm o Parsivel² conta, em relação "
                "às que o RD-80 indica, na proporção das classes vizinhas. " + " ".join(f"O de série {x['serial']} quase não as vê, e por isso elas ficam fora da comparação." for x in por if (x["menores"] or {}).get("nao_ve")),
                cor=TINTA2, tam=8)
    d = [x for x in r["tendencia"] if x.get("diametro")]
    if d:
        p.titulo("Escala de diâmetro")
        e = [x["diametro"]["escala"] for x in d]
        p.texto(f"O espectro do RD-80 cai sobre o do Parsivel² se os diâmetros dele forem multiplicados por {n(float(np.median(e)), 3)} (de {n(min(e), 3)} a {n(max(e), 3)} por trimestre). "
                "Uma diferença de 5% no tamanho muda a contagem de cada classe em 20% a 30%, e 5% é a precisão que o fabricante dá para o diâmetro. "
                "Os dados não dizem qual dos dois está certo.")


def _pagina_tempo(p: Pdf, a) -> None:
    r = a.r
    if len(r["tendencia"]) < 2:
        return
    p.nova("Ao longo do tempo")
    if {"rd80", "met_campina"} <= set(a.series):
        p.y -= 0.018
        _acumulada(p.eixo(0.23, abaixo=0.040), a)
        if any(x["causa"] == "basculadas_sem_chuva" for x in a.recs):
            dias = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
            p.texto("Basculadas sem chuva (limpeza ou teste do pluviômetro?): " + "; ".join(
                f"{dias[pd.Timestamp(x['de']).weekday()]}, {_data(x['de'], True)}, {n(x['mm'])} mm" for x in a.recs if x["causa"] == "basculadas_sem_chuva") + ".", tam=8)
    p.y -= 0.022
    _tendencia(p.eixo(0.17, abaixo=0.050), r, (0.72, 1.32))
    p.texto("Barras: intervalo de 95%. Só trimestres com 8 eventos ou mais, sem os eventos em que um dos dois tinha outro defeito.", cor=TINTA2, tam=8)
    linhas = []
    for x in r["tendencia"]:
        d = x.get("diametro")
        linhas.append([f"{x['trimestre'][5:]}º de {x['trimestre'][:4]}", *[f"{n(x['pares'][k]['razao'], 2)} ({x['pares'][k]['n']})" if x["pares"].get(k) and x["pares"][k]["razao"] else ""
                      for k in ("rd80 x parsivel2", "rd80 x met_campina", "parsivel2 x met_campina")], n(d["escala"], 3) if d else ""])
    p.tabela([("Trimestre", 0.0, "left"), ("RD-80 / Parsivel² (eventos)", 0.36, "right"), ("RD-80 / pluviômetro", 0.58, "right"), ("Parsivel² / pluviômetro", 0.80, "right"),
              ("Escala de diâmetro", 1.0, "right")], linhas, passo=0.0145, tam=7.8)


def _pagina_contexto(p: Pdf, a) -> None:
    r = a.r
    p.nova("A chuva que só um viu, o vento e as marcações")
    g = r.get("energia")
    if g:
        p.y -= 0.02
        um = _padrao(p.eixo(0.125, abaixo=0.045), a)
        meses = sorted(g["por_mes"].items(), key=lambda x: -x[1]["mm"])[:4]
        p.texto(f"O RD-80 grava às vezes um minuto com sempre as mesmas contagens: cerca de {um[19]:.0f} gotas na classe 20, {um[5]:.0f} na classe 6 e quase nada nas outras. "
                f"Foram {g['minutos']} minutos em {g['episodios']} episódios, e somam {n(g['mm'])} mm que não caíram. Os meses com mais: "
                + ", ".join(f"{k[5:]}/{k[:4]}, {n(v['mm'])} mm" for k, v in meses) + ".")
        p.texto(f"Em {g['com_falha_nos_outros']} dos {g['episodios']} episódios, a estação ou o Parsivel² perdeu ou voltou a ter dado a até {g['perto_min']} minutos. Se fosse por acaso, isso "
                f"aconteceria em {pct(g['ao_acaso'], 1)} dos minutos. É o sinal de uma falha de energia no sítio.")
    mu = r.get("mudo") or {}
    if mu.get("trechos"):
        p.texto("Zeros que não são seca. " + "; ".join(f"De {_data(x['de'], True)} a {_data(x['ate'], True)}, o RD-80 gravou {x['horas']:.0f} h de zeros, com {x['gotas']} gotas ao todo"
                                                       for x in mu["trechos"]) + f". O resto do sítio também estava sem dado. O maior trecho sem gota que outro aparelho confirma seco tem {mu['seca_mais_longa_h']:.0f} h.")
    w = r.get("testemunha")
    if w:
        p.titulo("Choveu mesmo quando só o RD-80 viu?")
        x = w["grupos"]
        p.tabela([("Eventos de dia (8 h às 18 h locais)", 0.0, "left"), ("N", 0.58, "right"), (f"Esfriou {w['queda_c']:g} °C ou mais", 0.80, "right"), ("Queda mediana (°C)", 1.0, "right")],
                 [[nome, x[k]["n"], pct(x[k]["fracao_que_esfriou"]), n(x[k]["mediana_c"])] for k, nome in (
                     ("chuva_confirmada", "chuva que os dois disdrômetros viram"), ("so_o_rd80_viu", "chuva que o RD-80 viu e o pluviômetro não"), ("horas_secas", "horas secas, sorteadas"))],
                 passo=0.0150, tam=7.8)
        p.texto(f"A temperatura não depende da báscula. Por ela, {pct(w['parcela_de_chuva'])} dos eventos que o pluviômetro não viu foram chuva (95%: {pct(w['ic'][0])} a {pct(min(w['ic'][1], 1.0))}).", tam=8)
    lon = [x for x in r.get("longos") or [] if max(x["mm_parsivel2"], x.get("mm_rd80") or 0) >= 1]
    if lon:
        p.titulo("A chuva das horas em que o Parsivel² não mandou dado")
        p.tabela([("Início (UTC)", 0.0, "left"), ("Horas", 0.36, "right"), ("Parsivel² (mm)", 0.56, "right"), ("RD-80 (mm)", 0.76, "right"), ("Pluviômetro (mm)", 1.0, "right")],
                 [[_data(x["inicio"], True), n(x["horas"]), n(x["mm_parsivel2"]), n(x.get("mm_rd80")), n(x.get("mm_met_campina"))] for x in lon], passo=0.0150, tam=7.8)
        p.texto("Sem comunicação, ele continua medindo, e o primeiro telegrama depois traz a média do intervalo. O NetCDF guarda esse registro com o intervalo em time_bounds: não é um minuto.", tam=8)
    s = r["tempo_seco"]
    if s:
        p.titulo("O que o RD-80 conta sem chuva")
        fs = s["falsa_chuva_min"]
        outros = sum(v for k, v in fs.items() if k != "surto")
        p.texto(f"Longe de qualquer chuva, com o Parsivel² sem nenhuma partícula, o RD-80 contou alguma gota em {pct(s['fracao'], 1)} dos minutos, "
                f"{pct(s['parcela_na_menor_classe'])} delas na menor classe. Fora o padrão eletrônico, {outros} minutos com 0,1 mm/h ou mais que só ele viu."
                + (" Parcela dos minutos secos com alguma gota, por vento: " + ", ".join(f"{x['vento']} m/s, {pct(x['fracao'])}" for x in s["por_vento"] if x["minutos"] >= 60) + "." if s.get("por_vento") else ""))
    p.titulo("Vento, em janelas de 10 minutos, sem os eventos em que um dos dois tinha defeito")
    v = [x for x in r["vento"] if x["metricas"]]
    if v:
        pares = list(dict.fromkeys(tuple(x["par"]) for x in v))
        linhas = []
        for vento in dict.fromkeys(x["vento"] for x in v):
            do_par = {tuple(x["par"]): x for x in v if x["vento"] == vento}
            linhas.append([vento] + [c for k in pares for c in ([do_par[k]["janelas"], *[n(do_par[k]["metricas"][m], 2) for m in ("razao", "vies")]] if k in do_par else [""] * 3)])
        colunas = [(f"{NOME[k[0]]} / {NOME[k[1]].lower() if k[1] == 'met_campina' else NOME[k[1]]}: janelas", 0.36 + 0.42 * i, "right") for i, k in enumerate(pares)]
        p.tabela([("Vento (m/s)", 0.0, "left")] + [c for i, k in enumerate(colunas) for c in (k, ("razão", 0.46 + 0.42 * i, "right"), ("viés (mm)", 0.58 + 0.42 * i, "right"))],
                 linhas, passo=0.0145, tam=7.8)
    else:
        p.texto("Sem vento medido durante a chuva.")
    p.titulo("Com e sem as marcações, em janelas de 60 minutos")
    nomes = {"todos": "todos os minutos", "sem_poucas_gotas": "sem os de menos de 10 gotas", "sem_marca_de_tempo": "sem os marcados no qc_time", "sem_falsa_chuva": "sem a chuva que não houve"}
    p.tabela([("Recorte do RD-80", 0.0, "left"), ("Minutos fora", 0.44, "right"), ("Chuva fora (mm)", 0.60, "right"), ("Razão, Parsivel²", 0.80, "right"), ("Razão, pluviômetro", 1.0, "right")],
             [[nomes[x["recorte"]], x["minutos_fora"], n(x["mm_fora"], 2), *[n(x[b]["razao"], 3) if x.get(b) else "" for b in ("parsivel2", "met_campina")]] for x in r["marcacoes"]], passo=0.0145, tam=7.8)


def _pagina_divergencias(p: Pdf, a) -> None:
    r = a.r
    inv = r["investigacao"]
    p.nova("As divergências e as causas")
    sit = inv["situacao"]
    p.texto(f"Dos {len(a.casos)} eventos, {sit.get('concordam', 0)} têm todos os instrumentos de acordo, {sit.get('limite', 0)} ficam no limite do critério, {sit.get('divergem', 0)} divergem e "
            f"{sit.get('sem_par', 0)} só têm um instrumento completo. Dois instrumentos concordam quando a diferença é de até 25% ou 1 mm. Com três, o que fica sozinho é o suspeito.")
    linhas = [[NOME[ap], CAUSAS[c], k] for ap, d in inv["suspeitos"].items() for c, k in sorted(d.items(), key=lambda t: -t[1])]
    if linhas:
        p.tabela([("Suspeito", 0.0, "left"), ("Causa que os dados sustentam", 0.20, "left"), ("Eventos", 0.80, "right")], linhas, passo=0.0150)
    bom = _maior_concordante(a)
    ex = ([bom] if bom is not None else []) + _exemplos(a, 5)
    if ex:
        p.titulo("Chuva sincronizada: o maior evento em que todos concordam e o maior caso de cada causa")
        for i in ex:
            if p.y < 0.17:
                break
            p.y -= 0.016
            _sincronizada(p.eixo(0.086, abaixo=0.036), a, i)
        p.texto("Médias de 5 minutos (10 nos eventos longos). Para ver o raciocínio de um evento: atto-campina-validar --evento <código>.", cor=TINTA2, tam=8)


def _pagina_registro(p: Pdf, a) -> None:
    r = a.r
    p.nova("Inventário, protocolo e registro da revisão")
    p.titulo("Instrumentos")
    linhas = []
    for x in r["inventario"]["instrumentos"].values():
        serial = " e ".join(s["serial"].split(" (")[0] for s in x["seriais"][:3])
        linhas.append([x["nome"], f"{_data(x['primeiro_dia'])} a {_data(x['ultimo_dia'])}", x["dias_com_netcdf"], pct(x["cobertura"]), n(x["mm"], 0), serial])
    p.tabela([("Instrumento", 0.0, "left"), ("Período", 0.25, "left"), ("Dias", 0.52, "right"), ("Cobertura", 0.63, "right"), ("Chuva (mm)", 0.76, "right"), ("Número de série", 0.80, "left")], linhas)
    b = r["inventario"]["instrumentos"].get("met_campina", {}).get("bascula", [])
    if b:
        p.texto("Chuva por basculada, lida do próprio dado: " + "; ".join(f"{n(x['mm'], 3)} mm de {x['de'][5:]}/{x['de'][:4]} a {x['ate'][5:]}/{x['ate'][:4]}" for x in b) + ".")
    p.titulo("O NetCDF contra o arquivo bruto")
    for c in r["produto"]["bruto"]:
        if c["dias"]:
            p.texto(f"{NOME[c['aparelho']]}: {c['dias']} dias sorteados, {c['iguais']} de {c['minutos']} minutos iguais, {c['so_no_bruto']} só no bruto, {c['so_no_netcdf']} só no NetCDF; "
                    f"{c['sha_ok']} de {c['sha_ok'] + c['sha_ruim']} assinaturas SHA-256 certas.", marca="• ")
    q = r["produto"]["recalculo"]
    if q.get("rd80", {}).get("minutos"):
        igual = "é idêntica" if q["rd80"]["pior"] < 1e-6 else f"difere no máximo {q['rd80']['pior']:.0e}"
        p.texto(f"RD-80: a chuva refeita das contagens, com a tabela de classes do manual, {igual} em {q['rd80']['minutos']} minutos.", marca="• ")
    if (x := r["produto"].get("marcas")) is not None:
        difere = x["so_no_arquivo"] + x["so_no_validador"]
        p.texto(f"RD-80: o arquivo marca {x['no_arquivo']} minutos do padrão eletrônico, " + (
            "os mesmos que o validador acha com a regra dele." if not difere else
            f"e o validador discorda: {x['so_no_arquivo']} só no arquivo e {x['so_no_validador']} só no validador."), marca="• ")
    if q.get("parsivel2", {}).get("minutos"):
        x = q["parsivel2"]
        p.texto(f"Parsivel²: a chuva refeita do espectro, com filtro de velocidade e área efetiva, dá {n(x['mediana'], 3)} da que o aparelho informa, na mediana de {x['minutos']} minutos "
                f"(98% deles entre {n(x['p01'], 2)} e {n(x['p99'], 2)}).", marca="• ")
    p.titulo("Relógios")
    for x in r["relogios"]["pares"]:
        longe = x["fora"]
        p.texto(f"{NOME[x['par'][0]]} e {NOME[x['par'][1]]}: defasagem mediana de {n(x['mediana_min'], 0)} min em {x['eventos']} eventos; {pct(x['dentro'], 0 if x['dentro'] == 1 else 1)} dentro de {x['tolerancia_min']} min"
                + (f"; fora: {', '.join(y['id'] + ' (' + str(y['defasagem_min']) + ' min)' for y in longe[:4])}{' e outros' if len(longe) > 4 else ''}" if longe else "") + ".", marca="• ")
    if not r["relogios"]["errados"]:
        p.texto("Nenhum evento em que dois relógios batem e o terceiro não.", marca="• ")
    pr = r["protocolo"]
    p.titulo("Protocolo")
    p.texto(f"Versão {pr['versao']}, fixada em {_data(pr['fixado_em'])}, SHA-256 {pr['sha256'][:16]}. Eventos separados por 15 minutos secos e com 1 mm ou mais (Tokay et al., 2001); par comparado só com 95% dos minutos nos dois. "
            "Cada critério e o porquê estão em protocolo.json.")
    for m in pr["mudancas"]:
        p.texto(f"Mudança na {m['versao']}: {m['o_que']}. {m['porque']}", marca="• ", tam=8)
    if pr["diferencas"]:
        p.texto("Diferenças em relação ao protocolo do pacote: " + "; ".join(pr["diferencas"][:6]) + ".", marca="• ")
    ex = r["catalogo"]["excluidos"]
    if ex:
        p.texto("Eventos fora de cada par, por falta de dado: " + ", ".join(f"{' e '.join(NOME[k] for k in c.split(' x '))}, {q_}" for c, q_ in ex.items()) + ". O motivo de cada um está em excluidos.csv, e o catálogo completo, em eventos.csv.", marca="• ")
    p.titulo("Limitações")
    for x in r["limitacoes"]:
        p.texto(x, marca="• ", tam=8)
    p.titulo("Registro da revisão")
    dec = [x for x in r["recomendacoes"] if x.get("decisao")]
    if dec:
        for x in dec[:5]:
            d = x["decisao"]
            p.texto(f"{x['id']}: {d['resposta']} por {d['por']} em {d['quando_utc']} UTC" + (f" ({d['nota']})" if d["nota"] else "") + ".", marca="• ")
    p.y -= 0.008
    for i, campo in enumerate(("Quem revisou", "Data", "Assinatura")):
        x = X0 + i * 0.30
        p.fig.add_artist(plt.Line2D([x, x + 0.26], [p.y - 0.012] * 2, color=EIXO, lw=0.8))
        p.fig.text(x, p.y - 0.015, campo, fontsize=7.5, color=TINTA2, va="top")


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def markdown(a) -> str:
    r = a.r
    de, ate = r["periodo"]
    L = [f"# Validação do ATTO-Campina, {_data(de)} a {_data(ate)}", "", r["resumo"]["texto"], "", "## Parecer por instrumento", "",
         "| Instrumento | Apto | Com ressalva | Não usar | Sem evidência | Suspeito em |", "|---|---|---|---|---|---|"]
    for ap, d in r["parecer"]["contagem"].items():
        s = r["investigacao"]["suspeitos"].get(ap, {})
        L.append(f"| {NOME[ap]} | {d.get(PC.APTO, 0)} | {d.get(PC.RESSALVA, 0)} | {d.get(PC.NAO_USAR, 0)} | {d.get(PC.SEM_EVIDENCIA, 0)} | {sum(s.values())} eventos |")
    L += ["", "Em meses.", "", "## Recomendações", ""]
    for x in r["recomendacoes"]:
        d = x.get("decisao")
        L.append(f"- **{x['id']}**, {NOME[x['aparelho']]}, {_data(x['de'], x['eventos'] == 0)}" + (f" a {_data(x['ate'], x['eventos'] == 0)}" if (x["eventos"] or x["causa"] == "mudo") and x["ate"][:10] != x["de"][:10] else "")
                 + f": {x['o_que_fazer']}. {x['motivo'][0].upper() + x['motivo'][1:]}." + (f" Decisão: {d['resposta']} por {d['por']}." if d else f" Esperando decisão ({x['ja_dito']}, e o problema continuou)." if x.get("ja_dito") else ""))
    if not r["recomendacoes"]:
        L.append("Nenhuma.")
    if len(a.e):
        L += ["", "## Estatísticas dos pares", "", "| " + " | ".join(c[0] for c in COLUNAS_DO_PAR) + " |", "|" + "---|" * len(COLUNAS_DO_PAR)]
        L += ["| " + " | ".join(str(v) for v in x) + " |" for x in _linhas_do_par(r)]
    L += ["", "## O que o agente fez", ""]
    L += [f"{i}. {x['pergunta']} {x['resposta']}. ({n(x['segundos'])} s)" for i, x in enumerate(r["passos"], 1)]
    L += ["", "## Limitações", "", *[f"- {x}" for x in r["limitacoes"]], "",
          f"Protocolo {r['protocolo']['versao']}, SHA-256 `{r['protocolo']['sha256']}`. Arquivos: `validacao.pdf`, `validacao.json`, `eventos.csv`, `excluidos.csv`, `entradas.csv`, `casos.jsonl`, `recomendacoes.json`.", ""]
    return "\n".join(L)
