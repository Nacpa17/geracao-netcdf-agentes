"""A pergunta curta ao modelo: o que a descrição diz do horário, com o trecho que o diz.

A leitura do arquivo (separador, colunas, data) sai dos detectores, do relógio e da física. Três
coisas só a descrição diz: o fuso do relógio, se o horário marca o início ou o fim do intervalo e,
numa data como 03/05, se o dia vem antes do mês. As regras (`descricao`) leem as frases comuns; esta
pergunta é para as outras, e para conferir as regras.

O modelo não vê o arquivo nem mexe na ficha. Ele responde num JSON curto e copia as palavras em que
se apoiou, e o programa confere cada resposta: o fuso tem de existir; o trecho tem de estar na
descrição e falar do assunto (modelos pequenos citam qualquer coisa para não responder null); não pode
ser o relógio de outro aparelho, o fuso que se pede para a saída, o que a frase nega ou o fim do dia
no lugar do fim do minuto; e, se as regras leem no trecho outra coisa ("3 horas atrás do UTC"
respondido como UTC+3), a resposta volta. O que não passa fica sem resposta, e o relatório pede a
conferência.
"""
from __future__ import annotations

import re
import time
import zoneinfo
from dataclasses import dataclass, field
from functools import lru_cache

from geracao_netcdf import descricao as DE
from geracao_netcdf.llm import ClienteLLM, extrair_json

