"""Chat sobre os dados do ATTO-Campina, para o painel.

Responde a partir do que a rotina já produziu: o livro dos dias (chuva de cada aparelho,
intensidade máxima, temperatura, umidade, pressão, minutos com dado), a última rodada, a auditoria e a última
validação.
Nada é inventado: a pergunta cuja resposta não está nesses dados recebe "não está nos dados".

- As contas são sempre feitas aqui, em Python: chuva de um dia, de um mês ou de um período,
  dias com chuva, o dia mais chuvoso, médias e extremos, dias com dado, alertas. Um modelo
  pequeno erra a soma de trinta números; esta parte não.
- Com modelo de linguagem (--llm), a pergunta pode ser qualquer uma. O modelo recebe a conta
  pronta, quando ela existe, e só as linhas do período perguntado: com menos texto, um modelo
  de 3 bilhões de parâmetros responde em segundos no processador, pelo Ollama
  (openai:qwen2.5:3b@http://localhost:11434/v1). Também serve um modelo por API.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from geracao_netcdf.estado import Estado
from geracao_netcdf.llm import por_que_caiu
from geracao_netcdf.produto import resumo_diario
from geracao_netcdf.validacao.parecer import ressalvas

ROTULO = {"rd80": "RD-80", "parsivel2": "Parsivel²", "met_campina": "estação meteorológica", "picarro": "Picarro",
          "maap": "MAAP", "efm": "medidor de campo elétrico", "gnss": "GNSS", "ceilometro": "ceilômetro", "mrr": "radar de chuva"}
ORDEM = ["rd80", "parsivel2", "met_campina"]
MESES = {m: i + 1 for i, m in enumerate(["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho",
                                         "agosto", "setembro", "outubro", "novembro", "dezembro"])}
CHOVEU = 0.2                   # mm: menos que isso num dia é orvalho ou uma gota só
UM_DIA = pd.Timedelta(1, unit="D")
INSTRUCOES = (
    "Você responde perguntas sobre os dados do sítio ATTO-Campina (Amazônia): disdrômetros RD-80 e "
    "Parsivel² e estação meteorológica. Use SÓ os dados abaixo. Se houver uma conta pronta, use os "
    "números dela, sem refazer a conta. Se a resposta não estiver nos dados, diga que não está nos "
    "dados processados. Responda em português, em poucas frases, com números, unidades e datas (UTC). "
    "Chuva em mm; temperatura em °C; pressão em hPa.")


# --------------------------------------------------------------------------
# os dados
# --------------------------------------------------------------------------

def dias_disponiveis(saida: str | Path) -> list[pd.Timestamp]:
    dias = set()
    for nc in Path(saida).glob("*/*.nc"):
        m = re.search(r"\.(\d{8})\.000000\.nc$", nc.name)
        if m:
            dias.add(pd.Timestamp(m.group(1)))
    return sorted(dias)


def aparelhos_disponiveis(saida: str | Path) -> list[str]:
    return sorted(p.name for p in Path(saida).iterdir() if p.is_dir() and any(p.glob("*.nc")))


def contexto(saida: str | Path, hoje: pd.Timestamp | None = None) -> dict:
    """A tabela diária vem do livro dos dias, sem reabrir os NetCDFs (uma pasta gerada por uma
    versão antiga não tem o livro: aí lê os NetCDFs)."""
    saida = Path(saida)
    resumo = Estado(saida).tabela()
    if resumo.empty:
        resumo = resumo_diario(saida, dias_disponiveis(saida), aparelhos_disponiveis(saida))
    # até a versão 1.14, a conferência do gerador se chamava auditoria.json
    feito = next((p for p in (saida / "conferencia.json", saida / "auditoria.json") if p.exists()), None)
    conf = json.loads(feito.read_text(encoding="utf-8")) if feito else {}
    aud = saida / "validacao" / "auditoria.json"
    aud = json.loads(aud.read_text(encoding="utf-8")) if aud.exists() else {}
    com = resumo[resumo["cobertura"].fillna(0) > 0] if "cobertura" in resumo else resumo
    dias = [pd.Timestamp(d) for d in sorted(com["dia"].unique())] if len(com) else []
    hoje = hoje if hoje is not None else pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    val = {}
    if (saida / "validacao" / "validacao.json").exists():
        val = json.loads((saida / "validacao" / "validacao.json").read_text(encoding="utf-8"))
    return {"resumo": resumo, "conferencia": conf, "auditoria": aud, "validacao": val, "saida": saida, "dias": dias, "hoje": hoje.normalize()}


# --------------------------------------------------------------------------
# o período da pergunta
# --------------------------------------------------------------------------

def _simples(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")


@dataclass
class Periodo:
    inicio: pd.Timestamp
    fim: pd.Timestamp                      # inclusive
    texto: str

    @property
    def um_dia(self) -> bool:
        return self.inicio == self.fim


def _dia(d: pd.Timestamp) -> Periodo:
    return Periodo(d, d, f"em {d:%d/%m/%Y}")


def _entre(a: pd.Timestamp, b: pd.Timestamp) -> Periodo:
    a, b = min(a, b), max(a, b)
    return _dia(a) if a == b else Periodo(a, b, f"de {a:%d/%m/%Y} a {b:%d/%m/%Y}")


def _mes(ano: int, mes: int) -> Periodo:
    a = pd.Timestamp(ano, mes, 1)
    nome = [m for m, i in MESES.items() if i == mes][0].replace("marco", "março")
    return Periodo(a, a + pd.offsets.MonthEnd(0), f"em {nome} de {ano}")


def _ano(texto: str | None, mes: int, dia: int, hoje: pd.Timestamp) -> int:
    """Sem o ano, é a última vez que essa data aconteceu."""
    if texto:
        a = int(texto)
        return a + 2000 if a < 100 else a
    return hoje.year if (mes, dia) <= (hoje.month, hoje.day) else hoje.year - 1


def periodo(pergunta: str, ctx: dict) -> Periodo | None:
    """O período de que a pergunta fala; None se ela não diz. Data impossível: ValueError."""
    p, hoje = _simples(pergunta), ctx["hoje"]
    dias = ctx["dias"]
    nomes = "|".join(MESES)

    def ts(ano, mes, dia) -> pd.Timestamp:
        try:
            return pd.Timestamp(int(ano), int(mes), int(dia))
        except ValueError:
            raise ValueError(f"a data {int(dia):02d}/{int(mes):02d}/{ano} não existe") from None

    datas = []                                         # todas as datas escritas, na ordem
    for m in re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b|\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", p):
        if m.group(1):
            datas.append((ts(m.group(1), m.group(2), m.group(3)), True))
        else:
            d, mes, ano = int(m.group(4)), int(m.group(5)), m.group(6)
            datas.append((ts(_ano(ano, mes, d, hoje), mes, d), bool(ano)))
    if len(datas) >= 2 and re.search(r"\b(a|ate|e|ao)\b", p):
        (a, tem_a), (b, _) = datas[0], datas[1]
        if not tem_a and a > b:                        # "de 20/12 a 05/01/2027"
            a = a.replace(year=a.year - 1)
        elif not tem_a and a.year != b.year and a.replace(year=b.year) <= b:
            a = a.replace(year=b.year)
        return _entre(a, b)
    if datas:
        return _dia(datas[0][0])
    m = re.search(rf"\b(\d{{1,2}})(?:o)?\s*(?:a|ate|e)\s*(\d{{1,2}})\s+de\s+({nomes})(?:\s+de\s+(\d{{4}}))?", p)
    if m:
        mes = MESES[m.group(3)]
        ano = _ano(m.group(4), mes, int(m.group(1)), hoje)
        return _entre(ts(ano, mes, m.group(1)), ts(ano, mes, m.group(2)))
    m = re.search(rf"\b(\d{{1,2}})(?:o)?\s+de\s+({nomes})(?:\s+de\s+(\d{{4}}))?", p)
    if m:
        mes = MESES[m.group(2)]
        return _dia(ts(_ano(m.group(3), mes, int(m.group(1)), hoje), mes, m.group(1)))
    m = re.search(rf"\b({nomes})\b(?:\s*(?:de|/)?\s*(\d{{4}}))?", p)
    if m:
        mes = MESES[m.group(1)]
        return _mes(_ano(m.group(2), mes, 1, hoje), mes)
    m = re.search(r"\b(?:semana|w)\s*-?(\d{1,2})(?:\s*(?:de|/)?\s*(\d{4}))?\b", p)
    if m and 1 <= int(m.group(1)) <= 53:
        a = pd.Timestamp.fromisocalendar(int(m.group(2) or hoje.isocalendar()[0]), int(m.group(1)), 1)
        return Periodo(a, a + 6 * UM_DIA, f"na semana {m.group(1)} ({a:%d/%m} a {a + 6 * UM_DIA:%d/%m/%Y})")
    m = re.search(r"\bultim[oa]s?\s+(\d{1,3})\s+dias\b", p)
    if m:
        return _entre(hoje - int(m.group(1)) * UM_DIA, hoje - UM_DIA)
    segunda = hoje - hoje.weekday() * UM_DIA
    if re.search(r"semana passada|ultima semana", p):
        return _entre(segunda - 7 * UM_DIA, segunda - UM_DIA)
    if re.search(r"(esta|essa|nesta|nessa|desta|dessa) semana", p):
        return _entre(segunda, hoje)
    if re.search(r"mes passado|ultimo mes", p):
        a = hoje.replace(day=1) - UM_DIA
        return _mes(a.year, a.month)
    if re.search(r"(este|esse|neste|nesse|deste|desse) mes", p):
        return _mes(hoje.year, hoje.month)
    if "anteontem" in p:
        return _dia(hoje - 2 * UM_DIA)
    if "ontem" in p:
        return _dia(hoje - UM_DIA)
    if re.search(r"\bhoje\b", p):
        return _dia(hoje)
    if dias and "ultimo dia" in p:
        return _dia(dias[-1])
    m = re.search(r"\b(20\d\d)\b", p)
    if m:
        ano = int(m.group(1))
        return Periodo(pd.Timestamp(ano, 1, 1), pd.Timestamp(ano, 12, 31), f"em {ano}")
    return None


# --------------------------------------------------------------------------
# as contas
# --------------------------------------------------------------------------

def _n(x: float, casas: int = 1) -> str:
    return f"{x:.{casas}f}".replace(".", ",")


def _recorte(ctx: dict, per: Periodo) -> pd.DataFrame:
    r = ctx["resumo"]
    if not len(r):
        return r
    return r[(r["dia"] >= f"{per.inicio:%Y-%m-%d}") & (r["dia"] <= f"{per.fim:%Y-%m-%d}")]


def _aparelhos(t: pd.DataFrame) -> list[str]:
    presentes = set(t["aparelho"]) if len(t) else set()
    return [a for a in ORDEM if a in presentes] + sorted(presentes - set(ORDEM))


def _com_dado(t: pd.DataFrame, coluna: str = "chuva_mm") -> pd.DataFrame:
    return t[t[coluna].notna()] if coluna in t else t.iloc[0:0]


def _n_dias(per: Periodo, ctx: dict) -> int:
    """Dias do período que já passaram."""
    fim = min(per.fim, ctx["hoje"] - UM_DIA)
    return max(0, (fim - per.inicio).days + 1)


def _incompleto(t: pd.DataFrame, n_dias: int) -> str:
    """O total de um período só vale pelos dias com dado: diz quantos faltam."""
    bons = int((t["cobertura"].fillna(0) >= 0.9).sum()) if "cobertura" in t else len(t)
    return "" if bons >= n_dias else f", com dado em {bons} dos {n_dias} dias"


def _falsa(x: pd.DataFrame) -> str:
    """Quanto do total é o padrão que o RD-80 grava quando a energia oscila."""
    falsa = float(x["chuva_falsa_mm"].fillna(0).sum()) if "chuva_falsa_mm" in x else 0.0
    if falsa < 0.05:
        return ""
    return f", dos quais {_n(falsa)} mm são falsos, do padrão eletrônico: sem eles, {_n(x['chuva_mm'].sum() - falsa)} mm"


def _chuva(per: Periodo, ctx: dict) -> str:
    t = _com_dado(_recorte(ctx, per))
    if t.empty:
        return _sem_dado(per, ctx)
    partes = []
    for a in _aparelhos(t):
        x = t[t["aparelho"] == a]
        pico = x.loc[x["intensidade_max_mm_h"].fillna(0).idxmax()]
        if per.um_dia:
            parcial = f", com dado em {x['cobertura'].iloc[0]:.0%} do dia" if x["cobertura"].iloc[0] < 0.9 else ""
            partes.append(f"{ROTULO.get(a, a)}: {_n(x['chuva_mm'].iloc[0])} mm "
                          f"(máx. {_n(pico['intensidade_max_mm_h'] or 0)} mm/h{parcial}){_falsa(x)}")
        else:
            chuvosos = int((x["chuva_mm"] >= CHOVEU).sum())
            partes.append(f"{ROTULO.get(a, a)}: {_n(x['chuva_mm'].sum())} mm em {chuvosos} dia(s) de chuva "
                          f"(máx. {_n(pico['intensidade_max_mm_h'] or 0)} mm/h em "
                          f"{pd.Timestamp(pico['dia']):%d/%m}{_incompleto(x, _n_dias(per, ctx))}){_falsa(x)}")
    return f"Chuva {per.texto} (UTC): " + "; ".join(partes) + "." + _ressalvas(per, ctx, _aparelhos(t))


def _ressalvas(per: Periodo, ctx: dict, aparelhos: list[str]) -> str:
    """O que a validação aponta nestes dias, para o número não sair sem o aviso."""
    ruins = _nao_fecharam(ctx, per, aparelhos)
    aviso = " Atenção, a auditoria do segundo agente não fechou: " + "; ".join(ruins[:3]) + "." if ruins else ""
    if "saida" not in ctx:
        return aviso
    partes = []
    for r in ressalvas(ctx["saida"], f"{per.inicio:%Y-%m-%d}", f"{per.fim:%Y-%m-%d}"):
        if r["aparelho"] in aparelhos and (r["eventos"] or r["mm"] >= 1 or r["causa"] == "mudo"):
            quem = f"aceito por {r['decisao']['por']}" if r["decisao"] else "esperando decisão"
            minutos = f" ({r['motivo']})" if r.get("minutos") else ""
            partes.append(f"{ROTULO.get(r['aparelho'], r['aparelho'])} de {pd.Timestamp(r['de']):%d/%m/%Y} a "
                          f"{pd.Timestamp(r['ate']):%d/%m/%Y}, {r['o_que_fazer']}{minutos} ({quem})")
    return aviso + (" Validação: " + "; ".join(partes[:3]) + "." if partes else "")


def _nao_fecharam(ctx: dict, per: Periodo | None, aparelhos: list[str] | None = None) -> list[str]:
    """Os arquivos do período que o auditor não aprovou."""
    fora = []
    for p in (ctx.get("auditoria") or {}).get("dias", {}).values():
        d = pd.Timestamp(p["dia"])
        if p["parecer"] in ("não confere", "sem NetCDF") and (per is None or per.inicio <= d <= per.fim) and (aparelhos is None or p["aparelho"] in aparelhos):
            fora.append(f"{ROTULO.get(p['aparelho'], p['aparelho'])}, {d:%d/%m/%Y}, {p['problemas'][0]}")
    return fora


def _auditoria(per: Periodo | None, ctx: dict) -> str:
    """O que o segundo agente achou ao conferir os arquivos com o bruto."""
    dias = [p for p in (ctx.get("auditoria") or {}).get("dias", {}).values()
            if per is None or per.inicio <= pd.Timestamp(p["dia"]) <= per.fim]
    vistos = [p for p in dias if p["parecer"] in ("confere", "não confere", "sem NetCDF")]
    if not vistos:
        return "O segundo agente ainda não auditou arquivos " + (per.texto if per else "nesta pasta") + ": rode o atto-campina-validar --ontem."
    certos = sum(p["parecer"] == "confere" for p in vistos)
    texto = f"O segundo agente auditou {len(vistos)} arquivos{' ' + per.texto if per else ''}, e {'todos' if certos == len(vistos) else certos} conferem com o bruto."
    ruins = _nao_fecharam(ctx, per)
    return texto + (" Não fecharam: " + "; ".join(ruins[:5]) + "." if ruins else "")


def _parecer(per: Periodo | None, ctx: dict) -> str:
    """Se cada instrumento serve no período, segundo a última validação."""
    v = ctx.get("validacao") or {}
    if "parecer" not in v:
        return "Ainda não há validação nesta pasta: rode o atto-campina-validar."
    if per is None:
        return v["resumo"]["texto"]
    m = pd.DataFrame(v["parecer"]["meses"])
    m = m[(m["mes"] >= f"{per.inicio:%Y-%m}") & (m["mes"] <= f"{per.fim:%Y-%m}")]
    if m.empty:
        return f"A última validação, de {v['periodo'][0]} a {v['periodo'][1]}, não cobre o período."
    partes = []
    for a in _aparelhos(m):
        x = m[m["aparelho"] == a]
        c = x["parecer"].value_counts()
        partes.append(f"{ROTULO.get(a, a)}: " + (x["parecer"].iloc[0] if len(x) == 1 else ", ".join(
            f"{p} em {k} {'mês' if k == 1 else 'meses'}" for p, k in c.items())))
    texto = f"Parecer da validação {per.texto}: " + "; ".join(partes) + "."
    return texto + _ressalvas(per, ctx, _aparelhos(m))


def _mais_chuvoso(per: Periodo, ctx: dict) -> str:
    t = _com_dado(_recorte(ctx, per))
    if t.empty:
        return _sem_dado(per, ctx)
    partes = []
    for a in _aparelhos(t):
        x = t[t["aparelho"] == a]
        r = x.loc[x["chuva_mm"].idxmax()]
        partes.append(f"{ROTULO.get(a, a)}: {pd.Timestamp(r['dia']):%d/%m/%Y}, com {_n(r['chuva_mm'])} mm")
    return f"O dia mais chuvoso {per.texto}: " + "; ".join(partes) + "."


def _dias_de_chuva(per: Periodo, ctx: dict) -> str:
    t = _com_dado(_recorte(ctx, per))
    if t.empty:
        return _sem_dado(per, ctx)
    partes = [f"{ROTULO.get(a, a)}: {int((x['chuva_mm'] >= CHOVEU).sum())} de {len(x)} dia(s) com dado"
              for a in _aparelhos(t) for x in [t[t["aparelho"] == a]]]
    return f"Dias com chuva (pelo menos {_n(CHOVEU)} mm) {per.texto}: " + "; ".join(partes) + "."


def _tempo(per: Periodo, ctx: dict) -> str:
    t = _com_dado(_recorte(ctx, per), "temp_media")
    if t.empty:
        return _sem_dado(per, ctx, "A estação meteorológica não tem dado")
    if per.um_dia:
        r = t.iloc[0]
        return (f"{per.texto[0].upper()}{per.texto[1:]} (UTC): temperatura média {_n(r.temp_media)} °C (mín. "
                f"{_n(r.temp_min)}, máx. {_n(r.temp_max)}), umidade média {_n(r.umidade_media, 0)}% e pressão "
                f"média {_n(r.pressao_media_hpa)} hPa.")
    fria, quente = t.loc[t["temp_min"].idxmin()], t.loc[t["temp_max"].idxmax()]
    return (f"{per.texto[0].upper()}{per.texto[1:]} (UTC): temperatura média {_n(t['temp_media'].mean())} °C, "
            f"mínima de {_n(fria.temp_min)} em {pd.Timestamp(fria.dia):%d/%m} e máxima de {_n(quente.temp_max)} "
            f"em {pd.Timestamp(quente.dia):%d/%m}; umidade média {_n(t['umidade_media'].mean(), 0)}% e pressão "
            f"média {_n(t['pressao_media_hpa'].mean())} hPa{_incompleto(t, _n_dias(per, ctx))}.")


def _cobertura(per: Periodo, ctx: dict) -> str:
    t, n = _recorte(ctx, per), _n_dias(per, ctx)
    if t.empty:
        return _sem_dado(per, ctx)
    partes = []
    for a in _aparelhos(ctx["resumo"]):
        x = t[t["aparelho"] == a]
        cob = x["cobertura"].fillna(0) if "cobertura" in x else pd.Series(dtype=float)
        if per.um_dia:
            partes.append(f"{ROTULO.get(a, a)}: {cob.iloc[0]:.0%}" if len(cob) else f"{ROTULO.get(a, a)}: sem dado")
        else:
            partes.append(f"{ROTULO.get(a, a)}: {int((cob >= 0.9).sum())} dia(s) completo(s) e "
                          f"{int(((cob > 0) & (cob < 0.9)).sum())} pela metade, de {n}")
    return f"Dado {per.texto} (UTC): " + "; ".join(partes) + "."


def _sem_dado(per: Periodo, ctx: dict, comeco: str = "Não há dado processado") -> str:
    texto = f"{comeco} {per.texto}."
    if ctx["dias"] and per.inicio > ctx["dias"][-1]:
        texto += f" O mais recente é de {ctx['dias'][-1]:%d/%m/%Y}: o FTP recebe o dado em lote, no dia seguinte."
    elif ctx["dias"] and per.fim < ctx["dias"][0]:
        texto += f" O mais antigo é de {ctx['dias'][0]:%d/%m/%Y}."
    return texto


def _alertas(ctx: dict) -> str:
    aud = ctx.get("conferencia") or {}
    if not aud:
        return "Ainda não há nenhuma rodada nesta pasta."
    al = [a for a in aud.get("achados", []) if a["nivel"] == "alerta"]
    titulo = aud.get("titulo", "Última rodada")
    ruins = _nao_fecharam(ctx, None)
    dele = " A auditoria do segundo agente não fechou: " + "; ".join(ruins[:3]) + "." if ruins else ""
    if not al:
        return f"{titulo}: nenhum alerta." + dele
    desde = {f"{o['aparelho']}|{o['codigo']}": o["desde"] for o in aud.get("ocorrencias", [])}
    partes = []
    for a in al[:5]:
        d = desde.get(f"{a['aparelho']}|{a['codigo']}")
        partes.append(f"{ROTULO.get(a['aparelho'], a['aparelho'])}: {a['mensagem']}"
                      + (f" (desde {pd.Timestamp(d):%d/%m/%Y})" if d else ""))
    return f"{titulo}: {len(al)} alerta(s). " + ". ".join(partes) + "." + dele


# (palavras na pergunta, sem acento) -> a conta
ASSUNTOS = [
    (r"auditor|segundo agente|confere|conferem|bate com o bruto|batem com o bruto", "auditoria"),
    (r"validac|validad|parecer|confia|posso usar|da para usar|serve|entupi", "validacao"),
    (r"alerta|problema|status|situacao|aviso|funcionando", "alertas"),
    (r"ultimo dado|ate quando|mais recente|tem dado ate", "recente"),
    (r"mais chuvos|choveu mais|maior chuva|mais choveu", "mais_chuvoso"),
    (r"quantos dias.*(chuv|chov)|dias (de|com) chuva", "dias_de_chuva"),
    (r"faltou|faltando|disponib|cobertura|dias (com|sem) dado|quantos dias.*dado|tem dado", "cobertura"),
    (r"chuv|chov|precip|\bmm\b|intensidade", "chuva"),
    (r"temperatura|calor|frio|quente|umidade|pressao", "tempo"),
]
CONTAS = {"chuva": _chuva, "mais_chuvoso": _mais_chuvoso, "dias_de_chuva": _dias_de_chuva, "tempo": _tempo,
          "cobertura": _cobertura}


def assunto(pergunta: str) -> str | None:
    p = _simples(pergunta)
    return next((a for padrao, a in ASSUNTOS if re.search(padrao, p)), None)


def conta(pergunta: str, ctx: dict, anterior: str | None = None) -> str | None:
    """A resposta calculada, ou None se a pergunta não é uma das que se calculam. `anterior`:
    a pergunta de antes, para "e em dezembro?" ou "e a temperatura?" fazerem sentido."""
    try:
        quem = assunto(pergunta)
        per = periodo(pergunta, ctx)
        if anterior and (quem is None) != (per is None):          # falta só uma das partes
            quem = quem or assunto(anterior)
            per = per or periodo(anterior, ctx)
    except ValueError as e:
        return f"{str(e)[0].upper()}{str(e)[1:]}."
    if quem == "alertas":
        return _alertas(ctx)
    if quem == "auditoria":
        return _auditoria(per, ctx)
    if quem == "validacao":
        return _parecer(per, ctx)
    if quem == "recente":
        return f"O dia mais recente processado é {ctx['dias'][-1]:%d/%m/%Y}." if ctx["dias"] else \
            "Não há NetCDFs processados nesta pasta."
    if quem is None:
        return None
    if per is None:
        if quem != "mais_chuvoso" or not ctx["dias"]:
            return None
        per = Periodo(ctx["dias"][0], ctx["dias"][-1], f"entre {ctx['dias'][0]:%d/%m/%Y} e {ctx['dias'][-1]:%d/%m/%Y}")
    return CONTAS[quem](per, ctx)


AJUDA = ("Sem modelo de linguagem, eu respondo sobre a chuva, a temperatura e os dias com dado de um dia, de um "
         "mês ou de um período (ex.: \"quanto choveu em dezembro?\", \"qual foi o dia mais chuvoso de 2026?\", "
         "\"temperatura de 01/12 a 15/12\"), os alertas e o dia mais recente. Para perguntas livres, abra o painel "
         "com --llm (ex.: openai:qwen2.5:3b@http://localhost:11434/v1).")


# --------------------------------------------------------------------------
# com modelo
# --------------------------------------------------------------------------

def _tabela_para_o_modelo(ctx: dict, per: Periodo | None) -> str:
    """As linhas do período perguntado; de períodos longos, os totais por mês."""
    r = ctx["resumo"]
    if not len(r):
        return "(sem dados processados)"
    t = _recorte(ctx, per) if per else r[r["dia"].isin(sorted(r["dia"].unique())[-14:])]
    if "cobertura" in t:
        t = t[t["cobertura"].notna()]                  # um dia sem dado é uma linha que falta
    if t.empty:
        return "(nenhum dado no período perguntado)"
    fora = [c for c in ("passos", "passos_com_dado") if c in t]
    if t["dia"].nunique() <= 31:
        return "Por dia:\n" + t.drop(columns=fora).to_csv(index=False)
    m = t.assign(mes=t["dia"].str[:7]).groupby(["mes", "aparelho"]).agg(
        chuva_mm=("chuva_mm", "sum"), dias_com_dado=("chuva_mm", "count"),
        intensidade_max_mm_h=("intensidade_max_mm_h", "max"),
        **({"temp_media": ("temp_media", "mean"), "temp_min": ("temp_min", "min"), "temp_max": ("temp_max", "max")}
           if "temp_media" in t else {})).round(1).reset_index()
    return "Por mês:\n" + m.to_csv(index=False)


def mensagens(pergunta: str, ctx: dict, historico: list[tuple[str, str]] | None = None) -> list[dict]:
    anterior = next((t for q, t in reversed(historico or []) if q == "user"), None)
    pronta = conta(pergunta, ctx, anterior)
    try:
        per = periodo(pergunta, ctx) or (periodo(anterior, ctx) if anterior else None)
    except ValueError:
        per = None
    aud = ctx.get("conferencia") or {}
    achados = [a for a in aud.get("achados", []) if a["nivel"] in ("alerta", "aviso")]
    linhas = [f"- [{a['nivel']}] {ROTULO.get(a['aparelho'], a['aparelho'])} {a.get('dia', '')}: {a['mensagem']}"
              for a in achados[:15]] or ["- nenhum alerta nem aviso"]
    dias = ctx["dias"]
    sistema = "\n".join([
        INSTRUCOES, "", f"Hoje é {ctx['hoje']:%d/%m/%Y}. Há dado de {dias[0]:%d/%m/%Y} a {dias[-1]:%d/%m/%Y}."
        if dias else "", *([f"\nConta pronta: {pronta}"] if pronta else []),
        "\nchuva_mm = chuva no dia; cobertura = fração dos minutos com dado.", _tabela_para_o_modelo(ctx, per),
        f"Última rodada ({aud.get('titulo', 'nenhuma')}):", *linhas,
        *([_auditoria(per, ctx)] if (ctx.get("auditoria") or {}).get("dias") else []),
        *([f"Última validação: {ctx['validacao']['resumo']['texto']}"] if (ctx.get("validacao") or {}).get("resumo") else [])])
    conversa = [{"role": q, "content": t} for q, t in (historico or [])[-4:]]
    return [{"role": "system", "content": sistema}, *conversa, {"role": "user", "content": pergunta}]


def regras(pergunta: str, ctx: dict, historico: list[tuple[str, str]] | None = None) -> str:
    """Resposta sem modelo."""
    anterior = next((t for q, t in reversed(historico or []) if q == "user"), None)
    return conta(pergunta, ctx, anterior) or AJUDA


def responder(pergunta: str, ctx: dict, cliente=None, historico: list[tuple[str, str]] | None = None) -> str:
    """Com o modelo fora do ar, responde com a conta, se houver uma."""
    if cliente is None:
        return regras(pergunta, ctx, historico)
    try:
        return cliente.conversar(mensagens(pergunta, ctx, historico)).strip()
    except Exception as e:                    # noqa: BLE001 - servidor do modelo desligado, sem rede...
        anterior = next((t for q, t in reversed(historico or []) if q == "user"), None)
        pronta = conta(pergunta, ctx, anterior)
        motivo = por_que_caiu(e)
        return f"{pronta}\n\n(O modelo não respondeu: {motivo}. Resposta calculada sem ele.)" if pronta else \
            f"Não consegui falar com o modelo: {motivo}. {AJUDA}"
