"""O que a descrição diz do horário, lido sem modelo.

Três coisas não estão nos arquivos: o fuso do relógio, se o horário marca o começo ou o fim do
intervalo e, numa data como 03/05, qual é o dia e qual é o mês. Quem descreve o arquivo costuma
dizê-las com as mesmas palavras ("hora de Manaus", "UTC-4", "no fim do minuto", "mm/dd/aaaa"), e
isso dá para ler com regras. Elas também fazem a conta de "4 horas atrás do UTC" e de "some 3 horas
para ter UTC", e sabem que "quero o NetCDF em UTC" fala da saída, não do arquivo.

A regra é conservadora: só vale o que tem uma leitura só. Dois fusos diferentes na descrição, uma
negação ("não está em UTC") ou "hora local" sem dizer de onde não decidem nada, e o relatório
continua a pedir a conferência. Sem modelo, isto completa a ficha dos detectores; com modelo,
serve para avisar quando a ficha dele diz outra coisa.
"""
from __future__ import annotations

import re
import unicodedata
import zoneinfo
from copy import deepcopy
from functools import lru_cache

import pandas as pd

from geracao_netcdf.tempo import ordem_do_formato

LUGARES = {"manaus": "America/Manaus", "amazonas": "America/Manaus", "manacapuru": "America/Manaus", "atto": "America/Manaus",
           "campina": "America/Manaus", "parintins": "America/Manaus", "itacoatiara": "America/Manaus",
           "presidente figueiredo": "America/Manaus", "brasilia": "America/Sao_Paulo", "sao paulo": "America/Sao_Paulo",
           "rio de janeiro": "America/Sao_Paulo", "cachoeira paulista": "America/Sao_Paulo", "campinas": "America/Sao_Paulo",
           "sao jose dos campos": "America/Sao_Paulo", "curitiba": "America/Sao_Paulo", "porto alegre": "America/Sao_Paulo",
           "santa maria": "America/Sao_Paulo", "sao borja": "America/Sao_Paulo", "belo horizonte": "America/Sao_Paulo",
           "florianopolis": "America/Sao_Paulo", "goiania": "America/Sao_Paulo", "vitoria": "America/Sao_Paulo",
           "cuiaba": "America/Cuiaba", "rondonopolis": "America/Cuiaba", "campo grande": "America/Campo_Grande",
           "belem": "America/Belem", "macapa": "America/Belem", "maraba": "America/Belem",
           "santarem": "America/Santarem", "porto velho": "America/Porto_Velho", "rondonia": "America/Porto_Velho",
           "ji-parana": "America/Porto_Velho", "rio branco": "America/Rio_Branco", "acre": "America/Rio_Branco",
           "cruzeiro do sul": "America/Rio_Branco", "boa vista": "America/Boa_Vista",
           "roraima": "America/Boa_Vista", "fortaleza": "America/Fortaleza", "alcantara": "America/Fortaleza",
           "sao luis": "America/Fortaleza", "teresina": "America/Fortaleza", "joao pessoa": "America/Fortaleza",
           "natal": "America/Fortaleza",
           "recife": "America/Recife", "maceio": "America/Maceio", "aracaju": "America/Maceio", "salvador": "America/Bahia",
           "palmas": "America/Araguaina", "buenos aires": "America/Argentina/Buenos_Aires", "bogota": "America/Bogota",
           "lima": "America/Lima", "iquitos": "America/Lima", "leticia": "America/Bogota", "tabatinga": "America/Eirunepe",
           "tefe": "America/Manaus", "maranhao": "America/Fortaleza", "ceara": "America/Fortaleza", "piaui": "America/Fortaleza",
           "paraiba": "America/Fortaleza", "rio grande do norte": "America/Fortaleza", "pernambuco": "America/Recife",
           "alagoas": "America/Maceio", "sergipe": "America/Maceio", "bahia": "America/Bahia", "tocantins": "America/Araguaina",
           "amapa": "America/Belem", "goias": "America/Sao_Paulo", "minas gerais": "America/Sao_Paulo",
           "espirito santo": "America/Sao_Paulo", "santa catarina": "America/Sao_Paulo",
           "rio grande do sul": "America/Sao_Paulo", "mato grosso": "America/Cuiaba"}
# países e estados com uma hora só, e cidades que em português têm outro nome: só depois de "hora (local) de"
_POR_FUSO = {
    "America/Los_Angeles": "california", "America/Denver": "colorado, utah, wyoming, montana, novo mexico, nuevo mexico, new mexico", "Pacific/Honolulu": "havai, hawai, hawaii",
    "America/Mexico_City": "cidade do mexico, ciudad de mexico",
    "America/Chicago": "oklahoma, minnesota, iowa, missouri, wisconsin, illinois, arkansas, louisiana, mississippi, alabama",
    "America/New_York": "nova york, nueva york, nova iorque, ohio, pensilvania, pennsylvania, nova jersey, nueva jersey, new jersey, massachusetts, connecticut, vermont, "
                        "new hampshire, maine, maryland, virginia, carolina do norte, carolina del norte, north carolina, carolina do sul, carolina del sur, south carolina",
    "America/Lima": "peru", "America/Bogota": "colombia", "America/Caracas": "venezuela", "America/La_Paz": "bolivia", "America/Asuncion": "paraguai, paraguay, assuncao",
    "America/Montevideo": "uruguai, uruguay, montevideu", "America/Argentina/Buenos_Aires": "argentina", "America/Guyana": "guiana, guyana",
    "America/Cayenne": "guiana francesa, guayana francesa, french guiana, caiena", "America/Paramaribo": "suriname, surinam", "America/Havana": "cuba, havana, la habana",
    "Europe/Berlin": "alemanha, alemania, germany, berlim, munique, munich, hamburgo, hamburg, leipzig, mainz, jena, colonia, cologne, karlsruhe",
    "Europe/Paris": "franca, francia, france, toulouse, lyon, grenoble", "Europe/Rome": "italia, italy, roma, milao, milan, bolonha", "Europe/London": "inglaterra, england, reino unido, "
    "united kingdom, londres, manchester, leeds, reading", "Europe/Zurich": "suica, suiza, switzerland, zurique, genebra, ginebra, geneva, berna, bern", "Europe/Vienna": "austria, viena",
    "Europe/Amsterdam": "holanda, paises baixos, paises bajos, netherlands, amsterda, wageningen", "Europe/Brussels": "belgica, belgium, bruxelas, bruselas",
    "Europe/Copenhagen": "dinamarca, denmark, copenhague, copenhaga", "Europe/Stockholm": "suecia, sweden, estocolmo", "Europe/Oslo": "noruega, norway",
    "Europe/Helsinki": "finlandia, finland, helsinque", "Europe/Warsaw": "polonia, poland, varsovia", "Europe/Prague": "republica tcheca, republica checa, czech republic, praga",
    "Europe/Budapest": "hungria, hungary, budapeste", "Europe/Athens": "grecia, greece, atenas", "Europe/Dublin": "irlanda, ireland", "Europe/Lisbon": "lisboa", "Europe/Madrid": "madri",
    "Asia/Tokyo": "japao, japon, japan, toquio, tokio", "Asia/Shanghai": "china, pequim, pekin, beijing, xangai", "Asia/Seoul": "coreia do sul, corea del sur, south korea, seul",
    "Asia/Kolkata": "india, nova delhi, nueva delhi, new delhi, mumbai, bangalore", "Asia/Singapore": "singapura, singapur", "Asia/Bangkok": "tailandia, thailand", "Asia/Taipei": "taiwan",
    "Africa/Johannesburg": "africa do sul, sudafrica, south africa", "Africa/Nairobi": "quenia, kenya", "Africa/Lagos": "nigeria", "Africa/Accra": "gana, ghana"}
REGIOES = {lugar: fuso for fuso, lugares in _POR_FUSO.items() for lugar in lugares.split(", ")}
NUMEROS = {"uma": 1, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10,
           "onze": 11, "doze": 12, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "una": 1, "dos": 2, "cuatro": 4, "siete": 7, "ocho": 8,
           "nueve": 9, "diez": 10, "once": 11, "doce": 12}