CAMPOS = ("fuso", "marca", "ordem")
NOMES = {"fuso": "o fuso", "marca": "o início/fim do intervalo", "ordem": "a ordem do dia e do mês"}
PERGUNTA = """\
Leia a descrição de um arquivo de medidas e diga o que ela informa sobre o horário dos registros.

- "fuso": em que fuso estava o relógio que gravou os horários deste arquivo. Responda "UTC", o nome da IANA do lugar ("America/Manaus", "America/Sao_Paulo") ou a diferença em horas ("UTC-4" é 4 horas atrás do UTC). Se a hora é local, use o lugar da estação. Não vale o fuso em que se quer a saída, nem o de outro aparelho, nem o que se usava antes.
- "marca": "inicio" se o horário de cada registro é o começo do intervalo que ele cobre, "fim" se é o final.
- "ordem": numa data como 03/05, "dia" se o dia vem antes do mês, "mes" se o mês vem antes. Com o ano na frente (2024-03-05), null.

Em cada item, copie primeiro em "trecho" as palavras da descrição que o dizem, sem mudar nada, e depois dê o "valor" que elas dizem. Se a descrição não diz, se está em dúvida ou se diz duas coisas diferentes, responda null. Não suponha.

Exemplo de descrição: "O notebook ficou três horas atrás do UTC. Cada linha soma as gotas do minuto que acabou."
```json
{"fuso": {"trecho": "três horas atrás do UTC", "valor": "UTC-3"}, "marca": {"trecho": "as gotas do minuto que acabou", "valor": "fim"}, "ordem": null}
```
Exemplo de descrição: "Dados de Manaus, um arquivo por dia. Preciso do resultado em UTC."
```json
{"fuso": null, "marca": null, "ordem": null}
```
Exemplo de descrição: "O radar grava em UTC; o disdrômetro, na hora de Belém, e cada carimbo abre o seu minuto. Datas como mm/dd/aaaa."
```json
{"fuso": {"trecho": "o disdrômetro, na hora de Belém", "valor": "America/Belem"}, "marca": {"trecho": "cada carimbo abre o seu minuto", "valor": "inicio"}, "ordem": {"trecho": "Datas como mm/dd/aaaa", "valor": "mes"}}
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
    a_conferir: dict[str, str] = field(default_factory=dict)  # idem, com o porquê: a descrição também diz outra coisa
    problemas: list[str] = field(default_factory=list)       # respostas recusadas, e por quê
    respostas: list[str] = field(default_factory=list)
    duracao_s: float = 0.0


# o que um trecho precisa ter para dizer alguma coisa do assunto
_FALA_DE = {
    "fuso": r"utc|gmt|greenwich|universal|zulu|fuso|huso|zone|hora|horario|hour|relogio|reloj|clock|time|local|america/|standard",
    "marca": (r"inici|comec|comienz|empiez|abr[ei]|abert|fim|final|termin|acab|fech|conclu|start|beg[aiu]n|open|\bend|finish|complet|over\b|clos|"
              r"antes|depois|apos|\bate\b|desde|a partir|seguinte|anterior|previ|passad|preced|before|after|until|since|up to|from|follow|"
              r"next|last|edge|left|right|primeir|ultim|segundo zero|pront[oa]|\bready|hh:mm|sigue|hasta|\b(?:so )?entao\b|\bthen\b|frente|onward|\bja tinha|"
              r"\d[:h]\d\d.*\d[:h]\d\d"),
    # "um arquivo por dia" cita o dia e não fala da data
    "ordem": (r"\bdd|\bmm\b|\bdmy|\bmdy|american|brasileir|europe|\bu\.?s\b|\beua\b|(?:\bdia|\bday).*(?:\bmes|month)|(?:\bmes|month).*(?:\bdia|\bday)|"
              r"(?:\bdia|\bday|\bmes|month)\b.*\b(?:primeiro|antes|depois|frente|first|before|after|primero|delante)|"
              r"\b(?:primeiro|antes|first|before|primero)\b.*(?:\bdia|\bday|\bmes|month)")}
# o mesmo valor dito de outro jeito
_SINONIMOS = {"marca": {"inicio": r"inici\w*|comec\w*|start\w*|begin\w*|left", "fim": r"fim|final\w*|termin\w*|end\w*|right"},
              "ordem": {"dia": r"d(?:ia|ay|d|my)?\b.*", "mes": r"m(?:es|onth|m|dy)?\b.*"}}
# trocadas ao copiar de cabeça ("do começo do minuto" por "no começo do minuto"), não mudam o que se citou
_PEQUENAS = frozenset("a o as os ao aos um uma de do da dos das em no na nos nas e eh esta the an of at in on is are el la los las del al en y es".split())
# "fim do dia", "desde o início do evento", "início 13:53", "a chuva começa": não é o começo nem o fim do intervalo de
# cada registro
_PONTA = r"(?:fim|final|termino|inicio|comeco|end|start|beginning|comienzo)"
_FIM_DE_OUTRA_COISA = (rf"\b(?:(?:desde|ate|a partir|from|since|until|hasta)\s+(?:d?[oa]s?\s+|the\s+|el\s+)?)?{_PONTA}\s+(?:(?:d[aeo]s?|del?|of)\s+)?(?:the\s+)?"
                       r"(?:(?:gravac(?:ao|oes)|medic(?:ao|oes)|medidas?|coletas?|aquisic(?:ao|oes)|operacao|recordings?|acquisition|collection|"
                       r"measurements?)\s+(?:d[aeo]s?|del?|of)\s+)?(?:(?:cada|each|every|the|[oa]|el|la|n?est[ea])\s+)?"
                       r"(?:dia|semana|mes|ano|manha|tarde|noite|madrugada|arquivo|planilha|tabela|serie|campanha|projeto|experimento|temporada|"
                       r"day|week|month|year|file|series|campaign|project|experiment|season|archivo|campana|proyecto|anterior|previous|seguinte|"
                       r"proximo|chuva|evento|tempestade|rain|rainfall|event|storm|lluvia)\b"
                       r"|\b(?:arquivos?|files?|serie|series|campanha|campaign|dados|data|datos|coleta|temporada|chuva|evento|tempestade|rain|event|"
                       r"storm|lluvia)\s+(?:so\s+)?(?:comec|inici|termin|acab|start|beg[ia]n|end|stop|empiez|comienz)\w*[^.;,\n]*"
                       rf"|\b{_PONTA}\s*[:=(]?\s*\d{{1,2}}[:h/.]\d\d|\d{{1,2}}[:h/.]\d\d[\w:/]*\s*\(?{_PONTA}\b")
# o que grava ou guarda alguma coisa: "no fim do minuto o aparelho zera os contadores" não diz que horário fica na linha
_DO_REGISTRO = (rf"\b(?:{DE._TEMPO}|{DE._LINHA}|instantes?|momentos?|marc(?!o\b)\w+|mark\w*|carimb\w+|stamp\w*|label\w*|rotul\w*|identific\w+|"
                rf"acumul\w+|accumul\w+|integr\w+|averag\w+|mean|media|soma\w*|total\w*|sums?|conta(?:m|gem|d[oa]s?|r)?|count(?:s|ed|ing)?|"
                rf"gotas?|drops?|chuva|rain\w*|grav\w+|escrev\w+|escrit\w+|anot\w+|registr\w+|record\w*|writ\w+|log(?:s|ged)?|sai|vale|cobre|"
                rf"covers?|utc|gmt|dados|data|datos)\b|\d[:h]\d\d")
_HORA_LOCAL = r"\bhora(?:rio)?s?\b[^.;\n]{0,15}\bloca(?:l|is)\b|\blocal (?:standard )?time\b|\btimes are local\b"
# "metade dos arquivos está em UTC e metade em hora de Manaus"
_MISTURA = (r"\b(?:metade|parte|algu(?:ns|mas)|uns|umas|half|some|mitad|algunos)\b[^\n]*\b(?:e|and|y)\s+(?:[oa]s?\s+)?"
            r"(?:metade|parte|outr[oa]s?|resto|half|others?|the rest|mitad|otr[oa]s?)\b")
_DO_CABECALHO = r"\b(?:cabecalhos?|headers?|rodape|footer|encabezado|nomes? d[oe]s? arquivos?|file ?names?|nombre del archivo)\b"
# palavras que só dizem um dos lados ("antes" e "depois" servem aos dois: "carimbado antes da contagem" é o início)
_SO_DIZ = {"inicio": r"\b(?:inici|comec|comienz|empiez|abr[eiu]|abert|start|beg[aiu]n|open|left)",
           "fim": r"\b(?:fim|final|termin|acab|fech|conclu|complet|pront[oa]|ends?\b|ended|ending|finish|clos(?:e|ed|es|ing)\b|right)"}
_CARIMBA_E_ESPERA = (r"\b(?:anot|grav|registr|carimb|escrev|marc|stamp|writ|record|not(?:es?|ed)\b|log)\w*.*"
                     r"\b(?:espera\w*|aguard\w*|waits?|then|entao|depois(?!\s+(?:que|d[eoa])\b))\b")
_DIZ_MARCA = {"inicio": r"inici|comec|comienz|empiez|\babr|abert|start|beg[aiu]n|open|left|depois|apos|after|seguinte|\bfrom\b|a partir|desde",
              "fim": r"\bfim|final|termin|acab|fech|conclu|\bend|finish|complet|clos|right|antes|\bate\b|before|until|prior|preced|hasta"}
# "o relógio nunca foi mudado da hora de Manaus" afirma Manaus
_NAO_MUDOU = r"\b(?:mov\w+|chang\w+|alter\w+|touch\w*|adjust\w*|left|mex\w+|mud\w+|sai\w*|tir\w+|troc\w+|ajust\w+|cambi\w+)\b"
# "o radar está em UTC, ...": o que se disse do radar acaba na vírgula; "o radar, que fica ao lado, ..." ainda não
_ORACAO_FECHADA = (r"^(?!\s*,)[^,]*\b(?:e|eh|sao|est[ao]\w*|usa\w*|fic\w+|marc\w+|grav\w+|segu\w+|vai|vem|tem|is|are|was|were|runs?|uses?|logs?|"
                   r"stamps?|records?|keeps?|has|marks?|writes?|es|son|guard\w+)\b[^,]*,")


def montar(descricao: str) -> str:
    return PERGUNTA % descricao.strip().replace('"""', '"')


