"""Sorteia arquivos de registradores no GitHub para testar o agente de aparelho novo, sem que ninguém escolha nem olhe.

    python scripts/sortear_ineditos.py --n 15 --semente 20261224 --saida /tmp/leva3 --lista benchmarks/ineditos/terceira_medida.json

Cada busca junta duas palavras de medida, da mesma língua, um horário (como 14:30) e uma extensão, tirados por sorteio, e o arquivo também é tirado por sorteio entre
os resultados. O horário está ali porque, sem ele, a busca só traz dicionários de dados e textos sobre o assunto. Um arquivo serve se passa nas contas
de `serve`, que não olham como ele está escrito. Só vale depois de congelar o agente: o commit dele vai na lista, e o programa não roda
com mudanças por gravar em geracao_netcdf/.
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

# as duas palavras de uma busca são da mesma língua; o inglês sai mais vezes, como nos arquivos
PALAVRAS = {
    "en": ["temperature", "humidity", "pressure", "wind speed", "wind direction", "rain", "precipitation", "solar radiation", "dew point", "soil moisture", "PM2.5", "PM10", "CO2", "ozone", "NO2",
           "battery voltage", "water level", "discharge", "turbidity", "conductivity", "dissolved oxygen", "irradiance", "light intensity", "noise level", "gust", "evapotranspiration", "leaf wetness",
           "black carbon", "particle concentration", "heat flux", "snow depth", "water temperature", "barometric pressure", "visibility", "PAR"],
    "pt": ["temperatura", "umidade", "chuva", "vento", "pressão", "radiação", "precipitação", "orvalho"], "es": ["temperatura", "humedad", "lluvia", "viento", "presión", "radiación", "precipitación", "rocío"],
    "de": ["Temperatur", "Luftfeuchtigkeit", "Luftdruck", "Niederschlag", "Windgeschwindigkeit", "Windrichtung", "Taupunkt"], "fr": ["température", "humidité", "pression", "pluie", "vent", "précipitations"]}
LINGUAS = ["en"] * 6 + ["pt", "es", "de", "fr"]
# o radical de uma medida, em qualquer das línguas: um dos primeiros 50 e poucos campos do arquivo tem de falar de alguma
MEDIDA = re.compile(r"(?i)temp|hum|umid|feucht|press?|druck|baro|wind|vent|vient|rain|chuva|lluvi|plui|regen|niederschl|precip|pr[ée]cip|radia|solar|irrad|dew|orvalho|roc[ií]o|soil|solo|moist|pm ?_?\d|co2|o3|ozon|no2|volt|"
                    r"level|n[ií]vel|discharge|flow|turbid|conduct|oxyg|light|lux|noise|gust|evapo|wet|carbon|partic|heat|flux|snow|visib|par\b|tair|wspd|wdir")
EXTENSOES = ["csv", "csv", "csv", "txt", "txt", "dat", "tsv"]
MENOR, MAIOR = 6_000, 6_000_000
HORA = re.compile(rb"(?<!\d)\d{1,2}[:h]\d{2}(?!\d)")


def serve(corpo: bytes) -> str:
    """'' se o arquivo serve, ou por que não. São contas que não olham como ele está escrito: o tamanho, se é quase só número, se as linhas têm hora e se
    o começo fala de alguma medida."""
    if not MENOR < len(corpo) < MAIOR:
        return "tamanho"
    if b"\0" in corpo[:4000]:
        return "binário"
    linhas = [x for x in re.split(rb"[\r\n]+", corpo) if x.strip()]
    if len(linhas) < 60:
        return "menos de 60 linhas"
    amostra = linhas[50:2050]
    if len(re.findall(rb"[\d.,;:+\-/|\s]", b"\n".join(amostra))) < 0.7 * sum(len(x) + 1 for x in amostra):
        return "tem mais texto que número"
    if sum(bool(HORA.search(x)) for x in amostra) < 0.5 * len(amostra):
        return "poucas linhas com hora"
    return "" if MEDIDA.search(b"\n".join(linhas[:50]).decode("utf-8", "replace")[:20000]) else "não fala de nenhuma medida"


def buscar(consulta: str, pausa: float) -> list[dict]:
    r = None
    for _ in range(3):
        try:
            r = requests.get("https://api.github.com/search/code", params={"q": consulta, "per_page": 100}, headers={"Accept": "application/vnd.github+json"}, timeout=60)
        except requests.RequestException:
            time.sleep(30)
            continue
        time.sleep(pausa)
        if r.ok:
            return r.json().get("items", [])
        if r.status_code >= 500:                      # a busca deles caiu nesta consulta: fica para a próxima
            break
        time.sleep(30)                                # o limite de buscas por minuto
    print(f"  sem resposta ({r.status_code if r is not None else 'sem conexão'}) para {consulta}", flush=True)
    return []


def baixar(url: str) -> tuple[bytes, str]:
    """(o arquivo, por que não serve). O começo diz quase sempre: não baixa 6 MB para jogar fora."""
    try:
        with requests.get(url, timeout=60, stream=True) as r:
            if not r.ok:
                return b"", f"http {r.status_code}"
            corpo = b""
            for pedaco in r.iter_content(65536):
                primeiro = not corpo
                corpo += pedaco
                if primeiro and len(corpo) >= 65536 and (motivo := serve(corpo)):
                    return b"", motivo
                if len(corpo) > MAIOR:
                    break
    except requests.RequestException as e:
        return b"", type(e).__name__
    return corpo, serve(corpo)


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
    usados = {"/".join(u.split("/")[3:5]) for g in a.menos for c in json.loads(Path(g).read_text(encoding="utf-8"))["casos"] for u in c["arquivos"] if u.startswith("https://raw.")}
    vistos, sairam, tentados = set(), [], []
    while len(sairam) < a.n and len(tentados) < 40 * a.n:
        horario = f"{sorteio.randrange(24):02d}:{sorteio.choice(('00', '05', '10', '15', '20', '30', '45', '50'))}"
        partes = [*sorteio.sample(PALAVRAS[sorteio.choice(LINGUAS)], 2), horario]
        consulta = " ".join(p if p.isalnum() else f'"{p}"' for p in partes) + f" extension:{sorteio.choice(EXTENSOES)}"
        itens = buscar(consulta, a.pausa)
        sorteio.shuffle(itens)
        for it in itens[:15]:
            repo = it["repository"]["full_name"]
            url = it["html_url"].replace("https://github.com/", "https://raw.githubusercontent.com/", 1).replace("/blob/", "/", 1)
            if repo in usados:
                continue
            corpo, motivo = baixar(url)
            motivo = motivo or ("igual a outro" if cabeca(corpo) in vistos else "")
            tentados.append({"busca": consulta, "url": url, "fora_porque": motivo})
            if motivo:
                continue
            usados.add(repo)
            vistos.add(cabeca(corpo))
            nome = f"s{len(sairam) + 1:02d}"
            destino = saida / nome / re.sub(r"[^\w.\- ]", "_", urllib.parse.unquote(url.rsplit("/", 1)[-1]))
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(corpo)
            sairam.append({"id": nome, "busca": consulta, "url": url, "bytes": len(corpo), "sha256": hashlib.sha256(corpo).hexdigest()})
            print(f"{nome}: {len(corpo)} bytes, da busca {consulta} ({len(tentados)} olhados)", flush=True)
            break
    lista = {"agente": git("rev-parse", "HEAD"), "semente": a.semente, "criterios": serve.__doc__, "arquivos": sairam,
             "descartados": {m: sum(t["fora_porque"] == m for t in tentados) for m in sorted({t["fora_porque"] for t in tentados} - {""})}}
    Path(a.lista).write_text(json.dumps(lista, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(sairam)} arquivos; descartados: {lista['descartados']}")


if __name__ == "__main__":
    main()
