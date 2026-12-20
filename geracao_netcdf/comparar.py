"""Junta rodadas do benchmark de geração (modelos e modos diferentes) numa tabela só.

Uso:
    python -m geracao_netcdf.comparar benchmarks/results/modelos_* --saida benchmarks/results/comparacao

Lê o resumo.json de cada pasta e grava <saida>.md e <saida>.csv, com uma linha por
rodada (modelo e modo) e uma coluna por formato de arquivo do benchmark.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def carregar_resumos(caminhos: list[str | Path]) -> list[dict[str, Any]]:
    """Lê os resumo.json das pastas (ou arquivos) indicados; ignora o que não tiver resumo."""
    resumos = []
    for c in caminhos:
        arq = Path(c) / "resumo.json" if Path(c).is_dir() else Path(c)
        if arq.name == "resumo.json" and arq.exists():
            resumos.append(json.loads(arq.read_text(encoding="utf-8")))
    return resumos


def nome_do_modelo(llm: str) -> str:
    """'hf:Qwen/Qwen2.5-Coder-7B-Instruct' -> 'Qwen2.5-Coder-7B-Instruct'; o modelo treinado
    ('hf:modelos/ficha-7b-r2/fundido') leva o nome da pasta dele ('ficha-7b-r2')."""
    tipo, _, nome = llm.partition(":")
    if tipo == "roteiro":
        return "respostas gravadas"
    if not nome:
        return llm
    partes = [p for p in nome.split("@")[0].split("/") if p]
    if len(partes) > 1 and partes[-1] in ("fundido", "lora"):
        return partes[-2]
    return partes[-1]


def rotulo_do_modo(r: dict[str, Any]) -> str:
    """O modo, marcando as rodadas sem anti-repetição (as anteriores à versão 1.2.0 também
    não tinham o campo, nem a anti-repetição)."""
    if str(r["modo"]).startswith("ficha"):        # ficha: não tem anti-repetição
        partes = [r.get("conjunto", "benchmark")]
        if not r.get("controle", True):
            partes.append("sem pontos de controle")
        return f"{r['modo']} ({', '.join(partes)})"
    return r["modo"] + ("" if r.get("anti_repeticao", False) else " (sem anti-repetição)")


def tabela(resumos: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    """Cabeçalho e linhas da comparação, ordenadas por modelo e modo."""
    variantes: list[str] = []
    for r in resumos:
        for x in r["linhas"]:
            if x["variante"] not in variantes:
                variantes.append(x["variante"])
    cab = ["modelo", "modo", "corretas", "na 1ª tentativa", "média de tentativas",
           "respostas repetidas", "tempo do modelo (min)", *variantes]
    linhas = []
    for r in sorted(resumos, key=lambda r: (nome_do_modelo(r["llm"]), rotulo_do_modo(r))):
        por_variante = {x["variante"]: x for x in r["linhas"]}
        minutos = sum(x.get("tempo_modelo_s", 0.0) for x in r["linhas"]) / 60
        celulas = []
        for v in variantes:
            x = por_variante.get(v)
            celulas.append("—" if x is None else
                           f"{'sim' if x['correto'] else 'não'} ({x['iteracoes']})")
        reps = [x["repeticoes"] for x in r["linhas"] if "repeticoes" in x]
        linhas.append([nome_do_modelo(r["llm"]), rotulo_do_modo(r), f"{r['corretas']}/{r['variantes']}",
                       r["acerto_na_1a"], r["media_iteracoes"],
                       sum(reps) if reps else "—", round(minutos, 1), *celulas])
    return cab, linhas


def markdown(cab: list[str], linhas: list[list[Any]]) -> str:
    texto = ["| " + " | ".join(cab) + " |", "|" + "---|" * len(cab)]
    texto += ["| " + " | ".join(str(c) for c in linha) + " |" for linha in linhas]
    nota = ("\nEm cada formato: se o NetCDF saiu igual ao gabarito e, entre parênteses, "
            "quantas tentativas o agente usou.\n")
    return "\n".join(texto) + "\n" + nota


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pastas", nargs="+", help="pastas de rodadas do benchmark (com resumo.json)")
    ap.add_argument("--saida", default="benchmarks/results/comparacao",
                    help="prefixo dos arquivos de saída (.md e .csv)")
    a = ap.parse_args()
    resumos = carregar_resumos(a.pastas)
    if not resumos:
        ap.error("nenhum resumo.json encontrado nas pastas indicadas")
    cab, linhas = tabela(resumos)
    saida = Path(a.saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    md = markdown(cab, linhas)
    saida.with_suffix(".md").write_text(md, encoding="utf-8")
    with saida.with_suffix(".csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([cab, *linhas])
    print(md)


if __name__ == "__main__":
    main()