def _plano(texto: str) -> str:
    """Sem acento, maiúsculas, pontuação e espaços a mais: o que se compara de duas frases."""
    return re.sub(r"[^a-z0-9+/:-]+", " ", DE._simples(texto)).strip()


def _palavras(texto: str) -> list[tuple[str, int, int]]:
    """As palavras e os números (com o sinal, sem zeros à esquerda) e onde estão; as pequenas não contam."""
    return [(re.sub(r"\s|(?<!\d)0+(?=\d)", "", m[0]), *m.span()) for m in re.finditer(r"[+-]\s?\d+|\d+|[a-z]+", texto)
            if m[0] not in _PEQUENAS]


def _mesma(a: str, b: str) -> bool:
    """A mesma palavra, ou só no plural: "terminam" e "termina", "minuto" e "minutos"."""
    a, b = sorted((a, b), key=len)
    return a == b or (len(a) >= 5 and b.startswith(a) and b[len(a):] in ("m", "s", "es"))


def _onde(trecho: str, texto: str) -> list[tuple[int, int]]:
    """Os lugares da descrição (`texto`, sem acentos e em minúsculas) em que o trecho está. Uma preposição ou um
    artigo trocado não importa, nem reticências no lugar do que se pulou; uma palavra, um número ou um sinal, sim."""
    do_texto = _palavras(texto)
    partes = [p for p in ([x for x, *_ in _palavras(x)] for x in DE._em_numeros(DE._simples(trecho)).split("...")) if p]
    achados = []
    for i in range(len(do_texto)) if partes else ():
        j = i
        for n, p in enumerate(partes):
            j = next((k for k in (range(j, j + 1) if n == 0 else range(j, len(do_texto)))
                      if k + len(p) <= len(do_texto) and all(_mesma(x[0], y) for x, y in zip(do_texto[k:k + len(p)], p))), None)
            if j is None:
                break
            j += len(p)
        else:
            achados.append((do_texto[i][1], do_texto[j - 1][2]))
    return achados


