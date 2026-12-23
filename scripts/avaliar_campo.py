"""Mede o agente, sem modelo, em formatos de campo sorteados (`geracao_netcdf.sintetico_campo`).

Cada formato é entregue como uma pessoa entregaria: os arquivos e a descrição em texto livre. A nota
sai da comparação da tabela lida com a que gerou os arquivos: horários em UTC, as 20 contagens e a
duração do intervalo.

    python scripts/avaliar_campo.py --n 300 --semente 9001 --saida resultado.json

- certo: a tabela é a mesma;
- errado com aviso: o relatório diz qual é a dúvida (dia ou mês, fuso ou início/fim que a descrição
  não disse);
- errado sem aviso: o que não pode acontecer;
- recusado: o agente não achou uma leitura que se sustente e não entrega nada.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from geracao_netcdf import agente_ficha as A, ficha as F, sintetico_campo as SC  # noqa: E402
from geracao_netcdf.bench import ESQUEMA_RD80  # noqa: E402
from geracao_netcdf.esquema import carregar_esquema  # noqa: E402
from geracao_netcdf.sintetico import CONTAGENS, constantes_rd80  # noqa: E402

SEMPRE = "sem pontos de controle"          # este aviso sai em toda ficha sem pontos: não conta como dúvida
DUVIDA = ("trocados", "suposto", "não decidem", "não diz", "confira")


def diferenca(t: pd.DataFrame, certo: pd.DataFrame) -> str:
    """"" se a tabela lida é a que gerou os arquivos; senão, o que está errado."""
    t = t.sort_index()
    if len(t) < len(certo) - 2:
        return f"faltam {len(certo) - len(t)} registros"
    fora = ~t.index.isin(certo.index)
    if fora.any():
        d = (t.index[0] - certo.index[0]).total_seconds()
        return f"horários errados ({int(fora.sum())} de {len(t)}; o primeiro está {d / 3600:+.3f} h)"
    b = certo.loc[t.index]
    a, b2 = t[CONTAGENS].to_numpy(float), b[CONTAGENS].to_numpy(float)
    if not ((a == b2) | (np.isnan(a) & np.isnan(b2))).all():
        return "contagens erradas"
    sem = np.isnan(b2).all(axis=1)
    if not (np.abs(t["Interval"].to_numpy(float)[~sem] - b["Interval"].to_numpy(float)[~sem]) < 1).all():
        return "duração do intervalo errada"
    return ""


def um(tarefa: tuple[int, int, int, bool, bool]) -> dict:
    semente, i, minutos, passo_dado, secos = tarefa
    rng = np.random.default_rng([semente, i])
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="campo_") as tmp:
        c = SC.sortear(rng, Path(tmp) / "dados", minutos, **({"seco": True} if secos else {}))
        const = constantes_rd80()
        if passo_dado:
            const["integration_time"] = c.passo
        rec = F.receita("rd80", const)
        erro = ""
        try:
            res = A.rodar(c.arquivos, rec, carregar_esquema(ESQUEMA_RD80), const, Path(tmp) / "agente",
                          descricao=c.descricao, cliente=None, log=lambda *a: None, reparo=True, ler_descricao=True)
            avisos = [a for a in res.avisos if not a.startswith(SEMPRE)]
            if res.sucesso:
                erro = diferenca(F.ler(res.ficha, c.arquivos, rec, const), c.certo)
                nota = "certo" if not erro else \
                    "errado com aviso" if any(d in a for a in avisos for d in DUVIDA) else "errado sem aviso"
            else:
                nota, erro = "recusado", f"{res.etapa_final}: {(res.problemas or ['?'])[0][:160]}"
        except Exception as e:                        # noqa: BLE001 - o agente não pode cair
            nota, erro, avisos = "caiu", f"{type(e).__name__}: {str(e)[:160]}", []
    return {"i": i, "nota": nota, "erro": erro, "avisos": avisos[:4], "segundos": round(time.time() - t0, 1),
            "descricao": c.descricao, **{k: v for k, v in c.escolhas.items() if k != "fuso"}, "fuso": c.fuso}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--semente", type=int, default=9001)
    ap.add_argument("--minutos", type=int, default=720, help="minutos por arquivo (padrão: 720)")
    ap.add_argument("--processos", type=int, default=2)
    ap.add_argument("--passo-dado", action="store_true", help="dá a integração certa nas constantes")
    ap.add_argument("--secos", action="store_true", help="só dias sem chuva, em que a física não confere as colunas")
    ap.add_argument("--so", type=int, nargs="+", help="só estes formatos (pelo número)")
    ap.add_argument("--saida", help="grava o resultado em JSON")
    a = ap.parse_args(argv)
    t0 = time.time()
    tarefas = [(a.semente, i, a.minutos, a.passo_dado, a.secos) for i in (a.so or range(a.n))]
    if a.processos > 1 and len(tarefas) > 4:
        with ProcessPoolExecutor(a.processos) as ex:
            linhas = list(ex.map(um, tarefas, chunksize=4))
    else:
        linhas = [um(t) for t in tarefas]
    notas = Counter(x["nota"] for x in linhas)
    por_tempo = {k: f"{sum(x['nota'] == 'certo' for x in g)}/{len(g)}" for k, g in
                 ((k, [x for x in linhas if x["tempo"] == k]) for k in SC.TEMPOS) if g}
    r = {"semente": a.semente, "formatos": len(linhas), "minutos_por_arquivo": a.minutos, "passo_dado": a.passo_dado, "secos": a.secos,
         "notas": dict(notas), "certos_por_tipo_de_tempo": por_tempo, "segundos": round(time.time() - t0, 1),
         "falhas": [x for x in linhas if x["nota"] != "certo"]}
    print(json.dumps({k: v for k, v in r.items() if k != "falhas"}, ensure_ascii=False, indent=1))
    for x in r["falhas"][:200 if a.so else 0]:
        print(json.dumps(x, ensure_ascii=False))
    if a.saida:
        Path(a.saida).parent.mkdir(parents=True, exist_ok=True)
        Path(a.saida).write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
