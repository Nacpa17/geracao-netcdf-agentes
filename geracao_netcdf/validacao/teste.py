"""O teste de 2027: o que se disse antes de ver a chuva, contra o que a chuva mostrou.

    atto-campina-validar --teste-2027                                # o que já dá para ver, como parcial
    atto-campina-validar --teste-2027 --caderno caderno_2027.csv     # com o que as pessoas anotaram

As previsões, os critérios (o protocolo inteiro) e a conta de cada medida foram fixados em dezembro de 2026, em
`teste_2027/`, antes de cair a chuva de janeiro a maio de 2027. Ninguém pode ajustar um critério ao resultado: se o
protocolo do pacote mudar no caminho, o teste continua com o que foi congelado, e mostra os dois.

São três perguntas:

1. os instrumentos continuam na proporção de sempre? (intervalos, `previsoes.json`)
2. o que se afirmou do RD-80 vale em chuva nova? (o tempo morto, a correção dele, o padrão eletrônico)
3. o agente acha o que as pessoas viram no sítio? (o caderno de campo, que só é aberto depois)

Os intervalos saem de `scripts/previsoes_2027.py`, e o texto, com o porquê de cada um, está em docs/teste_de_2027.md.
"""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import VERSAO
from geracao_netcdf.estado import gravar_json
from geracao_netcdf.validacao import espectros as ES, pares as PA, protocolo as PR
from geracao_netcdf.validacao.eventos import Acumulado

PASTA = Path(__file__).with_name("teste_2027")
DENTRO, FORA, POUCO = "dentro", "fora", "sem dado bastante"
PERTO = pd.Timedelta(2, unit="D")                            # o caderno nem sempre tem a hora certa