# siglas que só querem dizer um fuso; EST, CST e MST ficam de fora (estação, China...)
SIGLAS = {"PST": 8, "PDT": 7, "EDT": 4, "MDT": 6, "CDT": 5}
# "hora local de Manaus", "o relógio do computador está no horário de Manaus", "clock set to Manaus time"
_RELOGIO = (r"\b(?:horas?|horarios?|relogio|fuso|time|clock|timezone)\b"
            r"(?:[\s(:,=]+(?:local|oficial|legal|d[eoa]|del|n[oa]|em|en|e|[oa]|l[ao]|el|para|esta|estava|computador|logger|"
            r"datalogger|pc|sistema|configurado|ajustado|horario|hora|sao|segue|is|was|in|the|of|at|set|to|zone))*[\s(:,=]+")
_INTERVALO = (r"(?:minutos?|intervalos?|integracao|acumulacao|accumulation|amostra(?:s|gem)?|media|minutes?|intervals?|integration|averaging|summari[sz]ation|"
              r"samples?|muestras?|\d+\s*(?:s|seg|segundos|seconds|min|minutos)(?=\b))")
# o que uma linha guarda; "fim do registro" pode ser o fim da linha, e por isso só vale com "cada"
_LINHA = r"(?:registros?|linhas?|medidas?|medic(?:ao|oes)|leituras?|valor(?:es)?|records?|rows?|measurements?|readings?)"
_TEMPO = r"(?:horarios?|horas?|carimbos?|tempos?|time(?:s| ?stamps?)?|hour)"
_COMECA = r"(?:comec\w+|inici\w+|start\w*|beg[aiu]n\w*|comienz\w+|empiez\w+)"
_TERMINA = r"(?:termin\w+|acab\w+|ends?|ended|ending|finish\w*|finaliz\w+)"
_HORA = r"(\d{1,2})[:h](\d{2})(?::\d{2})?(?:\s*h)?"
_MEIO = r"(?:\s+[\w-]+){0,4}?\s+"
_NEGA = r"\b(?:nao|nunca|nem|not|never|nor)\b"
_DUVIDA = (r"\?|\b(?:acho|ach[ao]mos|acham? que|n(?:ao|o) (?:posso |podemos |puedo )?garant\w+|(?:cannot|can't|not) guarantee\w*|suponho|supomos|supost\w+|imagino|creio|creo|deve(?:m|ria|riam)? (?:ser|estar) (?!convert|entreg|export|salv|grav|gerad|envi)|"
           r"(?:i|we) (?:think|believe|guess|assume|suppose)|assumed|apparently|presumably|aparentemente|incomplet\w*|talvez|provavel\w*|parece\w*|nao sei|duvidas?|conferir|confirmar|maybe|probably|perhaps|"
           r"unsure|not sure|(?:ninguem|nobody|no one) (?:sabe|lembra|anot\w+|confer\w+|registr\w+|knows|remembers|wrote|checked|recorded)|desconhecid\w+|unknown|"
           r"(?:nao (?:tenho|temos|ha)|sem) certeza|not certain|no estoy segur[oa])\b")
# "qualquer dúvida, me escreva" é cortesia, não dúvida
_CORTESIA = (r"\b(?:qualquer|quaisquer|em caso de|caso (?:haja|tenha\w*)|se (?:houver|tiver\w*|surgir\w*)|para|sem)\s+(?:alguma\s+|mais\s+)?"
             r"(?:duvidas?|questao|questoes)\b|\b(?:tudo (?:bem|bom|certo|joia)|como vai|how are you|que tal|como estas?)\b\s*\??|\bduvidas?\s*[:(]|\bduvidas?\s+(?:com|falar|para|escrev\w+|me\b)"
             r"|\b(?:any|for)\s+questions?\b[^.;\n]{0,40}\?|\bquestions\?")
# "estação em Tefé", "station at Lamont": um lugar, conhecido ou não
_ONDE = (r"\b(?:estacao|estacion|station|sitio|site|torre|tower|aparelho|instrumento|instrument|sensor|disdrom\w+|rd-?80)\s+"
         r"(?:[\w-]+,?\s+){0,3}?(?:em|at|in|en)\s+(?:the\s+|el\s+|la\s+|o\s+|a\s+)?(?!hora|local|utc|gmt)([a-z][\w-]+)")
_UTC = r"(?:utc|gmt|greenwich|(?:tempo|tiempo|hora|horario) universal|universal time)"
_N_HORAS = r"(\d{1,2})\s*h(?:oras?|ours?|rs?)?\b"
_ANTES = r"(?:atras|detras|atrasad\w*|(?:a )?menos|behind|earlier|less)"
_DEPOIS = r"(?:adiantad\w*|adelantad\w*|a frente|adelante|a mais|ahead|later|more)"
_SOMAR = r"\b(?:some|soma[rs]?|somando|sum[ae]r?|adicion\w+|acrescent\w+|add(?:ing)?)\b"
_TIRAR = r"\b(?:subtra\w+|tir[ae]r?|diminu\w+|rest[ae]r?|subtract\w*)\b"
# conta com o UTC: (expressão, sinal do fuso do relógio)
_CONTAS = [(rf"{_N_HORAS}[^.;\d]{{0,20}}?\b{_ANTES}\b[^.;]{{0,25}}?\b{_UTC}\b", -1),
           (rf"{_N_HORAS}[^.;\d]{{0,20}}?\b{_DEPOIS}\b[^.;]{{0,25}}?\b{_UTC}\b", 1),
           # "o UTC está 4 horas à frente"; "em UTC (4 horas a mais que Manaus)" é outra coisa
           (rf"\b{_UTC}\s+(?:esta|fica|e|eh|is)\s+{_N_HORAS}[^.;\d]{{0,12}}?\b{_ANTES}\b", 1),
           (rf"\b{_UTC}\s+(?:esta|fica|e|eh|is)\s+{_N_HORAS}[^.;\d]{{0,12}}?\b{_DEPOIS}\b", -1),
           # "some 4 horas ao UTC" parte do UTC; "some 4 horas para ter UTC" chega nele
           (rf"{_SOMAR}[^.;\d]{{0,20}}?{_N_HORAS}\s+(?:ao|no|to|a la|al)\s+(?:horario\s+|tempo\s+|hora\s+)?{_UTC}\b", 1),
           (rf"{_TIRAR}[^.;\d]{{0,20}}?{_N_HORAS}\s+(?:do|de|from|del)\s+(?:horario\s+|tempo\s+|hora\s+)?{_UTC}\b", -1),
           (rf"{_SOMAR}[^.;\d]{{0,20}}?{_N_HORAS}[^.;]{{0,45}}?\b{_UTC}\b", -1),
           (rf"\b(?:para|to|into|ao)\b[^.;,\d]{{0,20}}?\b{_UTC}\b[^.;\d]{{0,20}}?{_SOMAR}[^.;\d]{{0,20}}?{_N_HORAS}", -1),
           (rf"{_TIRAR}[^.;\d]{{0,20}}?{_N_HORAS}[^.;]{{0,45}}?\b{_UTC}\b", 1),
           (rf"\b(?:para|to|into|ao)\b[^.;,\d]{{0,20}}?\b{_UTC}\b[^.;\d]{{0,20}}?{_TIRAR}[^.;\d]{{0,20}}?{_N_HORAS}", 1),
           (rf"\b{_UTC}\s+(?:minus|menos)\s+{_N_HORAS}", -1), (rf"\b{_UTC}\s+(?:plus|mais|mas)\s+{_N_HORAS}", 1),
           # "+4 h para chegar ao UTC"
           *((rf"{sinal}\s*{_N_HORAS}\s+(?:para|to)\s+(?:(?:chegar|passar|ir|ter|obter|get|reach|obtain)\s+)?(?:(?:a|ao|o|em|to|the)\s+)*{_UTC}\b", s)
             for sinal, s in ((r"\+", -1), ("-", 1)))]
