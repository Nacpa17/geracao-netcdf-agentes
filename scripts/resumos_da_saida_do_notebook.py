"""Recupera os resumos do benchmark a partir da saída em texto do notebook do Colab.

Para quando o ambiente de execução acaba antes de a célula de resultados rodar: a saída
da célula das rodadas (copiada da página) tem, para cada formato, as linhas das tentativas
e o resultado. Uso:

    python scripts/resumos_da_saida_do_notebook.py saida_celula3.txt benchmarks/results/<pasta> \
        [plugins_md5.txt]

Grava um resumo.json por rodada, no formato do geracao_netcdf.bench, mas sem os detalhes
da avaliação (quais variáveis diferem), que só existem no ambiente de execução. O
terceiro argumento, opcional, lista o início do md5 de cada plugin_N.py ("<7B|14B>_<modo>
<variante> h1 h2 ..."); com ele, cada formato ganha "repeticoes" (tentativas com o mesmo
código de uma anterior), que o agente antigo não registrava. Rodadas
interrompidas entram só com os formatos que terminaram (campo "completa": false). Desde a
versão 1.2.0, o notebook imprime o resumo.json de cada rodada (linha RESUMO_JSON), e este
script só é necessário para as rodadas de 28/11/2026.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RODADA = re.compile(r"^>> python -m geracao_netcdf\.bench --llm (\S+) --modo (\S+) "
                    r"--max-iteracoes (\d+) --saida (\S+)")
TENTATIVA = re.compile(r"^\[rd80_(\w+)\] tentativa (\d+): (\w+)(?: \((\d+) problema\(s\)\))?"
                       r"(?:, repete a (\d+))? \| modelo ([\d.]+) s, execução ([\d.]+) s")
RESULTADO = re.compile(r"^== (\w+): (CORRETO|ERRADO) \((\d+)/(\d+) variáveis, (\d+) tentativa")
TABELA = re.compile(r"^\| (\w+) \| (sim|não) \| (\d+) \| (\w+) \| (\d+/\d+) \| (\d+/\d+) \| ([\d.]+) \|")
N_FORMATOS = 7


def ler_rodadas(texto: str) -> list[dict]:
    rodadas, atual = [], None
    for linha in texto.splitlines():
        if m := RODADA.match(linha):
            atual = {"llm": m[1], "modo": m[2], "max_iteracoes": int(m[3]),
                     "pasta": m[4], "tentativas": {}, "resultados": {}, "tabela": {}}
            rodadas.append(atual)
        elif atual is None:
            continue
        elif m := TENTATIVA.match(linha):
            atual["tentativas"].setdefault(m[1], []).append(
                {"numero": int(m[2]), "etapa": m[3], "problemas": int(m[4] or 0),
                 "repete": int(m[5]) if m[5] else None,
                 "modelo_s": float(m[6]), "execucao_s": float(m[7])})
        elif m := RESULTADO.match(linha):
            atual["resultados"][m[1]] = {"correto": m[2] == "CORRETO",
                                         "variaveis": f"{m[3]}/{m[4]}", "iteracoes": int(m[5])}
        elif m := TABELA.match(linha):
            atual["tabela"][m[1]] = {"etapa_final": m[4], "dias": m[6]}
    return rodadas


def ler_hashes(caminho: Path | None) -> dict[tuple[str, str], list[str]]:
    if caminho is None:
        return {}
    hashes = {}
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        if linha.strip() and not linha.startswith("#"):
            rodada, variante, *hs = linha.split()
            hashes[(rodada, variante)] = hs
    return hashes


def chave_da_rodada(r: dict) -> str:
    tamanho = re.search(r"(\d+(?:\.\d+)?B)", r["llm"])
    return f"{tamanho[1] if tamanho else r['llm']}_{r['modo']}"


def resumo(r: dict, hashes: dict | None = None) -> dict:
    hashes = hashes or {}
    linhas = []
    for v, res in r["resultados"].items():
        tent = r["tentativas"].get(v, [])
        hs = hashes.get((chave_da_rodada(r), v))
        if hs:
            assert len(hs) == len(tent), (v, hs, len(tent))
            for i, t in enumerate(tent):
                t["md5"] = hs[i]
                t["repete"] = next((j + 1 for j in range(i) if hs[j] == hs[i]), None)
        linhas.append({
            "variante": v, "agente_ok": bool(tent) and tent[-1]["etapa"] == "ok",
            "correto": res["correto"], "iteracoes": res["iteracoes"],
            "etapa_final": r["tabela"].get(v, {}).get("etapa_final",
                                                      tent[-1]["etapa"] if tent else "?"),
            "variaveis": res["variaveis"], "dias": r["tabela"].get(v, {}).get("dias"),
            "tempo_modelo_s": round(sum(t["modelo_s"] for t in tent), 1),
            **({"repeticoes": sum(1 for t in tent if t["repete"])} if hs else {}),
            "tentativas": tent})
    n_ok = sum(x["correto"] for x in linhas)
    n = len(linhas)
    return {"llm": r["llm"], "modo": r["modo"], "controle": True, "historico": "ultima",
            "anti_repeticao": False, "max_iteracoes": r["max_iteracoes"], "variantes": n,
            "corretas": n_ok, "taxa_acerto": round(n_ok / n, 3) if n else 0.0,
            "acerto_na_1a": sum(x["correto"] and x["iteracoes"] == 1 for x in linhas),
            "media_iteracoes": round(sum(x["iteracoes"] for x in linhas) / n, 2) if n else 0.0,
            "completa": n == N_FORMATOS,
            "fonte": "transcrito da saída do notebook (sem os detalhes da avaliação)",
            "linhas": linhas}


def main() -> None:
    entrada, destino = Path(sys.argv[1]), Path(sys.argv[2])
    hashes = ler_hashes(Path(sys.argv[3]) if len(sys.argv) > 3 else None)
    for r in ler_rodadas(entrada.read_text(encoding="utf-8")):
        if not r["resultados"]:
            continue
        pasta = destino / Path(r["pasta"]).name
        pasta.mkdir(parents=True, exist_ok=True)
        dados = resumo(r, hashes)
        (pasta / "resumo.json").write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
        print(f"{pasta.name}: {dados['corretas']}/{dados['variantes']}"
              + ("" if dados["completa"] else " (rodada incompleta)"))


if __name__ == "__main__":
    main()
