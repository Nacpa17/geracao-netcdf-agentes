"""Quando dois instrumentos discordam, descobrir qual errou e por quê.

Para cada evento o agente segue o mesmo roteiro que uma pessoa seguiria, e anota cada passo:
1. quem tem o evento inteiro;
2. quem concorda com quem (critério do protocolo). Com três instrumentos, o que ficou sozinho é o
   suspeito. Com dois, a divergência existe e não dá para dizer de quem é, a não ser que um deles
   traga a prova no próprio dado;
3. as hipóteses que explicam aquele erro naquele instrumento, da mais específica para a mais
   geral. A primeira que os dados sustentam fica; se nenhuma serve, o caso vai para uma pessoa.

Nada aqui apaga ou corrige dado: o resultado é um caso com evidências.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from geracao_netcdf.validacao.dados import MEIO_D, Serie, area_efetiva_m2, tempo
from geracao_netcdf.validacao.eventos import Acumulado
from geracao_netcdf.validacao.pares import concordam
from geracao_netcdf.validacao.relogios import Relogios, melhor_defasagem

# o nome curto de cada causa, como aparece no relatório
CAUSAS = {
    "lacuna": "ficou sem dado na hora da chuva",
    "surto": "padrão eletrônico, de falha de energia",
    "mudo": "gravou zeros com o sensor parado",
    "falsa_chuva": "chuva que só o RD-80 marcou (toque ou ruído no cone)",
    "botao_de_teste": "botão de teste do processador",
    "basculadas_sem_chuva": "basculadas sem chuva (limpeza ou calibração)",
    "relogio": "relógio fora do lugar",
    "incoerencia_interna": "a chuva informada não bate com o espectro",
    "laser_fraco": "sinal do laser baixo (janela suja?)",
    "entupido": "pluviômetro entupido",
    "perdeu_chuva": "perdeu a chuva só neste evento",
    "escala": "mede sempre a mesma fração dos outros (calibração)",
    "tempo_morto": "perdeu gotas pequenas em chuva forte",
    "respingo": "muitas partículas fora da curva de queda",
    "vento": "vento acima do limite do protocolo",
    "sem_explicacao": "sem explicação nos dados",
}


@dataclass
class Caso:
    id: str
    inicio: str
    fim: str
    classe: str
    mm: dict[str, float]
    situacao: str                          # concordam, limite, divergem, sem_par
    suspeito: str | None = None
    causa: str | None = None
    confianca: str | None = None           # alta, media, baixa
    evidencias: dict = field(default_factory=dict)
    passos: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def mm(x: float) -> str:
    return f"{x:.1f} mm".replace(".", ",")


def _perto(marca: np.ndarray, folga: int) -> np.ndarray:
    """Há algum minuto marcado a até `folga` minutos de cada um?"""
    soma = np.r_[0, np.cumsum(marca)]
    i = np.arange(len(marca))
    return soma[np.minimum(i + folga + 1, len(marca))] - soma[np.maximum(i - folga, 0)] > 0


def tem_padrao_eletronico(n: np.ndarray, c: dict) -> np.ndarray:
    """Para cada minuto (linha de 20 contagens), se é o padrão que o processador do RD-80 grava quando a
    energia oscila: sempre as mesmas contagens, com um pico na classe 20 e nada nas classes 18 e 19, o
    que chuva nenhuma faz. Achado na primeira execução: 794 minutos de dez/2022 a dez/2026, 645 deles em
    setembro de 2023. A classe 6 não entra na procura do pico e confirma todos."""
    n = np.asarray(n, dtype=np.int64)
    vezes = np.maximum(np.rint(n[:, 19] / c["gotas_na_20"]), 1)
    return (n[:, 19] >= c["classe_20_min"]) & (n[:, 19] >= c["razao_para_18_e_19"] * (n[:, 17] + n[:, 18])) \
        & (n[:, 5] >= c["classe_6_por_repeticao"] * vezes)


def surto(rd: Serie, prot) -> np.ndarray:
    return rd.onde[tem_padrao_eletronico(rd.n, prot["falsa_chuva"]["surto"])]


def _trechos(marca: np.ndarray) -> np.ndarray:
    """Começo e fim (fora) de cada sequência de minutos marcados."""
    d = np.diff(np.r_[0, marca.astype(np.int8), 0])
    return np.column_stack([np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]])


def mudo(series: dict[str, Serie], prot) -> dict:
    """Zeros que não são seca. Sem energia no sensor, o computador do RD-80 continua gravando zero em todos os
    minutos. O que separa isso de um dia seco é a duração, sem nem o ruído que o cone sempre conta, com o resto do
    sítio sem dado no mesmo tempo. `seca_mais_longa_h`: o maior trecho sem gota que outro aparelho confirma seco."""
    fora: dict = {"trechos": [], "seca_mais_longa_h": 0.0}
    rd = series.get("rd80")
    if rd is None or len(series) < 2:
        return fora
    c, gotas = prot["mudo"], np.nan_to_num(rd.v["gotas"])
    outro = np.any([s.tem() for a, s in series.items() if a != "rd80"], axis=0)
    zeros = _trechos(rd.tem() & (gotas == 0))
    zeros = zeros[np.diff(zeros, axis=1)[:, 0] >= c["zeros_min_h"] * 60]
    for i, j in zeros:
        if outro[i:j].mean() >= 0.9:
            fora["seca_mais_longa_h"] = max(fora["seca_mais_longa_h"], (j - i) / 60)
    juntos: list[list[int]] = []
    for i, j in zeros.tolist():
        if juntos and i - juntos[-1][1] <= c["emenda_min"] and gotas[juntos[-1][1]:i].sum() <= c["gotas_na_emenda"]:
            juntos[-1][1] = j
        else:
            juntos.append([i, j])
    for i, j in juntos:
        sem = int((~outro[i:j]).sum())
        if j - i >= c["horas_min"] * 60 and sem >= c["horas_min"] * 60:
            fora["trechos"].append({"i0": i, "i1": j, "de": f"{rd.inicio + pd.Timedelta(i, unit='min'):%Y-%m-%d %H:%M}",
                                    "ate": f"{rd.inicio + pd.Timedelta(j, unit='min'):%Y-%m-%d %H:%M}", "horas": round((j - i) / 60, 1),
                                    "gotas": int(gotas[i:j].sum()), "horas_sem_ninguem": round(sem / 60, 1)})
    return fora


def falsa_chuva(series: dict[str, Serie], prot) -> dict[str, np.ndarray]:
    """Minutos em que o RD-80 marcou chuva que não houve, pelo tipo: o padrão eletrônico (`surto`), que
    se reconhece sozinho, e os que ninguém mais viu: o botão de teste do processador, uma pancada no
    cone (quase tudo numa classe só) ou outra coisa.

    O espectro sozinho não basta: na frente de uma pancada de chuva as gotas grandes chegam primeiro,
    e o RD-80 conta 15 gotas de 1,9 mm e nenhuma das menores (03/01/2024, 16:53). Quem decide é o
    Parsivel², que naquele minuto viu as mesmas gotas."""
    rd = series.get("rd80")
    vazio = {k: np.zeros(0, dtype=np.int64) for k in ("surto", "botao", "pancada", "outra")}
    if rd is None or rd.n is None or not len(rd.onde):
        return vazio
    c = prot["falsa_chuva"]
    eletronico = surto(rd, prot)
    m = np.setdiff1d(rd.onde[np.nan_to_num(rd.v["r"][rd.onde]) >= c["intensidade_min_mm_h"]], eletronico)
    if not len(m):
        return vazio | {"surto": eletronico}
    n = rd.n[np.searchsorted(rd.onde, m)].astype(np.int64)
    total = n.sum(axis=1)
    chove = np.nan_to_num(rd.v["r"]) >= c["intensidade_min_mm_h"]
    seco_met = np.ones(len(m), dtype=bool)
    if "met_campina" in series:
        seco_met = ~_perto(np.nan_to_num(series["met_campina"].v["mm"]) > 0, c["pluviometro_seco_min"])[m]
    tem_pa = pa_seco = np.zeros(len(m), dtype=bool)
    if "parsivel2" in series:
        pa = series["parsivel2"]
        tem_pa = _perto(pa.tem(), c["parsivel_seco_min"])[m]
        pa_seco = tem_pa & ~_perto((np.nan_to_num(pa.v["gotas"]) > 0) | (np.nan_to_num(pa.v["r"]) > 0),
                                   c["parsivel_seco_min"])[m]
    # sem o Parsivel²: um pico numa classe grande, com as vizinhas vazias e o RD-80 seco em volta
    sp = c["sem_parsivel"]
    vizinhas = np.maximum(np.c_[np.zeros(len(n), int), n[:, :-1]], np.c_[n[:, 1:], np.zeros(len(n), int)])
    pico = (n >= sp["gotas_min"]) & (vizinhas <= sp["vizinhas_max"] * n)
    pico[:, :sp["classe_min"] - 1] = False
    em_volta = np.array([chove[max(0, k - sp["isolado_min"]): k + sp["isolado_min"] + 1].sum() for k in m]) <= 2
    falsa = seco_met & (pa_seco | (~tem_pa & pico.any(axis=1) & em_volta))
    b = c["botao"]
    botao = (total >= b["gotas_min"]) & (n[:, [x - 1 for x in b["classes"]]].sum(axis=1) >= b["fracao_min"] * total)
    pancada = ~botao & (n.max(axis=1) >= c["pancada"]["fracao_min"] * total)
    return {"surto": eletronico, "botao": m[falsa & botao], "pancada": m[falsa & pancada], "outra": m[falsa & ~botao & ~pancada]}


def _perto_antes(marca: np.ndarray, minutos: int) -> np.ndarray:
    """Se houve algum minuto marcado neste ou nos `minutos` anteriores."""
    soma = np.concatenate([[0], np.cumsum(marca)])
    i = np.arange(len(marca))
    return soma[i + 1] - soma[np.maximum(i - minutos, 0)] > 0


class Investigador:
    def __init__(self, series: dict[str, Serie], eventos: pd.DataFrame, prot, costume: dict[str, float] | None = None):
        """`costume`: a razão de sempre de cada par, como {"rd80/met_campina": 0.88}. Sem ela, a do protocolo."""
        self.s, self.e, self.prot, self.h = series, eventos, prot, prot["hipoteses"]
        self.costume = costume if costume is not None else self.h["escala"]["costume"]
        self.ac = {a: Acumulado(x.v["mm"]) for a, x in series.items()}
        self.inicio = next(iter(series.values())).inicio
        self.n = len(next(iter(series.values())))
        self.falsas = falsa_chuva(series, prot)
        self.mudo = mudo(series, prot)
        self.relogios = Relogios(series, eventos, prot)
        self._mediana_dos_outros()
        self._pares_no_costume()

    # ------------------------------------------------------------------ contexto de cada evento
    def _maioria(self, x) -> tuple[list[str], list[tuple], str | None]:
        """(quem tem o evento inteiro, pares que concordam, o que ficou sozinho contra dois que concordam)."""
        com = [a for a in self.s if x[f"ok_{a}"]]
        bons = [(a, b) for k, a in enumerate(com) for b in com[k + 1:]
                if concordam(x[f"mm_{a}"], x[f"mm_{b}"], self.prot)]
        return com, bons, next(a for a in com if a not in bons[0]) if len(com) == 3 and len(bons) == 1 else None

    def _mediana_dos_outros(self) -> None:
        """Razão de cada instrumento para a mediana dos outros, evento por evento. Quem ficou sozinho
        num evento não entra na referência dos outros: um pluviômetro entupido faria o RD-80 parecer
        que mede em dobro."""
        self.razao = {a: np.full(len(self.e), np.nan) for a in self.s}
        for i in range(len(self.e)):
            x = self.e.iloc[i]
            com, _, sozinho = self._maioria(x)
            for a in com:
                ref = [x[f"mm_{b}"] for b in com if b != a and b != sozinho]
                if ref and np.median(ref) >= 1.0:
                    self.razao[a][i] = x[f"mm_{a}"] / np.median(ref)

    def _pares_no_costume(self) -> None:
        """Razão de cada par em cada evento, dividida pela de costume: 1 é o de sempre, e não a igualdade."""
        self.par: dict[tuple[str, str], np.ndarray] = {}
        for chave, sempre in self.costume.items():
            a, b = chave.split("/")
            if a not in self.s or b not in self.s or not len(self.e):
                continue
            e = self.e
            vale = (e[f"ok_{a}"] & e[f"ok_{b}"] & (e[[f"mm_{a}", f"mm_{b}"]].max(axis=1) >= 1.0) & (e[[f"mm_{a}", f"mm_{b}"]].min(axis=1) > 0)).to_numpy(bool)
            with np.errstate(invalid="ignore", divide="ignore"):
                r = np.where(vale, e[f"mm_{a}"].to_numpy(float) / e[f"mm_{b}"].to_numpy(float) / sempre, np.nan)
            self.par[a, b], self.par[b, a] = r, 1 / r

    def _do_par(self, i: int, a: str, b: str, dias: int) -> tuple[float, float, int]:
        """(razão deste evento, mediana dos vizinhos, quantos), as duas divididas pela de costume."""
        r = self.par.get((a, b))
        if r is None:
            return np.nan, np.nan, 0
        t = self.e["inicio"].to_numpy()
        perto = np.abs(t - t[i]) <= np.timedelta64(dias, "D")
        perto[i] = False
        v = r[perto & np.isfinite(r)]
        return float(r[i]), float(np.median(v)) if len(v) else np.nan, len(v)

    def mudou_de_escala(self, i: int, com: list[str]) -> tuple[str, dict, str] | None:
        """Com os três medindo, quem saiu da razão de costume com os outros dois, enquanto os outros dois
        continuam na deles. Decide o que a maioria não decide: os instrumentos têm diferenças que são de
        sempre, e um que passe a medir 40% a mais pode ficar perto de um deles e longe do outro."""
        h = self.h["escala"]
        if len(com) != 3:
            return None
        for a in com:
            b, c = (x for x in com if x != a)
            (rb, mb, nb), (rc, mc, nc) = self._do_par(i, a, b, h["vizinhos_dias"]), self._do_par(i, a, c, h["vizinhos_dias"])
            _, entre, n = self._do_par(i, b, c, h["vizinhos_dias"])
            if min(nb, nc, n) < h["vizinhos_min"] or abs(np.log(entre)) >= np.log1p(h["desvio_min"]):
                continue
            desvios = np.log([mb, mc])
            if min(abs(desvios)) < np.log1p(h["desvio_min"]) or desvios[0] * desvios[1] < 0:
                continue
            # este evento tem de mostrar o mesmo que os vizinhos
            if max(abs(np.log(rb / mb)), abs(np.log(rc / mc))) > np.log1p(h["evento_varia_ate"]):
                continue
            fator = float(np.exp(desvios.mean()))
            return a, {"fator_sobre_o_costume": round(fator, 2), "vizinhos": min(nb, nc), "os_outros_entre_si": round(entre, 2)}, \
                f"mede {fator:.2f} vez o que costuma, contra os dois outros, na mediana de {min(nb, nc)} eventos vizinhos; os outros continuam no de sempre ({entre:.2f})".replace(".", ",")
        return None

    def vizinhos(self, i: int, a: str, dias: int) -> np.ndarray:
        """As razões do instrumento nos outros eventos a até `dias` dias deste."""
        t = self.e["inicio"].to_numpy()
        perto = np.abs(t - t[i]) <= np.timedelta64(dias, "D")
        perto[i] = False
        r = self.razao[a][perto]
        return r[np.isfinite(r)]

    # ------------------------------------------------------------------ hipóteses
    # Cada uma devolve None (não se aplica) ou (serve?, evidências, frase para o relatório)
    def _lacuna(self, i, x, a, outros):
        tem = self.s[a].tem()[x.a:x.b]
        if tem.all():
            return None
        perdido = float(np.median([np.nansum(np.where(~tem, self.s[b].v["mm"][x.a:x.b], 0)) for b in outros]))
        falta = float(np.median([x[f"mm_{b}"] for b in outros]) - x[f"mm_{a}"])
        return falta > 0 and perdido >= self.h["lacuna"]["parte_da_diferenca"] * falta, {"minutos_sem_dado": int((~tem).sum()), "mm_nos_outros": perdido}, \
            f"{int((~tem).sum())} min sem dado, em que os outros mediram {mm(perdido)}"

    def _falsa(self, i, x, a, outros, *tipos):
        if a != "rd80":
            return None
        m = np.sort(np.concatenate([self.falsas[t] for t in tipos]))
        m = m[(m >= x.a) & (m < x.b)]
        if not len(m):
            return None
        chuva = float(np.nansum(self.s[a].v["mm"][m]))
        sobra = float(x[f"mm_{a}"] - np.median([x[f"mm_{b}"] for b in outros]))
        return sobra > 0 and chuva >= self.h["falsa_chuva"]["parte_da_diferenca"] * sobra, {"minutos": [f"{tempo(self.inicio, k):%H:%M}" for k in m[:10]],
                                                    "mm": chuva}, \
            f"{len(m)} min {'com o padrão eletrônico' if tipos == ('surto',) else 'que só o RD-80 viu'} somam {mm(chuva)}"

    def _sem_chuva(self, i, x, a, outros):
        if a != "met_campina" or not {"rd80", "parsivel2"} & set(outros):
            return None
        maior = max(float(x[f"mm_{b}"]) for b in outros)
        return maior < self.h["basculadas_sem_chuva"]["mm_max_dos_disdrometros"], {"mm_dos_disdrometros": maior}, f"os disdrômetros ficaram secos (até {mm(maior)})"

    def _relogio(self, i, x, a, outros):
        """O evento só está no lugar errado: a mesma chuva, com o mesmo total, aparece nos outros antes ou
        depois. Se os vizinhos têm a mesma defasagem, basta isso."""
        c = self.prot["relogio"]
        folga = c["busca_min"]
        p, q = max(0, x.a - folga), min(self.n, x.b + folga)
        ref = np.median([np.nan_to_num(self.s[b].v["mm"][p:q]) for b in outros], axis=0)
        y = np.nan_to_num(self.s[a].v["mm"][p:q])
        if y.sum() < 0.5 or ref.sum() < 0.5:
            return None
        k = np.ones(5) / 5                                   # a báscula vem aos saltos
        lag, corr, no_zero = melhor_defasagem(np.convolve(y, k, "same"), np.convolve(ref, k, "same"), folga)
        vizinhos = [f for j, f in enumerate(self.relogios.fora) if f and f[0] == a and j != i
                    and abs((self.e["inicio"].iloc[j] - x["inicio"]).days) <= c["vizinhos_dias"]]
        tipico = int(np.median([f[1] for f in vizinhos])) if len(vizinhos) >= 2 else None
        tol = self.relogios.tol[a] if len(outros) < 2 else max(self.relogios.tol.values())
        serve = abs(lag) > tol and corr >= c["correlacao_min"] and corr - no_zero >= c["ganho_min"] and concordam(y.sum(), ref.sum(), self.prot)
        ev = {"defasagem_min": lag, "correlacao": round(corr, 3), "correlacao_sem_defasagem": round(no_zero, 3)}
        texto = f"a mesma chuva aparece {abs(lag)} min {'depois' if lag > 0 else 'antes'} (correlação {corr:.2f} contra {no_zero:.2f} sem deslocar)".replace(".", ",")
        if tipico is not None and not serve:                 # a janela cortou a chuva, mas o relógio já se conhece
            m = int(np.clip(abs(tipico), 0, folga))
            serve, lag = abs(tipico) > tol, tipico
            ev = {"defasagem_min": tipico, "vizinhos_com_a_mesma": len(vizinhos)}
            texto = f"os eventos vizinhos mostram o relógio {m} min {'atrasado' if lag > 0 else 'adiantado'}"
        return serve, ev, texto

    def _incoerencia(self, i, x, a, outros):
        if a != "parsivel2":
            return None
        v = self.s[a].v
        calc = float(np.nansum(v["r_calc"][x.a:x.b])) / 60
        dado = float(x[f"mm_{a}"])
        return abs(calc - dado) > self.h["incoerencia_interna"]["diferenca_rel"] * max(dado, 1.0), {"mm_do_espectro": calc}, \
            f"o espectro dá {mm(calc)}, e o aparelho informou {mm(dado)}"

    def _laser(self, i, x, a, outros):
        if a != "parsivel2":
            return None
        h, las = self.h["laser_fraco"], self.s[a].v["laser"]
        agora = float(np.nanmedian(las[x.a:x.b]))
        p, q = max(0, x.a - h["dias"] * 1440), min(self.n, x.b + h["dias"] * 1440)
        tipico = float(np.nanpercentile(las[p:q], 90))
        return agora < h["fracao_do_tipico"] * tipico, {"laser": agora, "laser_tipico": tipico}, \
            f"sinal do laser em {agora:.0f}, contra {tipico:.0f} do melhor período do mês"

    def _escorrido(self, x, outros) -> float:
        """Chuva que a báscula registrou com os disdrômetros secos havia `espera_min` minutos: água presa no
        funil, que desce depois. Vale entre uma pancada e outra do mesmo evento, e nas horas seguintes até
        a próxima chuva."""
        h, a = self.h["entupido"], "met_campina"
        q = min(self.n, x.b + h["escorre_h"] * 60)
        p = max(0, x.a - h["espera_min"])
        molhado = np.any([np.nan_to_num(self.s[b].v["r"][p:q]) >= self.prot["evento"]["intensidade_min_mm_h"] for b in outros], axis=0)
        i = np.nonzero(molhado)[0]
        if not len(i):
            return 0.0
        seco = ~_perto_antes(molhado, h["espera_min"])
        seco[:i[0]] = False                                  # antes da chuva não há o que escorrer
        depois = np.nonzero(molhado[x.b - p:])[0]            # a próxima chuva já é outro evento
        if len(depois):
            seco[x.b - p + depois[0]:] = False
        return float(np.nansum(np.where(seco, self.s[a].v["mm"][p:q], 0.0)))

    def _mudo(self, x, outros) -> tuple[float, int]:
        """A maior chuva que os outros mediram enquanto a báscula, que já vinha registrando, ficou parada:
        (mm, minutos). Um minuto de cada lado fica fora, pela diferença de relógio."""
        tips = np.nonzero(np.nan_to_num(self.s["met_campina"].v["mm"][x.a:x.b]) > 0)[0] + x.a
        ref = np.median([np.nan_to_num(self.s[b].v["mm"][x.a:x.b]) for b in outros], axis=0)
        if not len(tips):                                    # nenhuma basculada no evento inteiro
            return float(ref.sum()), int(x.b - x.a)
        soma, m = np.r_[0.0, np.cumsum(ref)], self.h["entupido"]["mudo_margem_min"]
        maior = (0.0, 0)
        for t, q in zip(tips, np.r_[tips[1:], x.b]):
            p, u = t + 1 + m, q - m
            if u > p:
                maior = max(maior, (float(soma[u - x.a] - soma[p - x.a]), int(q - t - 1)))
        return maior

    def _entupido(self, i, x, a, outros):
        if a != "met_campina":
            return None
        h, r = self.h["entupido"], self.razao[a][i]
        depois, (mudo, parado) = self._escorrido(x, outros), self._mudo(x, outros)
        escorreu = depois >= max(h["escorre_min_mm"], h["escorre_fracao"] * x[f"mm_{a}"])
        travou = mudo >= h["mudo_min_mm"]
        if not r < h["fracao_max"] and not escorreu and not travou:
            return None
        viz = self.vizinhos(i, a, h["vizinhos_dias"])
        baixos = int((viz < h["fracao_max"]).sum())
        ev = {"fracao_dos_outros": round(float(r), 2), "vizinhos": len(viz), "vizinhos_abaixo_da_metade": baixos, "mm_depois_da_chuva": round(depois, 2)}
        texto = f"registrou {r:.0%} dos outros"
        if len(viz):
            texto += f"; nos {len(viz)} eventos a até {h['vizinhos_dias']} dias, ficou abaixo da metade em {baixos}"
        if escorreu:
            texto += f"; {mm(depois)} desceram depois que a chuva parou"
        if travou:
            ev |= {"mm_dos_outros_com_ele_parado": round(mudo, 1), "minutos_parado": parado}
            texto += f"; ficou {parado} min sem bascular, e os outros mediram {mm(mudo)} nesse tempo"
        return bool(escorreu or travou or (len(viz) >= h["vizinhos_min"] and baixos >= h["vizinhos_fracao"] * len(viz))), ev, texto

    def _perdeu(self, i, x, a, outros):
        if a != "met_campina" or not self.razao[a][i] < self.h["entupido"]["fracao_max"]:
            return None
        return True, {"fracao_dos_outros": round(float(self.razao[a][i]), 2)}, \
            f"registrou {self.razao[a][i]:.0%} dos outros, e os eventos vizinhos estão bons"

    def _escala(self, i, x, a, outros):
        h = self.h["escala"]
        r, viz = self.razao[a][i], self.vizinhos(i, a, h["vizinhos_dias"])
        if not np.isfinite(r) or len(viz) < h["vizinhos_min"]:
            return None
        med = float(np.median(viz))
        return abs(med - 1) >= h["desvio_min"] and abs(r - med) <= h["repeticao_max"], {"razao": round(float(r), 2), "mediana_dos_vizinhos": round(med, 2),
                                                               "vizinhos": len(viz)}, \
            f"mede {r:.2f} vez os outros, e {med:.2f} na mediana de {len(viz)} eventos vizinhos".replace(".", ",")

    def _tempo_morto(self, i, x, a, outros):
        h = self.h["tempo_morto"]
        if a != "rd80" or "parsivel2" not in outros or x["pico_10min"] < h["pico_min_mm_h"]:
            return None
        rd, pa = self.s["rd80"], self.s["parsivel2"]
        classes = np.array(self.prot["instrumentos"]["rd80"]["classes"])
        nr = rd.contagens(x.a, x.b)[1].sum(axis=0) / self.prot["instrumentos"]["rd80"]["area_m2"]
        np_ = pa.contagens(x.a, x.b)[1].sum(axis=0) / area_efetiva_m2(MEIO_D)
        lo = self.prot["espectro"]["faixa_mm"][0]                 # as menores dependem de qual Parsivel² está lá
        peq = nr[(classes[:, 0] >= lo) & (classes[:, 0] < 1.0)].sum() / max(np_[(MEIO_D >= lo) & (MEIO_D < 1.0)].sum(), 1)
        gra = nr[(classes[:, 0] >= 1.5) & (classes[:, 0] < 5.0)].sum() / max(np_[(MEIO_D >= 1.5) & (MEIO_D < 5.0)].sum(), 1)
        return x["mm_rd80"] < x["mm_parsivel2"] and peq < h["pequenas_max"] and h["grandes"][0] <= gra <= h["grandes"][1], \
            {"razao_ate_1mm": round(float(peq), 2), "razao_acima_de_1_5mm": round(float(gra), 2)}, \
            f"contou {peq:.0%} das gotas de 0,5 a 1 mm do Parsivel² e {gra:.0%} das maiores que 1,5 mm"

    def _respingo(self, i, x, a, outros):
        if a != "parsivel2":
            return None
        f = self.s[a].v["fora_da_curva"][x.a:x.b]
        g = np.nan_to_num(self.s[a].v["gotas"][x.a:x.b])
        fora = float(np.nansum(np.nan_to_num(f) * g) / max(g.sum(), 1))
        return fora >= self.h["respingo"]["fora_da_curva_min"] and x[f"mm_{a}"] > np.median([x[f"mm_{b}"] for b in outros]), {"fracao_fora_da_curva": round(fora, 2)}, \
            f"{fora:.0%} das partículas fora da curva de queda"

    def _vento(self, i, x, a, outros):
        v, lim = x.get("vento", np.nan), self.prot["fabricante"]["vento_max_m_s"]
        if not np.isfinite(v):
            return None
        return v > lim, {"vento_medio": round(float(v), 1)}, f"vento médio de {v:.1f} m/s".replace(".", ",")

    # a ordem importa: o que é próprio do instrumento vem antes do que vale para qualquer um
    HIPOTESES = (
        ("lacuna", "_lacuna", True), ("surto", "_surto", True), ("relogio", "_relogio", False), ("botao_de_teste", "_botao", True),
        ("falsa_chuva", "_toque", True), ("basculadas_sem_chuva", "_sem_chuva", True),
        ("incoerencia_interna", "_incoerencia", True), ("laser_fraco", "_laser", True), ("entupido", "_entupido", False),
        ("escala", "_escala", False), ("perdeu_chuva", "_perdeu", False), ("tempo_morto", "_tempo_morto", False),
        ("respingo", "_respingo", True), ("vento", "_vento", False))

    def _surto(self, i, x, a, outros):
        return self._falsa(i, x, a, outros, "surto")

    def _botao(self, i, x, a, outros):
        return self._falsa(i, x, a, outros, "botao")

    def _toque(self, i, x, a, outros):
        return self._falsa(i, x, a, outros, "pancada", "outra")

    def _procurar_causa(self, i, x, a, outros, caso: Caso, so_proprias: bool = False) -> bool:
        for causa, metodo, propria in self.HIPOTESES:
            if so_proprias and not propria:
                continue
            r = getattr(self, metodo)(i, x, a, outros)
            if r is None:
                continue
            serve, ev, texto = r
            if serve:
                caso.causa = causa
                caso.evidencias |= ev
                caso.passos.append(f"{self.prot.nome(a)}, {CAUSAS[causa]}: sim, {texto}")
                return True
            if not so_proprias:
                caso.passos.append(f"{self.prot.nome(a)}, {CAUSAS[causa]}: não ({texto})")
        return False

    # ------------------------------------------------------------------ o roteiro
    def investigar(self, i: int) -> Caso:
        x = self.e.iloc[i]
        prot = self.prot
        com, bons, sozinho = self._maioria(x)
        caso = Caso(x["id"], f"{x['inicio']:%Y-%m-%d %H:%M}", f"{x['fim']:%Y-%m-%d %H:%M}", x["classe"],
                    {a: round(float(x[f"mm_{a}"]), 2) for a in com}, "sem_par")
        caso.passos.append("com o evento inteiro: " + (", ".join(f"{prot.nome(a)} ({mm(x[f'mm_{a}'])})" for a in com) or "ninguém"))
        if len(com) < 2:
            return caso
        fora = self.relogios.fora[i]
        if fora and fora[2] >= 2 and fora[0] in com:         # o total bate, mas a chuva está fora do lugar
            a, lag, iguais = fora
            caso.situacao, caso.suspeito, caso.causa, caso.confianca = "divergem", a, "relogio", "alta"
            caso.evidencias = {"defasagem_min": lag, "vizinhos_com_a_mesma": iguais}
            caso.passos.append(f"os relógios dos outros dois batem, e o do {prot.nome(a)} está {abs(lag)} min {'atrasado' if lag > 0 else 'adiantado'}, "
                               f"como em {iguais} eventos vizinhos")
            return caso
        if len(bons) == len(com) * (len(com) - 1) // 2 and len(com) == 3:
            h, depois = self.h["entupido"], self._escorrido(x, [a for a in com if a != "met_campina"])
            if depois >= max(h["escorre_min_mm"], h["escorre_fracao"] * x["mm_met_campina"]):
                caso.situacao, caso.suspeito, caso.causa, caso.confianca = "divergem", "met_campina", "entupido", "media"
                caso.evidencias = {"mm_depois_da_chuva": round(depois, 2)}
                caso.passos.append(f"os totais batem, mas {mm(depois)} do {prot.nome('met_campina')} desceram depois que a chuva parou")
                return caso
        if len(bons) == len(com) * (len(com) - 1) // 2:
            caso.situacao = "concordam"
            caso.passos.append("todos concordam")
            return caso
        caso.situacao = "divergem"
        if len(com) == 3 and len(bons) == 2:
            caso.passos.append("os extremos discordam, e o do meio concorda com os dois: a maioria não decide")
            meio = next(a for a in com if sum(a in p for p in bons) == 2)
            for a in (y for y in com if y != meio):             # algum dos extremos traz a prova no próprio dado?
                if self._procurar_causa(i, x, a, [y for y in com if y != a], caso, so_proprias=True):
                    caso.suspeito, caso.confianca = a, "media"
                    return caso
            if self._pela_escala(i, com, caso):
                return caso
            caso.situacao = "limite"
            return caso
        if sozinho:
            suspeito = sozinho
            outros = [a for a in com if a != suspeito]
            caso.suspeito = suspeito
            caso.passos.append(f"{prot.nome(outros[0])} e {prot.nome(outros[1])} concordam; o {prot.nome(suspeito)} ficou sozinho")
            achou = self._procurar_causa(i, x, suspeito, outros, caso)
            caso.confianca = "alta" if achou else "media"
            if not achou:
                caso.causa = "sem_explicacao"
                self._pela_escala(i, com, caso)
            return caso
        caso.passos.append("sem maioria: " + ("os três discordam entre si" if len(com) == 3 else "só há dois instrumentos"))
        for a in com:                         # algum traz a prova no próprio dado?
            outros = [b for b in com if b != a]
            if self._procurar_causa(i, x, a, outros, caso, so_proprias=True):
                caso.suspeito, caso.confianca = a, "alta" if caso.causa in ("surto", "botao_de_teste") else "media"
                return caso
        if self._pela_escala(i, com, caso):
            return caso
        if set(com) == {"rd80", "met_campina"} and x["mm_met_campina"] < 0.5 * x["mm_rd80"]:
            f = self._espectro_de_chuva(x)                      # choveu mesmo? o espectro do RD-80 responde
            c = self.h["espectro_de_chuva"]
            if f >= c["fracao_min"]:
                caso.passos.append(f"{f:.0%} da chuva do RD-80 vem de minutos com gotas em {c['classes_seguidas_min']} ou mais classes seguidas: choveu, "
                                   f"e o {prot.nome('met_campina')} não viu")
                caso.suspeito, caso.confianca = "met_campina", "media"
                if not self._procurar_causa(i, x, "met_campina", ["rd80"], caso):
                    caso.causa = "sem_explicacao"
                caso.evidencias["fracao_com_espectro_de_chuva"] = round(f, 2)
                return caso
        caso.causa, caso.confianca = "sem_explicacao", "baixa"
        return caso

    def _pela_escala(self, i: int, com: list[str], caso: Caso) -> bool:
        """Aplica `mudou_de_escala`, e com ela também muda de suspeito: quem ficou sozinho num evento pode ser o
        único que continua como sempre."""
        r = self.mudou_de_escala(i, com)
        if r is None:
            return False
        a, ev, texto = r
        caso.situacao, caso.suspeito, caso.causa, caso.confianca = "divergem", a, "escala", "media"
        caso.evidencias = ev
        caso.passos.append(f"{self.prot.nome(a)}, {CAUSAS['escala']}: sim, {texto}")
        return True

    def _espectro_de_chuva(self, x) -> float:
        """Parcela da chuva do RD-80 no evento que vem de minutos com cara de chuva: gotas em várias
        classes seguidas e nenhuma classe com quase tudo."""
        c, rd = self.h["espectro_de_chuva"], self.s["rd80"]
        t, n = rd.contagens(x.a, x.b)
        if not len(t):
            return 0.0
        n = n.astype(np.int64)
        total, seguidas, maior = n.sum(axis=1), np.zeros(len(n), dtype=int), np.zeros(len(n), dtype=int)
        for k in range(n.shape[1]):
            seguidas = np.where(n[:, k] > 0, seguidas + 1, 0)
            maior = np.maximum(maior, seguidas)
        bom = (total >= c["gotas_min"]) & (maior >= c["classes_seguidas_min"]) & (n.max(axis=1) <= c["maior_classe_max"] * total) \
            & ~np.isin(t, self.falsas["surto"])
        mm_ = np.nan_to_num(rd.v["mm"][t])
        return float(mm_[bom].sum() / max(mm_.sum(), 1e-9))

    def todos(self) -> list[Caso]:
        return [self.investigar(i) for i in range(len(self.e))]
