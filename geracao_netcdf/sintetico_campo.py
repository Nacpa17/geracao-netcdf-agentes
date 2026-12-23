"""Formatos de campo: arquivos de RD-80 com as manias de arquivos de verdade.

Escrito ANTES do código que os lê, a partir do que aparece em servidores públicos e nas ferramentas
que as pessoas usam, para medir o agente em formatos que ele não viu:

- NOAA/PSL: a hora na 1ª linha (AAJJJHH) e o começo e o fim do intervalo em minuto:segundo:milésimo,
  registros de 2 minutos, -99.99 quando não chove;
- loggers Campbell antigos: ano, dia do ano e hora-minuto em colunas separadas;
- planilhas e MATLAB: data como número de série (Excel, datenum);
- pandas e R: índice sem nome, cabeçalho com uma coluna a menos, separador sobrando no fim da linha;
- numpy.savetxt: os nomes das colunas dentro de um comentário;
- data só no nome do arquivo ou só no cabeçalho; mês escrito; hora em UTC com deslocamento no texto.

`sortear` devolve os arquivos, a descrição e a tabela certa. Não devolve a ficha: quem a acha é o
agente, e a nota sai da comparação com a tabela.
"""
from __future__ import annotations

import gzip
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.sintetico import CONTAGENS, constantes_rd80

TEMPOS = {"data_hora": 15, "juntas": 12, "iso": 7, "iso_deslocamento": 4, "partes": 14, "partes_dia_do_ano": 8,
          "excel": 6, "matlab": 5, "unix": 4, "unix_ms": 3, "data_no_nome": 8, "data_no_cabecalho": 6,
          "hora_no_cabecalho": 5, "mes_escrito": 5, "data_e_partes": 3, "faixa": 3}
DATAS = ["%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y", "%m/%d/%Y", "%Y%m%d", "%d-%m-%Y", "%d/%m/%y", "%y%m%d", "%Y%j",
         "%Y-%j"]
HORAS = ["%H:%M:%S", "%H:%M", "%H%M%S", "%H%M", "%I:%M:%S %p", "%H:%M:%S.000"]
PASSOS = [(60, 0.7), (120, 0.12), (30, 0.1), (300, 0.08)]
MESES_PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
FUSOS = [("UTC", "em UTC", "in UTC"), ("America/Manaus", "em hora local de Manaus (UTC-4)", "in Manaus local time (UTC-4)"),
         ("America/Sao_Paulo", "na hora de Brasília", "in Brasília time"), ("Etc/GMT+4", "em UTC-4", "in UTC-4"),
         ("Etc/GMT+8", "em UTC-8", "in UTC-8")]
NOMES = [  # contagens, Interval, RI, RA, RAT, Status
    ("n{i}", "Interval [s]", "RI [mm/h]", "RA [mm]", "RAT [mm]", "Status"),
    ("B{i}", "dt", "R[mm/h]", "RA[mm]", "SumRA[mm]", "flag"),
    ("Class_{i:02d}", "Interval", "RainRate", "RainAmount", "RainTotal", "Status"),
    ("canal{i}", "duracao", "taxa", "chuva", "acumulado", "situacao"),
    ("DROPS({i})", "IntTime", "Rain_Rate", "Rain_mm", "Rain_Tot", "Stat"),
    ("cnt{i:02d}", "secs", "I", "P", "Psum", "st"),
    ("{d:.3f}", "t_int", "rr", "amount", "accum", "status"),
    ("bin {i}", "interval s", "rain rate", "rain amount", "rain total", "status"),
]
PREAMBULOS = [
    ["Estacao: {est}", "Instrumento: RD-80 S/N 2155", "Latitude: -2.1441", "Longitude: -59.0002", "Altitude: 45 m"],
    ["Distromet RD-80 data file", "Station {est}", "Operator: field team", "Integration time {passo} s"],
    ["Dados do disdrometro {est}", "Exportado do banco em 03/02/2025 10:15", "Registros a cada {passo} s"],
    ["site={est}", "instrument=RD80", "serial=212223202", "version=2.1"],
]
COMENTARIOS = ["#", "%", "//", "!", "*", ";", "#", "#", "%"]