_LUGAR = "(" + "|".join(sorted(LUGARES, key=len, reverse=True)) + ")"
# a mesma conta com uma cidade: "4 horas a mais que Manaus", "uma hora atrás de Brasília"
_CONTAS_COM_LUGAR = [(re.sub("LUGAR", _LUGAR.replace("(", "(?P<lugar>", 1), conta), sinal) for conta, sinal in (
    (rf"{_N_HORAS}[^.;\d]{{0,20}}?\b{_ANTES}\b[^.;,\d]{{0,30}}?\bLUGAR\b", -1),
    (rf"{_N_HORAS}[^.;\d]{{0,20}}?\b{_DEPOIS}\b[^.;,\d]{{0,30}}?\bLUGAR\b", 1),
    (rf"\b(?:atrasa|atrasava)\s+{_N_HORAS}[^.;,\d]{{0,40}}?\bLUGAR\b", -1),
    (rf"\b(?:adianta|adiantava)\s+{_N_HORAS}[^.;,\d]{{0,40}}?\bLUGAR\b", 1),
    # "para a hora de Brasília, subtraia 3 h": o arquivo está 3 horas à frente de Brasília
    (rf"\b(?:para|to|into)\b[^.;,\d]{{0,35}}?\bLUGAR\b[^.;\d]{{0,25}}?{_TIRAR}\s+-?\s*{_N_HORAS}", 1),
    (rf"\b(?:para|to|into)\b[^.;,\d]{{0,35}}?\bLUGAR\b[^.;\d]{{0,25}}?{_SOMAR}\s+\+?\s*{_N_HORAS}", -1),
    (rf"{_TIRAR}\s+-?\s*{_N_HORAS}[^.;\d]{{0,20}}?\b(?:para|to|into)\b[^.;,\d]{{0,35}}?\bLUGAR\b", 1),
    (rf"{_SOMAR}\s+\+?\s*{_N_HORAS}[^.;\d]{{0,20}}?\b(?:para|to|into)\b[^.;,\d]{{0,35}}?\bLUGAR\b", -1))]
# "12:00 no arquivo são 15:00 em UTC", "quando são 12:00 em UTC, o arquivo marca 09:00"
_AS = r"(\d{1,2})(?:[:h](\d{2})|\s*h(?:oras?)?\b)(?:\s*h(?:oras?)?\b)?"
_EM = r"\s*(?:em\s+|in\s+|en\s+|d[oe]\s+|of\s+|\()?"
_DO_RELOGIO = r"(?:arquivo|file|archivo|relogio|clock|reloj|computador|logger|datalogger|aparelho|local|registro|record|pc)"
_ERA = r"(?:era|eram|sao|is|was|it (?:is|was)|marca\w*|mostra\w*|diz\w*|says?|said|reads?|shows?|son|eran)"
_DUAS_HORAS = [(conta.replace("ONDE", onde), sinal) for onde in (_UTC, _LUGAR.replace("(", "(?P<lugar>", 1)) for conta, sinal in (
    (rf"\b{_AS}[^.;\d]{{0,30}}?\b{_DO_RELOGIO}\b[^.;\d]{{0,30}}?(?:\b(?:sao|is|are|es|son|e|equivale\w*|corresponde\w*)\b|=)"
     rf"[^.;\d]{{0,8}}{_AS}{_EM}ONDE\b", 1),
    (rf"\b{_AS}{_EM}ONDE\b[^.;\d]{{0,30}}?\b{_DO_RELOGIO}\b[^.;\d]{{0,20}}?\b(?:marca|mostra|diz|indica|esta em|says?|shows?|reads?|"
     rf"dice|muestra)\s+(?:as\s+)?{_AS}", -1),
    (rf"\b{_DO_RELOGIO}\b[^.;\d]{{0,30}}?\b{_AS}[^.;\d]{{0,25}}?(?:\b(?:quando|when|cuando|sao|is|equivale\w*|corresponde\w*)\b|=)"
     rf"[^.;\d]{{0,20}}?\b{_AS}{_EM}ONDE\b", 1),
    (rf"\bONDE\s+{_ERA}\s+{_AS}[^.;\d]{{0,12}}?\b(?:arquivo|file|archivo|datalogger|logger)\s+{_ERA}\s+{_AS}", -1))]
# "14:00 UTC" é um instante, não o relógio do arquivo; "das 00:00 às 23:59 UTC" são os horários dele
_INSTANTE = (rf"(?<!\d)(?<!\d:)(?<!\d (?:a|e) )(?<!\d as )(?<!\d ate )(?<!\d to )(?<!\d - )(?<!\d-)"
             rf"\b\d{{1,2}}(?:[:h]\d{{2}}(?::\d{{2}})?|\s*h(?:oras?)?)?(?:\s*[ap]m|\s+d[ae] (?:manha|tarde|noite|madrugada))?{_EM}{_UTC}\b")
# "a reunião foi às 10:00, hora de Manaus": o lugar explica esse horário
_INSTANTE_LOCAL = (r"\b\d{1,2}(?:[:h]\d{2}(?::\d{2})?|\s*h(?:oras?)?)\s*[,(]?\s*(?:em\s+|na\s+|no\s+|in\s+)?(?:hora|horario)\s+(?:local\s+|oficial\s+)?"
                   r"d[eoa]\s+\w+(?:\s\w+)?")
# "4 horas" ao lado de "UTC" é uma conta, a menos que seja a quantidade de dados
_HORAS_DE_CONTA = r"\b\d{1,2}\s*h(?:oras?|ours?|rs?)?\b(?!\s+(?:de|of)\s+(?:dados|data|medid|registr|chuva|medic|grava)|\s+(?:por|per|a|cada)\s)"
# "das 00:00 às 23:59": a faixa dos horários do arquivo
_FAIXA = (r"\b\d{1,2}(?:[:h]\d{2}(?::\d{2})?|\s*h(?:oras?)?)?\s*(?:a|as|ate|ate as|to|until|till|and|e|-)\s*"
          r"\d{1,2}(?:[:h]\d{2}(?::\d{2})?|\s*h(?:oras?)?)\b")
# o relógio de outro aparelho não é o deste arquivo
_OUTRO = (r"\b(?:radar|pluviometros?|pluviografo|estac[ai]on? meteorologica|estacao meteorologica|met station|weather station|rain gauges?|"
          r"parsivel|mrr|ceilometro|ceilometer|anemometro|anemometer|outr[oa]s? (?:data)?(?:logger|aparelho|instrumento|sensor|arquivo|estacao)\w*|"
          r"other (?:logger|instrument|sensor|file|station)s?)\b")
_ESTE = (r"\b(?:disdrom\w+|rd-?80|joss|[dn]?est[ea]s?\s+(?:arquivos?|dados|aparelho|sensor|instrumento)|th(?:is|ese)\s+(?:file|data|"
         r"instrument|sensor)s?)\b")
_SAUDACAO = (r"\b(?:dear|hi|hello|oi|ola|hola|car[oa]s?|prezad[oa]s?|bom dia|boa tarde|boa noite|buenos dias|buenas tardes)\b"
             r"[^.;,!?:\n]{0,25}[,!.:\n]")
# o que era antes não é o que está neste arquivo
_ANTIGO = (r"\b(?:antig[oa]s?|(?<!porto )velh[oa]s?|gravavam?os?|gravava|usavam?os?|usava|mandavam?os?|mandava|old|former\w*|used to|previously logged|"
           r"antes (?:era|usa\w+|grava\w+|manda\w+|estava))\b")
_DESDE = r"\b(?:desde|since|ate|until|a partir de)\s+(?:\w+\s+(?:de\s+)?)?(?:19|20)\d\d\b"      # e o arquivo, é de quando?
_AMBOS = r"\b(?:tambem|tambien|also|too|both|ambos|igualmente|(?:todos os|all) (?:aparelhos|instrumentos|sensores|instruments|sensors|loggers))\b"
_CLAUSULA = r"[.;\n]|,\s*(?:mas|porem|ja|enquanto|while|but|whereas|pero|mientras|e)\s|\s(?:mas|enquanto|while|but|whereas|pero|mientras)\s|\se\s(?=(?:[oa]s?|est[ea]s?)\s)"
# "UTC" ao lado de uma conta que as expressões acima não entenderam não é o relógio do arquivo
_CONTA_PERTO = (rf"{_N_HORAS}[\s(]{{0,3}}(?:utc|gmt)\b|\b(?:utc|gmt)[\s(:]{{0,3}}{_N_HORAS}"
                r"|\b(?:menos|minus|plus|somar?|some|sumar?|add|rest[ae]r?|subtra\w+)\b")
_PARA_UTC = r"[^.;]{0,45}?\s(?:para|to|into|a)\s+(?:o\s+)?(?:utc|gmt)\b"
# "já foram convertidos para UTC" é o arquivo; "precisam ser convertidos para UTC" é um pedido
_CONVERTIDO = r"\b(?:converti|convertemos|converted|convertid[oa]s?|convertimos)\b" + _PARA_UTC
_PEDIDO = (r"\b(?:dev\w+|precis\w+|tem que|temos que|falta\w*|quero|queremos|gostari\w+|favor|podem?|should|must|needs?|want|please|"
           r"to be|serem|a ser|deben?|hay que|quiero)\b")
