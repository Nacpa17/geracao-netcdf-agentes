"""O que se lê do horário em descrições escritas de muitos jeitos: só com as regras, ou com um modelo.

Cada frase de `benchmarks/geracao/descricoes.json` traz a resposta certa (fuso, início ou fim do
intervalo, ordem do dia e do mês), e null onde ela não diz ou não se decide. Ler errado é o que não
pode acontecer; não ler é aceitável, porque o relatório avisa e o modelo ou a pessoa completa.

São 232 frases em seis provas, cada uma escrita antes de ajustar as regras com ela; a 6ª foi feita
para derrubá-las. A primeira leitura de cada uma está em docs/ficha.md.

    python scripts/avaliar_descricoes.py
    python scripts/avaliar_descricoes.py --llm openai:ficha-7b@http://localhost:11434/v1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from geracao_netcdf import agente_ficha as A, descricao as DE, ficha as F  # noqa: E402
from geracao_netcdf.sintetico import constantes_rd80, escrever_variante, simular_minutos  # noqa: E402

FRASES = RAIZ / "benchmarks" / "geracao" / "descricoes.json"


def igual(campo: str, lido, certo) -> bool:
    if campo == "fuso" and lido and certo:             # UTC-4 e Manaus são o mesmo relógio
        return DE._deslocamento(str(lido)) == DE._deslocamento(certo)
    return lido == certo


def avaliar_regras(frases: list[dict]) -> dict:
    c = {"certos": 0, "não lidos": 0, "errados": 0}
    erros, por_prova = [], {}
    for f in frases:
        dito = DE.ler(f["texto"])
        for campo in ("fuso", "marca", "ordem"):
            lido, certo = dito.get(campo), f[campo]
            nota = "certos" if igual(campo, lido, certo) else "não lidos" if lido is None else "errados"
            if certo is not None or lido is not None:
                c[nota] += 1
                conta = por_prova.setdefault(str(f.get("prova", 1)), {"certos": 0, "não lidos": 0, "errados": 0})
                conta[nota] += 1
            if nota != "certos":
                erros.append({"texto": f["texto"], "campo": campo, "certo": certo, "lido": lido, "nota": nota})
    return {**c, "por_prova": por_prova, "sem_decidir_quando_nao_da": sum(not any(f[k] for k in ("fuso", "marca", "ordem")) and not DE.ler(f["texto"])
                                                  for f in frases), "falhas": erros}


def avaliar_modelo(frases: list[dict], llm: str, pasta: Path) -> dict:
    """O modelo recebe o pedido de sempre, com um arquivo do RD-80 já lido certo, e muda só o horário."""
    from geracao_netcdf.llm import criar_cliente
    cliente, rec = criar_cliente(llm), F.receita("rd80", constantes_rd80())
    arqs = escrever_variante("original", simular_minutos(n_minutos=240), pasta, 1440)
    c, erros = {"certos": 0, "não lidos": 0, "errados": 0}, []
    from geracao_netcdf import deteccao as D
    proposta, notas = D.propor_ficha(arqs, rec)
    for f in frases:
        if f["fuso"] is None and f["marca"] is None:
            continue
        resposta = cliente.conversar([{"role": "user", "content": A.montar_pedido(f["texto"], arqs, rec, proposta, notas)}])
        t = (A.mesclar(proposta, A.extrair_json(resposta) or {}).get("leitura") or {}).get("tempo") or {}
        for campo in ("fuso", "marca"):
            if f[campo] is None:
                continue
            certo = igual(campo, t.get(campo), f[campo])
            c["certos" if certo else "errados"] += 1
            if not certo:
                erros.append({"texto": f["texto"], "campo": campo, "certo": f[campo], "lido": t.get(campo)})
    return {**c, "falhas": erros}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--llm", default="nenhum")
    ap.add_argument("--saida", help="grava o resultado em JSON")
    a = ap.parse_args(argv)
    frases = json.loads(FRASES.read_text(encoding="utf-8"))
    if a.llm == "nenhum":
        r = avaliar_regras(frases)
    else:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            r = avaliar_modelo(frases, a.llm, Path(tmp))
    r = {"llm": a.llm, "frases": len(frases), **r}
    print(json.dumps({k: v for k, v in r.items() if k != "falhas"}, ensure_ascii=False))
    for f in r["falhas"]:
        print("  " + json.dumps(f, ensure_ascii=False))
    if a.saida:
        Path(a.saida).write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