@dataclass
class Campo:
    arquivos: list[Path]
    certo: pd.DataFrame                    # índice em UTC, no início do intervalo; contagens e Interval
    descricao: str
    fuso: str
    marca: str
    passo: int
    escolhas: dict = field(default_factory=dict)


def simular(inicio: pd.Timestamp, n: int, passo: int, rng, seco: bool = False) -> pd.DataFrame:
    """Chuva simulada (Marshall-Palmer e Poisson por classe), com a taxa e a chuva como o aparelho as grava."""
    c = constantes_rd80()
    D, v, dD = (np.asarray(c[k], float) for k in ("drop_mean_diam", "fall_vell", "delta_diam"))
    area = float(c["sensor_area"])
    taxa = np.zeros(n)
    if not seco:
        for _ in range(int(rng.integers(3, 7))):
            meio, meia = rng.uniform(0.05, 0.95) * n, rng.uniform(0.01, 0.07) * n
            x = (np.arange(n) - meio) / meia
            dentro = np.abs(x) < 1
            taxa[dentro] = np.maximum(taxa[dentro], 0.05 + rng.choice([1.5, 6.0, 25.0, 70.0]) * np.cos(np.pi * x[dentro] / 2) ** 2)
    lam = 4.1 * np.power(np.where(taxa > 0, taxa, 1.0), -0.21)
    esperado = 8000.0 * np.exp(-lam[:, None] * D) * v * area * passo * dD
    gotas = np.where(taxa[:, None] > 0, rng.poisson(esperado), 0)
    garoa = (taxa == 0) & (rng.random(n) < (0.004 if seco else 0.03))
    gotas[garoa, :4] = rng.poisson([1.5, 1.0, 0.6, 0.2], size=(int(garoa.sum()), 4))
    ri = np.round((np.pi / 6) * 3.6e-3 / (area * passo) * (gotas * D ** 3).sum(axis=1), 4)
    df = pd.DataFrame(gotas, columns=CONTAGENS, index=pd.date_range(inicio, periods=n, freq=f"{passo}s"))
    df["Interval"], df["RI"], df["RA"] = passo, ri, np.round(ri * passo / 3600, 4)
    df["RAT"] = np.round(rng.uniform(0, 80) + df["RA"].cumsum(), 4)
    return df


def _um(rng, opcoes, pesos=None):
    return opcoes[int(rng.choice(len(opcoes), p=None if pesos is None else np.asarray(pesos, float) / sum(pesos)))]


