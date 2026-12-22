"""O que a descrição diz do horário, lido sem modelo.

Três coisas não estão nos arquivos: o fuso do relógio, se o horário marca o começo ou o fim do
intervalo e, numa data como 03/05, qual é o dia e qual é o mês. Quem descreve o arquivo costuma
dizê-las com as mesmas palavras ("hora de Manaus", "UTC-4", "no fim do minuto", "mm/dd/aaaa"), e
isso dá para ler com regras.

A regra é conservadora: só vale o que tem uma leitura só. Dois fusos diferentes na descrição, uma
negação ("não está em UTC") ou "hora local" sem dizer de onde não decidem nada, e o relatório
continua a pedir a conferência. Sem modelo, isto completa a ficha dos detectores; com modelo,
serve para avisar quando a ficha dele diz outra coisa.
"""
from __future__ import annotations

import re
import unicodedata
from copy import deepcopy

import pandas as pd

LUGARES = {"manaus": "America/Manaus", "amazonas": "America/Manaus", "brasilia": "America/Sao_Paulo",
           "sao paulo": "America/Sao_Paulo", "cuiaba": "America/Cuiaba", "belem": "America/Belem",
           "porto velho": "America/Porto_Velho", "rio branco": "America/Rio_Branco", "boa vista": "America/Boa_Vista"}
# "hora local de Manaus", "o relógio do computador está no horário de Manaus", "clock set to Manaus time"
_RELOGIO = (r"\b(?:horas?|horario|relogio|fuso|time|clock|timezone)\b"
            r"(?:[\s(:,=]+(?:local|oficial|legal|d[eoa]|n[oa]|em|e|[oa]|para|esta|estava|computador|logger|"
            r"datalogger|pc|sistema|configurado|ajustado|horario|hora|is|was|in|the|of|at|set|to|zone))*[\s(:,=]+")
_INTERVALO = r"(?:minuto|intervalo|integracao|amostra(?:gem)?|minute|interval|integration|averaging|sample)"
_MEIO = r"(?:\s+[\w-]+){0,4}?\s+"
_NEGA = r"\b(?:nao|nunca|not|never)\b"
_DUVIDA = (r"\?|\b(?:acho|talvez|provavel\w*|parece\w*|nao sei|duvida|conferir|confirmar|maybe|probably|perhaps|"
           r"unsure|not sure)\b")


def _simples(texto: str) -> str:
    texto = str(texto).replace("\u2212", "-").replace("\u2013", "-")
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def _deslocamento(fuso: str) -> float | None:
    """Horas de diferença para o UTC, fora do horário de verão; None se o nome não é um fuso."""
    try:
        t = pd.Timestamp("2024-07-01").tz_localize(fuso)
    except Exception:                                 # noqa: BLE001 - nome que não é da IANA
        return None
    return t.utcoffset().total_seconds() / 3600


def _fuso(descricao: str) -> str | None:
    texto = _simples(descricao)
    # "converta para UTC" é o que se pede, não o que o arquivo tem
    texto = re.sub(r"\b(?:convert|pass|transform|mud)\w*\s+(?:para|to|into)\s+(?:o\s+)?(?:utc|gmt)\b", " ", texto)
    texto = re.sub(r"\bhora em hora\b", " ", texto)
    if re.search(r"\b(?:atras|atrasad\w*|adiantad\w*|h(?:oras?)? a (?:menos|mais)|behind|ahead|diferenca|defasad\w*)\b"
                 r"|(?<!sem )\bhorario de verao\b|(?<!no )(?<!without )\bdaylight\b", texto):
        return None                                   # "4 horas atrás do UTC": é conta, não nome
    achados: list[tuple[int, str]] = []
    for m in re.finditer(r"\b(?:utc|gmt)\b(?:\s*([-+])\s*(\d{1,2})(?::?(\d{2}))?\b(?!-\d))?", texto):
        if m[1] and int(m[2]) and int(m[2]) <= 14:
            if m[3] not in (None, "00"):
                return None                           # fuso de meia hora não tem nome Etc/GMT
            achados.append((m.start(), f"Etc/GMT{'+' if m[1] == '-' else '-'}{int(m[2])}"))   # na IANA, ao contrário
        else:
            achados.append((m.start(), "UTC"))
    achados += [(m.start(), "America/Sao_Paulo") for m in re.finditer(r"\bbrt\b", texto)]
    achados += [(m.start(), "UTC") for m in re.finditer(r"\btempo universal\b|\buniversal time\b|\bgreenwich\b", texto)]
    for m in re.finditer(r"\b(?:America|Etc|Atlantic|Europe|Africa|Asia|Pacific)/[A-Za-z_+\-0-9]+", str(descricao)):
        if _deslocamento(m[0].rstrip("-+")) is not None:
            achados.append((m.start(), m[0].rstrip("-+")))
    # o nome da cidade só conta depois de uma palavra de relógio: "estação de Manaus" não é fuso
    for lugar, fuso in LUGARES.items():
        achados += [(m.end(), fuso) for m in re.finditer(
            rf"{_RELOGIO}{lugar}\b|\b{lugar}\s+(?:local\s+|standard\s+)?time\b", texto)]
    if not achados or any(re.search(_NEGA + r"[^.;\n]{0,25}$", texto[:i]) for i, _ in achados):
        return None
    if len({_deslocamento(f) for _, f in achados}) != 1:
        return None
    nomes = [f for _, f in achados]                   # "Manaus (UTC-4)": fica o nome do lugar
    return next((f for f in nomes if f != "UTC" and not f.startswith("Etc/")), nomes[0])