def previsoes() -> dict:
    return json.loads((PASTA / "previsoes.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# as medidas: uma conta para cada, a mesma para o passado e para 2027
# --------------------------------------------------------------------------

def _razao(m: dict | None) -> dict:
    return {"valor": m["razao"], "n": m["n"], "ic": m.get("ic_razao")} if m and m["n"] > 1 else {"valor": None, "n": (m or {}).get("n", 0)}


def medir(a) -> dict[str, dict]:
    """{medida: {valor, n, ic?}} de um Agente que já rodou. `n` é o que diz se há dado bastante: eventos, minutos ou arquivos."""
    fora: dict[str, dict] = {}
    e, prot = a.e, a.prot
    tres = {"rd80", "parsivel2", "met_campina"} <= set(a.series)
    if len(e) and {"rd80", "met_campina"} <= set(a.series):
        # sem o Parsivel² não há quem confirme o pluviômetro: valem os eventos em que o agente não culpa nenhum dos dois
        ninguem = np.array([c.suspeito not in ("rd80", "met_campina") for c in a.casos])
        fora["rd80/pluviometro, sem suspeito"] = _razao(PA.por_evento(e, "rd80", "met_campina", prot, ninguem))
    if len(e) and tres:
        for medida, x, y, c in (("rd80/parsivel2", "rd80", "parsivel2", "met_campina"), ("rd80/pluviometro", "rd80", "met_campina", "parsivel2"),
                                ("parsivel2/pluviometro", "parsivel2", "met_campina", "rd80")):
            fora[medida] = _razao(PA.por_evento(e, x, y, prot, a._confirmada(y, c)))
        nova = ES.corrigida(a.series["rd80"], prot, a.inv.falsas["surto"])
        ec = e.assign(mm_rd80=Acumulado(nova.v["mm"]).total(e["a"].to_numpy(), e["b"].to_numpy()))
        ok = a._confirmada("met_campina", "parsivel2")
        antes, depois = (PA.por_evento(x, "rd80", "met_campina", prot, ok) for x in (e, ec))
        fora["rd80 corrigido/pluviometro"] = _razao(depois)
        if depois and depois["n"] > 1 and antes["mae_rel"] > 0:                      # a soma das diferenças de cada evento, sobre o total
            fora["erro com a correcao / sem"] = {"valor": depois["mae_rel"] / antes["mae_rel"], "n": depois["n"], "sem": antes["mae_rel"], "com": depois["mae_rel"]}
        for nome, series in (("pequenas", a.series), ("pequenas corrigidas", {**a.series, "rd80": nova})):
            t = ES.tempo_morto(ES.comparar(series, prot), prot)
            for x in (t or {}).get("faixas", []):
                fora[f"{nome}, {x['de']:g}"] = {"valor": x["pequenas"], "n": x["minutos"]}
            if nome == "pequenas" and t and t["aparece"] is not None:
                fora["variacao das grandes"] = {"valor": t["variacao_das_grandes"], "n": sum(x["minutos"] for x in t["faixas"] if x["de"] >= 10)}
        d = ES.escala_do_diametro(a.series, prot, 0, len(a.series["rd80"]))
        fora["escala do diametro"] = {"valor": (d or {}).get("escala"), "n": (d or {}).get("minutos", 0)}
    if {"rd80", "parsivel2"} <= set(a.series):
        m, pa = a.inv.falsas["surto"], a.series["parsivel2"].v["gotas"]
        com = m[np.isfinite(pa[m])]
        fora["padrao eletronico, parsivel2 seco"] = {"valor": float((pa[com] == 0).mean()) if len(com) else None, "n": len(com)}
        for x in a.inv.relogios.resumo():
            if x["par"] == ["rd80", "parsivel2"]:
                fora["relogio"] = {"valor": abs(x["mediana_min"]), "n": x["eventos"]}
    return fora


def medir_auditoria(saida: str | Path, de: pd.Timestamp, ate: pd.Timestamp) -> dict:
    """A parcela dos arquivos do período que a auditoria de todo dia achou iguais ao bruto."""
    p = Path(saida) / "validacao" / "auditoria.json"
    livro = json.loads(p.read_text(encoding="utf-8")).get("dias", {}) if p.exists() else {}
    vistos = [x["parecer"] == "confere" for x in livro.values() if de <= pd.Timestamp(x["dia"]) <= ate and x["parecer"] in ("confere", "não confere")]
    return {"valor": float(np.mean(vistos)) if vistos else None, "n": len(vistos)}


def julgar(prev: dict, medido: dict | None) -> str:
    if not medido or medido.get("valor") is None or medido["n"] < prev["n_min"]:
        return POUCO
    de, ate = prev["de"], prev["ate"]
    return DENTRO if (de is None or medido["valor"] >= de - 1e-9) and (ate is None or medido["valor"] <= ate + 1e-9) else FORA


# --------------------------------------------------------------------------
# o caderno de campo
# --------------------------------------------------------------------------

APARELHOS = {"rd80": "rd80", "rd-80": "rd80", "parsivel2": "parsivel2", "parsivel": "parsivel2", "parsivel²": "parsivel2", "pluviometro": "met_campina",
             "pluviômetro": "met_campina", "estacao": "met_campina", "estação": "met_campina", "met_campina": "met_campina", "sitio": "", "sítio": "", "energia": ""}
O_QUE = ("limpeza", "teste", "defeito", "energia", "troca", "outro")
A_ACHAR = ("teste", "defeito")                               # uma limpeza sem basculada, ou uma queda curta de energia, não deixa rastro no dado


def ler_caderno(arquivo: str | Path) -> list[dict]:
    """CSV com as colunas inicio_utc, fim_utc, aparelho, o_que, observacao e quem (docs/caderno_de_campo_2027.csv)."""
    texto = Path(arquivo).read_text(encoding="utf-8-sig")
    sep = ";" if texto.splitlines()[0].count(";") > texto.splitlines()[0].count(",") else ","
    linhas = []
    for i, x in enumerate(csv.DictReader(texto.splitlines(), delimiter=sep), 2):
        x = {str(k).strip().lower(): (v or "").strip() for k, v in x.items() if k}
        if not any(x.values()):
            continue
        ap, o_que = x.get("aparelho", "").lower(), x.get("o_que", "").lower()
        if ap not in APARELHOS or o_que not in O_QUE:
            raise ValueError(f"linha {i} do caderno: o aparelho tem de ser um de {', '.join(sorted(set(APARELHOS)))}, e o que houve, um de {', '.join(O_QUE)}")
        de = pd.Timestamp(x["inicio_utc"])
        linhas.append({"de": de, "ate": pd.Timestamp(x["fim_utc"]) if x.get("fim_utc") else de, "aparelho": APARELHOS[ap], "o_que": o_que, "observacao": x.get("observacao", "")})
    return linhas


def com_o_caderno(recs: list[dict], caderno: list[dict], de: pd.Timestamp, ate: pd.Timestamp) -> dict:
    """O que o agente acusou, contra o que as pessoas viram. Uma acusação está explicada se há, a até dois dias, uma
    anotação do mesmo aparelho (ou de energia, para os zeros e o padrão eletrônico do RD-80)."""
    caderno = [x for x in caderno if x["de"] <= ate + pd.Timedelta(1, unit="D") and x["ate"] >= de]

    def junto(r: dict, x: dict) -> bool:
        mesmo = x["aparelho"] == r["aparelho"] or (x["o_que"] == "energia" and r["causa"] in ("surto", "mudo"))
        return mesmo and any(pd.Timestamp(i) - PERTO <= x["ate"] and x["de"] <= pd.Timestamp(j) + PERTO for i, j in r["trechos"])
    achar = [x for x in caderno if x["o_que"] in A_ACHAR]
    achadas = [any(junto(r, x) for r in recs) for x in achar]
    explicadas = [any(junto(r, x) for x in caderno) for r in recs]
    meta = previsoes()["caderno"]

    def julga(certos: list[bool], minimo: float) -> str:
        return POUCO if len(certos) < meta["n_min"] else DENTRO if np.mean(certos) >= minimo else FORA
    return {"anotacoes": len(caderno), "a_achar": len(achar), "achadas": int(sum(achadas)), "acusacoes": len(recs), "explicadas": int(sum(explicadas)),
            "achou": julga(achadas, meta["achadas_min"]), "explicou": julga(explicadas, meta["explicadas_min"]),
            "nao_vistas": [f"{x['de']:%d/%m/%Y %H:%M}, {x['o_que']}, {x['aparelho'] or 'sítio'}{': ' + x['observacao'] if x['observacao'] else ''}" for x, ok in zip(achar, achadas) if not ok],
            "sem_explicacao": [f"{r['id']}, {r['aparelho']}, {r['causa']}, de {r['de']} a {r['ate']}" for r, ok in zip(recs, explicadas) if not ok]}


# --------------------------------------------------------------------------
# a rodada
# --------------------------------------------------------------------------

def rodar(saida: str | Path, caderno: str | Path | None = None, agora: pd.Timestamp | None = None, series: dict | None = None, log=print) -> dict:
    """Mede janeiro a maio de 2027 com os critérios congelados e julga cada previsão. Antes de junho, é parcial."""
    from geracao_netcdf.validacao.agente import Agente, limpo
    P = previsoes()
    agora = agora if agora is not None else pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    de, fim = pd.Timestamp(P["de"]), pd.Timestamp(P["ate"])
    ate = min(fim, agora.normalize() - pd.Timedelta(1, unit="D"))
    r: dict = {"versao": VERSAO, "quando_utc": f"{agora:%Y-%m-%d %H:%M}", "de": P["de"], "ate": f"{ate:%Y-%m-%d}", "fechado": bool(agora > fim + pd.Timedelta(1, unit="D")),
               "protocolo": P["protocolo"], "fixado_em": P["fixado_em"], "itens": [], "medidas": {}}
    if ate < de:
        return r | {"erro": f"o período começa em {de:%d/%m/%Y}"}
    congelado = PR.carregar(PASTA / "protocolo.json")
    protocolos = {"congelado": congelado}
    if PR.carregar().sha256 != congelado.sha256:             # o do pacote mudou desde então: os dois, lado a lado
        protocolos["atual"] = PR.carregar()
    recs: list[dict] = []
    for nome, prot in protocolos.items():
        a = Agente(saida, de, ate, prot, None, log=log, series=series)
        a.rodar()
        if "erro" in a.r:
            return r | {"erro": a.r["erro"]}
        r["medidas"][nome] = limpo(medir(a) | {"auditoria": medir_auditoria(saida, de, ate)})
        if nome == "congelado":
            recs = a.recs
            b = a.r["inventario"]["instrumentos"]
            r["aparelhos"] = {"parsivel2": [x["serial"] for x in b.get("parsivel2", {}).get("seriais", [])], "bascula_mm": [x["mm"] for x in b.get("met_campina", {}).get("bascula", [])]}
    trocou = {"parsivel2": bool(set(r["aparelhos"]["parsivel2"]) - {P["aparelhos"]["parsivel2"]}),
              "met_campina": any(abs(x - P["aparelhos"]["bascula_mm"]) > 0.01 for x in r["aparelhos"]["bascula_mm"])}
    for p in P["previsoes"]:
        m = r["medidas"]["congelado"].get(p["medida"])
        item = {"id": p["id"], "o_que": p["o_que"], "de": p["de"], "ate": p["ate"], "formato": p["formato"], "medido": m, "veredito": julgar(p, m),
                "trocado": [x for x in p.get("depende_de", []) if trocou.get(x)]}
        if "atual" in r["medidas"]:
            item["veredito_atual"], item["medido_atual"] = julgar(p, r["medidas"]["atual"].get(p["medida"])), r["medidas"]["atual"].get(p["medida"])
        r["itens"].append(item)
    r["caderno"] = com_o_caderno(recs, ler_caderno(caderno), de, ate) if caderno else None
    pasta = Path(saida) / "validacao"
    pasta.mkdir(parents=True, exist_ok=True)
    gravar_json(pasta / "teste_2027.json", limpo(r))
    (pasta / "TESTE_2027.md").write_text(markdown(r), encoding="utf-8")
    return r


def _mostra(x: float | None, formato: str) -> str:
    if x is None:
        return ""
    return (f"{x:.0%}" if formato == "%" else f"{x:.{formato}f}").replace(".", ",")


def faixa(p: dict) -> str:
    de, ate = (_mostra(p[k], p["formato"]) for k in ("de", "ate"))
    if p["formato"] == "%" and p["de"] == 1 and not ate:
        return "todos"
    return f"{de} a {ate}" if de and ate else f"{de} ou mais" if de else f"até {ate}"


def markdown(r: dict) -> str:
    cabeca = [f"# O teste de 2027: de {pd.Timestamp(r['de']):%d/%m/%Y} a {pd.Timestamp(r['ate']):%d/%m/%Y}", "",
              f"Previsões e critérios fixados em {pd.Timestamp(r['fixado_em']):%d/%m/%Y} (protocolo {r['protocolo']['versao']}, {r['protocolo']['sha256'][:12]}). "
              + ("Resultado final." if r["fechado"] else "**Parcial**: o período ainda não acabou, e só o resultado de junho vale."), ""]
    conta = {v: sum(x["veredito"] == v for x in r["itens"]) for v in (DENTRO, FORA, POUCO)}
    linhas = [f"**{conta[DENTRO]} dentro, {conta[FORA]} fora e {conta[POUCO]} sem dado bastante.**", "", "| | O que se previu | Previsto | Medido | N | |", "|---|---|---|---|---|---|"]
    for x in r["itens"]:
        m = x["medido"] or {}
        linhas.append(f"| {x['id']} | {x['o_que']} | {faixa(x)} | {_mostra(m.get('valor'), x['formato'])} | {m.get('n', 0)} | {x['veredito']}{' (aparelho trocado)' if x['trocado'] else ''} |")
    if any("veredito_atual" in x for x in r["itens"]):
        mudou = [x for x in r["itens"] if x["veredito_atual"] != x["veredito"]]
        linhas += ["", "O protocolo do pacote mudou depois que o teste foi escrito. Com o de agora, " + (
            "nenhum resultado muda." if not mudou else "mudam: " + "; ".join(f"{x['id']}, {x['veredito_atual']}" for x in mudou) + ". O que vale é o congelado.")]
    c = r.get("caderno")
    if c:
        linhas += ["", "## O agente e o caderno de campo", "",
                   f"O caderno tem {c['anotacoes']} anotações no período. Das {c['a_achar']} de defeito ou teste, o agente apontou {c['achadas']} ({c['achou']}). "
                   f"Ele fez {c['acusacoes']} acusações, e {c['explicadas']} têm uma anotação que as explica ({c['explicou']}).", ""]
        for titulo, quais in (("Estão no caderno, e ele não viu", c["nao_vistas"]), ("Ele acusou, e o caderno não diz nada", c["sem_explicacao"])):
            if quais:
                linhas += [f"{titulo}:", "", *[f"- {x}" for x in quais], ""]
    return "\n".join([*cabeca, *linhas, ""])