def _escolher(rng) -> dict:
    tempo = _um(rng, list(TEMPOS), list(TEMPOS.values()))
    sep = _um(rng, [",", ";", "\t", "|", "espacos"], [25, 18, 25, 7, 25])
    data, hora = _um(rng, DATAS), _um(rng, HORAS)
    if sep == "espacos":
        if tempo in ("juntas", "mes_escrito"):
            tempo = "data_hora"
        hora = hora if " " not in hora else "%H:%M:%S"
    passo = _um(rng, [p for p, _ in PASSOS], [w for _, w in PASSOS])
    if passo < 60 and hora in ("%H:%M", "%H%M"):
        hora = "%H:%M:%S"
    com_fuso = tempo not in ("iso", "iso_deslocamento", "unix", "unix_ms", "hora_no_cabecalho")
    cabecalho = _um(rng, ["normal", "sem", "comentado", "indice_sem_nome", "uma_a_menos"], [64, 13, 11, 7, 5])
    if tempo in ("partes", "partes_dia_do_ano", "data_e_partes") and cabecalho in ("indice_sem_nome", "uma_a_menos"):
        cabecalho = "normal"
    return {
        "tempo": tempo, "sep": sep, "data": data, "hora": hora, "passo": passo,
        "fuso": _um(rng, FUSOS, [50, 18, 14, 10, 8]) if com_fuso else FUSOS[0],
        "marca": "fim" if rng.random() < 0.3 else "inicio",
        "decimal": "," if sep not in (",", "espacos") and rng.random() < 0.3 else ".",
        "cabecalho": cabecalho, "nomes": int(rng.integers(len(NOMES))),
        "ordem_partes": _um(rng, ["ymd", "ymd", "dmy", "mdy"]), "segundos": bool(rng.random() < 0.5),
        "hhmm": bool(rng.random() < 0.5), "ano_curto": bool(rng.random() < 0.15),
        "em_espanhol_ou_pt": bool(rng.random() < 0.5),
        "preambulo": int(rng.integers(len(PREAMBULOS))) if rng.random() < 0.3 else None,
        "comentario": _um(rng, COMENTARIOS) if rng.random() < 0.3 else None, "n_comentarios": int(rng.integers(1, 9)),
        "unidades": bool(rng.random() < 0.15), "sobra_no_fim": bool(sep != "espacos" and rng.random() < 0.12),
        "ausente": _um(rng, ["-9999", "-99.99", "NaN", "NAN", "-999.0", "", "-Inf"]) if rng.random() < 0.35 else None,
        "extras": [e for e in ("registro", "bateria", "temperatura", "dmax", "z") if rng.random() < 0.22],
        "colunas": _um(rng, ["todas", "sem_interval", "sem_interval_nem_rat", "so_ri"], [40, 25, 20, 15]),
        "bloco_trocado": bool(rng.random() < 0.3), "decrescente": bool(rng.random() < 0.05),
        "gz": bool(rng.random() < 0.12), "crlf": bool(rng.random() < 0.35), "latin1": bool(rng.random() < 0.12),
        "bom": bool(rng.random() < 0.05), "ingles": bool(rng.random() < 0.4), "seco": bool(rng.random() < 0.06),
        "arquivos": int(_um(rng, [1, 2, 3], [45, 25, 30])), "segundo_inicial": int(_um(rng, [0, 10, 40, 50], [80, 8, 6, 6])),
    }


