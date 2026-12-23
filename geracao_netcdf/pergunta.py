"""A pergunta curta ao modelo: o que a descrição diz do horário, com o trecho que o diz.

A leitura do arquivo (separador, colunas, data) sai dos detectores, do relógio e da física. Três
coisas só a descrição diz: o fuso do relógio, se o horário marca o início ou o fim do intervalo e,
numa data como 03/05, se o dia vem antes do mês. As regras (`descricao`) leem as frases comuns; esta
pergunta é para as outras, e para conferir as regras.

O modelo não vê o arquivo nem mexe na ficha. Ele responde num JSON curto e copia as palavras em que
se apoiou, e o programa confere cada resposta: o fuso tem de existir; o trecho tem de estar na
descrição e falar do assunto (modelos pequenos citam qualquer coisa para não responder null); e, se as
regras leem no trecho outra coisa ("3 horas atrás do UTC" respondido como UTC+3), a resposta volta. O
que não passa fica sem resposta, e o relatório pede a conferência.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from geracao_netcdf import descricao as DE
from geracao_netcdf.llm import ClienteLLM, extrair_json

CAMPOS = ("fuso", "marca", "ordem")
NOMES = {"fuso": "o fuso", "marca": "o início/fim do intervalo", "ordem": "a ordem do dia e do mês"}
PERGUNTA = """\
Leia a descrição de um arquivo de medidas e diga o que ela informa sobre o horário dos registros.

- "fuso": em que fuso estava o relógio que gravou os horários do arquivo. Responda "UTC", o nome da IANA do lugar ("America/Manaus", "America/Sao_Paulo") ou a diferença em horas ("UTC-4" é 4 horas atrás do UTC). Se a hora é local, use o lugar da estação. Não vale o fuso em que se quer a saída nem o de outro aparelho.
- "marca": "inicio" se o horário de cada registro é o começo do intervalo que ele cobre, "fim" se é o final.
- "ordem": numa data como 03/05, "dia" se o dia vem antes do mês, "mes" se o mês vem antes.

Em cada resposta, copie em "trecho" as palavras da descrição que a dizem, sem mudar nada. Se a descrição não diz, se está em dúvida ou se diz duas coisas diferentes, responda null. Não suponha.

Exemplo de descrição: "O notebook ficou três horas atrás do UTC. Cada linha soma as gotas do minuto que acabou."
```json
{"fuso": {"valor": "UTC-3", "trecho": "três horas atrás do UTC"}, "marca": {"valor": "fim", "trecho": "as gotas do minuto que acabou"}, "ordem": null}
```
Exemplo de descrição: "Dados de Manaus, um arquivo por dia. Preciso do resultado em UTC."
```json
{"fuso": null, "marca": null, "ordem": null}
```
Exemplo de descrição: "Relógio acertado pelo GPS (UTC); as datas vêm como mm/dd/aaaa."
```json
{"fuso": {"valor": "UTC", "trecho": "Relógio acertado pelo GPS (UTC)"}, "marca": null, "ordem": {"valor": "mes", "trecho": "as datas vêm como mm/dd/aaaa"}}
```

Descrição a ler:
\"\"\"
%s
\"\"\"

Responda só com o JSON."""


@dataclass
class Leitura:
    """O que o modelo leu: `dito` tem a mesma forma de `descricao.ler`."""
    dito: dict[str, str] = field(default_factory=dict)
    trechos: dict[str, str] = field(default_factory=dict)
    sem_trecho: list[str] = field(default_factory=list)      # valem, mas o relatório pede a conferência
    problemas: list[str] = field(default_factory=list)       # respostas recusadas, e por quê
    respostas: list[str] = field(default_factory=list)
    duracao_s: float = 0.0


# o que um trecho precisa ter para dizer alguma coisa do assunto
_FALA_DE = {
    "fuso": r"utc|gmt|greenwich|universal|zulu|fuso|huso|zone|hora|horario|hour|relogio|reloj|clock|time|local|america/|standard",
    "marca": (r"inici|comec|comienz|empiez|abr[ei]|abert|fim|final|termin|acab|fech|conclu|start|beg[aiu]n|open|\bend|finish|complet|over\b|clos|"
              r"antes|depois|apos|\bate\b|desde|a partir|seguinte|anterior|previ|passad|preced|before|after|until|since|up to|from|follow|"
              r"next|last|edge|left|right|primeiro|sigue|hasta|\b(?:so )?entao\b|\bthen\b|frente|onward|\bja tinha|\bca(?:iu|em|iram)|fell|"
              r"\d[:h]\d\d.*\d[:h]\d\d"),
    "ordem": r"\bdd|\bmm\b|\bdia|\bmes|day|month|american|brasileir|europe|\bus\b|formato|format"}


def montar(descricao: str) -> str:
    return PERGUNTA % descricao.strip().replace('"""', '"')


