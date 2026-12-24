"""As previsões do teste de 2027 (docs/teste_de_2027.md), tiradas dos quatro anos já vistos.

    python scripts/previsoes_2027.py --saida netcdf_atto --ate 2026-12-22 --json previsoes.json

O centro de cada previsão é o que se mediu com os aparelhos que estão no sítio hoje: o Parsivel² de série 452948 (desde
abril de 2026) e a báscula de 0,203 mm (desde junho de 2025). A folga sai de quanto um mês inteiro já se afastou da média
do seu conjunto de aparelhos, nos quatro anos, como se os cinco meses de 2027 pudessem se afastar todos juntos. É mais
larga que a de uma média de cinco meses, de propósito.

No fim, o ensaio: cada trecho de cinco meses do passado é previsto só com os outros meses.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.validacao import protocolo as PR, teste as TE
from geracao_netcdf.validacao.agente import Agente

PARSIVEL, BASCULA = "2026-04", "2025-06"                      # o primeiro mês de cada aparelho de hoje
T95 = {4: 2.132, 5: 2.015, 6: 1.943, 7: 1.895, 8: 1.860, 9: 1.833, 10: 1.812, 12: 1.782, 15: 1.753, 20: 1.725, 25: 1.708, 30: 1.697, 40: 1.684, 10**9: 1.645}
RAZAO = {"casas": 2, "mes": 10, "n_min": 30, "unidade": "eventos"}
GOTAS = {"casas": "%", "mes": 100, "n_min": 300, "unidade": "minutos"}
# medida, o que dizer, opções, de que aparelhos ela depende (a troca de um deles muda o conjunto)
INTERVALOS = [
    ("rd80/parsivel2", "RD-80 / Parsivel², nos eventos em que o pluviômetro confirma o Parsivel²", RAZAO, ("parsivel2", "met_campina")),
    ("rd80/pluviometro", "RD-80 / pluviômetro, nos eventos em que o Parsivel² confirma o pluviômetro", RAZAO, ("parsivel2", "met_campina")),
    ("parsivel2/pluviometro", "Parsivel² / pluviômetro, nos eventos em que o RD-80 confirma o pluviômetro", RAZAO, ("parsivel2", "met_campina")),
    ("rd80/pluviometro, sem suspeito", "RD-80 / pluviômetro, nos eventos em que o agente não culpa nenhum dos dois (vale também sem o Parsivel²)", RAZAO, ("met_campina",)),
    ("rd80 corrigido/pluviometro", "RD-80 com a correção do tempo morto / pluviômetro, nos eventos de P2", RAZAO, ("parsivel2", "met_campina")),
    ("pequenas, 0.5", "Das gotas de 0,5 a 1 mm que o Parsivel² conta, quantas o RD-80 conta, em chuva de 0,5 a 2,5 mm/h", GOTAS, ("parsivel2",)),
    ("pequenas, 2.5", "A mesma parcela, de 2,5 a 10 mm/h", GOTAS, ("parsivel2",)),
    ("pequenas, 10", "A mesma parcela, de 10 a 50 mm/h", GOTAS, ("parsivel2",)),
    ("pequenas, 50", "A mesma parcela, acima de 50 mm/h", GOTAS | {"mes": 30, "n_min": 60}, ("parsivel2",)),
    ("pequenas corrigidas, 2.5", "A parcela de P6, depois da correção do tempo morto", GOTAS, ("parsivel2",)),
    ("pequenas corrigidas, 10", "A parcela de P7, depois da correção do tempo morto", GOTAS, ("parsivel2",)),
    ("escala do diametro", "Por quanto multiplicar os diâmetros do RD-80 para o espectro dele cair sobre o do Parsivel²", {"casas": 3, "mes": 300, "n_min": 1000, "unidade": "minutos"}, ("parsivel2",))]
LIMITES = [
    ("erro com a correcao / sem", "Erro absoluto do RD-80 contra o pluviômetro com a correção, dividido pelo erro sem ela", None, None, 2, 30, "eventos", ("parsivel2", "met_campina")),
    ("variacao das grandes", "Quanto a parcela das gotas de 1,5 a 4 mm muda da chuva fraca para a forte", None, 0.15, "%", 300, "minutos", ("parsivel2",)),
    ("padrao eletronico, parsivel2 seco", "Dos minutos com o padrão eletrônico, em quantos o Parsivel² não vê nenhuma gota", 0.99, None, "%", 5, "minutos", ()),
    ("relogio", "Defasagem mediana entre o RD-80 e o Parsivel², em minutos", None, 1.0, 0, 30, "eventos", ()),
    ("auditoria", "Arquivos iguais ao bruto do servidor, em todas as variáveis", 1.0, None, "%", 60, "arquivos", ())]


def t95(gl: int) -> float:
    return T95[max(k for k in T95 if k <= max(gl, 4))]


def conjunto(mes: str, depende: tuple) -> str:
    """Com que aparelhos o mês foi medido."""
    return "|".join(["P2" if mes >= PARSIVEL else "P1"] * ("parsivel2" in depende) + ["B2" if mes >= BASCULA else "B1"] * ("met_campina" in depende))


def medido(saida, de, ate, prot) -> dict:
    a = Agente(saida, de, ate, prot, None, log=lambda *_: None)
    return {} if "erro" in a.rodar() else TE.medir(a)


def prever(centro: float, meses: pd.DataFrame, k_hoje: int) -> tuple[float, float, float]:
    """(de, até, desvio de um mês). `meses`: x, n e o conjunto de aparelhos de cada um."""
    y = np.log(meses["x"].to_numpy())
    w = meses["n"].to_numpy(float)
    g = meses["conjunto"].to_numpy()
    r = y.copy()
    for c in set(g):
        r[g == c] -= np.average(y[g == c], weights=w[g == c])
    gl = len(y) - len(set(g))
    dp = math.sqrt((w * r**2).sum() / w.sum() * len(y) / gl)
    f = t95(gl) * dp * math.sqrt(1 + 1 / max(k_hoje, 1))
    return centro * math.exp(-f), centro * math.exp(f), dp


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--saida", default="netcdf_atto")
    p.add_argument("--ate", required=True, help="o último dia já visto")
    p.add_argument("--json")
    a = p.parse_args(argv)
    prot, ate = PR.carregar(), pd.Timestamp(a.ate)
    linhas = []
    for m in pd.period_range("2022-12", ate.to_period("M"), freq="M"):
        for k, x in medido(a.saida, m.start_time, min(m.end_time.normalize(), ate), prot).items():
            if x["valor"] is not None:
                linhas.append((k, str(m), x["n"], x["valor"]))
    meses = pd.DataFrame(linhas, columns=["medida", "mes", "n", "x"])
    hoje = {"parsivel2": medido(a.saida, f"{PARSIVEL}-01", ate, prot), "met_campina": medido(a.saida, "2025-06-18", ate, prot)}        # 17/06/2025: o último dia do pluviômetro entupido
    fora = []
    for medida, o_que, o, depende in INTERVALOS:
        t = meses[(meses["medida"] == medida) & (meses["n"] >= o["mes"])].copy()
        t["conjunto"] = [conjunto(m, depende) for m in t["mes"]]
        agora = conjunto(str(ate.to_period("M")), depende)
        c = hoje["parsivel2" if "parsivel2" in depende else "met_campina"][medida]
        de, ate_, dp = prever(c["valor"], t, int((t["conjunto"] == agora).sum()))
        casas = 2 if o["casas"] == "%" else o["casas"]
        passo = 10**-casas
        fora.append({"medida": medida, "o_que": o_que, "centro": round(c["valor"], 3), "de": round(math.floor(de / passo) * passo, casas), "ate": round(math.ceil(ate_ / passo) * passo, casas),
                     "formato": o["casas"], "n_min": o["n_min"], "unidade": o["unidade"], "depende_de": list(depende),
                     "de_onde": f"{c['n']} {o['unidade']} com os aparelhos de hoje; um mês se afasta {100 * dp:.1f}% da média, em {len(t)} meses".replace(".", ",")})
    for medida, o_que, de, ate_, formato, n_min, unidade, depende in LIMITES:
        c = hoje["parsivel2"].get(medida) or {}
        item = {"medida": medida, "o_que": o_que, "centro": round(c["valor"], 3) if c.get("valor") is not None else None, "de": de, "ate": ate_, "formato": formato, "n_min": n_min, "unidade": unidade,
                "depende_de": list(depende)}
        if medida.startswith("erro com"):
            t = meses[(meses["medida"] == medida) & (meses["n"] >= 10)].copy()
            t["conjunto"] = [conjunto(m, depende) for m in t["mes"]]
            _, topo, dp = prever(c["valor"], t, int((t["conjunto"] == conjunto(str(ate.to_period("M")), depende)).sum()))
            item |= {"ate": math.ceil(topo * 100) / 100, "de_onde": f"{c['n']} eventos com os aparelhos de hoje; um mês se afasta {100 * dp:.0f}% da média, em {len(t)} meses"}
        fora.append(item)
    ordem = ["rd80/parsivel2", "rd80/pluviometro", "parsivel2/pluviometro", "rd80/pluviometro, sem suspeito", "pequenas, 0.5", "pequenas, 2.5", "pequenas, 10", "pequenas, 50", "variacao das grandes",
             "rd80 corrigido/pluviometro", "erro com a correcao / sem", "pequenas corrigidas, 2.5", "pequenas corrigidas, 10", "escala do diametro", "padrao eletronico, parsivel2 seco", "relogio", "auditoria"]
    fora.sort(key=lambda x: ordem.index(x["medida"]))
    for i, x in enumerate(fora, 1):
        x["id"] = f"P{i}"
        print(f"| P{i} | {x['o_que']} | {TE.faixa(x)} | {TE._mostra(x['centro'], x['formato'])} | {x['n_min']} {x['unidade']} | {x.get('de_onde', '')} |")
    # o ensaio: cinco meses do passado, previstos só com os outros meses
    dentro, casos = 0, []
    for ini, fim in (("2022-12", "2023-04"), ("2023-05", "2023-09"), ("2023-10", "2024-02"), ("2024-03", "2024-07"), ("2025-06", "2025-10"), ("2025-11", "2026-03"), ("2026-04", "2026-08"), ("2026-08", "2026-12")):
        real = medido(a.saida, f"{ini}-01", min(pd.Period(fim).end_time.normalize(), ate), prot)
        for medida, _, o, depende in INTERVALOS:
            r = real.get(medida)
            if not r or r["valor"] is None or r["n"] < o["n_min"]:
                continue
            t = meses[(meses["medida"] == medida) & (meses["n"] >= o["mes"]) & ~meses["mes"].between(ini, fim)].copy()
            t["conjunto"] = [conjunto(m, depende) for m in t["mes"]]
            meu = t[t["conjunto"] == conjunto(ini, depende)]
            if len(meu) < 2 or conjunto(ini, depende) != conjunto(fim, depende):
                continue
            de, ate_, _ = prever(float(np.average(meu["x"], weights=meu["n"])), t, len(meu))
            ok = de <= r["valor"] <= ate_
            dentro += ok
            casos.append((ini, medida, round(de, 3), round(r["valor"], 3), round(ate_, 3), ok))
    print(f"\nEnsaio: {dentro} de {len(casos)} previsões de cinco meses do passado ficaram dentro.")
    for c in casos:
        if not c[-1]:
            print("  fora:", c)
    if a.json:
        base = json.loads(Path(a.json).read_text(encoding="utf-8")) if Path(a.json).exists() else {}
        base |= {"previsoes": [{k: x[k] for k in ("id", "medida", "o_que", "centro", "de", "ate", "formato", "n_min", "unidade", "depende_de", "de_onde") if k in x} for x in fora],
                 "ensaio": {"dentro": int(dentro), "de": len(casos)}}
        Path(a.json).write_text(json.dumps(base, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
