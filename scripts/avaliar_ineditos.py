"""O agente de aparelho novo em arquivos que ele nunca viu, contra um gabarito escrito antes.

    python scripts/avaliar_ineditos.py --gabarito benchmarks/ineditos/gabarito.json --dados /tmp/ineditos --saida /tmp/ineditos_saida
    python scripts/avaliar_ineditos.py ... --llm openai:qwen2.5-coder:7b@http://localhost:11434/v1

Baixa os arquivos do servidor do grupo ou do endereço de cada um (o que já está em --dados não é baixado de novo), roda cada caso num processo à parte,
sem e com a descrição, e diz o que cada um entregou. Confere a ficha (a coluna, a conta, a unidade, o fuso) e, onde o gabarito traz pontos, os valores
que estão no NetCDF. O que não se confere pelo gabarito, como a qualidade de uma mensagem, fica para uma pessoa ler: as mensagens saem inteiras no JSON.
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

import numpy as np
import pandas as pd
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


def fonte(v: dict) -> str:
    return v.get("coluna") or v["expressao"]


def valores(pasta: Path, nome: str) -> pd.Series:
    """A variável de todos os NetCDFs, pelo horário."""
    from geracao_netcdf.utils import abrir_nc
    partes = []
    for nc in sorted(pasta.glob("*.nc")):
        with abrir_nc(nc) as ds:
            horas = pd.Timestamp(int(ds["base_time"][...]), unit="s") + pd.to_timedelta(np.asarray(ds["time"][:], dtype=float), unit="s")
            partes.append(pd.Series(np.ma.filled(ds[nome][:].astype(float), np.nan), index=horas))
    return pd.concat(partes) if partes else pd.Series(dtype=float)


def conferir_ponto(ponto: dict, ficha: dict, leitura: dict, pasta: Path) -> str | None:
    """O que há de errado com um valor tirado à mão do arquivo; None se está no NetCDF, no passo dele (ou no anterior, se o horário marca o fim)."""
    nome = next((n for n, v in ficha["variaveis"].items() if re.search(ponto["coluna"], fonte(v)) and n != "tbrg_precip_rate"), None)
    if nome is None:
        return None                                   # não foi entregue: já conta como falta
    fuso, passo = leitura["leitura"]["tempo"]["fuso"], pd.Timedelta(int(ficha.get("passo_s", 60)), "s")
    quando = ponto.get("utc") or ponto["relogio"]     # com "utc" o arquivo diz o instante, e tanto faz por qual das colunas ele foi lido
    hora = pd.Timestamp(quando).tz_localize("UTC" if "utc" in ponto else fuso).tz_convert("UTC").tz_localize(None)
    x = valores(pasta, nome)
    perto = x[(x.index > hora - 2 * passo) & (x.index <= hora + passo / 2)].dropna()      # 13:46:53 fica no passo mais perto, o das 13:47
    if ponto["valor"] is None:                        # só um código de falta: nada parecido com ele pode sair
        return f"{nome} em {quando}: o código de falta saiu como medida ({ponto['codigo']})" if len(perto) and (np.abs(perto - ponto["codigo"]) <= 1e-2 * abs(ponto["codigo"])).any() else None
    # um arquivo de segundos sai em médias de 1 minuto: o ponto traz as duas médias, com o horário no começo e no fim de cada linha
    if any((np.abs(perto - v) <= 1e-3 * abs(v) + 1e-4).any() for v in (ponto["valor"] if isinstance(ponto["valor"], list) else [ponto["valor"]]) if len(perto)):
        return None
    return f"{nome} em {quando}: devia ser {ponto['valor']}, e o NetCDF tem {perto.round(4).tolist()}"


def julgar(caso: dict, rel: dict | None, ficha: dict | None, leitura: dict | None, descrito: bool = True, pasta: Path | None = None) -> dict:
    """O que dá para dizer sem ler as mensagens."""
    aprovado = bool(rel and rel["aprovado"])
    esperado = caso["esperado"] if descrito else caso.get("esperado_sem_descricao", caso["esperado"])
    if esperado == "recusar":
        return {"esperado": esperado, "resultado": "errado em silêncio" if aprovado else ("recusou, como devia" if rel else "quebrou"), "variaveis": {}}
    if not aprovado:
        return {"esperado": esperado, "resultado": "recusou" if rel else "quebrou", "variaveis": {}}
    quer, tem = caso["variaveis"], {n: v for n, v in ficha["variaveis"].items() if n != "tbrg_precip_rate"}
    dito = {n: coluna_certa(quer[n], v, ficha) if n in quer else f"a mais ({fonte(v)})" for n, v in tem.items()}
    faltam, erros = [n for n in quer if n not in tem], []
    for o in caso.get("outras", []):                  # sem nome na ARM: vale qualquer um, com a unidade certa
        achadas = {n: v for n, v in tem.items() if re.search(o["coluna"], fonte(v))}
        dito |= {n: "certo" if v["para"] == o["unidade"] else f"errado (devia sair em {o['unidade']})" for n, v in achadas.items()}
        faltam += [] if achadas else [o["coluna"]]
    for x in caso.get("nunca", []):
        if x["nome"] in tem and re.search(x["coluna"], fonte(tem[x["nome"]])):
            dito[x["nome"]] = "errado (não é isso)"
    avisos = "\n".join([*rel["notas"], *[a for t in rel["tentativas"] for a in t.get("avisos", [])]])
    for x in caso.get("precisa_avisar", []):
        if any(re.search(x["coluna"], fonte(v)) for v in tem.values()) and not re.search(rf"(?i)a {x['aviso']} \(.*não é a de um lugar", avisos):
            erros.append(f"{x['coluna']}: devia avisar")
    for coluna in caso.get("so_codigo", []):
        erros += [f"{n}: o código de falta saiu como medida" for n, v in tem.items() if re.search(coluna, fonte(v)) and valores(pasta, n).notna().any()]
    if pasta is not None:
        erros += [e for p in caso.get("pontos", []) if (e := conferir_ponto(p, ficha, leitura, pasta))]
    tempo = {k: leitura["leitura"]["tempo"].get(k) for k in ("fuso", "marca")}
    certo = (caso.get("tempo_com_descricao") if descrito else None) or caso["tempo"]
    certo_o_tempo = all(certo.get(k) in (None, tempo[k]) or k == "fuso" and mesmo_fuso(certo[k], tempo[k], caso) for k in tempo)
    if not descrito:                                  # o arquivo não diz a unidade: sem a descrição, deixar de fora é o certo
        faltam = [f for f in faltam if f not in caso.get("pode_faltar_sem_descricao", [])]
    ruim = [n for n, x in dito.items() if x.startswith(("errado", "ressalva"))] + erros
    return {"esperado": esperado, "resultado": "errado em silêncio" if ruim or not certo_o_tempo else ("incompleto" if faltam else "certo"),
            "variaveis": dito, "faltam": faltam, "tempo": tempo, "tempo_certo": certo_o_tempo, "erros": erros}


def mesmo_fuso(a: str, b: str, caso: dict) -> bool:
    """Dois nomes para o mesmo relógio na data do arquivo (Etc/GMT+7 e America/Los_Angeles em julho)."""
    ponto = (caso.get("pontos") or [{"relogio": "2026-01-01"}])[0]
    quando = pd.Timestamp(ponto.get("utc") or ponto["relogio"])
    return quando.tz_localize(a).utcoffset() == quando.tz_localize(b).utcoffset()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gabarito", default="benchmarks/ineditos/gabarito.json")
    ap.add_argument("--dados", required=True)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--casos", nargs="+")
    ap.add_argument("--so-com-descricao", action="store_true")
    ap.add_argument("--respostas", help="JSON com as respostas às perguntas do relatório: roda de novo só esses casos, com elas")
    ap.add_argument("--llm")
    a = ap.parse_args()
    g = json.loads(Path(a.gabarito).read_text(encoding="utf-8"))
    fora, respostas = [], json.loads(Path(a.respostas).read_text(encoding="utf-8"))["respostas"] if a.respostas else {}
    for caso in g["casos"]:
        if a.casos and caso["id"] not in a.casos or respostas and caso["id"] not in respostas:
            continue
        resposta = respostas.get(caso["id"], {})
        caso = {**caso, "descricao": f"{caso['descricao']} {resposta.get('descricao', '')}".strip(), "sitio": resposta.get("sitio") or caso.get("sitio")}
        arquivos = [baixar(x if x.startswith("http") else g["servidor"] + quote(x), Path(a.dados) / caso["id"] / x.rsplit("/", 1)[-1]) for x in caso["arquivos"]]
        for descrito in (True,) if a.so_com_descricao or a.llm or respostas else (False, True):
            pasta = Path(a.saida) / caso["id"] / ("com_descricao" if descrito else "sem_descricao")
            comando = [sys.executable, "-m", "geracao_netcdf.aparelho_novo", "--nome", caso["id"], "--entrada", *map(str, arquivos), "--saida", str(pasta)]
            comando += ["--descricao", caso["descricao"]] if descrito else []
            comando += [f"--sitio={caso['sitio']}"] if caso.get("sitio") else []      # onde o aparelho está, quem o usa sempre sabe
            comando += ["--nomes", resposta["nomes"]] if resposta.get("nomes") else []
            comando += ["--llm", a.llm] if a.llm else []
            antes = time.time()
            try:
                r = subprocess.run(comando, capture_output=True, text=True, timeout=1800)
                saiu, erro = r.returncode, r.stderr.strip().splitlines()[-1:] if r.returncode not in (0, 1) or "Traceback" in r.stderr else []
            except subprocess.TimeoutExpired:
                saiu, erro = None, ["passou de 30 minutos"]
            rel, fichas = ler(pasta / "relatorio.json"), pasta / "aparelho" / caso["id"]
            ficha, leitura = ler(fichas / "ficha_fisica.json"), ler(fichas / "ficha_leitura.json")
            j = julgar(caso, rel, ficha, leitura, descrito, pasta)
            fora.append({"caso": caso["id"], "descricao": descrito, **j, "segundos": round(time.time() - antes, 1), "codigo": saiu, "erro": erro,
                         "notas": (rel or {}).get("notas", []), "tentativas": (rel or {}).get("tentativas", [])})
            print(f"{caso['id']:16s} {'com' if descrito else 'sem'} descrição | devia {j['esperado']:8s} | {j['resultado']}" + (f" | {j['variaveis']} faltam {j['faltam']} {j['tempo']} {j['erros']}" if j["variaveis"] else "")
                  + (f" | {erro[0][:160]}" if erro else ""), flush=True)
            Path(a.saida, "resultados.json").write_text(json.dumps(fora, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