def _frase(texto: str, i: int, j: int) -> str:
    """A frase inteira em que texto[i:j] está."""
    return texto[max(texto.rfind(x, 0, i) for x in ".\n") + 1:min((k for k in (texto.find(x, j) for x in ".\n") if k >= 0), default=len(texto))]


@lru_cache(maxsize=1)
def _iana() -> dict[str, str]:
    return {z.lower(): z for z in zoneinfo.available_timezones()}


def fuso_valido(valor: str) -> str | None:
    """"UTC-4", "GMT-03:00", "-3", o nome da IANA (com ou sem acento) ou uma cidade conhecida -> o nome da
    IANA; None se não é um fuso."""
    v = DE._simples(valor).strip()
    if re.fullmatch(r"utc|gmt|z|etc/utc|etc/gmt|(?:utc|gmt)\s*[+-]?\s*0+(?::?00)?", v):
        return "UTC"
    m = re.fullmatch(r"(?:utc|gmt)?\s*([-+])\s*(\d{1,2})(?::?00)?\s*h?", v)
    if m:
        return DE._etc(int(m[2]) * (-1 if m[1] == "-" else 1)) if int(m[2]) <= 14 else None
    if "/" in v and v.replace(" ", "_") in _iana():
        return _iana()[v.replace(" ", "_")]
    fusos = {f for lugar, f in DE.LUGARES.items() if re.search(rf"\b{lugar}\b", v.replace("_", " "))}
    return fusos.pop() if len(fusos) == 1 and not re.search(r"\d", v) else None