def _plano(texto: str) -> str:
    """Sem acento, maiúsculas, pontuação e espaços a mais: o que se compara de um trecho."""
    return re.sub(r"[^a-z0-9+/:-]+", " ", DE._simples(texto)).strip()


def fuso_valido(valor: str) -> str | None:
    """"UTC-4", "GMT-03:00", "-3" ou um nome da IANA -> o nome da IANA; None se não é um fuso."""
    v = str(valor).strip().replace("\u2212", "-").replace("\u2013", "-")
    if re.fullmatch(r"(?i)utc|gmt|z|etc/utc|etc/gmt", v):
        return "UTC"
    m = re.fullmatch(r"(?i)(?:utc|gmt)?\s*([-+])\s*(\d{1,2})(?::?00)?\s*h?", v)
    if m:
        return DE._etc(int(m[2]) * (-1 if m[1] == "-" else 1)) if int(m[2]) <= 14 else None
    return v if "/" in v and DE._deslocamento(v) is not None else None


def _lugares(trecho: str) -> set[float | None]:
    """Os fusos (em horas) das cidades citadas no trecho. Nada, se ele fala do UTC, faz conta com o
    lugar ("4 horas a mais que Manaus") ou cita outro que não se conhece ("em Tabatinga")."""
    t = DE._simples(trecho)
    onde = [m[1] for m in re.finditer(DE._ONDE, t)]
    if re.search(rf"{DE._UTC}|\bhoras? a (?:mais|menos)|\bahead\b|\bbehind\b|adiantad|atrasad", t) or any(
            not any(lugar.startswith(x) for lugar in DE.LUGARES) for x in onde):
        return set()
    return {DE._deslocamento(fuso) for lugar, fuso in DE.LUGARES.items() if re.search(rf"\b{lugar}\b", t)}


def interpretar(resposta: str, descricao: str) -> Leitura:
    """Confere a resposta item por item."""
    lido, obj = Leitura(respostas=[resposta]), extrair_json(resposta)
    if obj is None:
        lido.problemas.append("não achei o JSON na resposta")
        return lido
    if isinstance(obj.get("leitura"), dict) or isinstance(obj.get("tempo"), dict):
        t = (obj.get("leitura") or obj).get("tempo") or {}   # um modelo treinado para devolver a ficha inteira
        obj = {k: t.get(k) for k in ("fuso", "marca")}
    texto, duvidas = _plano(descricao), DE._duvidas(descricao)
    for campo in CAMPOS:
        item = obj.get(campo)
        valor, trecho = (item.get("valor"), str(item.get("trecho") or "")) if isinstance(item, dict) else (item, "")
        if valor is None or str(valor).strip().lower() in ("", "null", "none"):
            continue
        if campo == "fuso":
            certo = fuso_valido(valor)
        else:
            v = DE._simples(valor).strip()
            certo = v if v in {"marca": ("inicio", "fim"), "ordem": ("dia", "mes")}[campo] else None
        if certo is None:
            lido.problemas.append(f'{campo}: "{valor}" não é uma resposta possível')
            continue
        if campo in duvidas:
            lido.problemas.append(f"{campo}: a descrição está em dúvida sobre isso; responda null")
            continue
        if trecho and _plano(trecho) not in texto:
            lido.problemas.append(f'{campo}: o trecho "{trecho}" não está na descrição; copie as palavras exatas, ou responda null')
            continue
        if trecho and not re.search(_FALA_DE[campo], DE._simples(trecho)):
            lido.problemas.append(f'{campo}: o trecho "{trecho}" não fala disso; copie as palavras que dizem {NOMES[campo]}, '
                                  "ou responda null")
            continue
        lugares = _lugares(trecho) if campo == "fuso" else set()
        if lugares and DE._deslocamento(certo) not in lugares:
            lido.problemas.append(f'{campo}: o trecho "{trecho}" fala de outro lugar, e a resposta foi "{valor}"')
            continue
        do_trecho = DE.ler(trecho).get(campo) if trecho else None
        if do_trecho and not iguais(campo, do_trecho, certo):
            lido.problemas.append(f'{campo}: o trecho "{trecho}" diz {do_trecho}, e a resposta foi "{valor}"')
            continue
        lido.dito[campo] = certo
        if trecho:
            lido.trechos[campo] = trecho
        else:
            lido.sem_trecho.append(campo)
    return lido


