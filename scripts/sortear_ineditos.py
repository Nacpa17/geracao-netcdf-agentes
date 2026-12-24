"""Sorteia arquivos de registradores no GitHub para testar o agente de aparelho novo, sem que ninguém escolha nem olhe.

    python scripts/sortear_ineditos.py --n 15 --semente 20261224 --saida /tmp/leva3 --lista benchmarks/ineditos/terceira_medida.json

Cada busca junta duas palavras de medida e uma extensão, tiradas por sorteio, e o arquivo também é tirado por sorteio entre os resultados. Um arquivo
serve se passa nas contas de `serve`, que não olham o que ele mede nem como está escrito. Só vale depois de congelar o agente: o commit dele vai na
lista, e o programa não roda com mudanças por gravar em geracao_netcdf/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import requests

PALAVRAS = ["temperature", "humidity", "pressure", "wind speed", "wind direction", "rain", "precipitation", "solar radiation", "dew point", "soil moisture", "PM2.5", "PM10", "CO2", "ozone", "NO2",
            "battery voltage", "water level", "discharge", "turbidity", "conductivity", "dissolved oxygen", "irradiance", "light intensity", "noise level", "gust", "evapotranspiration", "leaf wetness",
            "black carbon", "particle concentration", "heat flux", "snow depth", "water temperature", "barometric pressure", "visibility", "PAR",
            "Temperatur", "Luftfeuchtigkeit", "Luftdruck", "temperatura", "umidade", "humedad", "viento", "chuva", "lluvia", "précipitations", "humidité", "pression", "pressão", "presión", "radiação"]
EXTENSOES = ["csv", "csv", "csv", "txt", "txt", "dat", "tsv"]
MENOR, MAIOR = 6_000, 6_000_000
HORA = re.compile(rb"(?<!\d)\d{1,2}[:h]\d{2}(?!\d)")


def serve(corpo: bytes) -> str:
    """'' se o arquivo serve, ou por que não. São as contas de um registrador: linhas, algarismos e horas, e nada do que ele mede."""
    if not MENOR < len(corpo) < MAIOR:
        return "tamanho"
    if b"\0" in corpo[:4000]:
        return "binário"
    linhas = [x for x in re.split(rb"[\r\n]+", corpo) if x.strip()]
    if len(linhas) < 60:
        return "menos de 60 linhas"
    amostra = b"".join(linhas[:2000])
    if len(re.findall(rb"\d", amostra)) < 0.25 * len(amostra):
        return "poucos algarismos"
    com_hora = sum(bool(HORA.search(x)) for x in linhas[:2000])
    return "" if com_hora >= 0.5 * min(len(linhas), 2000) else "poucas linhas com hora"


def buscar(consulta: str, pausa: float) -> list[dict]:
    for _ in range(3):
        r = requests.get("https://api.github.com/search/code", params={"q": consulta, "per_page": 100}, headers={"Accept": "application/vnd.github+json"}, timeout=60)
        time.sleep(pausa)
        if r.ok:
            return r.json().get("items", [])
        time.sleep(30)                                # o limite de buscas por minuto
    raise SystemExit(f"a busca do GitHub não respondeu: {r.status_code} {r.text[:200]}")


def cabeca(corpo: bytes) -> str:
    """As primeiras linhas sem os algarismos: dois arquivos do mesmo registrador têm a mesma."""
    return hashlib.sha256(re.sub(rb"\d+", b"0", b"\n".join(corpo.splitlines()[:3]))).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=15)
    ap.add_argument("--semente", type=int, required=True)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--lista", required=True)
    ap.add_argument("--menos", nargs="*", default=[], help="gabaritos cujos arquivos já foram usados")
    ap.add_argument("--pausa", type=float, default=7.0)
    a = ap.parse_args()
    git = lambda *x: subprocess.run(["git", *x], capture_output=True, text=True, check=True).stdout.strip()
    if git("status", "--porcelain", "geracao_netcdf"):
        sys.exit("há mudanças por gravar em geracao_netcdf/: congele o agente antes de sortear")
    sorteio, saida = random.Random(a.semente), Path(a.saida)
    usados = {u.split("/")[4] + "/" + u.split("/")[3] for g in a.menos for c in json.loads(Path(g).read_text(encoding="utf-8"))["casos"] for u in c["arquivos"] if u.startswith("https://raw.")}
    vistos, sairam, tentados = set(), [], []
    while len(sairam) < a.n and len(tentados) < 12 * a.n:
        duas = sorteio.sample(PALAVRAS, 2)
        consulta = " ".join(f'"{p}"' if " " in p or "." in p else p for p in duas) + f" extension:{sorteio.choice(EXTENSOES)}"
        itens = buscar(consulta, a.pausa)
        sorteio.shuffle(itens)
        for it in itens[:8]:
            repo = it["repository"]["full_name"]
            url = it["html_url"].replace("https://github.com/", "https://raw.githubusercontent.com/", 1).replace("/blob/", "/", 1)
            if repo in usados:
                continue
            try:
                r = requests.get(url, timeout=60)
            except requests.RequestException:
                continue
            motivo = f"http {r.status_code}" if not r.ok else serve(r.content) or ("igual a outro" if cabeca(r.content) in vistos else "")
            tentados.append({"busca": consulta, "url": url, "fora_porque": motivo})
            if motivo:
                continue
            usados.add(repo)
            vistos.add(cabeca(r.content))
            nome = f"s{len(sairam) + 1:02d}"
            destino = saida / nome / re.sub(r"[^\w.\- ]", "_", urllib.parse.unquote(url.rsplit("/", 1)[-1]))
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(r.content)
            sairam.append({"id": nome, "busca": consulta, "url": url, "bytes": len(r.content), "sha256": hashlib.sha256(r.content).hexdigest()})
            print(f"{nome}: {len(r.content)} bytes, da busca {consulta}", flush=True)
            break
    lista = {"agente": git("rev-parse", "HEAD"), "semente": a.semente, "criterios": serve.__doc__, "arquivos": sairam,
             "descartados": {m: sum(t["fora_porque"] == m for t in tentados) for m in sorted({t["fora_porque"] for t in tentados} - {""})}}
    Path(a.lista).write_text(json.dumps(lista, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(sairam)} arquivos; descartados: {lista['descartados']}")


if __name__ == "__main__":
    main()
