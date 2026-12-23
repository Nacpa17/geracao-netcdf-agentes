"""Refaz, sem GPU, as respostas que os modelos deram no SDumont2nd: a mesma ficha, com o agente de hoje.

Lê o `tentativas.tar.gz` de uma rodada e refaz cada formato duas vezes: com o modelo sozinho (tem
de dar o resultado gravado no SDumont) e com o agente completo (correção pela física, descrição
lida por regras, anti-repetição). A partir da 2ª tentativa, a resposta gravada foi dada a um
retorno que pode não ser o de hoje: por isso a tabela separa o que passou na 1ª.

    python scripts/refazer_respostas.py benchmarks/results/sdumont_treino_2026-12-20
"""
from __future__ import annotations

import argparse
import json
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from geracao_netcdf import bench  # noqa: E402


def extrair(pacote: Path, destino: Path) -> dict[tuple[str, str], Path]:
    """Só os `resposta_N.md` das rodadas com pontos de controle: {(modelo, conjunto): pasta}."""
    achadas: dict[tuple[str, str], Path] = {}
    with tarfile.open(pacote) as tar:
        for m in tar:
            partes = PurePosixPath(m.name).parts
            if not (m.isfile() and len(partes) >= 4 and partes[-1].startswith("resposta_") and partes[-3] == "agente"
                    and partes[-4].endswith("_com_controle")):
                continue
            modelo, conjunto = partes[-4].removesuffix("_com_controle").rsplit("_", 1)
            pasta = destino / modelo / conjunto
            (pasta / partes[-2]).mkdir(parents=True, exist_ok=True)
            (pasta / partes[-2] / partes[-1]).write_bytes(tar.extractfile(m).read())
            achadas[modelo, conjunto] = pasta
    return achadas


def refazer(pasta: Path, log=print) -> list[dict]:
    linhas = []
    with tempfile.TemporaryDirectory(prefix="respostas_") as tmp:
        for (modelo, conjunto), respostas in sorted(extrair(pasta / "tentativas.tar.gz", Path(tmp) / "r").items()):
            gravado = json.loads((pasta / f"{modelo}_{conjunto}_com_controle" / "resumo.json").read_text(encoding="utf-8"))
            for completo, controle in ((False, True), (True, True), (True, False)):
                r = bench.rodar(f"roteiro:{respostas}", "ficha", conjunto=conjunto, controle=controle, max_iteracoes=3,
                                pasta=Path(tmp) / f"{modelo}_{conjunto}_{completo}_{controle}", agente_completo=completo,
                                log=lambda *a: None)
                linha = {"modelo": modelo, "conjunto": conjunto, "pontos_de_controle": controle,
                         "agente_completo": completo, "corretas": r["corretas"], "total": len(r["linhas"]),
                         "na_1a_tentativa": sum(x["correto"] and x["iteracoes"] == 1 for x in r["linhas"]),
                         "corrigidos_pela_fisica": [x["variante"] for x in r["linhas"] if x["corrigida_pela_fisica"]],
                         "errados": {x["variante"]: x["etapa_final"] for x in r["linhas"] if not x["correto"]}}
                if not completo:
                    linha["corretas_no_sdumont"] = gravado["corretas"]
                linhas.append(linha)
                log(f"{modelo:14s} {conjunto:10s} {'agente completo' if completo else 'só o modelo':15s} "
                    f"{'com' if controle else 'sem'} controle: {linha['corretas']}/{linha['total']}"
                    + (f" (no SDumont: {gravado['corretas']})" if not completo else ""))
    return linhas


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pasta", help="pasta da rodada, com o tentativas.tar.gz")
    ap.add_argument("--saida", help="padrão: refeito.json, na própria pasta")
    a = ap.parse_args(argv)
    linhas = refazer(Path(a.pasta))
    saida = Path(a.saida or Path(a.pasta) / "refeito.json")
    saida.write_text(json.dumps(linhas, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    diferentes = [x for x in linhas if x.get("corretas_no_sdumont", x["corretas"]) != x["corretas"]]
    print(f"Gravado em {saida}." + (f" ATENÇÃO: {len(diferentes)} rodada(s) não deram o resultado do SDumont."
                                    if diferentes else " Só com o modelo, tudo igual ao SDumont."))
    return 1 if diferentes else 0


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