# o que se pede para a saída não é o que o arquivo tem
_SAIDA = (rf"\b(?:convert[ae]?m?|converter|converting|pass[ae]r?|transform[ae]r?|mud[ae]r?)\b{_PARA_UTC}"
          r"|\b(?:quero|quiero|queremos|preciso d\w+|necesito|ger[ae]r?|entreg\w+|salv[ae]r?|grav[ae]r|want|need|write|produce|"
          r"(?:se )?pid\w+|ped\w+(?:-se)?|solicit\w+|request\w*|required)\b"
          r"[^.;]{0,40}?\b(?:em|in|en)\s+(?:utc|gmt)\b"
          r"|\b(?:netcdf|saida|salida|output|resultado|produto|producto)\b[^.;]{0,20}?\b(?:em|in|en)\s+(?:utc|gmt)\b")


# o que vem depois disto, na mesma oração, é o que se quer na saída
_SE_PEDE = (r"\b(?:quer(?:o|emos)|precis(?:o|amos)(?!\s+(?:de\s+)?(?:som|adicion|acrescent|subtra|tir|diminu))|gostari\w+|quiero|queremos|"
            r"necesit(?:o|amos)(?!\s+(?:sum|rest))|(?:i|we) (?:want|need|would like)|saida|salida|output|netcdf|resultado|"
            r"produto final|final product)\b")
# "já somei 4 horas", "we shifted every record by +4 h": o arquivo não está mais na hora em que foi gravado
_JA_MUDOU = (r"\b(?:som(?:ei|ou|amos|aram|ad[oa]s?)|adicion(?:ei|ou|amos|aram|ad[oa]s?)|acrescent(?:ei|ou|amos|aram|ad[oa]s?)|"
             r"subtra(?:i|iu|imos|iram|id[oa]s?)|tir(?:ei|ou|amos|aram|ad[oa]s?)|deslo(?:quei|cou|camos|cad[oa]s?)|added|subtracted|shifted|moved|"
             r"sum(?:e|o|amos|aron|ad[oa]s?)|rest(?:amos|aron|ad[oa]s?))\b[^.;\d]{0,40}?[+-]?\s*\d{1,2}\s*h(?:oras?|ours?|rs?)?\b"
             r"(?!\s+(?:de|of)\s+(?:dados|data|medid|registr|chuva|medic|grava))")


# "arquivo gerado às 14 h UTC" fala do arquivo, não do relógio da medida
_DO_ARQUIVO = (r"\b(?:arquivos?|planilhas?|files?)\s+(?:(?:foi|foram|was|were)\s+)?(?:gerad|baixad|enviad|exportad|criad|copiad|salv|"
               r"download|creat|export|generat|sent|saved)\w*[^.;]*")


_ASSUNTO = {"fuso": rf"\b(?:{_UTC}|fusos?|huso|time ?zones?|relogio|clock|reloj|local|de onde|donde|where|{'|'.join(LUGARES)})\b",
            "marca": r"\b(?:inicio|comeco|fim|final|termino|start|beginning|end|marca|carimbo|time ?stamps?|intervalo|interval)\b",
            "ordem": r"\b(?:datas?|dates?|dia|mes|day|month|formato)\b"}


def _no_verao(texto: str) -> bool:
    """Fala do horário de verão, e não de que ele não existe ("lá não tem horário de verão", "no DST")."""
    return any(not re.search(r"\b(?:nao|sem|sin|no|not|never|nunca|without)\b[^.;,\n]{0,25}$", texto[:m.start()])
               for m in re.finditer(r"\b(?:hora|horario) de vera(?:o|no)\b|\bdaylight\b|\bsummer time\b|\bdst\b", texto))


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


def _etc(horas: int) -> str:
    """-4 -> "Etc/GMT+4": na IANA o sinal é ao contrário."""
    return "UTC" if horas == 0 else f"Etc/GMT{'+' if horas < 0 else '-'}{abs(horas)}"


def _em_numeros(texto: str) -> str:
    """"Meio-dia", "zero hora" e "4 da manhã" em números, no mesmo espaço (menos em "noon"): as posições das outras
    palavras não mudam."""
    texto = re.sub(r"\b(?:meia[- ]noite|midnight|medianoche|zero horas?)\b", lambda m: "00:00".ljust(len(m[0])), texto)
    texto = re.sub(r"\b(?:meio[- ]dia|noon|mediodia)\b", lambda m: "12:00".ljust(len(m[0])), texto)
    return re.sub(r"\b(\d{1,2})(?::00|\s*h(?:oras?)?)? (?:da|de la) (manha|madrugada|tarde|noite|manana|noche)\b", lambda m: (
        f"{int(m[1]) + (12 if m[2] in ('tarde', 'noite', 'noche') and int(m[1]) < 12 else 0)}:00".ljust(len(m[0]))), texto)


def _vazio(m: re.Match) -> str:
    """Espaços no lugar do que não conta: as posições das outras palavras não mudam."""
    return " " * len(m[0])


def _sem_outros_aparelhos(texto: str) -> str:
    """Tira o que se diz de outro aparelho, ou de como era antes: "o radar está em UTC, mas o disdrômetro segue a hora de
    Manaus" fica só com a segunda parte. Em cada oração, a informação é do último aparelho citado."""
    texto = re.sub(_SAUDACAO, _vazio, texto)          # o "all" de "Dear all" não fala de aparelhos
    cortes = [0, *(m.end() for m in re.finditer(_CLAUSULA, texto)), len(texto)]
    partes = []
    for i, j in zip(cortes, cortes[1:]):
        x = texto[i:j]
        if re.search(_ANTIGO, x) and not re.search(_DESDE, texto):
            partes.append(" " * len(x))
            continue
        outros = [m.start() for m in re.finditer(_OUTRO, x)]
        if outros and not re.search(_AMBOS, x):
            estes = [m.start() for m in re.finditer(_ESTE, x)]
            for k in outros:
                de = max(x.rfind(",", 0, k), x.rfind(":", 0, k)) + 1
                ate = min((e for e in estes if e > k), default=len(x))
                x = x[:de] + " " * (ate - de) + x[ate:]
        partes.append(x)
    return "".join(partes)


def _oracao_ate(texto: str, i: int) -> str:
    """O começo da oração em que texto[i] está."""
    return texto[max((m.end() for m in re.finditer(_CLAUSULA, texto) if m.end() <= i), default=0):i]


def _sem_pedidos(texto: str) -> str:
    """Tira o que se quer na saída: "o produto final sai em UTC, no início do minuto". Depois de uma vírgula, uma
    oração nova volta a falar do arquivo."""
    for m in reversed(list(re.finditer(_SE_PEDE, texto))):
        fim = next((x.start() for x in re.finditer(_CLAUSULA, texto) if x.start() >= m.end()), len(texto))
        nova = re.search(r",(?!\s*(?:com|e|with|and|no|na|em|in|at|on|do|da|con|y|en)\b)", texto[m.end():fim])
        fim = m.end() + nova.start() if nova else fim
        texto = texto[:m.start()] + " " * (fim - m.start()) + texto[fim:]
    return texto


_DO_LUGAR = rf"\b{_LUGAR}\s*\(\s*(?:utc|gmt)\s*-\s*0?(\d{{1,2}})(?::?00)?\s*\)"


def _sem_o_fuso_do_lugar(texto: str) -> str:
    """"A estação fica em Manaus (UTC-4), mas o logger está em UTC": o parêntese explica o lugar. Sai, se a oração não fala
    de relógio e a descrição diz outro fuso adiante."""
    for m in reversed(list(re.finditer(_DO_LUGAR, texto))):
        resto = texto[:m.start()] + " " * (m.end() - m.start()) + texto[m.end():]
        if _deslocamento(LUGARES[m[1]]) == -int(m[2]) and re.search(rf"\b{_UTC}\b", resto) and not re.search(
                r"\b(?:horas?|horarios?|relogio|clock|reloj|time|times|fuso|logger|pc|computador)\b", _oracao_ate(texto, m.start())):
            texto = resto
    return texto