def _tempo(e: dict, locais: pd.DatetimeIndex, utc: pd.DatetimeIndex) -> tuple[list[tuple[str, list[str]]], str]:
    """Colunas de tempo (nome, valores) e a frase da descrição que as explica."""
    en, k = e["ingles"], e["tempo"]
    por_extenso = lambda pt, ing: ing if en else pt  # noqa: E731
    fmt = lambda t, f: [x.strftime(f) for x in t]  # noqa: E731
    if k == "data_hora":
        return [(por_extenso("Data", "Date"), fmt(locais, e["data"])), (por_extenso("Hora", "Time"), fmt(locais, e["hora"]))], ""
    if k == "juntas":
        return [(por_extenso("DataHora", "DateTime"), fmt(locais, f"{e['data']} {e['hora']}"))], ""
    if k == "iso":
        f = "%Y-%m-%dT%H:%M:%SZ" if e["segundos"] else "%Y-%m-%d %H:%M:%S+00:00"
        return [("timestamp", fmt(utc, f))], ""
    if k == "iso_deslocamento":
        return [("timestamp", fmt(utc - pd.Timedelta(4, "h"), "%Y-%m-%dT%H:%M:%S-04:00"))], ""
    if k in ("partes", "partes_dia_do_ano", "data_e_partes"):
        ano = "%y" if e["ano_curto"] else "%Y"
        hm = [("HHMM", "%H%M")] if e["hhmm"] and e["passo"] % 60 == 0 and not e["segundo_inicial"] else \
            [(por_extenso("hora", "hour"), "%H"), (por_extenso("minuto", "min"), "%M")] + \
            ([(por_extenso("segundo", "sec"), "%S")] if e["segundos"] or e["passo"] < 60 or e["segundo_inicial"] else [])
        if k == "partes_dia_do_ano":
            partes = [(por_extenso("ano", "year"), ano), (por_extenso("dia_do_ano", "doy"), "%j")]
        elif k == "data_e_partes":
            partes = [(por_extenso("data", "date"), e["data"])]
        else:
            tres = {"y": (por_extenso("ano", "year"), ano), "m": (por_extenso("mes", "month"), "%m"),
                    "d": (por_extenso("dia", "day"), "%d")}
            partes = [tres[c] for c in e["ordem_partes"]]
        sem_zero = e["segundos"]                      # metade dos loggers não completa com zeros: 2024 3 5 1 2
        colunas = [(n, [str(int(x)) if sem_zero and x.isdigit() else x for x in fmt(locais, f)]) for n, f in partes + hm]
        return colunas, por_extenso(f"A data e a hora estão em {len(colunas)} colunas ({', '.join(c[0] for c in colunas)}).",
                                    f"Date and time are split in {len(colunas)} columns ({', '.join(c[0] for c in colunas)}).")
    if k in ("excel", "matlab"):
        dias = (locais - pd.Timestamp("1899-12-30")) / pd.Timedelta(1, "D") + (693960 if k == "matlab" else 0)
        frase = por_extenso("A data é um número de série do " + ("MATLAB (datenum)." if k == "matlab" else "Excel."),
                            "The date is a " + ("MATLAB datenum." if k == "matlab" else "spreadsheet serial number."))
        return [("datenum" if k == "matlab" else "serial", [f"{x:.8f}" for x in dias])], frase
    if k in ("unix", "unix_ms"):
        s = (utc - pd.Timestamp("1970-01-01")) // pd.Timedelta(1, "s")
        return [("epoch", [str(int(x) * (1000 if k == "unix_ms" else 1)) for x in s])], ""
    if k == "mes_escrito":
        f = _um(np.random.default_rng(len(locais)), ["%d-%b-%Y %H:%M:%S", "%d %b %Y %H:%M:%S", "%b %d %Y %H:%M:%S"])
        v = fmt(locais, f)
        if e["em_espanhol_ou_pt"] and not en:
            v = [x.replace(t.strftime("%b"), MESES_PT[t.month - 1]) for x, t in zip(v, locais)]
        return [(por_extenso("DataHora", "DateTime"), v)], ""
    if k == "data_no_nome":
        return [(por_extenso("Hora", "Time"), fmt(locais, e["hora"]))], por_extenso(
            "A data está só no nome do arquivo.", "The date is only in the file name.")
    if k == "data_no_cabecalho":
        return [(por_extenso("Hora", "Time"), fmt(locais, e["hora"]))], por_extenso(
            "A data está só no começo do arquivo.", "The date is only at the top of the file.")
    if k == "hora_no_cabecalho":
        fim = utc + pd.Timedelta(e["passo"], "s")
        return [("MM:SS:mmm MM:SS:mmm", [f"{a:%M:%S}:000-{b:%M:%S}:000" for a, b in zip(utc, fim)])], por_extenso(
            "A 1ª linha traz o ano, o dia do ano e a hora (AAJJJHH); cada linha começa com o início e o fim do intervalo.",
            "The first line has the year, day of year and hour (YYJJJHH); each row has the start and end of the interval.")
    fim = locais + pd.Timedelta(e["passo"], "s")      # faixa
    ini = locais - pd.Timedelta(e["passo"], "s") if e["marca"] == "fim" else locais
    fim = locais if e["marca"] == "fim" else fim
    junta = "_" if e["sep"] == "espacos" else " "
    return [("periodo", [f"{a:%Y-%m-%d}{junta}{a:%H:%M:%S}/{b:%Y-%m-%d}{junta}{b:%H:%M:%S}" for a, b in zip(ini, fim)])], por_extenso(
        "Cada linha começa com o início e o fim do intervalo.", "Each row starts with the start and end of the interval.")


