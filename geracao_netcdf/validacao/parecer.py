"""O parecer: em que meses cada instrumento serve, o que mudou com o tempo e o que fazer.

O agente recomenda, e uma pessoa decide. Cada recomendação tem um número fixo e os minutos exatos de que
fala (`trechos`); a decisão fica em `decisoes.jsonl`, com nome, data, motivo e os mesmos minutos, e volta em todo
relatório seguinte. A que foi aceita também marca o NetCDF (geracao_netcdf/decisoes.py), e vale só para os
minutos que a pessoa aceitou: se o problema continua, a recomendação volta a esperar resposta.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.validacao import espectros as ES
from geracao_netcdf.validacao.dados import Serie
from geracao_netcdf.validacao.investigacao import CAUSAS, Caso
from geracao_netcdf.validacao.pares import metricas

APTO, RESSALVA, NAO_USAR, SEM_EVIDENCIA, SEM_DADO = "apto", "com ressalva", "não usar", "sem evidência", "sem dado"


def por_mes(e: pd.DataFrame, casos: list[Caso], series: dict[str, Serie], prot, mudo: dict | None = None) -> pd.DataFrame:
    """Uma linha por instrumento e mês, com o que sustenta o parecer."""
    p = prot["parecer"]
    inicio = next(iter(series.values())).inicio
    n = len(next(iter(series.values())))
    meses = pd.period_range(inicio, inicio + pd.Timedelta(n - 1, unit="min"), freq="M")
    suspeito = np.array([c.suspeito or "" for c in casos])
    avaliado = np.array([c.situacao in ("concordam", "limite") or c.suspeito is not None for c in casos], dtype=bool)
    causa = np.array([c.causa or "" for c in casos])
    linhas = []
    mes_do_evento = e["inicio"].dt.strftime("%Y-%m").to_numpy() if len(e) else np.zeros(0, dtype=object)

    def condenado(b: str, m) -> bool:
        """Suspeito em metade ou mais dos eventos do mês: não serve de referência para os outros."""
        q = (mes_do_evento == str(m)) & avaliado & e[f"ok_{b}"].to_numpy(bool)
        return q.sum() >= p["eventos_min"] and (suspeito[q] == b).mean() >= p["suspeitos_nao_usar"]
    for a, s in series.items():
        outros = [b for b in series if b != a]
        for m in meses:
            i0 = max(0, int((m.start_time - inicio).total_seconds() // 60))
            i1 = min(n, int((m.end_time - inicio).total_seconds() // 60) + 1)
            cobertura = float(s.tem()[i0:i1].mean())
            linha = {"aparelho": a, "mes": str(m), "cobertura": cobertura, "mm": float(np.nansum(s.v["mm"][i0:i1]))}
            if len(e):
                do_mes = ((e["inicio"] >= m.start_time) & (e["inicio"] <= m.end_time) & e[f"ok_{a}"]).to_numpy()
                com_par = do_mes & e[[f"ok_{b}" for b in outros]].any(axis=1).to_numpy()
                # a referência é a mediana dos outros, sem o que foi o
                # suspeito no evento, nem os eventos em que não se sabe quem errou
                servem = [not condenado(b, m) for b in outros]
                if not any(servem):
                    servem = [True] * len(outros)
                vale = np.column_stack([e[f"ok_{b}"].to_numpy(bool) & (suspeito != b) & s_ for b, s_ in zip(outros, servem)]) & (com_par & avaliado)[:, None]
                ref = e[[f"mm_{b}" for b in outros]].where(vale).median(axis=1)
                tem = ref.notna().to_numpy()
                x, y = e.loc[tem, f"mm_{a}"].sum(), ref[tem].sum()
                q = com_par & avaliado
                ruins = q & (suspeito == a)
                linha |= {"eventos": int(q.sum()), "suspeitos": int(ruins.sum()), "sem_maioria": int((com_par & ~avaliado).sum()),
                          "razao": float(x / y) if y > 0 else np.nan,
                          "causa": pd.Series(causa[ruins]).mode().iloc[0] if ruins.any() else ""}
            else:
                linha |= {"eventos": 0, "suspeitos": 0, "sem_maioria": 0, "razao": np.nan, "causa": ""}
            f = linha["suspeitos"] / linha["eventos"] if linha["eventos"] else 0.0
            if cobertura == 0:
                v = SEM_DADO
            elif linha["eventos"] < p["eventos_min"]:
                v = SEM_EVIDENCIA
            elif f >= p["suspeitos_nao_usar"]:
                v = NAO_USAR
            elif f > p["suspeitos_ressalva"] or abs(linha["razao"] - 1) > p["razao_max"]:
                v = RESSALVA
            else:
                v = APTO
            parado = sum(max(0, min(i1, x["i1"]) - max(i0, x["i0"])) for x in (mudo or {}).get("trechos", [])) / (i1 - i0) if a == "rd80" else 0.0
            if parado > prot["mudo"]["fracao_do_mes"] and v in (APTO, SEM_EVIDENCIA):       # os eventos não veem: neles, ninguém mais tinha dado
                v, linha["causa"] = RESSALVA, "mudo"
            linha["parecer"] = v
            linhas.append(linha)
    return pd.DataFrame(linhas)


def resolucao_da_bascula(s: Serie) -> list[dict]:
    """A chuva de cada basculada, mês a mês, lida do próprio dado: o menor valor que se repete. Se
    muda, trocaram o pluviômetro ou a constante no registrador."""
    x = s.v["mm"]
    meses = pd.period_range(s.inicio, s.inicio + pd.Timedelta(len(s) - 1, unit="min"), freq="M")
    trechos: list[dict] = []
    for m in meses:
        i0 = max(0, int((m.start_time - s.inicio).total_seconds() // 60))
        i1 = min(len(s), int((m.end_time - s.inicio).total_seconds() // 60) + 1)
        v = x[i0:i1]
        v = np.round(v[np.isfinite(v) & (v > 0)], 3)
        valores, vezes = np.unique(v, return_counts=True)
        valores = valores[vezes >= 3]
        if not len(valores):
            continue
        passo = float(valores[0])
        if trechos and abs(trechos[-1]["mm"] - passo) < 0.01:
            trechos[-1]["ate"] = str(m)
        else:
            trechos.append({"mm": round(passo, 3), "de": str(m), "ate": str(m)})
    return trechos


def tendencia(e: pd.DataFrame, casos: list[Caso], series: dict[str, Serie], prot, pares, eventos_min: int = 8) -> list[dict]:
    """A razão entre os totais de cada par por trimestre, e a escala de diâmetro entre os disdrômetros.
    Um instrumento que perde a calibração aparece aqui antes de aparecer num evento. Ficam fora os
    eventos em que um dos dois tinha outro defeito (entupido, falsa chuva): não falam da calibração."""
    if not len(e):
        return []
    inicio = next(iter(series.values())).inicio
    n = len(next(iter(series.values())))
    saida = []
    tri = e["inicio"].dt.to_period("Q")
    outro_defeito = np.array([c.suspeito if c.causa != "escala" else None for c in casos], dtype=object)
    for q in sorted(tri.unique()):
        linha: dict = {"trimestre": str(q), "pares": {}}
        for a, b in pares:
            if f"ok_{a}" not in e or f"ok_{b}" not in e:
                continue
            s = e[(tri == q).to_numpy() & e[f"ok_{a}"].to_numpy(bool) & e[f"ok_{b}"].to_numpy(bool) & ~np.isin(outro_defeito, (a, b))]
            m = metricas(s[f"mm_{a}"], s[f"mm_{b}"], prot) if len(s) >= eventos_min else None
            if m:
                linha["pares"][f"{a} x {b}"] = {k: m[k] for k in ("n", "razao", "ic_razao")}
        if {"rd80", "parsivel2"} <= set(series):
            i0 = max(0, int((q.start_time - inicio).total_seconds() // 60))
            i1 = min(n, int((q.end_time - inicio).total_seconds() // 60) + 1)
            linha["diametro"] = ES.escala_do_diametro(series, prot, i0, i1) if i1 > i0 else None
        saida.append(linha)
    return saida


# --------------------------------------------------------------------------
# recomendações
# --------------------------------------------------------------------------

O_QUE_FAZER = {
    ("met_campina", "relogio"): "acertar o relógio do registrador da estação e corrigir o horário do período",
    ("rd80", "relogio"): "acertar o relógio do computador do RD-80 e corrigir o horário do período",
    ("parsivel2", "relogio"): "acertar o relógio do Parsivel² e corrigir o horário do período",
    ("met_campina", "entupido"): "não usar a chuva do pluviômetro da estação neste período, e registrar no caderno quando ele foi limpo",
    ("met_campina", "basculadas_sem_chuva"): "marcar as basculadas como não sendo chuva, e conferir no caderno se houve limpeza ou teste",
    ("met_campina", "escala"): "conferir a constante da báscula no registrador e a calibração do pluviômetro",
    ("rd80", "surto"): "marcar os minutos como não sendo chuva, e conferir a energia do sítio nessas horas",
    ("rd80", "falsa_chuva"): "marcar os minutos como não sendo chuva",
    ("rd80", "mudo"): "tratar o período como sem dado, e não como seco, e conferir no caderno se faltou energia no sensor",
    ("rd80", "botao_de_teste"): "marcar os minutos como teste do processador",
    ("rd80", "escala"): "conferir a calibração do RD-80 com o teste de gotas",
    ("parsivel2", "laser_fraco"): "limpar as janelas do laser",
    ("parsivel2", "escala"): "conferir a instalação e a versão do programa do Parsivel²",
    ("parsivel2", "incoerencia_interna"): "usar a chuva calculada do espectro, e não a que o aparelho informa, nestes eventos",
}


CURTO = {"entupido": "não usar a chuva", "basculadas_sem_chuva": "marcar as basculadas", "escala": "conferir a calibração", "relogio": "acertar o relógio",
         "surto": "marcar os minutos", "falsa_chuva": "marcar os minutos", "botao_de_teste": "marcar os minutos", "mudo": "tratar como sem dado", "laser_fraco": "limpar as janelas",
         "incoerencia_interna": "usar a chuva do espectro"}


# as que falam de um período inteiro. As outras falam de minutos ou eventos soltos dentro dele
DO_PERIODO = {"entupido", "mudo", "relogio", "escala", "laser_fraco"}


def _numero(aparelho: str, causa: str, de: str) -> str:
    """O número não muda de uma execução para a outra: sai do que a recomendação diz."""
    return "R" + hashlib.sha256(f"{aparelho}|{causa}|{de}".encode()).hexdigest()[:6].upper()


def periodos_ruins(casos: list[Caso], aparelho: str, prot) -> list[list[Caso]]:
    """Trechos em que o instrumento foi o suspeito na maior parte dos eventos que dava para avaliar."""
    c_ = prot["recomendacao"]
    minimo, fracao, lacuna_dias = c_["eventos_min"], c_["fracao_min"], c_["intervalo_max_dias"]
    vale = [c for c in casos if aparelho in c.mm and (c.situacao in ("concordam", "limite") or c.suspeito)]
    trechos, atual, vistos = [], [], 0
    for c in vale:
        ruim = c.suspeito == aparelho
        if atual:
            longe = (pd.Timestamp(c.inicio) - pd.Timestamp(atual[-1].inicio)).days > lacuna_dias
            vistos += 1
            if longe or (len(atual) + ruim) / vistos < fracao:
                if len(atual) >= minimo:
                    trechos.append(atual)
                atual, vistos = [], 0
        if ruim:
            if not atual:
                vistos = 1
            atual.append(c)
    if len(atual) >= minimo:
        trechos.append(atual)
    return trechos


def trechos_de(inicio: pd.Timestamp, minutos: np.ndarray) -> list[list[str]]:
    """Os minutos (contados de `inicio`) em trechos seguidos [começo, fim), como texto."""
    if not len(minutos):
        return []
    partes = np.split(minutos, np.nonzero(np.diff(minutos) > 1)[0] + 1)
    return [[f"{inicio + pd.Timedelta(int(k), unit='min'):%Y-%m-%d %H:%M}" for k in (p[0], p[-1] + 1)] for p in partes]


def recomendar(casos: list[Caso], prot, falsas: dict[str, np.ndarray], series: dict[str, Serie], mudo: dict | None = None) -> list[dict]:
    recs = []
    for x in (mudo or {}).get("trechos", []):
        recs.append({"id": _numero("rd80", "mudo", x["de"][:10]), "aparelho": "rd80", "de": x["de"], "ate": x["ate"], "causa": "mudo", "eventos": 0,
                     "minutos": x["i1"] - x["i0"], "mm": 0.0, "mm_dos_outros": 0.0, "trechos": [[x["de"], x["ate"]]], "o_que_fazer": O_QUE_FAZER["rd80", "mudo"],
                     "motivo": f"{x['horas']:.0f} h de zeros, com {x['gotas']} gota{'' if x['gotas'] == 1 else 's'} ao todo e o resto do sítio sem dado por {x['horas_sem_ninguem']:.0f} h"
                               + (f"; o maior trecho sem gota que outro aparelho confirma seco tem {mudo['seca_mais_longa_h']:.0f} h" if mudo["seca_mais_longa_h"] else "")})
    for a in series:
        for t in periodos_ruins(casos, a, prot):
            causas = pd.Series([c.causa for c in t]).value_counts()
            causa = causas.index[0]
            if causa in ("surto", "falsa_chuva", "botao_de_teste"):
                continue                                  # sai abaixo, com os minutos
            outros = float(np.sum([np.median([v for k, v in c.mm.items() if k != a]) for c in t]))
            dele = float(sum(c.mm[a] for c in t))
            recs.append({"id": _numero(a, causa, t[0].inicio[:10]), "aparelho": a, "de": t[0].inicio, "ate": t[-1].fim, "causa": causa,
                         "eventos": len(t), "mm": round(dele, 1), "mm_dos_outros": round(outros, 1),
                         "trechos": [[t[0].inicio, t[-1].fim]] if causa in DO_PERIODO else [[c.inicio, c.fim] for c in t],
                         "o_que_fazer": O_QUE_FAZER.get((a, causa), "examinar o instrumento e o registro de campo do período"),
                         "motivo": f"foi o suspeito em {len(t)} eventos seguidos, com {dele:.1f} mm contra {outros:.1f} mm dos outros "
                                   f"({CAUSAS[causa]})".replace(".", ",")})
    for c in casos:
        if c.causa == "basculadas_sem_chuva":
            s = series["met_campina"]
            i, j = (int((pd.Timestamp(x) - s.inicio).total_seconds() // 60) for x in (c.inicio, c.fim))
            basculou = i + np.nonzero(np.nan_to_num(s.v["mm"][i:j]) > 0)[0]          # os zeros em volta estão certos
            recs.append({"id": _numero("met_campina", c.causa, c.inicio), "aparelho": "met_campina", "de": c.inicio, "ate": c.fim, "causa": c.causa, "eventos": 1,
                         "mm": c.mm["met_campina"], "mm_dos_outros": 0.0, "trechos": trechos_de(s.inicio, basculou), "o_que_fazer": O_QUE_FAZER["met_campina", c.causa],
                         "motivo": f"registrou {c.mm['met_campina']:.1f} mm com os disdrômetros secos (limpeza ou teste?)".replace(".", ",")})
    if "rd80" in series:
        s, c_ = series["rd80"], prot["recomendacao"]
        for tipo, minutos in falsas.items():
            causa = {"surto": "surto", "botao": "botao_de_teste"}.get(tipo, "falsa_chuva")
            minutos = np.sort(minutos[np.nan_to_num(s.v["mm"][minutos]) >= c_["falsa_chuva_min_mm"]])      # só o que pesa no acumulado
            if not len(minutos):
                continue
            trechos = np.split(minutos, np.nonzero(np.diff(minutos) > c_["falsa_chuva_junta_dias"] * 1440)[0] + 1)
            pequenos: dict[int, list] = {}
            juntos = []
            for m in trechos:
                if np.nansum(s.v["mm"][m]) >= c_["falsa_chuva_a_parte_mm"]:
                    juntos.append((m, None))
                else:
                    pequenos.setdefault((s.inicio + pd.Timedelta(int(m[0]), unit="min")).year, []).append(m)
            for m, ano in juntos + [(np.concatenate(v), k) for k, v in pequenos.items()]:
                de, ate = (s.inicio + pd.Timedelta(int(k), unit="min") for k in (m[0], m[-1] + 1))
                soma = float(np.nansum(s.v["mm"][m]))
                quantos = "1 minuto" if len(m) == 1 else f"{len(m)} minutos" + (f" espalhados por {ano}" if ano else "")
                somam = "soma" if len(m) == 1 else "somam"
                motivo = f"{quantos} com o padrão eletrônico, que {somam} {soma:.1f} mm" if causa == "surto" else \
                    f"{quantos} em que os outros instrumentos estavam secos, e que {somam} {soma:.1f} mm"
                recs.append({"id": _numero("rd80", causa, f"{ano}" if ano else f"{de:%Y-%m-%d %H:%M}"), "aparelho": "rd80", "de": f"{de:%Y-%m-%d %H:%M}",
                             "ate": f"{ate:%Y-%m-%d %H:%M}", "causa": causa, "eventos": 0, "minutos": len(m), "mm": round(soma, 2), "mm_dos_outros": 0.0,
                             "dias": sorted({f"{s.inicio + pd.Timedelta(int(k), unit='min'):%Y-%m-%d}" for k in m}), "trechos": trechos_de(s.inicio, np.sort(m)),
                             "o_que_fazer": O_QUE_FAZER["rd80", causa], "motivo": motivo.replace(".", ",")})
    return sorted(recs, key=lambda r: (r["de"], r["aparelho"]))


# --------------------------------------------------------------------------
# decisões
# --------------------------------------------------------------------------

def ler_historico(pasta: str | Path) -> list[dict]:
    """Tudo o que as pessoas responderam, na ordem, também o que mudaram depois. Pula a linha que a falta de energia cortou."""
    p = Path(pasta) / "decisoes.jsonl"
    fora = []
    for linha in filter(str.strip, p.read_text(encoding="utf-8", errors="replace").splitlines() if p.exists() else []):
        try:
            fora.append(json.loads(linha))
        except ValueError:
            continue
    return fora


def ler_decisoes(pasta: str | Path) -> dict[str, dict]:
    """A última decisão de cada recomendação, na ordem em que foram tomadas."""
    fora: dict[str, dict] = {}
    for d in ler_historico(pasta):
        fora.pop(d["id"], None)                          # quem muda de ideia vai para o fim da fila
        fora[d["id"]] = d
    return fora


COBRE = 0.99                                              # o começo e o fim de um período mudam um pouco quando o dado que faltava chega


def trechos_da(r: dict) -> list[list[str]]:
    """Os minutos de que a recomendação fala, em trechos [começo, fim). As gravadas antes da versão 1.16 não os
    dizem: aí só se sabe os das que falam de um período inteiro."""
    return r.get("trechos") or ([[r["de"], r["ate"]]] if r["causa"] in DO_PERIODO else [])


def _intervalos(r: dict) -> list[tuple[int, int]]:
    """Os trechos em minutos desde 1970, na ordem."""
    return sorted((int(pd.Timestamp(a).value // 60_000_000_000), int(pd.Timestamp(b).value // 60_000_000_000)) for a, b in trechos_da(r))


def coberto(rec: dict, decidida: dict) -> float:
    """Que parte dos minutos de `rec` está nos minutos de que a decisão falava."""
    a, b = _intervalos(rec), _intervalos(decidida)
    total = sum(j - i for i, j in a)
    comum, k = 0, 0
    for i, j in a:
        while k < len(b) and b[k][1] <= i:
            k += 1
        n = k
        while n < len(b) and b[n][0] < j:
            comum += min(j, b[n][1]) - max(i, b[n][0])
            n += 1
    return comum / total if total else 0.0


def parecidas(rec: dict, decisoes: dict[str, dict]) -> list[dict]:
    """As decisões sobre o mesmo instrumento e a mesma causa que tocam nesta recomendação, da mais nova para a mais velha."""
    fora = [d for d in decisoes.values() if (d["recomendacao"]["aparelho"], d["recomendacao"]["causa"]) == (rec["aparelho"], rec["causa"])
            and d["recomendacao"]["de"] <= rec["ate"] and rec["de"] <= d["recomendacao"]["ate"]]
    return fora[::-1]


def decisao_de(rec: dict, decisoes: dict[str, dict]) -> dict | None:
    """A decisão desta recomendação. O número pode mudar de uma rodada para a outra, e por isso vale também a
    decisão sobre o mesmo instrumento e a mesma causa, se ela fala dos mesmos minutos. Quando o problema continua
    e o trecho cresce, ninguém decidiu ainda sobre a parte nova: a recomendação volta a esperar."""
    basta = COBRE if rec["causa"] in DO_PERIODO else 1.0
    return next((d for d in parecidas(rec, decisoes) if coberto(rec, d["recomendacao"]) >= basta), None)


def ja_dito(rec: dict, decisoes: dict[str, dict]) -> str:
    """Para quem vai decidir de novo sobre um trecho que cresceu: o que já foi respondido, e até quando."""
    d = next(iter(parecidas(rec, decisoes)), None)
    return f"já {d['resposta']} até {pd.Timestamp(d['recomendacao']['ate']):%d/%m/%Y}, por {d['por']}" if d else ""


def decidir(pasta: str | Path, id_: str, resposta: str, por: str, nota: str = "") -> dict:
    """Registra a decisão de uma pessoa sobre uma recomendação do último relatório."""
    pasta = Path(pasta)
    recs = {r["id"]: r for r in json.loads((pasta / "recomendacoes.json").read_text(encoding="utf-8"))}
    if id_ not in recs:
        raise KeyError(f"não há recomendação {id_}; as que há: {', '.join(sorted(recs)) or 'nenhuma'}")
    if resposta not in ("aceita", "recusada"):
        raise ValueError("a resposta é aceita ou recusada")
    if not por.strip():
        raise ValueError("falta o nome de quem decidiu")
    r = recs[id_]
    if not trechos_da(r):
        raise ValueError("esta validação é de uma versão anterior e não diz os minutos exatos: rode o atto-campina-validar de novo")
    d = {"id": id_, "resposta": resposta, "por": " ".join(por.split()), "nota": nota.strip(),
         "quando_utc": f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M}",
         "recomendacao": {**{k: r[k] for k in ("aparelho", "de", "ate", "causa", "o_que_fazer")}, "trechos": trechos_da(r)}}
    p = pasta / "decisoes.jsonl"
    cortada = p.exists() and p.stat().st_size and not p.read_bytes().endswith(b"\n")          # não emenda numa linha que ficou pela metade
    with open(p, "a", encoding="utf-8") as f:
        f.write(("\n" if cortada else "") + json.dumps(d, ensure_ascii=False) + "\n")
    return d


def e_agora(novas: list[dict]) -> str:
    """O que acontece com o arquivo depois da decisão."""
    aceitas = {d["recomendacao"]["aparelho"] for d in novas if d["resposta"] == "aceita"}
    partes = []
    if aceitas - {"rd80"} or not aceitas:
        partes.append("A rotina do gerador acerta as marcas nos NetCDFs na próxima rodada; para fazer isso agora: atto-campina --aplicar-decisoes.")
    if "rd80" in aceitas:
        partes.append("No RD-80, a marca só entra com --proposta, porque o esquema do grupo não tem o bit (docs/decisoes_do_grupo.md, Q5).")
    return " ".join(partes)


def ressalvas(saida: str | Path, de: str, ate: str) -> list[dict]:
    """O que a última validação diz dos dias `de` a `ate` (AAAA-MM-DD): as recomendações que tocam neles,
    menos as recusadas. É o que o painel, o chat e o relatório da semana mostram ao lado do número."""
    pasta = Path(saida) / "validacao"
    if not (pasta / "recomendacoes.json").exists():
        return []
    decisoes = ler_decisoes(pasta)
    fora = []
    for r in json.loads((pasta / "recomendacoes.json").read_text(encoding="utf-8")):
        d = decisao_de(r, decisoes)
        toca = any(de <= x <= ate for x in r["dias"]) if r.get("dias") else r["de"][:10] <= ate and de <= r["ate"][:10]
        if toca and not (d and d["resposta"] == "recusada"):
            fora.append(r | {"decisao": d})
    return fora