def _lugares(trecho: str) -> set[float | None]:
    """Os fusos (em horas) das cidades citadas no trecho. Nada, se ele fala do UTC, faz conta com o
    lugar ("4 horas a mais que Manaus") ou cita outro que não se conhece ("em Tabatinga")."""
    t = DE._simples(trecho)
    onde = [m[1] for m in re.finditer(DE._ONDE, t)]
    if re.search(rf"{DE._UTC}|\bhoras? a (?:mais|menos)|\bahead\b|\bbehind\b|adiant|atras|\b\d{{1,2}}(?:[:h]\d\d|\s*h\b)|"
                 rf"\bmeio[- ]dia\b|\bnoon\b|{DE._JA_MUDOU}", t) or any(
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
    descricao = DE._respondidas(descricao)
    texto, duvidas = DE._em_numeros(DE._simples(descricao)), DE._duvidas(descricao)
    for campo in CAMPOS:
        item = obj.get(campo)
        valor, trecho = (item.get("valor"), str(item.get("trecho") or "")) if isinstance(item, dict) else (item, "")
        if valor is None or str(valor).strip().lower() in ("", "null", "none"):
            continue
        if campo == "fuso":
            certo = fuso_valido(valor)
        else:
            certo = next((c for c, jeitos in _SINONIMOS[campo].items() if re.fullmatch(jeitos, DE._simples(valor).strip())), None)
        if certo is None:
            lido.problemas.append(f'{campo}: "{valor}" não é uma resposta possível; use ' + {
                "fuso": '"UTC", um nome da IANA ou a diferença em horas, como "UTC-5"', "marca": '"inicio", "fim" ou null',
                "ordem": '"dia", "mes" ou null'}[campo])
            continue
        if campo in duvidas:
            lido.problemas.append(f"{campo}: a descrição está em dúvida sobre isso; responda null")
            continue
        onde = _onde(trecho, texto) if trecho else []
        if trecho and not onde:
            lido.problemas.append(f'{campo}: o trecho "{trecho}" não está na descrição; copie as palavras exatas, ou responda null')
            continue
        lugares = _lugares(trecho) if campo == "fuso" else set()
        # "Fuso: o mesmo de Cuiabá", com o trecho "o mesmo de Cuiabá": quem fala do relógio é o resto da frase
        falado = "; ".join(_frase(texto, i, j) for i, j in onde) if DE._deslocamento(certo) in lugares else DE._simples(trecho)
        if campo == "fuso":
            if DE._deslocamento(certo) in lugares and re.search(_HORA_LOCAL, texto):       # "a hora é local mesmo", noutra frase
                falado += " hora local"
            falado = re.sub(r"\b(?:\d{1,2}|uma|duas|tres|quatro|cinco|one|two|three|four|five)\s+(?:horas?|hours?)\b", " ", falado)
        do_trecho = DE.ler(trecho).get(campo) if trecho else None
        if trecho and not re.search(_FALA_DE[campo], falado) and not do_trecho:
            lido.problemas.append(f'{campo}: o trecho "{trecho}" não fala disso; copie as palavras que dizem {NOMES[campo]}, '
                                  "ou responda null")
            continue
        if campo == "fuso" and "/" in certo and not certo.startswith("Etc/") and DE._no_verao(DE._simples(trecho)):
            lido.problemas.append(f'{campo}: o trecho "{trecho}" fala do horário de verão, que está uma hora à frente da hora do lugar; '
                                  'responda com a diferença em horas, como "UTC-2", ou null')
            continue
        if lugares and DE._deslocamento(certo) not in lugares:
            lido.problemas.append(f'{campo}: o trecho "{trecho}" fala de outro lugar, e a resposta foi "{valor}"')
            continue
        if do_trecho and not iguais(campo, do_trecho, certo):
            lido.problemas.append(f'{campo}: o trecho "{trecho}" diz {do_trecho}, e a resposta foi "{valor}"')
            continue
        if campo == "fuso" and trecho and not do_trecho and not _mostra_o_fuso(certo, trecho):
            lido.problemas.append(f'{campo}: o trecho "{trecho}" não diz "{valor}"; copie as palavras que o dizem, ou responda null')
            continue
        if campo == "fuso" and re.search(DE._DESDE, texto) and len(_fusos_citados(texto)) > 1:
            lido.problemas.append(f"{campo}: a descrição diz que o fuso mudou com o tempo; responda null, a menos que ela diga de "
                                  "quando é este arquivo")
            continue
        if campo == "fuso" and re.search(_MISTURA, "; ".join(_frase(texto, i, j) for i, j in onde)):
            lido.problemas.append(f"{campo}: a descrição diz que os arquivos misturam mais de um fuso; responda null")
            continue
        motivos = [_de_outra_coisa(campo, certo, texto, i, j) for i, j in onde]
        if motivos and all(motivos):                  # se o trecho aparece duas vezes, basta uma que valha
            lido.problemas.append(f'{campo}: o trecho "{trecho}" {motivos[0]}')
            continue
        if campo == "fuso" and "/" in certo and not certo.startswith("Etc/"):
            if not _cita_lugar(descricao):
                lido.problemas.append(f'{campo}: a descrição não diz de que lugar é a hora; responda null')
                continue
            if trecho and not any(re.search(rf"\b{x}\b", DE._simples(trecho)) for x in DE.LUGARES) and len({DE._deslocamento(f) for x, f in DE.LUGARES.items() if re.search(rf"\b{x}\b", texto)}) > 1:
                lido.problemas.append(f'{campo}: a descrição cita mais de um lugar, e o trecho "{trecho}" não diz qual; copie o que diz, ou responda null')
                continue
        lido.dito[campo] = certo
        porque = _tambem_diz(campo, certo, texto, trecho)
        if porque:
            lido.a_conferir[campo] = porque
        if trecho:
            lido.trechos[campo] = trecho
        else:
            lido.sem_trecho.append(campo)
    return lido


def _de_outra_coisa(campo: str, certo: str, texto: str, i: int, j: int) -> str | None:
    """Por que o trecho em texto[i:j] não fala do horário deste arquivo; None se fala."""
    fala, k = _FALA_DE[campo], _palavra_da_resposta(campo, certo, texto, i, j)
    nega = re.search(DE._NEGA + r"([^.;,:(\n]{0,25})$", texto[:k])
    if nega and not re.search(rf"\b(?:mas|sim|but|sino|rather|instead)\b|{_NAO_MUDOU}", nega[1]):
        return f'está negado na descrição ("{texto[nega.start():j].strip()[:60]}"); use o que ela afirma, ou responda null'
    inicio = max((m.end() for m in re.finditer(DE._CLAUSULA, texto) if m.end() <= k), default=0)
    fim = next((m.start() for m in re.finditer(DE._CLAUSULA, texto) if m.start() >= k), len(texto))
    antes, depois = texto[inicio:k], texto[k:max(fim, j)]
    if campo in ("fuso", "marca") and not re.search(DE._AMBOS, antes + depois):
        outro, antigo = _ate_aqui(DE._OUTRO, antes), _ate_aqui(DE._ANTIGO, antes)
        for entre in (outro, None if antigo is None or re.search(DE._DESDE, texto) else antigo):
            if entre is not None and not re.search(rf"{DE._ESTE}|{_ORACAO_FECHADA}", entre):
                return "fala de outro aparelho, ou de como era antes; veja se a descrição diz o deste arquivo, ou responda null"
        if outro is None and re.match(rf"[^,]*?(?:{DE._OUTRO})", depois) and not re.search(DE._ESTE, antes + depois):
            return "fala de outro aparelho; veja se a descrição diz o deste arquivo, ou responda null"
        if antigo is None and re.match(rf"[^,]*?(?:{DE._ANTIGO})", depois) and not re.search(DE._DESDE, texto):
            return "fala de como era antes; veja se a descrição diz o deste arquivo, ou responda null"
        cabecalho = None if re.search(DE._AMBOS, _frase(texto, i, j)) else _ate_aqui(_DO_CABECALHO, antes)
        if cabecalho is not None and not re.search(rf"\b{DE._LINHA}\b|{_ORACAO_FECHADA}", cabecalho):
            return "fala do cabeçalho ou do nome do arquivo, e não do horário dos registros; veja se a descrição o diz, ou responda null"
    if campo == "fuso" and certo != "UTC" and any(not re.search(DE._PEDIDO, DE._oracao_ate(texto, m.start()))
                                                  for m in re.finditer(DE._JA_MUDOU, texto)):
        return ("é de antes de mudarem os horários (a descrição diz que já somaram ou tiraram horas); diga o fuso em que o "
                "arquivo está agora, ou responda null")
    if campo == "fuso" and re.search(r"\b(?:diferenca|difference|diferencia|defasagem|offset)\b", texto[i:j]) and certo != "UTC" and not re.search(
            rf"[+-]\s*\d|{DE._ANTES}|{DE._DEPOIS}|{DE._SOMAR}|{DE._TIRAR}", texto[i:j]):
        return "não diz se a diferença é para mais ou para menos; responda null"
    if campo == "fuso" and re.search(rf"{DE._SOMAR}|{DE._TIRAR}", texto[i:j]):
        return None                                   # "é preciso somar 4 horas para ter UTC": é a conta, não um pedido
    pedido = _ate_aqui(DE._SE_PEDE, antes)
    if (pedido is not None and not re.search(r",(?!\s*(?:com|e|with|and|no|na|em|in|at|on|do|da|con|y|en)\b)", pedido)) or (
            campo == "fuso" and _some(fala, DE._SAIDA, texto, i, j)):
        return "fala do que se quer na saída; veja se a descrição diz o que está neste arquivo, ou responda null"
    if campo == "fuso" and certo == "UTC" and _some(fala, rf"{DE._INSTANTE}|{DE._DO_ARQUIVO}", texto, i, j):
        return "é um horário dado em UTC, e não o fuso do relógio deste arquivo; veja se a descrição o diz, ou responda null"
    if campo == "marca" and _some(_DIZ_MARCA[certo], _FIM_DE_OUTRA_COISA, texto, i, j):
        return "não fala do intervalo que cada registro cobre; veja se a descrição o diz, ou responda null"
    if campo == "marca":
        frase = _frase(texto, i, j)
        if len(frase.split()) > 5 and not re.search(_DO_REGISTRO, re.sub(r"\bperiodo de (?:medicao|medidas?|coleta)\b", " ", frase)):
            return "não diz que horário fica no registro; veja se a descrição o diz, ou responda null"
        outro = "fim" if certo == "inicio" else "inicio"
        contra = re.search(_SO_DIZ[outro], texto[i:j])
        # "a linha das 10:00 fecha às 10:01" e "anota a hora, espera um minuto e fecha a linha" dizem o início
        if contra and not re.search(rf"{_SO_DIZ[certo]}|\d[:h]\d\d", texto[i:j]) and not (
                certo == "inicio" and re.search(_CARIMBA_E_ESPERA, texto[i:i + contra.start()])):
            return f'fala em "{texto[i + contra.start():j].split()[0]}", e a resposta foi "{certo}"; confira, ou responda null'
    if campo == "ordem" and _some(fala, DE._ANO_NA_FRENTE, texto, i, j):
        return "tem o ano na frente, e aí não há dúvida entre o dia e o mês; responda null"
    return None


def _fusos_citados(texto: str) -> set[float]:
    """As diferenças para o UTC dos lugares e das siglas que a descrição cita."""
    return {DE._deslocamento(f) for x, f in DE.LUGARES.items() if re.search(rf"\b{x}\b", texto)} | {
        float(m[1].replace(" ", "")) if m[1] else 0.0 for m in re.finditer(rf"\b{DE._UTC}\b(\s*[+-]\s*\d{{1,2}})?", texto)}


def _mostra_o_fuso(certo: str, trecho: str) -> bool:
    """O trecho traz o UTC, o lugar ("na hora daqui", "a hora da cidade") ou uma conta que dê no fuso respondido."""
    t = DE._simples(trecho)
    if certo == "UTC":
        return bool(re.search(rf"\b{DE._UTC}\b|\bzulu\b|\d{{2}}z\b|\d[:h]\d\d|\d\s*h(?:oras?|ours?)?\b", t))
    if re.search(r"\d|\b(?:uma|duas|tres|quatro|cinco|one|two|three|four|five|" + "|".join(DE.SIGLAS).lower() + r"|est|cst|mst|brt|amt|act)\b", t):
        return True
    return certo.startswith("Etc/") or DE._deslocamento(certo) in _fusos_citados(t) or bool(
        re.search(r"\b(?:loca(?:l|is)|cidade|daqui|la|aqui|sitio|estacao|there|here|city|site|station)\b", t)
        or re.search(r"(?<!^)\b[A-ZÀ-Ý][a-zà-ÿ]{2,}", trecho))


def _tambem_diz(campo: str, certo: str, texto: str, trecho: str) -> str | None:
    """O que, na descrição, pede uma conferência da resposta: outro fuso, o outro lado do intervalo, uma conta que as
    regras não conferiram."""
    if campo == "fuso":
        horas = DE._deslocamento(certo)
        if certo.startswith("Etc/") and not re.search(rf"[+-]\s*0?{abs(int(horas))}\b", DE._simples(trecho)) and not DE.ler(trecho).get("fuso"):
            return "a conta é dele"
        outros = {f for x, f in DE.LUGARES.items() if re.search(rf"\b{x}\b", texto) and DE._deslocamento(f) != horas}
        if certo != "UTC" and not certo.startswith("Etc/") and re.search(rf"\b{DE._UTC}\b(?!\s*[+-]\s*\d)", texto):
            outros.add("UTC")
        return f"a descrição também cita {' e '.join(sorted(outros))}" if outros else None
    if campo == "marca":
        outro = "fim" if certo == "inicio" else "inicio"
        return "a descrição fala dos dois lados do intervalo" if re.search(_SO_DIZ[outro], texto) and re.search(_SO_DIZ[certo], texto) else None
    return None


def _some(fala: str, padrao: str, texto: str, i: int, j: int) -> bool:
    """Tirando da descrição o que `padrao` acha, o trecho deixa de falar do assunto."""
    resto = re.sub(padrao, DE._vazio, texto)[i:j]
    return resto != texto[i:j] and not re.search(fala, resto)


def _ate_aqui(padrao: str, antes: str) -> str | None:
    """O que vai da última vez em que `padrao` aparece até o fim de `antes`; None se não aparece."""
    achados = list(re.finditer(padrao, antes))
    return antes[achados[-1].end():] if achados else None


def _palavra_da_resposta(campo: str, certo: str, texto: str, i: int, j: int) -> int:
    """Onde está, no trecho, a palavra que dá a resposta: é antes dela que uma negação ou um pedido importa."""
    procurar = [{"inicio": rf"\b(?:{DE._COMECA}|abr\w+|left)\b", "fim": rf"\b(?:fim|final|{DE._TERMINA}|fech\w+|right)\b"}.get(certo, r"\b\d")]
    if campo == "fuso":
        horas = DE._deslocamento(certo)
        lugares = [lugar for lugar, fuso in DE.LUGARES.items() if DE._deslocamento(fuso) == horas] if certo != "UTC" else []
        procurar = [rf"\b(?:{'|'.join(lugares)})\b"] * bool(lugares) + [rf"\b{DE._UTC}\b"]
    achado = next((m for m in (re.search(p, texto[i:j]) for p in procurar) if m), None)
    return i + achado.start() if achado else i


def _cita_lugar(descricao: str) -> bool:
    """Se a descrição cita algum lugar, conhecido ou não (um nome próprio fora do começo da frase). "Hora local",
    sozinha, não diz de onde."""
    t = DE._simples(descricao)
    if any(re.search(rf"\b{lugar}\b", t) for lugar in DE.LUGARES) or re.search(DE._ONDE, t):
        return True
    return any(not re.search(r"(?:^|[.!?;:\n])[\s\"'(]*$", descricao[:m.start()])
               for m in re.finditer(r"\b[A-ZÀ-Ý][a-zà-ÿ]{2,}|\b(?:BRT|AMT|ACT|[ECMP][SD]T)\b", descricao))


def iguais(campo: str, a: str | None, b: str | None) -> bool:
    if campo == "fuso" and a and b:                    # UTC-4 e Manaus são o mesmo relógio
        return DE._deslocamento(a) == DE._deslocamento(b)
    return a == b


def perguntar(cliente: ClienteLLM, descricao: str, max_tentativas: int = 2) -> Leitura:
    """Pergunta, confere e, se algo não passou, devolve o motivo e pergunta de novo uma vez."""
    if not descricao.strip():
        return Leitura()
    t0, mensagens, respostas, antes = time.time(), [{"role": "user", "content": montar(descricao)}], [], None
    for n in range(max_tentativas):
        resposta = cliente.conversar(mensagens)
        respostas.append(resposta)
        lido = interpretar(resposta, descricao)
        if antes:
            _manter(antes, lido)
        if not lido.problemas or n + 1 == max_tentativas:
            break
        antes = lido
        mensagens += [{"role": "assistant", "content": resposta}, {"role": "user", "content": montar_retorno(lido)}]
    lido.respostas, lido.duracao_s = respostas, time.time() - t0
    return lido


def _manter(antes: Leitura, lido: Leitura) -> None:
    """O que passou na primeira resposta vale, mesmo que a segunda, ao corrigir outro item, responda null ali.
    Se ela muda o que tinha passado, o modelo não sabe, e o item fica sem resposta."""
    for campo, valor in antes.dito.items():
        novo = lido.dito.get(campo)
        if novo is None:
            lido.dito[campo] = valor
            for este, dantes in ((lido.trechos, antes.trechos), (lido.a_conferir, antes.a_conferir)):
                este.update({campo: dantes[campo]} if campo in dantes else {})
            lido.sem_trecho += [campo] if campo in antes.sem_trecho and campo not in lido.sem_trecho else []
            lido.problemas = [p for p in lido.problemas if not p.startswith(f"{campo}:")]
        elif not iguais(campo, novo, valor):
            del lido.dito[campo]
            lido.trechos.pop(campo, None)
            lido.problemas.append(f"{campo}: respondeu {valor} e depois {novo}")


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
            else:                                     # nas frases que as regras não leem, o modelo erra 1 em cada 3 ou 4
                porque = f", e {lido.a_conferir[campo]}" if campo in lido.a_conferir else ""
                avisos.append(f"só o modelo leu {NOMES[campo]}: {valor}{onde}{porque}; confira")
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
