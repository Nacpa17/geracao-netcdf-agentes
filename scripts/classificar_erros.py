"""Classifica o erro de cada tentativa que falhou numa grade do benchmark.

Lê os retorno_N.md que o agente grava em <rodada>/agente/<formato>/ e, para cada tentativa,
anota a etapa em que parou, a exceção e se o erro vem de uma API que o pandas 3 removeu
(o idioma que os modelos aprenderam com o pandas 2).

    python scripts/classificar_erros.py benchmarks/results/sdumont_2026-12-02 --csv erros.csv
"""
from __future__ import annotations

import argparse
import collections
import csv
import re
from pathlib import Path

# APIs que o pandas 3.0 removeu, pela mensagem de erro que aparecem
PANDAS3 = [
    ("parse_dates juntando colunas (dicionário ou lista de listas)",
     r"Only booleans and lists are accepted for the 'parse_dates'"
     r"|validate_parse_dates_presence[\s\S]*list indices must be integers"),
    ("date_parser ou infer_datetime_format", r"date_parser|infer_datetime_format|keep_date_col"),
    ("apelido de frequência removido", r"Invalid frequency|is not supported as period frequency"),
]


def etapa(cabeca: str) -> str:
    c = cabeca.lower()
    if "ao rodar o plug-in" in c:
        return "execucao"
    if "ponto" in c or "controle" in c:
        return "controle"
    if "estátic" in c or "proibid" in c or "import" in c:
        return "estatico"
    return "outra"


def classificar(raiz: Path) -> list[dict]:
    linhas = []
    for rel in sorted(raiz.glob("*/agente/*/relatorio.json")):
        rodada, formato = rel.parent.parent.parent.name, rel.parent.name
        for ret in sorted(rel.parent.glob("retorno_*.md"), key=lambda p: int(p.stem.split("_")[1])):
            texto = ret.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"A tentativa \d+ falhou: (.*)", texto)
            cabeca = m.group(1) if m else (texto.splitlines() or [""])[0]
            excecao = ""
            bloco = re.findall(r"```text\n(.*?)```", texto, re.S)
            if bloco:
                for l in reversed(bloco[0].strip().splitlines()):
                    if re.match(r"^[A-Za-z_][\w.]*(Error|Exception)\b", l.strip()):
                        excecao = l.strip()
                        break
            linhas.append({
                "rodada": rodada,
                "modo": "do_zero" if "do_zero" in rodada else "com_exemplo",
                "formato": formato,
                "tentativa": int(ret.stem.split("_")[1]),
                "etapa": etapa(cabeca),
                "excecao": excecao,
                "pandas3": next((nome for nome, rx in PANDAS3 if re.search(rx, texto)), ""),
            })
    return linhas


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("grade", type=Path, help="pasta da grade (com as rodadas dentro)")
    ap.add_argument("--csv", type=Path, help="grava uma linha por tentativa que falhou")
    a = ap.parse_args()
    linhas = classificar(a.grade)
    if a.csv:
        with a.csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(linhas[0]) if linhas else ["rodada"])
            w.writeheader()
            w.writerows(linhas)
    for modo in ("com_exemplo", "do_zero"):
        sub = [l for l in linhas if l["modo"] == modo]
        if not sub:
            continue
        p3 = [l for l in sub if l["pandas3"]]
        print(f"\n{modo}: {len(sub)} tentativas falharam")
        print("  etapa:", dict(collections.Counter(l["etapa"] for l in sub).most_common()))
        print(f"  APIs removidas no pandas 3: {len(p3)} ({100 * len(p3) / len(sub):.0f}%)",
              dict(collections.Counter(l["pandas3"] for l in p3).most_common()))
        for rodada in sorted({l["rodada"] for l in sub}):
            r = [l for l in sub if l["rodada"] == rodada]
            n3 = sum(1 for l in r if l["pandas3"])
            print(f"    {rodada}: {n3} de {len(r)} ({100 * n3 / len(r):.0f}%)")
        print("  mensagens mais comuns:")
        for msg, c in collections.Counter(l["excecao"][:110] for l in sub if l["excecao"]).most_common(8):
            print(f"    {c:3d}  {msg}")


if __name__ == "__main__":
    main()