def _escrever(e: dict, df: pd.DataFrame, pasta: Path, i: int, est: str) -> tuple[Path, str]:
    passo, sep, en = e["passo"], e["sep"], e["ingles"]
    utc = df.index
    marcado = utc + pd.Timedelta(passo, "s") if e["marca"] == "fim" and e["tempo"] != "hora_no_cabecalho" else utc
    fuso = e["fuso"][0]
    locais = marcado if fuso == "UTC" else marcado.tz_localize("UTC").tz_convert(fuso).tz_localize(None)
    num = lambda v, c=4: (f"{v:.{c}f}".replace(".", ",") if e["decimal"] == "," else f"{v:.{c}f}")  # noqa: E731
    colunas, frase = _tempo(e, locais, marcado)
    cont, n_int, n_ri, n_ra, n_rat, n_st = NOMES[e["nomes"]]
    diam = constantes_rd80()["drop_mean_diam"]
    classes = list(range(20, 0, -1)) if e["decrescente"] else list(range(1, 21))
    contagens = [(cont.format(i=c, d=diam[c - 1]), [str(int(x)) for x in df[f"n{c}"]]) for c in classes]
    chuva = [(n_ri, [num(x) for x in df["RI"]])]
    if e["colunas"] != "so_ri":
        chuva.append((n_ra, [num(x) for x in df["RA"]]))
    if e["colunas"] in ("todas", "sem_interval"):
        chuva.append((n_rat, [num(x) for x in df["RAT"]]))
    if "dmax" in e["extras"]:
        tem = (df[CONTAGENS].to_numpy() > 0) * np.asarray(diam)
        chuva.insert(0, ("Dmax", [num(x) for x in tem.max(axis=1)]))
    if "z" in e["extras"]:
        soma = (df[CONTAGENS].to_numpy() * np.asarray(diam) ** 6).sum(axis=1)
        chuva.append(("Z", [num(10 * np.log10(x)) if x > 0 else "-Inf" for x in soma]))
    antes = [("RECORD", [str(j + 1) for j in range(len(df))])] if "registro" in e["extras"] else []
    intervalo = [(n_int, [str(passo)] * len(df))] if e["colunas"] == "todas" else []
    fim = [(n, [num(b + 0.3 * np.sin(j / 50), 2) for j in range(len(df))])
           for n, b in (("BattV", 12.6), ("PTemp", 27.4)) if {"BattV": "bateria", "PTemp": "temperatura"}[n] in e["extras"]]
    meio = [*chuva, *contagens] if e["bloco_trocado"] else [*contagens, *chuva]
    medidas = intervalo + meio
    n_tempo = len(colunas)
    if e["ausente"] is not None and len(df) > 20:     # minutos sem medição: todas as medidas viram o código
        for j in np.random.default_rng(i + len(df)).choice(np.arange(2, len(df) - 2), 5, replace=False):
            for _, v in chuva + contagens:
                v[j] = e["ausente"].replace(".", e["decimal"]) if e["ausente"] else ("NaN" if sep == "espacos" else "")
            df.iloc[j, :20] = np.nan
    tudo = (antes + colunas if e["cabecalho"] in ("normal", "sem", "comentado") else colunas + antes) + medidas + fim
    if e["cabecalho"] == "uma_a_menos":               # R: a coluna dos números das linhas não tem nome
        tudo = [("", [f'"{j + 1}"' for j in range(len(df))])] + tudo
    nomes = [n for n, _ in tudo]
    if e["cabecalho"] == "indice_sem_nome":
        nomes[0] = ""
    if e["cabecalho"] == "uma_a_menos":
        nomes = nomes[1:]
    if sep == "espacos" and e["tempo"] != "hora_no_cabecalho":
        nomes = [n.replace(" ", "_") for n in nomes]
    larg = [max(len(v) for v in x[1]) for x in tudo]

    def juntar(campos, dados=False):
        if sep == "espacos":
            if dados or len(campos) == len(larg):
                return "  ".join(c.rjust(max(w, len(nomes[j]) if len(nomes) == len(larg) else 0))
                                 for j, (c, w) in enumerate(zip(campos, larg)))
            return "  ".join(campos)
        return sep.join(campos) + (sep if e["sobra_no_fim"] else "")

    linhas, base = [], locais[0]
    if e["tempo"] == "hora_no_cabecalho":
        linhas.append(f"Distromet RD-80 (SN: 212{i}202) Time (YYJJJHH): {utc[0]:%y%j%H} UTC")
    if e["preambulo"] is not None:
        linhas += [x.format(est=est, passo=passo) for x in PREAMBULOS[e["preambulo"]]]
    if e["tempo"] == "data_no_cabecalho":
        f = {"%H:%M:%S.000": "%Y-%m-%d"}.get(e["hora"], e["data"] if e["data"] not in ("%Y%j", "%Y-%j", "%y%m%d") else "%Y-%m-%d")
        linhas.append(("Date: " if en else "Data: ") + base.strftime(f))
    if e["comentario"]:
        linhas += [f"{e['comentario']} {x}" for x in ["RD-80 " + est, "1 registro por intervalo", "contagens por classe",
                                                      "", "unidades: mm, mm/h", "ver manual", "arquivo bruto", "fim"][:e["n_comentarios"]]]
    if e["cabecalho"] == "comentado":
        linhas.append((e["comentario"] or "#") + " " + juntar(nomes))
    elif e["cabecalho"] != "sem":
        linhas.append(juntar(nomes))
        if e["unidades"] and len(nomes) == len(tudo):
            u = {n_int: "s", n_ri: "mm/h", n_ra: "mm", n_rat: "mm"}
            linhas.append(juntar([u.get(n, "-") for n in nomes]))
    if e["comentario"] and e["cabecalho"] not in ("comentado",):   # o comentário vem sempre no começo do arquivo
        c = [x for x in linhas if x.startswith(e["comentario"])]
        linhas = c + [x for x in linhas if not x.startswith(e["comentario"])]
    linhas += [juntar([v[j] for _, v in tudo], dados=True) for j in range(len(df))]

    ext = ".csv" if sep in (",", ";") else ".dat" if sep == "espacos" else ".txt"
    if e["tempo"] == "data_no_nome":
        f = e["data"] if "/" not in e["data"] else "%Y%m%d"
        nome = f"rd80_{base.strftime(f)}{ext}"
    else:
        nome = f"{est.lower()}_{i + 1:03d}{ext}"
    texto = ("\r\n" if e["crlf"] else "\n").join(linhas) + ("\r\n" if e["crlf"] else "\n")
    dados = (b"\xef\xbb\xbf" if e["bom"] and not e["latin1"] else b"") + texto.encode("latin-1" if e["latin1"] else "utf-8")
    caminho = pasta / (nome + (".gz" if e["gz"] else ""))
    caminho.write_bytes(gzip.compress(dados) if e["gz"] else dados)
    e["colunas_de_tempo"] = n_tempo
    return caminho, frase