def _fuso(descricao: str) -> str | None:
    texto = _simples(descricao)
    texto = re.sub(r"\b(" + "|".join(NUMEROS) + r")(?=\s+(?:horas?|hours?)\b)", lambda m: str(NUMEROS[m[1]]), texto)
    texto = re.sub(rf"\b(utc|gmt)\s+(menos|minus|mais|mas|plus)\s+({'|'.join(NUMEROS)}|\d{{1,2}})\b(?!\s*h)",      # "UTC menos quatro"
                   lambda m: f"{m[1]} {m[2]} {NUMEROS.get(m[3], m[3])} h", texto)
    texto = _em_numeros(texto)
    texto = _sem_outros_aparelhos(re.sub(rf"\bhora em hora\b|{_DO_ARQUIVO}", _vazio, texto))
    achados: list[tuple[int, str]] = []
    # "já somei 4 horas para ter UTC": está em UTC. "Vieram em hora de Brasília, mas já somaram 3 horas": não se sabe
    mudou = next((m for m in re.finditer(_JA_MUDOU, texto) if not re.search(_PEDIDO, _oracao_ate(texto, m.start()))), None)
    if mudou:
        texto = texto[:mudou.start()] + " " * (mudou.end() - mudou.start()) + texto[mudou.end():]
    # o mesmo instante nos dois relógios
    for conta, sinal in _DUAS_HORAS:
        m = re.search(conta, texto)
        if m:
            h1, m1, h2, m2 = (x for i, x in enumerate(m.groups(), start=1) if i != m.re.groupindex.get("lugar"))
            if (m1 or "00") != (m2 or "00"):
                return None                           # diferença que não é de horas inteiras
            dif = (int(h1) - int(h2)) * sinal
            if "lugar" in m.re.groupindex:            # "ao meio-dia de Manaus o arquivo marca 16:00"
                dif += int(_deslocamento(LUGARES[m["lugar"]]))
            achados.append((m.start(), _etc((dif + 12) % 24 - 12)))
            texto = texto[:m.start()] + " " * (m.end() - m.start()) + texto[m.end():]
    texto = re.sub(_FAIXA, _vazio, texto)
    # "4 horas atrás do UTC", "some 3 horas para ter UTC": o UTC da frase não é o relógio do arquivo
    for conta, sinal in _CONTAS:
        m = re.search(conta, texto)
        if m and 0 < int(m[1]) <= 14:
            achados.append((m.start(), _etc(sinal * int(m[1]))))
            texto = texto[:m.start()] + " " * (m.end() - m.start()) + texto[m.end():]
    for conta, sinal in _CONTAS_COM_LUGAR:
        m = re.search(conta, texto)
        horas = next((int(x) for x in m.groups() if x and x.isdigit()), 0) if m else 0
        if 0 < horas <= 14:
            achados.append((m.start(), _etc(int(_deslocamento(LUGARES[m["lugar"]])) + sinal * horas)))
            texto = texto[:m.start()] + " " * (m.end() - m.start()) + texto[m.end():]
    texto = re.sub(_INSTANTE_LOCAL, _vazio, re.sub(_INSTANTE, _vazio, texto))
    texto = _sem_o_fuso_do_lugar(texto)
    m = re.search(_CONVERTIDO, texto)
    if m:
        frase = texto[max(texto.rfind(x, 0, m.start()) for x in ".;\n") + 1:m.start()]
        if not re.search(rf"{_PEDIDO}|{_NEGA}", frase):
            achados.append((m.start(), "UTC"))
        texto = texto[:m.start()] + " " * (m.end() - m.start()) + texto[m.end():]
    texto = _sem_pedidos(re.sub(_SAIDA, _vazio, texto))
    if _no_verao(texto) or re.search(
            r"\b(?:atras|atrasad\w*|adiantad\w*|h(?:oras?)? a (?:menos|mais)|behind|ahead|diferenca|defasad\w*)\b", texto):
        return None                                   # uma conta que não deu para entender
    for m in re.finditer(r"\b(?:utc|gmt)\b(?:\s*([-+])\s*(\d{1,2})(?::?(\d{2}))?\b(?!-\d))?", texto):
        if m[1] and int(m[2]) and int(m[2]) <= 14:
            if m[3] not in (None, "00"):
                return None                           # fuso de meia hora não tem nome Etc/GMT
            achados.append((m.start(), _etc(int(m[2]) * (-1 if m[1] == "-" else 1))))
        else:
            trecho = texto[max(texto.rfind(x, 0, m.start()) for x in ".;\n") + 1:]
            trecho = re.split(r"[.;\n]", trecho, maxsplit=1)[0]
            if re.search(_CONTA_PERTO, trecho):
                return None
            achados.append((m.start(), "UTC"))
    for m in re.finditer(r"\b(?:fuso(?: horario)?|time ?zone|tz)\b\s*(?:e|eh|is|of|de)?\s*[:=]?\s*([-+])\s*0?(\d{1,2})(?::?00)?\b(?![:\d]|\.\d)", texto):
        if int(m[2]) <= 14:
            achados.append((m.start(), _etc(int(m[2]) * (-1 if m[1] == "-" else 1))))
    achados += [(m.start(), "America/Sao_Paulo") for m in re.finditer(r"\bbrt\b", texto)]
    achados += [(m.start(), "UTC") for m in re.finditer(
        r"\b(?:tempo|tiempo|hora|horario) universal\b|\buniversal time\b|\bgreenwich\b|\bzulu\b", texto)]
    achados += [(m.start(), _etc(-SIGLAS[m[0]])) for m in re.finditer(r"\b(?:" + "|".join(SIGLAS) + r")\b", str(descricao))]
    for nome, horas in (("pacific", 8), ("mountain", 7), ("central", 6), ("eastern", 5)):
        achados += [(m.start(), _etc(-horas)) for m in re.finditer(rf"\b{nome} standard time\b", texto)]
    for m in re.finditer(r"\b(?:America|Etc|Atlantic|Europe|Africa|Asia|Pacific)/[A-Za-z_+\-0-9]+", str(descricao)):
        if _deslocamento(m[0].rstrip("-+")) is not None:
            achados.append((m.start(), m[0].rstrip("-+")))
    # o nome da cidade só conta depois de uma palavra de relógio: "estação de Manaus" não é fuso
    for lugar, fuso in LUGARES.items():
        achados += [(m.end(), fuso) for m in re.finditer(
            rf"{_RELOGIO}{lugar}\b|\b{lugar}\s+(?:local\s+|standard\s+)?time\b", texto)]
    achados += _de_outros_lugares(texto, descricao)
    if not achados and re.search(r"\bhora(?:rio)?s? (?:e |eh |sao |esta |estao em )?loca(?:l|is)\b|\blocal (?:standard )?time\b|\btimes are local\b", texto):
        # "RD-80 em Manacapuru, hora local": a única cidade citada é a da estação. Se a estação fica
        # num lugar que não está na tabela, o nome de outra cidade no texto não serve.
        onde = [m.start(1) for m in re.finditer(_ONDE, texto)]
        achados = [(m.start(), fuso) for lugar, fuso in LUGARES.items() for m in re.finditer(rf"\b{lugar}\b", texto)]
        if any(all(i != j for j, _ in achados) for i in onde):
            return None
    if achados and _lugar_desconhecido(descricao):  # "se piden en UTC, pero el archivo está en hora de Mocoa"
        return None
    # outro horário na mesma oração: pode ser uma conta que não se entendeu ("às 9:00 da hora de Manaus, 13:00")
    if any(f == "UTC" or not f.startswith("Etc/") for f in _na_oracao_de_um_horario(achados, texto)):
        return None
    nomes = _sem_os_negados(achados, texto)           # "Manaus (UTC-4)": fica o nome do lugar
    if len({_deslocamento(f) for f in nomes}) != 1 or (mudou and set(nomes) != {"UTC"}):
        return None
    return next((f for f in nomes if f != "UTC" and not f.startswith("Etc/")), nomes[0])


@lru_cache(maxsize=1)
def _outros_lugares() -> tuple[dict[str, str], re.Pattern]:
    """Os lugares fora da tabela da casa: países e estados com uma hora só, e as cidades que dão nome a um fuso ("mexico city", America/Mexico_City)."""
    fora: dict[str, set[str]] = {}
    for z in zoneinfo.available_timezones():
        partes = z.split("/")
        if len(partes) > 1 and partes[0] in ("America", "Europe", "Africa", "Asia", "Australia", "Atlantic", "Indian", "Pacific") and len(partes[-1]) >= 4:
            fora.setdefault(_simples(partes[-1].replace("_", " ")), set()).add(z)
    lugares = {k: v for k, v in {**{k: next(iter(v)) for k, v in fora.items() if len(v) == 1}, **REGIOES}.items() if k not in LUGARES}
    return lugares, re.compile(rf"{_RELOGIO}({'|'.join(sorted(map(re.escape, lugares), key=len, reverse=True))})\b")