def _marca(descricao: str) -> str | None:
    texto = _simples(descricao)
    achados = {}
    for marca, palavras in (("fim", "fim|final|termino|end|ending"), ("inicio", "inicio|comeco|start|beginning")):
        m = re.search(rf"\b(?:{palavras})\b{_MEIO}{_INTERVALO}\b", texto)
        if m:
            achados[marca] = m.start()
    if len(achados) != 1:
        return None
    (marca, i), = achados.items()
    return None if re.search(_NEGA + r"[^.;\n]{0,15}$", texto[:i]) else marca


def _ordem(descricao: str) -> str | None:
    texto = _simples(descricao)
    mes = re.search(r"\bmm\s*[/.-]\s*dd\b|\bmes\s*[/-]\s*dia\b|\bmonth\s*[/-]\s*day\b|\bmes antes do dia\b"
                    r"|\b(?:data|formato) (?:norte-)?american[oa]\b|\bus date\b", texto)
    dia = re.search(r"\bdd\s*[/.-]\s*mm\b|\bdia\s*[/-]\s*mes\b|\bday\s*[/-]\s*month\b|\bdia antes do mes\b"
                    r"|\b(?:data|formato) brasileir[oa]\b", texto)
    return None if bool(mes) == bool(dia) else "mes" if mes else "dia"


def ler(descricao: str) -> dict:
    """{"fuso", "marca", "ordem"}, só com o que a descrição diz de um jeito só. `ordem` é o que
    vem primeiro na data: "dia" ou "mes"."""
    if re.search(_DUVIDA, _simples(descricao)):       # quem escreveu não tem certeza
        return {}
    achados = {"fuso": _fuso(descricao), "marca": _marca(descricao), "ordem": _ordem(descricao)}
    return {k: v for k, v in achados.items() if v}


def ordem_do_formato(formato: str) -> str | None:
    """O que vem primeiro num formato do strftime com dia e mês em números lado a lado."""
    m = re.search(r"%([dm])[/.\- ]?%([dm])", str(formato))
    return None if not m or m[1] == m[2] else "dia" if m[1] == "d" else "mes"


def aplicar(ficha: dict, dito: dict) -> tuple[dict, list[str]]:
    """A ficha com o fuso, a marca e a ordem da data que a descrição diz, e o que mudou."""
    f = deepcopy(ficha)
    t = f.get("leitura", {}).get("tempo")
    if not isinstance(t, dict) or not dito:
        return f, []
    notas = []
    if "fuso" in dito:
        t["fuso"] = dito["fuso"]
        notas.append(f"descrição: relógio em {dito['fuso']}")
    if "marca" in dito:
        t["marca"] = dito["marca"]
        notas.append(f"descrição: o horário marca o {'fim' if dito['marca'] == 'fim' else 'início'} do intervalo")
    atual = ordem_do_formato(t.get("formato"))
    if atual and dito.get("ordem") not in (None, atual):
        t["formato"] = re.sub(r"%([dm])([/.\- ]?)%([dm])", r"%\3\2%\1", t["formato"], count=1)
        notas.append(f"descrição: na data, o {'mês' if dito['ordem'] == 'mes' else 'dia'} vem primeiro")
    return f, notas


def conflitos(ficha: dict, dito: dict) -> list[str]:
    """O que a ficha (do modelo) diz diferente da descrição, em avisos para o relatório."""
    t = ficha.get("leitura", {}).get("tempo")
    if not isinstance(t, dict):
        return []
    avisos = []
    if "fuso" in dito and _deslocamento(str(t.get("fuso") or "UTC")) != _deslocamento(dito["fuso"]):
        avisos.append(f"a descrição parece dizer que o relógio está em {dito['fuso']}, e a ficha ficou com "
                      f"{t.get('fuso')}: confira")
    if "marca" in dito and (t.get("marca") or "inicio") != dito["marca"]:
        avisos.append(f"a descrição parece dizer que o horário marca o {dito['marca']} do intervalo, e a ficha "
                      f"ficou com {t.get('marca')}: confira")
    atual = ordem_do_formato(t.get("formato"))
    if atual and dito.get("ordem") not in (None, atual):
        avisos.append(f"a descrição parece dizer que, na data, o {'mês' if dito['ordem'] == 'mes' else 'dia'} vem "
                      f"primeiro, e a ficha ficou com o formato {t.get('formato')!r}: confira")
    return avisos