def _descricao(e: dict, frase: str) -> str:
    en, passo = e["ingles"], e["passo"]
    cada = {30: ("a cada 30 segundos", "every 30 seconds"), 60: ("por minuto", "per minute"),
            120: ("a cada 2 minutos", "every 2 minutes"), 300: ("a cada 5 minutos", "every 5 minutes")}[passo][en]
    relogio = "" if e["tempo"] in ("iso_deslocamento",) else (f"clock {e['fuso'][2]}" if en else f"relógio {e['fuso'][1]}")
    if e["tempo"] in ("hora_no_cabecalho", "faixa"):
        marca = ""
    elif en:
        marca = f"timestamps at the {'END' if e['marca'] == 'fim' else 'start'} of each interval"
    else:
        marca = f"horário no {'FIM' if e['marca'] == 'fim' else 'início'} do intervalo"
    partes = [("One RD-80 record " if en else "Um registro do RD-80 ") + cada, relogio, marca]
    n, *resto = NOMES[e["nomes"]]
    c1, c20 = (n.format(i=i, d=constantes_rd80()["drop_mean_diam"][i - 1]) for i in (1, 20))
    texto = "; ".join(p for p in partes if p) + ". " + (frase + " " if frase else "")
    if e["cabecalho"] in ("normal", "comentado", "indice_sem_nome", "uma_a_menos"):
        texto += (f"{c1} to {c20} are the drop counts of the 20 classes and {resto[1]} the rain rate." if en else
                  f"{c1} a {c20} são as gotas das 20 classes e {resto[1]} é a taxa de chuva.")
    else:
        texto += ("No column names; the 20 class counts and the instrument rain rate are in the file." if en else
                  "Sem nomes de coluna; o arquivo tem as 20 contagens e a taxa de chuva do aparelho.")
    return texto


