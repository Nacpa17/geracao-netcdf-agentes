"""Dados de treino para o modelo que preenche a ficha de leitura.

Gera formatos de arquivo ALEATÓRIOS do RD-80 (separador, decimal, cabeçalho,
nomes das colunas, data e hora, fuso, início ou fim do minuto, codificação), cada
um com a ficha certa, que se sabe por construção. Cada exemplo é o mesmo pedido
que o agente da ficha faz ao modelo (`agente_ficha.montar_pedido`, com a ficha
proposta pelos detectores e as notas) e a resposta certa num bloco ```json.

Os 13 formatos do benchmark (7 + 6 novos) NÃO entram no treino: são a avaliação.
Todo exemplo é conferido antes de ir para o arquivo: a ficha certa, aplicada pelo
leitor genérico, tem de devolver exatamente a tabela que gerou o arquivo.

    python -m geracao_netcdf.treino --n 2000 --saida treino/fichas.jsonl
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import agente_ficha as A, deteccao, ficha as F
from geracao_netcdf.sintetico import CONTAGENS, constantes_rd80, simular_minutos

FUSOS = [("UTC", "em UTC", "in UTC"), ("America/Manaus", "em hora local de Manaus (UTC-4)",
         "in Manaus local time (UTC-4)"), ("America/Sao_Paulo", "na hora de Brasília",
         "in Brasília time"), ("Etc/GMT+4", "em UTC-4", "in UTC-4"), ("Etc/GMT+5", "em UTC-5", "in UTC-5")]
CONTAGEM_NOMES = ["n{i}", "n{i:02d}", "Classe {i}", "bin{i}", "N_{i}", "c{i:02d}", "drop_{i}", "RD80_n({i})"]
OUTROS = {"Interval": ["Interval", "Intervalo [s]", "dt", "Interval [s]", "duration"],
          "RI": ["RI", "RI [mm/h]", "RainRate", "intensidade", "rain_intensity"],
          "RA": ["RA", "RA [mm]", "rain_amount", "chuva"],
          "RAT": ["RAT", "RAT [mm]", "rain_total", "acumulado"]}
SEPARADORES = [(",", ","), (";", ";"), ("\t", "tab"), ("|", "|")]
DATAS = ["%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y", "%m/%d/%Y", "%Y%m%d"]
HORAS = ["%H:%M:%S", "%H:%M"]


def _tabela(rng, n_minutos: int) -> pd.DataFrame:
    inicio = pd.Timestamp("2023-01-01") + pd.Timedelta(int(rng.integers(0, 600 * 1440)), unit="min")
    return simular_minutos(f"{inicio:%Y-%m-%d %H:%M:00}", n_minutos=n_minutos,
                           semente=int(rng.integers(1, 1_000_000)))


def formato(rng) -> dict:
    sep, nome_sep = SEPARADORES[int(rng.integers(len(SEPARADORES)))]
    virgula = sep != "," and rng.random() < 0.4
    iso = rng.random() < 0.25
    fuso = FUSOS[int(rng.integers(len(FUSOS)))] if not iso else FUSOS[0]
    juntas = not iso and rng.random() < 0.4
    return {
        "sep": sep, "nome_sep": nome_sep, "decimal": "," if virgula else ".",
        "iso": iso, "data": DATAS[int(rng.integers(len(DATAS)))], "hora": HORAS[int(rng.integers(len(HORAS)))],
        "juntas": juntas, "fuso": fuso, "marca": "fim" if rng.random() < 0.4 else "inicio",
        "contagem": CONTAGEM_NOMES[int(rng.integers(len(CONTAGEM_NOMES)))],
        "outros": {k: v[int(rng.integers(len(v)))] for k, v in OUTROS.items()},
        "sem_interval": rng.random() < 0.3,
        "comentarios": int(rng.integers(0, 3)) if rng.random() < 0.3 else 0,
        "linha_unidades": rng.random() < 0.2,
        "latin1": rng.random() < 0.15,
        "ordem_trocada": rng.random() < 0.3,
        "ingles": rng.random() < 0.4,
    }


def escrever(df: pd.DataFrame, pasta: Path, fmt: dict, nome: str = "dados.txt") -> tuple[Path, dict, str]:
    """Grava o arquivo no formato `fmt`; devolve (arquivo, ficha certa, descrição)."""
    sep, dec = fmt["sep"], fmt["decimal"]
    nomes_cont = [fmt["contagem"].format(i=i) for i in range(1, 21)]
    outros = dict(fmt["outros"])
    if fmt["sem_interval"]:
        outros.pop("Interval")
    fuso, fuso_pt, fuso_en = fmt["fuso"]
    tempos = df.index + (pd.Timedelta(60, unit="s") if fmt["marca"] == "fim" else pd.Timedelta(0))
    tempos = tempos.tz_localize("UTC").tz_convert(fuso).tz_localize(None) if fuso != "UTC" else tempos
    if fmt["iso"]:
        col_t, fmt_t, valores_t = ["time_utc"], "ISO8601", [[f"{t:%Y-%m-%dT%H:%M:%S}Z"] for t in tempos]
    elif fmt["juntas"]:
        f = f"{fmt['data']} {fmt['hora']}"
        col_t, fmt_t, valores_t = ["datahora"], f, [[t.strftime(f)] for t in tempos]
    else:
        col_t, fmt_t = ["data", "hora"], f"{fmt['data']} {fmt['hora']}"
        valores_t = [[t.strftime(fmt["data"]), t.strftime(fmt["hora"])] for t in tempos]
    blocos = [("cont", nomes_cont), ("outros", list(outros.values()))]
    if fmt["ordem_trocada"]:
        blocos.reverse()
    cabecalho = col_t + [n for _, ns in blocos for n in ns]

    def num(x, casas):
        s = f"{x:.{casas}f}"
        return s.replace(".", ",") if dec == "," else s

    linhas = [f"# comentário {i + 1}: registro do disdrômetro" for i in range(fmt["comentarios"])]
    linhas.append(sep.join(cabecalho))
    if fmt["linha_unidades"]:
        linhas.append(sep.join(["-"] * len(cabecalho)))
    for vt, (_, r) in zip(valores_t, df.iterrows()):
        vals = {"cont": [str(int(r[c])) for c in CONTAGENS],
                "outros": [str(int(r["Interval"])) if k == "Interval" else num(r[k], 4) for k in outros]}
        linhas.append(sep.join(vt + [x for b, _ in blocos for x in vals[b]]))
    caminho = pasta / nome
    caminho.write_bytes(("\n".join(linhas) + "\n").encode("latin-1" if fmt["latin1"] else "utf-8"))
    colunas = {"contagens": nomes_cont, **{k: v for k, v in outros.items()}}
    ficha = {"aparelho": "rd80", "leitura": {
        "codificacao": "latin-1" if fmt["latin1"] else "utf-8",
        "comentario": "#" if fmt["comentarios"] else None,
        "separador": fmt["nome_sep"], "decimal": dec,
        "linha_dos_nomes": 0, "linhas_depois_dos_nomes": 1 if fmt["linha_unidades"] else 0,
        "tempo": {"colunas": col_t, "formato": fmt_t, "fuso": "UTC" if fmt["iso"] else fuso,
                  "marca": fmt["marca"]},
        "colunas": colunas}}
    marca_pt = "no FIM do minuto" if fmt["marca"] == "fim" else "no início do minuto"
    marca_en = "at the END of each minute" if fmt["marca"] == "fim" else "at the start of each minute"
    if fmt["ingles"]:
        desc = f"RD-80 one-minute records; clock {fuso_en}, timestamps {marca_en}."
    else:
        desc = f"Registros de 1 minuto do RD-80; relógio {fuso_pt}, horário {marca_pt}."
    return caminho, ficha, desc


def confere(ficha: dict, arquivo: Path, df: pd.DataFrame, rec, const) -> bool:
    """A ficha certa tem de devolver a tabela que gerou o arquivo (tempos e contagens)."""
    try:
        t = F.ler(ficha, [arquivo], rec, const)
    except Exception:
        return False
    if len(t) != len(df) or not (t.index == df.index).all():
        return False
    return bool((t[CONTAGENS].to_numpy() == df[CONTAGENS].to_numpy()).all()
                and np.allclose(t["RI"].to_numpy(float), df["RI"].to_numpy(float)))


def exemplos(n: int, semente: int = 2026, n_minutos: int = 240, log=print):
    rng = np.random.default_rng(semente)
    const = constantes_rd80()
    rec = F.receita("rd80", const)
    feitos = descartados = 0
    with tempfile.TemporaryDirectory() as tmp:
        while feitos < n:
            pasta = Path(tmp) / f"x{feitos}_{descartados}"
            pasta.mkdir()
            df = _tabela(rng, n_minutos)
            fmt = formato(rng)
            arquivo, certa, desc = escrever(df, pasta, fmt)
            if not confere(certa, arquivo, df, rec, const):
                descartados += 1
                shutil.rmtree(pasta, ignore_errors=True)
                continue
            proposta, notas = deteccao.propor_ficha([arquivo], rec)
            pedido = A.montar_pedido(desc, [arquivo], rec, proposta, notas)
            resposta = f"```json\n{json.dumps(certa, ensure_ascii=False, indent=2)}\n```"
            shutil.rmtree(pasta, ignore_errors=True)
            feitos += 1
            yield {"messages": [{"role": "user", "content": pedido}, {"role": "assistant", "content": resposta}],
                   "formato": {k: v for k, v in fmt.items() if k != "fuso"} | {"fuso": fmt["fuso"][0]}}
    log(f"[treino] {feitos} exemplo(s); {descartados} formato(s) descartado(s) na conferência")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--semente", type=int, default=2026)
    ap.add_argument("--saida", default="treino/fichas.jsonl")
    a = ap.parse_args(argv)
    destino = Path(a.saida)
    destino.parent.mkdir(parents=True, exist_ok=True)
    with open(destino, "w", encoding="utf-8") as f:
        for ex in exemplos(a.n, a.semente):
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    print(f"{a.n} exemplos em {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
