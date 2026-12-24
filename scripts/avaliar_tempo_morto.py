"""O que a correção de tempo morto do fabricante faria com os dados do RD-80, medido contra o Parsivel² e o
pluviômetro. Não muda NetCDF nenhum: lê os que já existem, corrige na memória e compara antes e depois, nos
mesmos eventos e com as mesmas contas do validador.

    python scripts/avaliar_tempo_morto.py --saida netcdf_atto --de 2022-12-01 --ate 2026-12-22 --json tempo_morto.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from geracao_netcdf.aparelhos.rd80.tempo_morto import corrigir
from geracao_netcdf.validacao import dados as DA, espectros as ES, eventos as EV, investigacao as IN, pares as PA, protocolo as PR
from geracao_netcdf.validacao.agente import limpo
from geracao_netcdf.validacao.parecer import resolucao_da_bascula

FAIXAS = [0.1, 0.5, 2.5, 10, 50, np.inf]


def corrigida(rd: DA.Serie, prot) -> tuple[DA.Serie, dict]:
    """A série do RD-80 com as contagens corrigidas, e quanto a chuva muda em cada faixa de intensidade.
    Os minutos do padrão eletrônico ficam como estão: não são gotas."""
    d = np.array(prot["instrumentos"]["rd80"]["classes"])[:, 0]
    n = rd.n.astype(float)
    novo = corrigir(n, d)
    falsos = IN.tem_padrao_eletronico(rd.n, prot["falsa_chuva"]["surto"])
    novo[falsos] = n[falsos]
    k = np.pi / 6 * 3.6e-3 / (prot["instrumentos"]["rd80"]["area_m2"] * 60)
    antes, depois = k * (n @ d**3), k * (novo @ d**3)
    s = DA.Serie("rd80", rd.inicio, {c: x.astype(float) for c, x in rd.v.items()}, rd.onde, novo, rd.dias)
    tem = np.isfinite(s.v["r"][rd.onde])
    s.v["r"][rd.onde[tem]] *= (depois / np.maximum(antes, 1e-12))[tem]
    s.v["mm"][rd.onde[tem]] *= (depois / np.maximum(antes, 1e-12))[tem]
    vale = ~falsos
    faixas = []
    for lo, hi in zip(FAIXAS[:-1], FAIXAS[1:]):
        q = vale & (antes >= lo) & (antes < hi)
        faixas.append({"de": lo, "ate": None if np.isinf(hi) else hi, "minutos": int(q.sum()), "chuva": depois[q].sum() / antes[q].sum(),
                       "gotas": novo[q].sum() / n[q].sum(), "vazias": float((n[q][:, :6] == 0).mean())})
    q = vale & (antes >= FAIXAS[0])
    return s, {"chuva": depois[q].sum() / antes[q].sum(), "gotas": novo[q].sum() / n[q].sum(), "mm_antes": antes[q].sum() / 60,
               "mm_depois": depois[q].sum() / 60, "faixas": faixas}


def medir(series: dict, e, quais: np.ndarray, prot, trechos) -> dict:
    """RD-80 contra os outros nos eventos `quais`, por classe de intensidade, e os espectros."""
    e = e.copy()
    ac = EV.Acumulado(series["rd80"].v["mm"])
    e["mm_rd80"] = ac.total(e["a"].to_numpy(), e["b"].to_numpy())
    r = {}
    for outro in ("met_campina", "parsivel2"):
        r[outro] = PA.por_evento(e, "rd80", outro, prot, quais)
        r[outro]["por_classe"] = {k: PA.por_evento(e, "rd80", outro, prot, quais & (e["classe"] == k).to_numpy())
                                  for k in prot["classes_de_intensidade_mm_h"]["nomes"]}
    r["met_campina"]["por_bascula"] = PA.por_bascula(e, "rd80", "met_campina", prot, quais, trechos)
    esp = ES.comparar({"rd80": series["rd80"], "parsivel2": series["parsivel2"]}, prot)
    t = ES.tempo_morto(esp, prot)
    r["espectros"] = [{**x, "momentos": f["momentos"], "razao": f["razao"]} for x, f in zip(t["faixas"], esp["faixas"])]
    r["diametro_mm"], r["tempo_morto_aparece"] = esp["diametro_mm"], t["aparece"]
    return r


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--saida", default="netcdf_atto", help="pasta de saída do atto-campina, com os NetCDFs dos três aparelhos")
    p.add_argument("--de", required=True)
    p.add_argument("--ate", required=True)
    p.add_argument("--json", help="onde gravar os números")
    a = p.parse_args(argv)
    prot = PR.carregar()
    s = {x: DA.ler(a.saida, x, a.de, a.ate, prot, Path(a.saida) / "validacao" / "cache") for x in DA.APARELHOS}
    e = EV.catalogar(s, prot)                    # o catálogo é o de antes: os mesmos eventos nas duas contas
    quais = np.array([bool(x["ok_met_campina"] and x["ok_parsivel2"] and PA.concordam(x["mm_met_campina"], x["mm_parsivel2"], prot))
                      for _, x in e.iterrows()])
    trechos = resolucao_da_bascula(s["met_campina"])
    nova, efeito = corrigida(s["rd80"], prot)
    r = limpo({"periodo": [a.de, a.ate], "efeito": efeito, "antes": medir(s, e, quais, prot, trechos),
               "depois": medir({**s, "rd80": nova}, e, quais, prot, trechos),
               "parsivel2_x_pluviometro": PA.por_evento(e, "parsivel2", "met_campina", prot, quais)})
    if a.json:
        Path(a.json).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"A correção aumenta a chuva do RD-80 em {efeito['chuva'] - 1:.1%} e o número de gotas em {efeito['gotas'] - 1:.0%}.")
    for x in efeito["faixas"]:
        print(f"  {x['de']:g} a {x['ate'] or '...'} mm/h: chuva x {x['chuva']:.3f}, gotas x {x['gotas']:.2f} ({x['minutos']} minutos)")
    for nome, outro in (("pluviômetro", "met_campina"), ("Parsivel²", "parsivel2")):
        for quando in ("antes", "depois"):
            m = r[quando][outro]
            print(f"RD-80 / {nome}, {quando}: {m['razao']:.3f} ({m['ic_razao'][0]:.3f} a {m['ic_razao'][1]:.3f}) em {m['n']} eventos; "
                  f"{m['dentro_15']:.0%} a menos de 15%; por classe " + ", ".join(f"{k} {v['razao']:.2f}" for k, v in m["por_classe"].items() if v))
    for quando in ("antes", "depois"):
        print(f"Gotas do RD-80 sobre as do Parsivel², {quando}: " + "; ".join(
            f"{x['de']:g}+ mm/h: até 1 mm {x['pequenas']:.0%}, 1,5 a 4 mm {x['grandes']:.0%}, refletividade {x['momentos']['refletividade']:.2f}"
            for x in r[quando]["espectros"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