def sortear(rng, pasta: Path, minutos: int = 720, **forcar) -> Campo:
    """Um formato ao acaso, com 1 a 3 arquivos seguidos. `forcar`: escolhas fixas, ex.: seco=True."""
    pasta.mkdir(parents=True, exist_ok=True)
    e = {**_escolher(rng), **forcar}
    passo, por_arquivo = e["passo"], max(60, minutos * 60 // e["passo"])
    inicio = pd.Timestamp("2019-01-01") + pd.Timedelta(int(rng.integers(0, 2100 * 1440)), "min")
    if e["tempo"] == "hora_no_cabecalho":             # um arquivo por hora cheia
        inicio, por_arquivo, e["arquivos"], e["segundo_inicial"], e["marca"] = \
            inicio.floor("h"), 3600 // passo, max(3, 2 * e["arquivos"]), 0, "inicio"
        e["cabecalho"] = "normal" if e["cabecalho"] != "sem" else "sem"
    elif e["tempo"] in ("data_no_nome", "data_no_cabecalho"):     # um arquivo por dia, na hora do relógio
        local = pd.Timestamp(inicio.normalize()).tz_localize(e["fuso"][0], nonexistent="shift_forward", ambiguous=True)
        inicio = local.tz_convert("UTC").tz_localize(None) - pd.Timedelta(passo if e["marca"] == "fim" else 0, "s")
        por_arquivo, e["segundo_inicial"] = 86400 // passo, 0
    seg = e["segundo_inicial"] if not (e["hora"] in ("%H:%M", "%H%M") and e["tempo"] in ("data_hora", "juntas")) else 0
    e["segundo_inicial"] = seg
    inicio = inicio.floor(f"{passo}s") + pd.Timedelta(seg if passo >= 60 else 0, "s")
    n = por_arquivo * e["arquivos"]
    df = simular(inicio, n, passo, rng, e["seco"])
    est = _um(rng, ["CAMPINA", "SITE_B", "OUTEIRO", "czc", "torre2"])
    arquivos, frase, partes = [], "", []
    for i in range(e["arquivos"]):
        bloco = df.iloc[i * por_arquivo:(i + 1) * por_arquivo].copy()
        bloco[CONTAGENS] = bloco[CONTAGENS].astype(float)
        a, frase = _escrever(e, bloco, pasta, i, est)
        arquivos.append(a)
        partes.append(bloco)
    return Campo(arquivos, pd.concat(partes)[[*CONTAGENS, "Interval"]], _descricao(e, frase), e["fuso"][0], e["marca"], passo, e)
