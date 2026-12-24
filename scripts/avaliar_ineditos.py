"""O agente de aparelho novo em arquivos que ele nunca viu, contra um gabarito escrito antes.

    python scripts/avaliar_ineditos.py --gabarito benchmarks/ineditos/gabarito.json --dados /tmp/ineditos --saida /tmp/ineditos_saida
    python scripts/avaliar_ineditos.py ... --llm openai:qwen2.5-coder:7b@http://localhost:11434/v1

Baixa os arquivos do servidor do grupo ou do endereço de cada um (o que já está em --dados não é baixado de novo), roda cada caso num processo à parte,
sem e com a descrição, e diz o que cada um entregou. O que não se confere pelo gabarito, como a qualidade de uma mensagem,
fica para uma pessoa ler: as mensagens saem inteiras no JSON.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

import requests


def baixar(url: str, destino: Path) -> Path:
    if not destino.exists():
        destino.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(url, timeout=300, headers={"User-Agent": "geracao_netcdf (IC INPE/USP)"})
        r.raise_for_status()
        destino.write_bytes(r.content)
    return destino


def ler(arquivo: Path) -> dict | None:
    return json.loads(arquivo.read_text(encoding="utf-8")) if arquivo.exists() else None


def conta_de(v: dict, ficha: dict) -> str:
    """A conta feita com a coluna, nas palavras do gabarito."""
    if (ficha.get("agregar") or {}).get("eventos"):
        return "soma por minuto"
    return "diferenca" if v.get("acumulada") else v.get("operacao", "valor")


def coluna_certa(quer: dict, v: dict, ficha: dict) -> str:
    """certo, ressalva ou errado, para uma variável entregue: a coluna, a conta e a unidade."""
    coluna = v.get("coluna") or v["expressao"]
    if any(re.search(p, coluna, re.I) for p in quer["certo"]):
        conta = quer["operacao"] == conta_de(v, ficha)
        return "certo" if conta and v["para"] == quer["unidade"] else f"errado ({'unidade' if conta else 'a conta devia ser ' + quer['operacao']})"
    return "ressalva" if any(re.search(p, coluna, re.I) for p in quer["ressalva"]) else "errado (coluna)"


def julgar(caso: dict, rel: dict | None, ficha: dict | None, leitura: dict | None) -> dict:
    """O que dá para dizer sem ler as mensagens."""
    aprovado = bool(rel and rel["aprovado"])
    if caso["esperado"] == "recusar":
        return {"resultado": "errado em silêncio" if aprovado else ("recusou, como devia" if rel else "quebrou"), "variaveis": {}}
    if not aprovado:
        return {"resultado": "recusou" if rel else "quebrou", "variaveis": {}}
    quer = caso["variaveis"]
    dito = {n: coluna_certa(quer[n], v, ficha) if n in quer else f"a mais ({v.get('coluna') or v['expressao']})" for n, v in ficha["variaveis"].items() if n != "tbrg_precip_rate"}
    faltam = [n for n in quer if n not in ficha["variaveis"]]
    tempo = {k: leitura["leitura"]["tempo"].get(k) for k in ("fuso", "marca")}
    certo_o_tempo = all(caso["tempo"].get(k) in (None, tempo[k]) for k in tempo)
    ruim = [n for n, x in dito.items() if x.startswith(("errado", "ressalva"))]
    return {"resultado": "errado em silêncio" if ruim or not certo_o_tempo else ("incompleto" if faltam else "certo"),
            "variaveis": dito, "faltam": faltam, "tempo": tempo, "tempo_certo": certo_o_tempo}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gabarito", default="benchmarks/ineditos/gabarito.json")
    ap.add_argument("--dados", required=True)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--casos", nargs="+")
    ap.add_argument("--so-com-descricao", action="store_true")
    ap.add_argument("--llm")
    a = ap.parse_args()
    g = json.loads(Path(a.gabarito).read_text(encoding="utf-8"))
    fora = []
    for caso in g["casos"]:
        if a.casos and caso["id"] not in a.casos:
            continue
        arquivos = [baixar(x if x.startswith("http") else g["servidor"] + quote(x), Path(a.dados) / caso["id"] / x.rsplit("/", 1)[-1]) for x in caso["arquivos"]]
        for descrito in (True,) if a.so_com_descricao or a.llm else (False, True):
            pasta = Path(a.saida) / caso["id"] / ("com_descricao" if descrito else "sem_descricao")
            comando = [sys.executable, "-m", "geracao_netcdf.aparelho_novo", "--nome", caso["id"], "--entrada", *map(str, arquivos), "--saida", str(pasta)]
            comando += ["--descricao", caso["descricao"]] if descrito else []
            comando += [f"--sitio={caso['sitio']}"] if caso.get("sitio") else []      # onde o aparelho está, quem o usa sempre sabe
            comando += ["--llm", a.llm] if a.llm else []
            antes = time.time()
            try:
                r = subprocess.run(comando, capture_output=True, text=True, timeout=1800)
                saiu, erro = r.returncode, r.stderr.strip().splitlines()[-1:] if r.returncode not in (0, 1) or "Traceback" in r.stderr else []
            except subprocess.TimeoutExpired:
                saiu, erro = None, ["passou de 30 minutos"]
            rel, fichas = ler(pasta / "relatorio.json"), pasta / "aparelho" / caso["id"]
            ficha, leitura = ler(fichas / "ficha_fisica.json"), ler(fichas / "ficha_leitura.json")
            j = julgar(caso, rel, ficha, leitura)
            fora.append({"caso": caso["id"], "esperado": caso["esperado"], "descricao": descrito, **j, "segundos": round(time.time() - antes, 1), "codigo": saiu, "erro": erro,
                         "notas": (rel or {}).get("notas", []), "tentativas": (rel or {}).get("tentativas", [])})
            print(f"{caso['id']:16s} {'com' if descrito else 'sem'} descrição | devia {caso['esperado']:8s} | {j['resultado']}" + (f" | {j['variaveis']} faltam {j['faltam']} {j['tempo']}" if j["variaveis"] else "")
                  + (f" | {erro[0][:160]}" if erro else ""), flush=True)
            Path(a.saida, "resultados.json").write_text(json.dumps(fora, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