def _de_outros_lugares(texto: str, descricao: str) -> list[tuple[int, str]]:
    """"Hora local da Califórnia", "hora de Caracas". A maiúscula, na descrição, diz que é um nome."""
    lugares, padrao = _outros_lugares()
    nomes = {_simples(x) for x in re.findall(r"\b[A-ZÀ-Ý][\wÀ-ÿ'-]+", descricao)}
    return [(m.start(1), lugares[m[1]]) for m in padrao.finditer(texto) if nomes & set(m[1].split(" "))]


def _lugar_desconhecido(descricao: str) -> bool:
    """"Hora de Mocoa": o relógio está na hora de um lugar que a tabela não tem. A maiúscula diz que é um nome."""
    return any(not any(re.match(rf"{lugar}\b", _simples(descricao[m.start(1):])) for lugar in (*LUGARES, *_outros_lugares()[0]))
               for m in re.finditer(r"\b(?:[Hh]ora|[Hh]orário|[Hh]orario|[Ff]uso)\s+(?:(?:local|oficial|legal)\s+)?d[aeo]s?\s+"
                                    r"(?!UTC|GMT|RD|Verão|Verano|Greenwich|PC|Windows|GPS|Pacífico|Atlântico|Leste|Este|Oeste)([A-ZÀ-Ý][a-zà-ÿ]{2,})", descricao))


def _na_oracao_de_um_horario(achados: list[tuple[int, str]], texto: str) -> list[str]:
    cortes = [0, *(m.end() for m in re.finditer(r"[.,;()\n]", texto)), len(texto)]
    com_hora = [(i, j) for i, j in zip(cortes, cortes[1:])
                if re.search(rf"\b\d{{1,2}}(?:[:h]\d{{2}}|\s*h)\b|{_HORAS_DE_CONTA}", texto[i:j])]
    return [f for k, f in achados if any(i <= k < j for i, j in com_hora)]


def _sem_os_negados(achados: list[tuple[int, str]], texto: str) -> list[str]:
    """Os fusos afirmados. "Não está em UTC, está na hora de Manaus" afirma Manaus; "não está em UTC
    ou GMT" não afirma nada."""
    afirmados, usada = [], None                       # usada: onde está a negação que já pegou um fuso
    for i, fuso in sorted(achados):
        nega = None
        for m in re.finditer(_NEGA, texto[:i]):
            if i - m.end() <= 25 and not re.search(r"[.;\n]", texto[m.end():i]):
                nega = m
        # "não é hora local, é UTC": o que se nega veio antes da vírgula
        if nega is None or re.match(r"\s+[\w-]+\s+[^,]*\w,\s*(?:e|eh|esta|estao|ja|mas|sim|sao|is|it is|are|es)\s[^,]*$",
                                    texto[nega.end():i]) or (usada == nega.start() and re.search(
                r",|\b(?:mas|e sim|but|sino|sim)\b", texto[nega.end():i]) and not re.search(
                r"\b(?:ou|or|nem|nor|o)\s+[^,]*$", texto[nega.end():i])):
            afirmados.append(fuso)
        else:
            usada = nega.start()
    return afirmados


def _marca(descricao: str) -> str | None:
    texto = _sem_pedidos(_sem_outros_aparelhos(_simples(descricao)))
    # num arquivo de hora em hora, "o fim da hora" é o fim do intervalo; "o fim da hora de verão", não
    texto = re.sub(r"\b(fim|final|termino|inicio|comeco|end|start|beginning) (d[ae]|of) (cada |each |the |every )?(?:hora|hour)\b(?! (?:de|do|da|local|legal|oficial|of)\b)", r"\1 \2 \3intervalo", texto)
    marca_o = (rf"\b(?:{_TEMPO}|carimbo de tempo|registro|record|it|they|minute|minuto)\b[^.;]{{0,30}}?\b(?:marcam?|indican?|indicam?|"
               r"representam?|correspondem?|corresponds?|refere(?:m-se|-se|m)?|marks?|indicates?|represents?|refers?)\b[^.;]{0,12}?\b(?:%s)\b")
    e_o = (r"\b(?:horario|hora|carimbo|time ?stamps?)\s+(?:(?:e|eh|is|are|at)\s+)?(?:o\s+|the\s+|no\s+)?(?:d[oe]\s+)?\b(?:%s)\b"
           r"(?!\s+(?:d[aeo]s?|of)\b)")
    de_cada = (rf"\b{_TEMPO}\s+(?:d[eo]\s+|del\s+|of\s+)?(?:%s|%s)\s+(?:de|of|for)\s+(?:cada|each|every)\s+(?:{_LINHA}|{_INTERVALO})\b")
    quando = (rf"\b{_TEMPO}\b[^.;]{{0,25}}?\b(?:quando|when|cuando|em que)\s+(?:(?:[\w-]+\s+){{0,2}}?(?:{_LINHA}|{_INTERVALO})\s+"
              rf"(?:is\s+|esta\s+|has\s+)?%s|%s\s+(?:[ao]|the|la|el)\s+(?:{_LINHA}|{_INTERVALO}))\b")
    que = (r"\b(?:minutos?|intervalo|periodo|segundos|s|minutes?|interval|period|seconds)\s+(?:que|that|which)\s+"
           r"(?:(?:has|have|had|just|is|esta|vai|se)\s+){0,3}%s\b")
    perto = (r"\b(?:minuto|intervalo|periodo|minute|interval|period)\s+(?:\w+\s+)?(?:%s)\s+(?:d[eo]\s+)?(?:its|the|o|seu|cada)?\s*"
             rf"{_TEMPO}\b(?!\s+de verao)")
    # "integração terminando no horário", "time = end time", "marca no fim"
    curta = (r"\b%s(?:ando|endo|indo|ing)\s+(?:no|na|at|on)\s+(?:the\s+)?(?:horario|hora|time|carimbo)\b"
             r"|\btime\s*(?:=|is|:)\s*(?:the\s+)?(?:%s)\s+time\b|\bmarca\s*(?::|=|no|e|o)\s*(?:[od]\s+|do\s+|no\s+)?(?:%s)\b"
             r"|\b(?:(?:time ?)?stamp|carimbo|horario|hora|tempo|time|label|rotulo)\s*[=:]\s*(?:%s)(?=\s*(?:$|[.,;)\n]|d[oe]\s+(?:minuto|intervalo)))"
             r"|\b(?:instante|momento|instant)\s+(?:de\s+)?(?:%s)\b")
    formas = {
        "fim": ("fim|final|termino|fechamento|end|ending", "final", _TERMINA, "antes|before|prior to|anterior a",
                r"\b(?:minuto|intervalo|periodo|segundos|s)\s+(?:anterior(?:es)?|previos?|precedentes?|passados?)\b"
                r"|\b(?:previous|preceding|prior)\s+(?:\w+\s+)?(?:minute|interval|period|sample|seconds)\b|\binterval[- ]end(?:ing)?\b"
                r"|\bperiod[- ]ending\b|\bend[- ]of[- ](?:the[- ])?(?:interval|period|minute|sample)\b|"
                + curta % ("(?:termin|acab|end|finish)", "end", "fim|final|termino", "fim|final|termino|end|right", "final|termino")
                + r"|\bacumulad[oa]s? ate [oa] (?:horario|hora)\b|\b(?:counted|accumulated|summed) (?:up to|until) the time\b"
                r"|\bque precede a su hora\b|\b(?:minute|interval|period) that (?:led up to|precedes) its time\b"
                r"|\b(?:gotas|chuva|drops|rain)\b[^.;]{0,40}\b(?:antes d[oa] (?:horario|hora)|before the time)\b(?! de verao)"),
        "inicio": ("inicio|comeco|comienzo|abertura|start|beginning", "inicial", _COMECA, "depois|apos|after|seguinte a",
                   r"\b(?:minutos?|intervalo|periodo|segundos|s)\s+seguintes?\b|\bproximos?\s+(?:minuto|intervalo|\d+\s*(?:segundos|s))\b"
                   r"|\b(?:following|next)\s+(?:minute|interval|period|\d+\s*(?:seconds|s))\b|\binterval[- ](?:start|beginning)\b|\bperiod[- ]beginning\b"
                   r"|\b(?:start|beginning)[- ]of[- ](?:the[- ])?(?:interval|period|minute|sample)\b"
                   r"|\b(?:contad|acumulad|medid|somad)[oa]s? a partir d[oa] (?:horario|hora|carimbo)\b(?! (?:d[aeo]s? )?\d)|"
                   + curta % ("(?:comec|inici|start|beginn)", "start|beginning", "inicio|comeco", "inicio|comeco|start|left", "inicial|inicio")
                   + r"|\b(?:counted|accumulated|summed) from the time\b|\bque sigue a su hora\b"
                   r"|\b(?:minute|interval|period) that follows its time\b"
                   r"|\b(?:gotas|chuva|drops|rain)\b[^.;]{0,40}\b(?:depois d[oa] (?:horario|hora)|after the time)\b(?! de verao)")}
    achados = {}
    for marca, (palavras, adjetivo, verbo, lado, expressao) in formas.items():
        for forma in (rf"\b(?:{palavras})\b{_MEIO}{_INTERVALO}\b", expressao, marca_o % palavras, e_o % palavras,
                      de_cada % (palavras, adjetivo), quando % (verbo, verbo), que % verbo, perto % lado):
            m = next((m for m in re.finditer(forma, texto) if _fala_do_horario(m, texto)), None)
            if m:
                achados[marca] = m.start()
                break
    for marca, vale in (("fim", _ATE_O_HORARIO), ("inicio", _DESDE_O_HORARIO)):
        m = re.search(vale, texto)
        if m:
            achados.setdefault(marca, m.start())
    m = _exemplo(texto)
    if m:
        if achados.keys() - {m}:
            return None                               # o exemplo diz uma coisa e a frase, outra
        return m
    if len(achados) != 1:
        return None
    (marca, i), = achados.items()
    # "não é UTC, e a hora é a do fim": a negação já tem o que negar antes da vírgula
    nega = re.search(_NEGA + r"([^.;\n]{0,15})$", texto[:i])
    return marca if nega is None or re.match(r"\s+[\w-]+\s+[^,]*\w,", nega[1]) else None


