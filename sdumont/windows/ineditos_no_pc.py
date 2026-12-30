"""O agente de aparelho novo com um modelo do Ollama, nos arquivos que ninguém tinha dado a ele (usado pelo 13-aparelhos-ineditos-no-pc.cmd).

Roda os cinco gabaritos de benchmarks/ineditos com a descrição de cada aparelho, uma vez sem modelo e outra com ele, e mostra o que o modelo mudou.
Baixa os arquivos sozinho, uns 16 MB, na primeira vez. O resultado fica em resultados\\pc\\<data>_ineditos_<modelo>.json.

    python ineditos_no_pc.py [--modelo qwen2.5-coder:7b] [--url http://localhost:11434/v1] [--casos ae31 hobo]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

from testar_no_pc import Registro, conferir_ollama, descrever_pc, manter_acordado  # noqa: E402

GABARITOS = ("gabarito.json", "gabarito_2.json", "gabarito_3.json", "gabarito_4.json", "gabarito_5.json")


def rodar(gabarito: Path, pasta: Path, casos: list[str], llm: str | None, log) -> list[dict]:
    comando = [sys.executable, str(AQUI / "avaliar_ineditos.py"), "--gabarito", str(gabarito), "--dados", str(pasta / "dados" / gabarito.stem),
               "--saida", str(pasta / ("com_modelo" if llm else "sem_modelo") / gabarito.stem), "--so-com-descricao", *(["--casos", *casos] if casos else []), *(["--llm", llm] if llm else [])]
    with subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as p:
        for linha in p.stdout:
            log("  " + " | ".join(linha.rstrip().split(" | ")[:3]))
    arquivo = pasta / ("com_modelo" if llm else "sem_modelo") / gabarito.stem / "resultados.json"
    return json.loads(arquivo.read_text(encoding="utf-8")) if arquivo.exists() else []


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modelo", default="qwen2.5-coder:7b")
    ap.add_argument("--url", default="http://localhost:11434/v1")
    ap.add_argument("--casos", nargs="*", default=[])
    ap.add_argument("--saida", default=str(AQUI / "resultados" / "pc"))
    a = ap.parse_args()
    pasta = Path(a.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    nome = f"{datetime.now():%Y-%m-%d_%Hh%M}_ineditos_{a.modelo.replace(':', '-')}"
    log, t0 = Registro(pasta / f"{nome}.log"), time.time()
    manter_acordado()
    try:
        from importlib.metadata import version
        log(f"aparelhos inéditos, {a.modelo} no Ollama, geracao-netcdf {version('geracao-netcdf')}")
        log(f"PC: {descrever_pc()}")
        if not conferir_ollama(a.url, a.modelo, log):
            return 2
        trabalho, fora = pasta / "ineditos", {}
        for quem, llm in (("sem modelo", None), ("com o modelo", f"openai:{a.modelo}@{a.url}")):
            log(f"{quem}:")
            fora[quem] = [{**x, "caso": f"{g.removesuffix('.json')}/{x['caso']}"} for g in GABARITOS if (AQUI / "ineditos" / g).exists() for x in rodar(AQUI / "ineditos" / g, trabalho, a.casos, llm, log)]
        (pasta / f"{nome}.json").write_text(json.dumps({"llm": a.modelo, "onde": "PC, Ollama", **fora}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        for quem, xs in fora.items():
            log(f"{quem}: " + ", ".join(f"{n} {r}" for r, n in Counter(x["resultado"] for x in xs).most_common()))
        antes = {x["caso"]: x["resultado"] for x in fora["sem modelo"]}
        mudou = [f"{x['caso']}: {antes.get(x['caso'])} -> {x['resultado']}" for x in fora["com o modelo"] if antes.get(x["caso"]) != x["resultado"]]
        log("o modelo mudou: " + ("; ".join(mudou) if mudou else "nada"))
        log(f"{(time.time() - t0) / 60:.0f} min. Resultado em {pasta / nome}.json")
        return 0
    except Exception:                                 # noqa: BLE001 - a janela tem de mostrar o que houve
        log("ERRO:")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
