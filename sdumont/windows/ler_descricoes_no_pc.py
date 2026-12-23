"""O que os modelos do Ollama leem nas 399 descrições da prova (usado pelo 12-ler-descricoes-no-pc.cmd).

É a pergunta curta do agente, desde a versão 1.11.0: o modelo só recebe a descrição e responde o fuso,
o início ou fim do intervalo e a ordem da data, com o trecho que os diz. Na placa de vídeo leva uns
15 minutos por modelo. Cada resultado fica em resultados\\pc\\<data>_descricoes_<modelo>.json, com todas
as respostas.

    python ler_descricoes_no_pc.py [--modelo ficha-7b] [--modelo outro] [--url http://localhost:11434/v1] [--so 20]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

from testar_no_pc import Registro, conferir_ollama, descrever_pc, manter_acordado  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modelo", action="append", help="pode repetir (padrão: ficha-7b)")
    ap.add_argument("--url", default="http://localhost:11434/v1")
    ap.add_argument("--so", type=int, default=0, help="só as primeiras N frases (0 = todas)")
    ap.add_argument("--saida", default=str(AQUI / "resultados" / "pc"))
    a = ap.parse_args()
    pasta = Path(a.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    manter_acordado()
    return max(medir(modelo, a.url, a.so, pasta) for modelo in a.modelo or ["ficha-7b"])


def medir(modelo: str, url: str, so: int, pasta: Path) -> int:
    nome = f"{datetime.now():%Y-%m-%d_%Hh%M}_descricoes_{modelo.replace(':', '-')}"
    log = Registro(pasta / f"{nome}.log")
    try:
        from importlib.metadata import version

        from avaliar_descricoes import FRASES, avaliar_modelo
        from geracao_netcdf.llm import criar_cliente
        frases = json.loads(FRASES.read_text(encoding="utf-8"))
        frases = frases[:so] if so else frases
        log(f"{len(frases)} descrições, {modelo} no Ollama, geracao-netcdf {version('geracao-netcdf')}")
        log(f"PC: {descrever_pc()}")
        if not conferir_ollama(url, modelo, log):
            return 2
        t0 = time.time()
        r = avaliar_modelo(frases, criar_cliente(f"openai:{modelo}@{url}", temperatura=0.0), log=log)
        r = {"llm": modelo, "onde": "PC, Ollama", "frases": len(frases), **r}
        (pasta / f"{nome}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        for quem, texto in (("modelo_sozinho", "o modelo sozinho"), ("agente", "o agente (regras e, onde elas não leem, o modelo)")):
            p = r[quem]
            log(f"{texto}: {p['certos']} certas, {p['não lidos']} não lidas, {p['errados']} erradas")
        log(f"{(time.time() - t0) / 60:.0f} min, {r['segundos_por_frase']} s por descrição. Resultado em {pasta / nome}.json")
        return 0
    except Exception:                                 # noqa: BLE001 - a janela tem de mostrar o que houve
        log("ERRO:")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