def _fala_do_horario(m: re.Match, texto: str) -> bool:
    """"Horário no fim do minuto" e "fim de cada minuto" dizem a marca; "no fim do minuto o aparelho zera
    os contadores" e "marca o fim da campanha", não."""
    if re.match(rf"\s+(?:d[aeo]s?|del?|of)\s+(?!(?:cada|each|every|the|la|el|uma?)\s)(?!{_LINHA}|{_INTERVALO})\w", texto[m.end():]) \
            and not re.search(rf"{_INTERVALO}$", m[0]):
        return False
    de = max(texto.rfind(x, 0, m.start()) for x in ".;,(\n") + 1
    ate = min((i for i in (texto.find(x, m.end()) for x in ".;,)\n") if i >= 0), default=len(texto))
    oracao = texto[de:ate]
    return bool(re.search(rf"\b(?:{_TEMPO}|{_LINHA}|instante?s?|marca\w*|carimb\w+|stamp\w*|label\w*|rotul\w*|acumul\w+|accumul\w+|integra\w+|mean|"
                          rf"media|total|soma|gotas|drops|utc|gmt)\b", oracao)) or len(oracao.split()) <= 8


# "cada linha vale até o horário dela", "each row covers from its time on": o horário fecha a oração, para "o registro
# vai até a hora da queda de energia" ficar de fora
_SEU_HORARIO = r"(?:(?:seu|sua|its)\s+)?(?:own\s+)?(?:horario|hora|time|carimbo)\b(?:\s+(?:del[ae]|on|onwards?))?"
_ATE_O_HORARIO = rf"\b{_LINHA}\b[^.;,]{{0,40}}?\b(?:ate|up to|until|till)\s+(?:[oa]s?\s+)?{_SEU_HORARIO}(?=\s*(?:$|[.,;:)]))"
_DESDE_O_HORARIO = (rf"\b{_LINHA}\b[^.;,]{{0,30}}?\b(?:d[oa]|desde\s+[oa]|from(?=\s+(?:its|the)\b))\s+(?:the\s+)?{_SEU_HORARIO}"
                    r"(?=\s*(?:$|[.,;:)]|ate\b|until\b|to\b|em diante))")


def _exemplo(texto: str) -> str | None:
    """"10:01 é a chuva entre 10:00 e 10:01": o horário é o fim. O intervalo tem de ser curto."""
    achados = set()
    for m in re.finditer(rf"\b{_HORA}\b[^.;]{{0,60}}?\b(?:entre|de|das|desde|from|between|d[eo])\s+(?:as\s+)?{_HORA}\s*"
                         rf"(?:e|a|as|ate|ate as|to|and|until|till|-)\s*{_HORA}\b", texto):
        h = [int(m[i]) * 60 + int(m[i + 1]) for i in (1, 3, 5)]
        if 0 < (h[2] - h[1]) % 1440 <= 10 and h[0] in h[1:]:
            achados.add("inicio" if h[0] == h[1] else "fim")
    # "the drops between 10:00 and 10:01 are on the line labelled 10:00"
    for m in re.finditer(rf"\b(?:entre|between|from|das|de)\s+(?:as\s+)?{_HORA}\s*(?:e|a|as|ate|ate as|to|and|until|till|-)\s*{_HORA}\b"
                         rf"(?:(?!\se\s|\sand\s|\sy\s)[^.;\d]){{0,50}}?\b(?:{_LINHA}|label\w*|rotul\w*|carimb\w*|stamp\w*|marcad\w*|horario)\b[^.;\d]{{0,25}}?\b{_HORA}\b", texto):
        h = [int(m[i]) * 60 + int(m[i + 1]) for i in (1, 3, 5)]
        if 0 < (h[1] - h[0]) % 1440 <= 10 and h[2] in h[:2]:
            achados.add("inicio" if h[2] == h[0] else "fim")
    # "o registro das 10:00 cobre o que veio antes das 10:00"
    for m in re.finditer(rf"\b(?:{_LINHA}|{_INTERVALO})\s+d[aeo]s?\s+{_HORA}\b[^.;]{{0,45}}?\b(antes|depois|apos|before|after)\s+"
                         rf"(?:d[aeo]s?\s+|as\s+)?{_HORA}\b", texto):
        if (m[1], m[2]) == (m[4], m[5]):
            achados.add("fim" if m[3] in ("antes", "before") else "inicio")
    # "o minuto 10:00 é o que termina às 10:00", "a linha das 10:00 fecha às 10:01"
    for m in re.finditer(rf"\b(?:{_LINHA}|{_INTERVALO})\s+(?:d[aeo]s?\s+)?{_HORA}\b[^.;\d]{{0,30}}?\b(?:({_COMECA}|abre|opens?)|"
                         rf"({_TERMINA}|fecha|closes?))\s+(?:as|at|a las|in|em)\s+{_HORA}\b", texto):
        dif = (int(m[1]) * 60 + int(m[2]) - int(m[5]) * 60 - int(m[6]) + 720) % 1440 - 720
        if dif == 0 or 0 < dif * (1 if m[3] else -1) <= 10:
            achados.add("inicio" if (dif == 0) == bool(m[3]) else "fim")
    return achados.pop() if len(achados) == 1 else None


_MESES = {nome: n for n, nomes in enumerate((
    "jan janeiro january enero", "fev fevereiro feb february febrero", "mar marco march marzo", "abr abril apr april", "mai maio may mayo",
    "jun junho june junio", "jul julho july julio", "ago agosto aug august", "set setembro sep sept september septiembre",
    "out outubro oct october octubre", "nov novembro november noviembre", "dez dezembro dec december dic diciembre"), start=1)
    for nome in nomes.split()}


# aaaa-mm-dd não diz nada de 03/05: com o ano na frente, o mês vem sempre antes do dia
_ANO_NA_FRENTE = r"\b(?:a{2,4}|y{2,4}|ano|year)\s*[/.,-]?\s*(?:mm|mes|month)\s*[/.,-]?\s*(?:dd|dia|day)\b|\b(?:19|20)\d\d[/.-]\d\d?[/.-]\d\d?\b"


