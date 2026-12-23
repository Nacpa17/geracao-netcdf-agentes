"""O que se lê do horário em descrições escritas de muitos jeitos: só com as regras, ou com um modelo.

Cada frase de `benchmarks/geracao/descricoes.json` traz a resposta de uma pessoa que a lê (fuso, início
ou fim do intervalo, ordem do dia e do mês), e null onde ela não diz ou não se decide. Ler errado é o
que não pode acontecer; não ler é aceitável, porque o relatório avisa.

São 399 frases em dez provas, cada uma escrita antes de ajustar o código com ela. A 6ª foi feita para
derrubar as regras; a 8ª tem frases da documentação de outras redes (o campo "fonte" diz qual). A
primeira leitura de cada uma está em docs/ficha.md.

Com um modelo, saem três notas: a dele sozinho na pergunta curta (`geracao_netcdf.pergunta`), a do
agente (as regras e, onde elas não leem, o modelo) e a dos avisos: quantas vezes os dois discordam, e
em quantos erros do agente houve aviso.

    python scripts/avaliar_descricoes.py
    python scripts/avaliar_descricoes.py --llm openai:ficha-7b@http://localhost:11434/v1 --saida r.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if (RAIZ / "geracao_netcdf").is_dir():                # no repositório; na pasta do PC, vale o pacote instalado
    sys.path.insert(0, str(RAIZ))

from geracao_netcdf import descricao as DE, pergunta as PE  # noqa: E402

FRASES = next((p for p in (RAIZ / "benchmarks" / "geracao" / "descricoes.json", Path(__file__).with_name("descricoes.json"))
               if p.exists()), RAIZ / "benchmarks" / "geracao" / "descricoes.json")


class Placar:
    """Conta certos, não lidos e errados, no total e por prova. Ler o que a frase não diz é errar."""

    def __init__(self):
        self.total = dict.fromkeys(("certos", "não lidos", "errados"), 0)
        self.por_prova: dict[str, dict[str, int]] = {}
        self.falhas: list[dict] = []

    def somar(self, frase: dict, dito: dict, **extra) -> None:
        for campo in PE.CAMPOS:
            lido, certo = dito.get(campo), frase[campo]
            if lido is None and certo is None:
                continue
            nota = "certos" if PE.iguais(campo, lido, certo) else "não lidos" if lido is None else "errados"
            prova = self.por_prova.setdefault(str(frase.get("prova", 1)), dict.fromkeys(self.total, 0))
            self.total[nota] += 1
            prova[nota] += 1
            if nota != "certos":
                self.falhas.append({"texto": frase["texto"], "campo": campo, "certo": certo, "lido": lido, "nota": nota, **extra})

    def resumo(self) -> dict:
        return {**self.total, "por_prova": self.por_prova}


def avaliar_regras(frases: list[dict]) -> dict:
    p = Placar()
    for f in frases:
        p.somar(f, DE.ler(f["texto"]))
    return {**p.resumo(), "sem_decidir_quando_nao_da": sum(
        not any(f[k] for k in PE.CAMPOS) and not DE.ler(f["texto"]) for f in frases), "falhas": p.falhas}


def avaliar_modelo(frases: list[dict], cliente, log=print) -> dict:
    """O modelo sozinho e o agente (regras primeiro, modelo onde elas não leem)."""
    so, agente = Placar(), Placar()
    respostas, discordam, erros_avisados, segundos, recusadas = [], 0, 0, 0.0, 0
    for i, f in enumerate(frases, start=1):
        t0 = time.time()
        lido = PE.perguntar(cliente, f["texto"])
        segundos += time.time() - t0
        recusadas += len(lido.problemas)
        so.somar(f, lido.dito)
        regras = DE.ler(f["texto"])
        dito, avisos = PE.juntar(regras, lido)
        conflitos = [a for a in avisos if "valeram as regras" in a]
        discordam += len(conflitos)
        antes = agente.total["errados"]
        agente.somar(f, dito, avisos=avisos)
        erros_avisados += min(agente.total["errados"] - antes, len(avisos))
        respostas.append({"texto": f["texto"], "respostas": lido.respostas, "lido": lido.dito, "trechos": lido.trechos,
                          "problemas": lido.problemas})
        if i % 50 == 0:
            log(f"{i}/{len(frases)} frases, {segundos / i:.1f} s cada; o modelo: {so.total}")
    return {"modelo_sozinho": so.resumo(), "agente": agente.resumo(), "regras_e_modelo_discordam": discordam,
            "erros_do_agente_com_aviso": erros_avisados, "respostas_recusadas": recusadas,
            "segundos_por_frase": round(segundos / max(1, len(frases)), 2),
            "falhas_do_agente": agente.falhas, "falhas_do_modelo": so.falhas, "respostas": respostas}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--llm", default="nenhum")
    ap.add_argument("--saida", help="grava o resultado em JSON")
    ap.add_argument("--provas", help="só estas provas, ex.: 4,5,6")
    a = ap.parse_args(argv)
    frases = json.loads(FRASES.read_text(encoding="utf-8"))
    if a.provas:
        frases = [f for f in frases if str(f["prova"]) in a.provas.split(",")]
    if a.llm == "nenhum":
        r = avaliar_regras(frases)
    else:
        from geracao_netcdf.llm import criar_cliente
        r = avaliar_modelo(frases, criar_cliente(a.llm))
    r = {"llm": a.llm, "frases": len(frases), **r}
    if a.saida:                                       # antes de escrever na tela: um "| head" não perde o resultado
        Path(a.saida).parent.mkdir(parents=True, exist_ok=True)
        Path(a.saida).write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in r.items() if not isinstance(v, list)}, ensure_ascii=False))
    for f in r.get("falhas") or r["falhas_do_agente"]:
        print("  " + json.dumps(f, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
