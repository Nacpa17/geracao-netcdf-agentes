"""Quanto dá para confiar no validador? Põe defeitos conhecidos em dado real e vê se ele acha.

    python -m geracao_netcdf.validacao.defeitos --saida netcdf_atto --de 2026-05-01 --ate 2026-12-22 --gravar defeitos.json

Cada defeito é posto numa cópia de um mês em que os três instrumentos concordam, e o validador roda
de novo sem saber de nada. Conta-se, nos eventos em que o defeito mudou o total além da tolerância do
protocolo: quantas vezes o instrumento certo foi apontado, quantas a causa foi a certa e quantas
outro instrumento levou a culpa. Sem defeito nenhum, conta-se quantas vezes ele acusa alguém.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from geracao_netcdf.validacao import dados as DA, eventos as EV, investigacao as IN, parecer as PC, protocolo as PR
from geracao_netcdf.validacao.dados import MEIO_D, Serie, area_efetiva_m2


# --------------------------------------------------------------------------
# mexer nas séries sem estragar a coerência entre as grandezas
# --------------------------------------------------------------------------

def copiar(series: dict[str, Serie]) -> dict[str, Serie]:
    return {a: copy.deepcopy(s) for a, s in series.items()}


def trocar_contagens(s: Serie, prot, minutos: np.ndarray, n: np.ndarray) -> None:
    """Põe novas contagens nestes minutos e refaz a chuva com elas, como o aparelho faria."""
    todos = {int(m): c for m, c in zip(s.onde, s.n)}
    todos |= {int(m): c for m, c in zip(minutos, n)}
    s.onde = np.array(sorted(m for m, c in todos.items() if c.sum() > 0), dtype=np.int64)
    s.n = np.array([todos[m] for m in s.onde]) if len(s.onde) else np.zeros((0, s.n.shape[1]))
    n = np.asarray(n, dtype=float)
    if s.aparelho == "rd80":
        i = prot["instrumentos"]["rd80"]
        calc = np.pi / 6 * 3.6e-3 / (i["area_m2"] * 60) * (n * np.array(i["classes"])[:, 0] ** 3).sum(axis=1)
        fator = 1.0
    else:
        calc = np.pi / 6 * 3.6e-3 / 60 * (n * MEIO_D**3 / area_efetiva_m2(MEIO_D)).sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):             # o aparelho não faz bem esta conta
            fator = np.nan_to_num(s.v["r"][minutos] / s.v["r_calc"][minutos], nan=1.0, posinf=1.0)
    s.v["r_calc"][minutos] = calc
    s.v["r"][minutos] = calc * fator
    s.v["mm"][minutos] = calc * fator / 60
    s.v["gotas"][minutos] = n.sum(axis=1)


def desbastar(s: Serie, prot, de: int, ate: int, fica: np.ndarray, sorteio) -> None:
    """Cada gota tem a chance `fica[classe]` de ser contada."""
    m, n = s.contagens(de, ate)
    if len(m):
        trocar_contagens(s, prot, m, sorteio.binomial(n.astype(np.int64), np.clip(fica, 0, 1)))


def deslocar(s: Serie, minutos: int) -> None:
    """Relógio adiantado (`minutos` > 0: a chuva aparece mais tarde)."""
    for k, x in s.v.items():
        y = np.full_like(x, np.nan)
        if minutos > 0:
            y[minutos:] = x[:-minutos]
        else:
            y[:minutos] = x[-minutos:]
        s.v[k] = y
    if s.n is not None:
        i = s.onde + minutos
        ok = (i >= 0) & (i < len(s))
        s.onde, s.n = i[ok], s.n[ok]


def bascular(agua: np.ndarray, passo: float) -> np.ndarray:
    """Água por minuto -> basculadas inteiras."""
    cheias = np.floor(np.cumsum(np.nan_to_num(agua), dtype=float) / passo + 1e-6)
    return np.diff(np.r_[0.0, cheias]) * passo


def passo_da_bascula(s: Serie) -> float:
    b = PC.resolucao_da_bascula(s)
    return b[-1]["mm"] if b else 0.254


def trocar_chuva(s: Serie, mm: np.ndarray, de: int, ate: int) -> None:
    ok = np.isfinite(s.v["mm"][de:ate])
    s.v["mm"][de:ate] = np.where(ok, mm, np.nan)
    s.v["r"][de:ate] = s.v["mm"][de:ate] * 60


def pluviometro_sintetico(series: dict[str, Serie], prot, sorteio, passo: float = 0.254, erro: float = 0.08) -> Serie:
    """Um pluviômetro que funciona, feito da média dos disdrômetros, com erro próprio em cada evento.
    Serve para os períodos em que o de verdade estava entupido, e para os testes."""
    s = copy.deepcopy(series["met_campina"])
    chuva = np.nanmean([np.nan_to_num(series[a].v["mm"]) for a in ("rd80", "parsivel2")], axis=0)
    for a, b in EV.separar(chuva > 0, prot["evento"]["seco_min"]):
        chuva[a: b + 1] *= np.exp(sorteio.normal(0, erro))
    s.v["mm"] = bascular(chuva, passo).astype(np.float32)
    s.v["r"] = s.v["mm"] * 60
    return s


def simular(prot, dias: int = 40, semente: int = 1, inicio: str = "2025-01-01", erro: float = 0.05) -> dict[str, Serie]:
    """Três instrumentos perfeitos debaixo da mesma chuva: gotas de Marshall e Palmer (1948), sorteadas em
    cada classe conforme a área de cada disdrômetro, e uma báscula de 0,254 mm. Aqui a verdade é conhecida."""
    sorteio = np.random.default_rng(semente)
    n = dias * DA.MIN_DIA
    chuva = np.zeros(n)
    t = int(sorteio.integers(200, 900))
    while t < n - 400:
        dura = int(sorteio.integers(15, 150))
        pico = float(np.exp(sorteio.normal(2.2, 0.9)))
        forma = np.sin(np.pi * (np.arange(dura) + 0.5) / dura) ** 2 * np.exp(sorteio.normal(0, 0.25, dura))
        chuva[t: t + dura] = np.minimum(pico * forma, 120)
        t += dura + int(sorteio.integers(300, 2200))
    molhado = np.nonzero(chuva >= 0.05)[0]
    r = chuva[molhado][:, None]

    def esperado(d, largura, area):                                   # gotas por minuto em cada classe
        return 8000 * np.exp(-4.1 * r ** -0.21 * d) * DA.velocidade_de_queda(np.maximum(d, 0.2)) * area * 60 * largura
    c = np.array(prot["instrumentos"]["rd80"]["classes"])
    zero = {"r": np.zeros(n), "r_calc": np.zeros(n), "mm": np.zeros(n), "gotas": np.zeros(n)}
    ini = pd.Timestamp(inicio)
    rd = Serie("rd80", ini, {k: v.copy() for k, v in zero.items()} | {"marca_tempo": np.zeros(n)}, np.zeros(0, np.int64), np.zeros((0, 20)))
    bordas = np.r_[c[0, 0] - c[0, 2] / 2, (c[:-1, 0] + c[:-1, 2] / 2 + c[1:, 0] - c[1:, 2] / 2) / 2, c[-1, 0] + c[-1, 2] / 2]
    trocar_contagens(rd, prot, molhado, sorteio.poisson(esperado(c[:, 0], np.diff(bordas), prot["instrumentos"]["rd80"]["area_m2"])))
    pa = Serie("parsivel2", ini, {k: v.copy() for k, v in zero.items()} | {"fora_da_curva": np.zeros(n), "laser": np.full(n, 14000.0)},
               np.zeros(0, np.int64), np.zeros((0, 32)))
    e = esperado(MEIO_D, DA.LARGURA_D, area_efetiva_m2(MEIO_D))
    e[:, :2] = 0
    e[:, MEIO_D > 8] = 0
    trocar_contagens(pa, prot, molhado, sorteio.poisson(e))
    met = Serie("met_campina", ini, {"mm": np.zeros(n), "r": np.zeros(n), "vento": np.abs(sorteio.normal(1.0, 0.5, n)), "direcao": np.zeros(n)})
    s = {"rd80": rd, "parsivel2": pa, "met_campina": met}
    s["met_campina"] = pluviometro_sintetico(s, prot, sorteio, erro=erro)
    for x in s.values():
        x.dias = {f"{d:%Y-%m-%d}": {"versao": "simulado", "serial": "simulado"} for d in pd.date_range(ini, periods=dias)}
    return s


# --------------------------------------------------------------------------
# os defeitos
# --------------------------------------------------------------------------

@dataclass
class Defeito:
    nome: str
    aparelho: str
    causas: tuple[str, ...]                        # as respostas certas
    por: Callable                                  # (series, eventos, prot, sorteio) -> None ou o minuto mexido
    descricao: str
    minuto: bool = False                           # o alvo é um minuto, e não os eventos do mês


def _um_seco(series, sorteio) -> int:
    """Um minuto longe de qualquer chuva, com todos funcionando."""
    chove = np.any([np.nan_to_num(s.v["mm"]) > 0 for s in series.values()], axis=0)
    chove |= np.nan_to_num(series["parsivel2"].v["gotas"]) > 0
    bom = np.all([s.tem() for s in series.values()], axis=0) & ~IN._perto(chove, 45)
    i = np.nonzero(bom)[0]
    return int(sorteio.choice(i)) if len(i) else -1


def _botao(series, e, prot, sorteio):
    t = _um_seco(series, sorteio)
    if t < 0:
        return None
    n = np.zeros((1, 20), dtype=np.int64)
    n[0, 6], n[0, 5] = sorteio.integers(600, 4000), sorteio.integers(0, 300)
    trocar_contagens(series["rd80"], prot, np.array([t]), n)
    return t


def _pancada(series, e, prot, sorteio):
    t = _um_seco(series, sorteio)
    if t < 0:
        return None
    n = np.zeros((1, 20), dtype=np.int64)
    n[0, sorteio.integers(12, 20)] = sorteio.integers(10, 40)
    trocar_contagens(series["rd80"], prot, np.array([t]), n)
    return t


def _colunas(passo: int):
    def por(series, e, prot, sorteio):
        s = series["rd80"]
        n = np.zeros_like(s.n)
        if passo > 0:
            n[:, passo:] = s.n[:, :-passo]
        else:
            n[:, :passo] = s.n[:, -passo:]
        trocar_contagens(s, prot, s.onde.copy(), n)
    return por


def _calibracao(fator: float):
    """O transdutor vê as gotas `fator` vezes maiores: as contagens mudam de classe."""
    def por(series, e, prot, sorteio):
        from geracao_netcdf.validacao.espectros import bordas_rd80
        s = series["rd80"]
        b = bordas_rd80(prot)
        sobre = np.minimum(b[1:, None] * fator, b[None, 1:]) - np.maximum(b[:-1, None] * fator, b[None, :-1])
        m = np.clip(sobre, 0, None) / (np.diff(b)[:, None] * fator)
        m[-1, -1] += 1 - m[-1].sum()                                  # o que passa da última fica nela
        trocar_contagens(s, prot, s.onde.copy(), np.rint(s.n @ m).astype(np.int64))
    return por


def _relogio(a: str, minutos: int):
    def por(series, e, prot, sorteio):
        deslocar(series[a], minutos)
        if a == "met_campina":                                        # o vento é do mesmo registrador
            series[a].v["vento"] = np.nan_to_num(series[a].v["vento"], nan=0.0)
    return por


def _lacuna(a: str):
    """Fica mudo na metade mais chuvosa de um evento, sem deixar falha: grava zero."""
    def por(series, e, prot, sorteio):
        s = series[a]
        for _, x in e.iterrows():
            v = np.nan_to_num(s.v["mm"][x.a:x.b])
            k = int(np.argmax(np.convolve(v, np.ones(15), "same"))) + x.a
            p, q = max(x.a, k - 15), min(x.b, k + 15)
            for g in s.v:
                s.v[g][p:q] = np.nan
    return por


def _entupir(fica: float, solta: bool):
    """Só `fica` da água passa. Com `solta`, o que ficou no funil escorre devagar depois."""
    def por(series, e, prot, sorteio):
        s = series["met_campina"]
        agua = np.nan_to_num(s.v["mm"]).astype(float)
        passa = agua * fica
        if solta:
            preso = 0.0
            for t in range(len(agua)):
                preso = min(preso + agua[t] - passa[t], 8.0)
                escorre = min(preso, 1.2 / 60)
                passa[t] += escorre
                preso -= escorre
        trocar_chuva(s, bascular(passa, passo_da_bascula(s)), 0, len(agua))
    return por


def _travar(series, e, prot, sorteio):
    """Para de bascular por alguns minutos no pico de cada evento, e a água se perde pela borda."""
    s = series["met_campina"]
    for x in e.itertuples():
        k = int(np.argmax(np.convolve(np.nan_to_num(series["rd80"].v["mm"][x.a:x.b]), np.ones(5), "same"))) + x.a
        p, q = max(x.a, k - 2), min(x.b, k + int(sorteio.integers(5, 15)))
        trocar_chuva(s, np.zeros(q - p), p, q)


def _constante(fator: float):
    def por(series, e, prot, sorteio):
        s = series["met_campina"]
        trocar_chuva(s, s.v["mm"] * fator, 0, len(s))
    return por


def _limpeza(series, e, prot, sorteio):
    t = _um_seco(series, sorteio)
    if t < 0:
        return None
    s = series["met_campina"]
    passo = passo_da_bascula(s)
    q = min(len(s), t + int(sorteio.integers(3, 12)))
    trocar_chuva(s, sorteio.integers(1, 6, size=q - t) * passo + passo, t, q)
    return t


def _janela_suja(series, e, prot, sorteio):
    """Meio mês com o laser fraco: o sinal cai e as gotas pequenas somem primeiro."""
    s = series["parsivel2"]
    meio = len(s) // 2
    s.v["laser"][meio:] *= 0.6
    desbastar(s, prot, meio, len(s), np.interp(MEIO_D, [0.3, 3.0], [0.15, 0.75]), sorteio)


def _chuva_errada(series, e, prot, sorteio):
    s = series["parsivel2"]
    for g in ("r", "mm"):
        s.v[g] = s.v[g] * 1.5


def _perde_gotas(series, e, prot, sorteio):
    s = series["parsivel2"]
    desbastar(s, prot, 0, len(s), np.full(32, 0.65), sorteio)


def _tempo_morto(series, e, prot, sorteio):
    """Na chuva forte, o RD-80 perde as gotas pequenas que chegam logo depois das grandes."""
    s = series["rd80"]
    r = np.nan_to_num(s.v["r"][s.onde])
    m = s.onde[r >= 15]
    if len(m):
        d = np.array(prot["instrumentos"]["rd80"]["classes"])[:, 0]
        n = s.n[np.searchsorted(s.onde, m)].astype(np.int64)
        trocar_contagens(s, prot, m, sorteio.binomial(n, np.where(d < 1.0, 0.25, np.where(d < 1.5, 0.7, 1.0))))


DEFEITOS = [
    Defeito("RD-80: botão de teste", "rd80", ("botao_de_teste",), _botao, "600 a 4.000 gotas na classe 7 num minuto seco", True),
    Defeito("RD-80: pancada no cone", "rd80", ("falsa_chuva",), _pancada, "10 a 40 gotas numa classe grande num minuto seco", True),
    Defeito("RD-80: colunas trocadas para cima", "rd80", ("escala",), _colunas(1), "contagens uma classe acima, o mês todo"),
    Defeito("RD-80: colunas trocadas para baixo", "rd80", ("escala",), _colunas(-1), "contagens uma classe abaixo, o mês todo"),
    Defeito("RD-80: calibração 12% para cima", "rd80", ("escala",), _calibracao(1.12), "diâmetros 12% maiores, o mês todo"),
    Defeito("RD-80: relógio 20 min atrasado", "rd80", ("relogio",), _relogio("rd80", 20), "o mês todo 20 min depois"),
    Defeito("RD-80: hora local em vez de UTC", "rd80", ("relogio",), _relogio("rd80", -240), "o mês todo 4 h antes"),
    Defeito("RD-80: gotas pequenas perdidas", "rd80", ("tempo_morto",), _tempo_morto, "acima de 15 mm/h, só 25% das gotas até 1 mm"),
    Defeito("Parsivel²: janela suja", "parsivel2", ("laser_fraco",), _janela_suja, "meio mês com 60% do sinal e menos gotas"),
    Defeito("Parsivel²: chuva informada errada", "parsivel2", ("incoerencia_interna",), _chuva_errada, "chuva 50% acima da que o espectro dá"),
    Defeito("Parsivel²: perde 35% das gotas", "parsivel2", ("escala",), _perde_gotas, "o mês todo"),
    Defeito("Parsivel²: relógio 20 min atrasado", "parsivel2", ("relogio",), _relogio("parsivel2", 20), "o mês todo 20 min depois"),
    Defeito("Pluviômetro entupido", "met_campina", ("entupido",), _entupir(0.1, False), "só 10% da água passa, o mês todo"),
    Defeito("Pluviômetro entupido que solta depois", "met_campina", ("entupido",), _entupir(0.15, True), "15% passa na hora, e o resto escorre a 1,2 mm/h"),
    Defeito("Pluviômetro que trava no pico", "met_campina", ("entupido", "perdeu_chuva"), _travar, "7 a 16 min sem bascular no pico de cada evento"),
    Defeito("Pluviômetro: constante da báscula errada", "met_campina", ("escala",), _constante(0.6), "0,6 da chuva, o mês todo"),
    Defeito("Pluviômetro: limpeza ou calibração", "met_campina", ("basculadas_sem_chuva",), _limpeza, "basculadas por alguns minutos sem chuva", True),
    Defeito("Pluviômetro: relógio 1 h atrasado", "met_campina", ("relogio",), _relogio("met_campina", 60), "o mês todo 1 h depois"),
]


# --------------------------------------------------------------------------
# a medida
# --------------------------------------------------------------------------

def _rodar(series, prot, costume=None):
    e = EV.catalogar(series, prot)
    inv = IN.Investigador(series, e, prot, costume)
    return e, inv, (inv.todos() if len(e) else [])


def costume_sem_o_mes(e: pd.DataFrame, i0: int, i1: int, prot) -> dict[str, float]:
    """A razão de costume de cada par, medida fora do mês do teste (e dos 15 dias de cada lado): senão o próprio
    mês ajudaria a dizer o que é normal nele. Só nos eventos em que os três concordam."""
    dias = prot["hipoteses"]["escala"]["vizinhos_dias"] * DA.MIN_DIA
    fora = ((e["b"] < i0 - dias) | (e["a"] > i1 + dias)).to_numpy()
    aps = [a for a in DA.APARELHOS if f"mm_{a}" in e]
    juntos = np.array([all(x[f"ok_{a}"] for a in aps) and min(x[f"mm_{a}"] for a in aps) >= 1
                       and all(IN.concordam(x[f"mm_{a}"], x[f"mm_{b}"], prot) for a in aps for b in aps if a < b) for _, x in e.iterrows()], dtype=bool)
    q = fora & juntos
    fixo = prot["hipoteses"]["escala"]["costume"]
    if q.sum() < 30:
        return fixo
    return {k: float((e[f"mm_{k.split('/')[0]}"] / e[f"mm_{k.split('/')[1]}"])[q].median()) for k in fixo}


def medir(series: dict[str, Serie], d: Defeito, prot, sorteio, costume=None) -> dict | None:
    """Põe um defeito numa cópia e conta acertos. None: este mês não serve para ele."""
    antes, _, _ = _rodar(series, prot, costume)
    s = copiar(series)
    alvo = d.por(s, antes, prot, sorteio)
    if d.minuto and alvo is None:
        return None
    e, inv, casos = _rodar(s, prot, costume)
    if d.minuto and d.aparelho == "rd80":
        achou = {t: alvo in m for t, m in inv.falsas.items()}
        certo = achou["botao"] if d.causas == ("botao_de_teste",) else achou["pancada"] or achou["outra"]
        return {"alvos": 1, "instrumento": int(any(achou.values())), "causa": int(certo), "outro": 0}
    if d.minuto:
        quais = [c for c, (_, x) in zip(casos, e.iterrows()) if x.a <= alvo < x.b]
    else:
        # só conta o evento em que o defeito mudou o total além do que o protocolo tolera
        ac = EV.Acumulado(series[d.aparelho].v["mm"])
        quais = [c for c, (_, x) in zip(casos, e.iterrows())
                 if x[f"ok_{d.aparelho}"] and sum(bool(x[f"ok_{a}"]) for a in s) == 3
                 and ("relogio" in d.causas or not IN.concordam(x[f"mm_{d.aparelho}"], ac.total(x.a, x.b), prot))]
    if not quais:
        return None
    m = PC.por_mes(e, casos, s, prot).groupby("aparelho")["parecer"].agg(lambda v: bool((v != PC.APTO).any()))
    return {"alvos": len(quais), "mes": int(m[d.aparelho]), "mes_outro": int(m.drop(d.aparelho).any()), "instrumento": sum(c.suspeito == d.aparelho for c in quais),
            "causa": sum(c.suspeito == d.aparelho and c.causa in d.causas for c in quais),
            "outro": sum(c.suspeito not in (None, d.aparelho) for c in quais),
            "causas": pd.Series([c.causa or c.situacao for c in quais if c.suspeito in (None, d.aparelho)], dtype=str).value_counts().to_dict()}


def meses_bons(series: dict[str, Serie], prot) -> list[tuple[int, int, str]]:
    """Meses em que os três servem, pelo parecer do próprio validador."""
    e, _, casos = _rodar(series, prot)
    m = PC.por_mes(e, casos, series, prot)
    inicio, n = next(iter(series.values())).inicio, len(next(iter(series.values())))
    bons = []
    for mes, g in m.groupby("mes"):
        if len(g) == 3 and (g["parecer"] == PC.APTO).all():
            p = pd.Period(mes)
            i0 = max(0, int((p.start_time - inicio).total_seconds() // 60))
            bons.append((i0, min(n, i0 + p.days_in_month * 1440), mes))
    return bons


def recortar(series: dict[str, Serie], i0: int, i1: int) -> dict[str, Serie]:
    fora = {}
    for a, s in series.items():
        ok = (s.onde >= i0) & (s.onde < i1)
        fora[a] = Serie(a, s.inicio + pd.Timedelta(i0, unit="min"), {k: x[i0:i1].copy() for k, x in s.v.items()},
                        s.onde[ok] - i0, s.n[ok] if s.n is not None else None, s.dias)
    return fora


def avaliar(series: dict[str, Serie], prot, semente: int = 7, repete_minuto: int = 5, log=print) -> dict:
    bons = meses_bons(series, prot)
    sorteio = np.random.default_rng(semente)
    soma = {d.nome: {"alvos": 0, "instrumento": 0, "causa": 0, "outro": 0, "meses": 0, "mes": 0, "mes_outro": 0, "causas": {}} for d in DEFEITOS}
    alarme = {"eventos": 0, "acusados": 0, "por": {}}
    todos = EV.catalogar(series, prot)
    for i0, i1, mes in bons:
        do_mes = recortar(series, i0, i1)
        costume = costume_sem_o_mes(todos, i0, i1, prot)
        _, _, casos = _rodar(do_mes, prot, costume)
        vale = [c for c in casos if c.situacao in ("concordam", "limite", "divergem")]
        alarme["eventos"] += len(vale)
        for c in vale:
            if c.suspeito:
                alarme["acusados"] += 1
                alarme["por"][c.suspeito] = alarme["por"].get(c.suspeito, 0) + 1
        for d in DEFEITOS:
            for _ in range(repete_minuto if d.minuto else 1):
                r = medir(do_mes, d, prot, sorteio, costume)
                if r is None:
                    continue
                t = soma[d.nome]
                t["meses"] += 1
                for k in ("alvos", "instrumento", "causa", "outro", "mes", "mes_outro"):
                    t[k] += r.get(k, 0)
                for k, v in r.get("causas", {}).items():
                    t["causas"][k] = t["causas"].get(k, 0) + v
        log(f"[defeitos] {mes}: pronto")
    linhas = [{"defeito": d.nome, "descricao": d.descricao, **soma[d.nome]} for d in DEFEITOS]
    return {"meses": [m for _, _, m in bons], "sem_defeito": alarme, "defeitos": linhas}


def tabela(r: dict) -> str:
    L = [f"Meses usados: {', '.join(r['meses']) or 'nenhum'}.",
         f"Sem defeito nenhum: {r['sem_defeito']['acusados']} de {r['sem_defeito']['eventos']} eventos com alguém acusado.", "",
         "| Defeito posto | Casos | Instrumento certo | Causa certa | Culpou outro | Mês marcado |", "|---|---|---|---|---|---|"]
    for d, x in zip(DEFEITOS, r["defeitos"]):
        n = x["alvos"]
        L.append(f"| {x['defeito']} ({x['descricao']}) | {n} | " + " | ".join(f"{x[k]} ({x[k] / n:.0%})" if n else "" for k in ("instrumento", "causa", "outro"))
                 + f" | {'' if d.minuto or not x['meses'] else str(x['mes']) + ' de ' + str(x['meses'])} |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saida", default="netcdf_atto")
    ap.add_argument("--de", required=True)
    ap.add_argument("--ate", required=True)
    ap.add_argument("--gravar", help="arquivo .json com o resultado")
    a = ap.parse_args(argv)
    prot = PR.carregar()
    series = {x: DA.ler(a.saida, x, a.de, a.ate, prot, Path(a.saida) / "validacao" / "cache") for x in DA.APARELHOS}
    r = avaliar(series, prot, log=lambda t: print(t, file=sys.stderr))
    print(tabela(r))
    if a.gravar:
        Path(a.gravar).write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