def _data_de_exemplo(texto: str) -> set[str]:
    """"A data aparece como 05/02/2024 para 5 de fevereiro": a data por extenso diz qual número é o dia."""
    achados, meses = set(), "|".join(sorted(_MESES, key=len, reverse=True))
    # "03/11 quer dizer três de novembro"
    texto = re.sub(rf"\b({'|'.join([*NUMEROS, 'primeiro'])})(?=\s+(?:de|of)\s+(?:{meses})\b)", lambda m: str(NUMEROS.get(m[1], 1)), texto)
    for frase in re.split(r"[;\n]|\.(?!\d)", texto):
        extenso = {(int(m[1]), _MESES[m[2]]) for m in re.finditer(rf"\b(\d{{1,2}})o?\s+(?:de\s+|of\s+)?({meses})\b", frase)}
        extenso |= {(int(m[2]), _MESES[m[1]]) for m in re.finditer(rf"\b({meses})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?![/:.-]\d)", frase)}
        for m in re.finditer(r"(?<![\d/.-])(\d{1,2})[/.-](\d{1,2})(?:[/.-]\d{2,4})?(?![\d/-])", frase):
            a, b = int(m[1]), int(m[2])
            achados |= {"dia" if (a, b) == x else "mes" for x in extenso if a != b and x in ((a, b), (b, a))}
    return achados


def _ordem(descricao: str) -> str | None:
    texto = _simples(descricao)
    texto = re.sub(_ANO_NA_FRENTE, " ", texto)
    mes = re.search(r"\bmm\s*[/.,-]\s*dd\b|\bmes\s*[/,-]\s*dia\b|\bmonth\s*[/,-]\s*day\b|\bmes (?:vem )?antes do dia\b"
                    r"|\b(?:data|formato) (?:norte-)?american[oa]\b|\bus(?:[- ]style)? dates?\b"
                    r"|\b(?:month (?:comes )?(?:first|before the day)|mes (?:vem )?primeiro|primeiro o mes)\b", texto)
    dia = re.search(r"\bdd\s*[/.,-]\s*mm\b|\bdia\s*[/,-]\s*mes\b|\bday\s*[/,-]\s*month\b|\bdia (?:vem )?antes do mes\b"
                    r"|\b(?:data|formato) brasileir[oa]\b"
                    r"|\b(?:day (?:comes )?(?:first|before the month)|dia (?:vem )?primeiro|primeiro o dia)\b", texto)
    de_data = bool(re.search(r"\b(?:datas?|dates?|fechas?)\b", texto))
    achados = _data_de_exemplo(texto) | ({"mes"} if mes or re.search(r"\bmdy\b", texto) else set()) | (
        {"dia"} if dia or re.search(r"\bdmy\b", texto) else set())
    if de_data and re.search(r"\b(?:padrao|estilo|convencao) (?:norte-)?american[oa]\b|\b(?:us|american) (?:convention|format|style|order)\b", texto):
        achados.add("mes")
    if de_data and re.search(r"\b(?:padrao|estilo|convencao) (?:brasileir[oa]|europeia?|europeu)\b"
                             r"|\b(?:european|british|brazilian) (?:convention|format|style|order)\b", texto):
        achados.add("dia")
    return achados.pop() if len(achados) == 1 else None


def _respondidas(descricao: str) -> str:
    """"Dados em UTC? Não: hora de Brasília": a pergunta que se responde com "não" sai, e a que se responde com "sim" fica."""
    descricao = re.sub(r"[^.;?\n]*\?\s*(?:[Nn][ãa]o|[Nn]o)\s*[,:;.]", lambda m: " " * len(m[0]), descricao)
    return re.sub(r"\?(?=\s*(?:[Ss]im|[Yy]es|[Ss][ií])\s*[,:;.])", ",", descricao)


def ler(descricao: str, aparelho: str = "") -> dict:
    """{"fuso", "marca", "ordem"}, só com o que a descrição diz de um jeito só. `ordem` é o que
    vem primeiro na data: "dia" ou "mes". `aparelho` é o nome do aparelho do arquivo, se não é o disdrômetro."""
    descricao = _frases(_deste_aparelho(_respondidas(descricao), aparelho))
    achados = {"fuso": _fuso(descricao), "marca": _marca(descricao), "ordem": _ordem(descricao)}
    return {k: v for k, v in achados.items() if v and k not in _duvidas(descricao)}


def _deste_aparelho(descricao: str, aparelho: str) -> str:
    """Na ficha de um pluviômetro, "o pluviômetro está em UTC" fala deste arquivo, e o disdrômetro é que é o outro. As
    palavras do aparelho viram "este aparelho". Se o nome dado não ajuda ("estacao_2"), vale o primeiro que a
    descrição cita."""
    texto, nome = _simples(descricao), re.findall(r"[a-z]{3,}", _simples(aparelho))
    if not nome or re.search(_ESTE, " ".join(nome)):
        return descricao
    citados = [m[0] for m in re.finditer(_OUTRO, texto)]
    proprios = {c for c in citados if any(c.startswith(n[:6]) or n.startswith(c[:6]) for n in nome)} or set(citados[:1])
    if not proprios:
        return descricao
    com_acento = {"a": "[aáàâã]", "e": "[eéèê]", "i": "[ií]", "o": "[oóòôõ]", "u": "[uúü]", "c": "[cç]", " ": r"\s+"}

    def padrao(palavras):
        return r"\b(?:" + "|".join("".join(com_acento.get(x, re.escape(x)) for x in p) for p in sorted(palavras, key=len, reverse=True)) + r")\b"
    outros = set(re.findall(r"\b(?:disdrom\w+|rd-?80|joss)\b", texto))
    if outros:
        descricao = re.sub(padrao(outros), "outro aparelho", descricao, flags=re.IGNORECASE)
    return re.sub(padrao(proprios), "este aparelho", descricao, flags=re.IGNORECASE)


def _frases(texto: str) -> str:
    """Uma linha nova é outra frase ("Station: Campina" e, embaixo, "Time zone: UTC-4"), a menos que o
    e-mail tenha quebrado a linha no meio dela."""
    saida = ""
    for linha in str(texto).splitlines():
        antes = saida.rstrip()
        meio = len(antes) - antes.rfind("\n") > 50 and antes[-1:] not in ".;:!?" and linha.strip()[:1].islower()
        saida += linha if not saida else (" " if meio else " ;\n") + linha
    return saida


def _duvidas(descricao: str) -> set[str]:
    """Do que quem escreveu não tem certeza. "Não sei se é o início ou o fim do minuto" põe em dúvida
    a marca, não o fuso; "talvez seja hora de Manaus; vou confirmar", o que veio antes na frase; "preciso
    confirmar", sem dizer o quê, põe tudo."""
    incertos: set[str] = set()
    for frase in re.split(r"(?<=[.?\n])", re.sub(_CORTESIA, " ", _simples(descricao))):
        antes: set[str] = set()
        for parte in re.split(r"(?<=[,:;])", frase):
            sobre = {campo for campo, palavras in _ASSUNTO.items() if re.search(palavras, parte)}
            if re.search(_DUVIDA, parte):
                incertos |= sobre or antes or {"fuso", "marca", "ordem"}
            antes |= sobre
    return incertos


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
    """O que a ficha (do modelo) diz diferente da descrição. Quem chama aplica o que a descrição
    diz (`aplicar`) e leva estes avisos para o relatório."""
    t = ficha.get("leitura", {}).get("tempo")
    if not isinstance(t, dict):
        return []
    avisos = []
    if "fuso" in dito and _deslocamento(str(t.get("fuso") or "UTC")) != _deslocamento(dito["fuso"]):
        avisos.append(f"a descrição diz que o relógio está em {dito['fuso']}, e o modelo leu {t.get('fuso')}: "
                      "valeu a descrição; confira")
    if "marca" in dito and (t.get("marca") or "inicio") != dito["marca"]:
        avisos.append(f"a descrição diz que o horário marca o {dito['marca']} do intervalo, e o modelo leu "
                      f"{t.get('marca')}: valeu a descrição; confira")
    atual = ordem_do_formato(t.get("formato"))
    if atual and dito.get("ordem") not in (None, atual):
        avisos.append(f"a descrição diz que, na data, o {'mês' if dito['ordem'] == 'mes' else 'dia'} vem primeiro, e o "
                      f"modelo usou o formato {t.get('formato')!r}: valeu a descrição; confira")
    return avisos