def iguais(campo: str, a: str | None, b: str | None) -> bool:
    if campo == "fuso" and a and b:                    # UTC-4 e Manaus são o mesmo relógio
        return DE._deslocamento(a) == DE._deslocamento(b)
    return a == b


def perguntar(cliente: ClienteLLM, descricao: str, max_tentativas: int = 2) -> Leitura:
    """Pergunta, confere e, se algo não passou, devolve o motivo e pergunta de novo uma vez."""
    if not descricao.strip():
        return Leitura()
    t0, mensagens, respostas = time.time(), [{"role": "user", "content": montar(descricao)}], []
    for n in range(max_tentativas):
        resposta = cliente.conversar(mensagens)
        respostas.append(resposta)
        lido = interpretar(resposta, descricao)
        if not lido.problemas or n + 1 == max_tentativas:
            break
        mensagens += [{"role": "assistant", "content": resposta}, {"role": "user", "content": montar_retorno(lido)}]
    lido.respostas, lido.duracao_s = respostas, time.time() - t0
    return lido


def montar_retorno(lido: Leitura) -> str:
    return "\n".join(["A resposta não passou na conferência:", *[f"- {p}" for p in lido.problemas],
                      "Responda de novo, só com o JSON completo (fuso, marca e ordem)."])


def juntar(das_regras: dict, lido: Leitura) -> tuple[dict, list[str]]:
    """O que vale (as regras primeiro, o modelo onde elas não leram) e o que conferir."""
    dito, avisos = dict(das_regras), []
    for campo, valor in lido.dito.items():
        onde = f' ("{lido.trechos[campo]}")' if campo in lido.trechos else ""
        if campo not in das_regras:
            dito[campo] = valor
            if campo in lido.sem_trecho:
                avisos.append(f"o modelo leu {NOMES[campo]} ({valor}) sem mostrar onde a descrição o diz; confira")
        elif not iguais(campo, das_regras[campo], valor):
            avisos.append(f"{NOMES[campo]}: as regras leram {das_regras[campo]} na descrição, e o modelo leu {valor}{onde}: "
                          "valeram as regras; confira")
    return dito, avisos


def resumo(das_regras: dict, lido: Leitura, no_arquivo: dict | None = None) -> list[str]:
    """Para o relatório: o que a descrição e o cabeçalho do arquivo dizem, quem leu e com que palavras."""
    linhas = []
    for campo in CAMPOS:
        r, m = das_regras.get(campo), lido.dito.get(campo)
        if r is None and m is None:
            if (no_arquivo or {}).get(campo):
                linhas.append(f"{NOMES[campo]}: {no_arquivo[campo]} (no cabeçalho do arquivo; a descrição não diz)")
            continue
        quem = ("só o modelo" if r is None else ("regras" if not lido.respostas else "só as regras") if m is None else
                "regras e modelo" if iguais(campo, r, m) else f"regras; o modelo leu {m}")
        linhas.append(f"{NOMES[campo]}: {r or m} ({quem})" + (f', em "{lido.trechos[campo]}"' if campo in lido.trechos else ""))
    return linhas
