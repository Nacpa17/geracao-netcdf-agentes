"""Descrições de arquivos escritas de muitos jeitos, com a resposta certa e o trecho que a diz.

Servem para duas coisas: treinar o modelo na pergunta curta (`pergunta`) e pôr à prova as regras
(`descricao`), que nunca podem ler errado. Cada descrição junta, em ordem sorteada, uma saudação, o
aparelho, uma frase sobre o fuso, uma sobre a marca, às vezes uma sobre a ordem da data e coisas que
não interessam. Parte delas não diz o fuso ou a marca, e traz no lugar uma armadilha: o relógio de
outro aparelho, o fuso em que se quer a saída, uma dúvida, a cidade da estação sem falar do relógio.

As frases da prova (`benchmarks/geracao/descricoes.json`) ficam de fora. Uma em cada seis frases de
cada lista só aparece na parte "validacao": é nelas que se escolhe o ponto em que o treino para.
"""
from __future__ import annotations

from dataclasses import dataclass, field

LUGARES = {  # fuso -> como as pessoas o chamam
    "America/Manaus": ["Manaus", "Manacapuru", "Parintins", "Itacoatiara"],
    "America/Sao_Paulo": ["Brasília", "São Paulo", "Cachoeira Paulista", "Campinas", "Curitiba", "Santa Maria"],
    "America/Cuiaba": ["Cuiabá", "Rondonópolis"], "America/Belem": ["Belém", "Macapá", "Marabá"],
    "America/Porto_Velho": ["Porto Velho", "Ji-Paraná"], "America/Rio_Branco": ["Rio Branco", "Cruzeiro do Sul"],
    "America/Fortaleza": ["Fortaleza", "Alcântara", "São Luís", "Natal"], "America/Boa_Vista": ["Boa Vista"],
    "America/Bogota": ["Bogotá"], "America/Lima": ["Lima"], "America/Argentina/Buenos_Aires": ["Buenos Aires"]}
HORAS = {1: ("uma", "one", "una"), 2: ("duas", "two", "dos"), 3: ("três", "three", "tres"), 4: ("quatro", "four", "cuatro"),
         5: ("cinco", "five", "cinco"), 6: ("seis", "six", "seis"), 7: ("sete", "seven", "siete"), 8: ("oito", "eight", "ocho")}
LINGUAS, PESO_LINGUA = ("pt", "en", "es"), (0.64, 0.28, 0.08)

# {l}: lugar; {n}: horas em número; {h}: por extenso; {m}: 12 - n; {p}: 12 + n
UTC = {
    "pt": ["relógio em UTC", "horário em UTC", "tempo UTC", "os horários estão em GMT", "a hora é a de Greenwich (UTC)",
           "o datalogger foi acertado em UTC", "data e hora em tempo universal", "relógio do logger: UTC",
           "o relógio segue o GPS, em UTC", "o PC da torre fica em UTC", "tudo em UTC", "o aparelho já grava em UTC",
           "hora UTC, sincronizada por NTP", "horário: UTC", "fuso: UTC", "já vem em UTC e não precisa converter",
           "o horário é UTC, não o local", "não é hora local, é UTC", "o relógio foi acertado pelo GPS e está em UTC",
           "os horários foram convertidos para UTC antes do envio", "deixamos o computador em UTC desde o começo",
           "o relógio não acompanha a hora local, fica no UTC", "os carimbos são UTC, como nos arquivos da ARM",
           "o aparelho ignora o fuso daqui e trabalha em UTC", "nada foi convertido, porque ele já nasce em UTC"],
    "en": ["clock in UTC", "all times are UTC", "times given in GMT", "the logger clock runs on UTC", "UTC time",
           "date and time in Universal Time", "clock synchronized to UTC", "the site computer is set to UTC",
           "everything is recorded in UTC", "time zone: UTC", "times are already in UTC, no conversion needed",
           "the clock follows the GPS, so it is UTC", "it is UTC, not local time", "times were converted to UTC before delivery",
           "the instrument ignores the local zone and works in UTC", "no conversion was made because it logs UTC natively"],
    "es": ["hora UTC", "el reloj está en UTC", "fecha y hora en GMT", "todos los horarios en tiempo universal",
           "el registrador trabaja en UTC", "horario: UTC"]}
LUGAR = {
    "pt": ["relógio em hora de {l}", "hora local de {l}", "horário local ({l})", "o computador estava no horário de {l}",
           "data e hora de {l}", "relógio acertado pela hora oficial de {l}", "estação em {l}, tudo em hora local",
           "o horário é o de {l}, não é UTC", "o relógio não está em UTC, está na hora de {l}", "está em hora de {l}, ainda sem converter",
           "o PC do sítio usa a hora de {l}", "fuso horário: {l}", "o relógio é o de {l} mesmo, sem correção",
           "o aparelho fica em {l} e grava na hora local", "os horários são de {l}", "mandamos na hora de {l}, como sempre",
           "o relógio do aparelho mostra a mesma hora de um relógio de parede em {l}", "a hora é a que se usa em {l}",
           "quem ligou o aparelho acertou pela hora de {l}", "usamos a hora oficial de {l} em tudo",
           "eu sei que o certo seria UTC, mas o relógio ficou na hora de {l}"],
    "en": ["clock in {l} local time", "{l} local time", "station at {l}; times are local", "the PC was set to {l} time",
           "local time ({l})", "timestamps follow {l} time, not UTC", "recorded in the local time of {l}",
           "the clock was never moved from {l} time", "time zone: {l}", "the instrument is in {l} and logs local time",
           "the clock shows the same time as a wall clock in {l}", "whoever set the clock used {l} time",
           "UTC would have been better, but the clock stayed on {l} time"],
    "es": ["hora local de {l}", "el reloj está en la hora de {l}", "estación en {l}, hora local", "horario de {l}, no UTC"]}
ATRAS = {
    "pt": ["relógio em UTC-{n}", "horário UTC\u2212{n}", "GMT-{n}", "fuso -0{n}:00", "o relógio está {h} horas atrás do UTC",
           "{n} horas a menos que o UTC", "para chegar ao UTC, some {n} horas", "hora local, {h} horas atrasada em relação ao UTC",
           "é preciso somar {n} h para ter o horário em UTC", "quando são 12:00 em UTC, o arquivo marca {m}:00",
           "12:00 no arquivo são {p}:00 em UTC", "o UTC está {n} horas à frente do relógio", "UTC menos {h} horas",
           "o arquivo está {n} h atrás de Greenwich", "a diferença do relógio para o UTC é de -{n} h",
           "tire {n} horas do UTC e você tem a hora do arquivo", "quando em Greenwich é meio-dia, o relógio daqui marca {m}:00",
           "faltam {h} horas para o relógio alcançar o UTC"],
    "en": ["clock in UTC-{n}", "times are GMT-{n}", "time zone -0{n}00", "the clock is {h} hours behind UTC", "UTC minus {n} hours",
           "to convert to UTC add {n} h", "local standard time, UTC-0{n}:00", "add {h} hours to obtain UTC",
           "when it is 12:00 UTC the file says {m}:00", "12:00 in the file is {p}:00 UTC", "UTC is {n} hours ahead of the clock",
           "subtract {n} hours from UTC to get the time in the file", "at noon in Greenwich the logger reads {m}:00"],
    "es": ["reloj en UTC-{n}", "hora local, {h} horas menos que UTC", "GMT-{n}", "sumar {n} horas para obtener UTC",
           "el reloj está {n} horas detrás de UTC"]}
MARCA = {
    ("inicio", "pt"): [
        "horário no início do intervalo", "o horário marca o começo de cada minuto", "carimbo no início da integração",
        "o registro das 10:00 cobre o que vem depois das 10:00", "o tempo é o do começo da amostra", "horário inicial de cada registro",
        "a hora escrita é quando a medida começa", "o registro das 10:00 vai das 10:00 às 10:01",
        "as gotas contadas são as que caem depois do horário", "o aparelho grava a hora e só então conta por um minuto",
        "o tempo indica quando começou a acumulação", "marca o instante inicial", "timestamp = início",
        "cada linha vale dali para a frente, por um minuto", "o minuto 10:00 é o que começa às 10:00",
        "a hora é a de abertura do minuto", "o horário vem antes da chuva que ele conta", "a linha das 10:00 fecha às 10:01",
        "o horário é de quando o minuto abre", "cada registro vale a partir da hora dele", "primeiro sai a hora, depois vêm as gotas do minuto",
        "leia cada linha como \"a partir de\"", "na linha das 10:00 está o que caiu até as 10:01", "ele anota a hora, espera um minuto e fecha a linha"],
    ("inicio", "en"): [
        "timestamps at the start of each interval", "time stamps mark the beginning of the sample", "the time is when each measurement starts",
        "stamped at the start of the integration", "start-of-interval times", "the 10:00 record runs from 10:00 to 10:01",
        "drops are counted from the time shown onwards", "each row covers the minute that follows its time",
        "the time is written first and the minute is counted afterwards", "times are when the accumulation began",
        "read each row as \"from this time on\"", "a row is opened at its time and closed one minute later",
        "the stamp is taken before the counting", "the 10:00 row holds what fell until 10:01"],
    ("inicio", "es"): ["la hora marca el inicio del intervalo", "hora del comienzo de cada registro", "cada fila cubre el minuto que sigue a su hora"],
    ("fim", "pt"): [
        "horário no fim do intervalo", "o horário marca o final de cada minuto", "carimbo no término da integração",
        "o registro das 10:00 cobre o que veio antes das 10:00", "cada linha traz a chuva do minuto que acabou de passar",
        "horário final de cada registro", "a hora escrita é quando a medida termina", "como na Campbell, o horário é o do fim",
        "o registro das 10:00 vai das 09:59 às 10:00", "a linha é escrita quando o minuto acaba, com a hora desse momento",
        "as gotas contadas são as que caíram antes do horário", "ele conta por um minuto e grava com a hora em que terminou",
        "o tempo indica quando terminou a acumulação", "marca o instante final", "timestamp = fim",
        "o valor é o acumulado até o horário do registro", "o minuto 10:00 é o que termina às 10:00", "a hora é a de fechamento do minuto",
        "o horário vem depois da chuva que ele conta", "a linha das 10:00 começou às 09:59",
        "a chuva de cada linha já tinha caído quando ele anotou a hora", "cada registro vale até a hora dele",
        "primeiro ele conta, depois anota a hora", "leia cada linha como \"até\"", "na linha das 10:00 está o que caiu desde as 09:59",
        "a hora só aparece quando o minuto fecha"],
    ("fim", "en"): [
        "timestamps at the END of each interval", "time stamps mark the end of the sample", "the time is when each measurement finishes",
        "stamped at the end of the integration", "each row covers the period just before its time",
        "end-of-interval times, as Campbell loggers do", "the 10:00 record runs from 09:59 to 10:00",
        "drops are counted up to the time shown", "the row is written when the minute is over, with that time",
        "each row covers the minute that led up to its time", "times are when the accumulation finished",
        "read each row as \"up to this time\"", "by the time a row is written its minute is over",
        "the counting comes first and the stamp afterwards", "the 10:00 row holds what fell since 09:59"],
    ("fim", "es"): ["la hora marca el final del intervalo", "hora de término de cada registro", "cada fila cubre el minuto que precede a su hora"]}
ORDEM = {
    ("dia", "pt"): ["data em dd/mm/aaaa", "o dia vem antes do mês", "data no formato brasileiro", "data: dia, mês e ano"],
    ("dia", "en"): ["dates as dd/mm/yyyy", "the day comes before the month"], ("dia", "es"): ["fecha en dd/mm/aaaa"],
    ("mes", "pt"): ["data em mm/dd/aaaa", "o mês vem antes do dia", "data no formato americano", "data: mês, dia e ano"],
    ("mes", "en"): ["dates as mm/dd/yyyy", "the month comes first in the dates", "US-style dates"], ("mes", "es"): ["fecha en mm/dd/aaaa"]}

# o que parece dizer e não diz: a resposta certa é null
SEM_FUSO = {
    "pt": ["a estação fica em {l}", "quero o NetCDF em UTC", "acho que o relógio estava em UTC, mas não tenho certeza",
           "não sei em que fuso o relógio ficou", "metade dos arquivos está em UTC e metade em hora de {l}", "o radar ao lado está em UTC",
           "arquivo baixado às 14 h UTC", "hora local, mas ninguém anotou de onde", "o relógio atrasava uns 2 minutos por mês",
           "os horários precisam ser convertidos para UTC", "não está em UTC", "o técnico de {l} trocou a bateria",
           "o pluviômetro está em hora de {l} e não faz parte deste envio", "falta alguém confirmar o fuso",
           "a reunião foi às 10:00, hora de {l}", "o servidor que guarda os arquivos fica em {l}"],
    "en": ["the station is in {l}", "please deliver the NetCDF in UTC", "the clock was probably in UTC, not sure",
           "nobody wrote down the time zone", "half of the files are in UTC and half in {l} time", "the nearby radar runs on UTC",
           "file downloaded at 14:00 UTC", "the clock drifted about 2 minutes per month", "it is not in UTC"],
    "es": ["la estación está en {l}", "quiero la salida en UTC", "no sé en qué huso quedó el reloj"]}
SEM_MARCA = {
    "pt": ["o arquivo vai do início ao fim do dia", "no fim do mês trocamos o sensor", "choveu forte no início da tarde",
           "não sei se o horário é o do início ou o do fim do minuto", "o outro logger marca o fim do minuto", "um registro por minuto",
           "a medição começou em março e terminou em junho", "a primeira linha traz o começo da chuva", "o sensor foi limpo no fim do período seco",
           "os horários vão de minuto em minuto", "a chuva costuma começar no fim da tarde", "o último registro marca o fim da campanha"],
    "en": ["one record per minute", "the file covers the day from start to end", "not sure whether times are the start or the end of the minute",
           "the sensor was replaced at the end of the month", "the other logger stamps the end of the minute"],
    "es": ["un registro por minuto", "el archivo cubre todo el día"]}
# o relógio de outro aparelho ao lado do que interessa
CONTRASTE = {
    "pt": ["o radar está em UTC, mas o disdrômetro segue a hora de {l}", "o PC da torre usa UTC; já o disdrômetro ficou na hora de {l}",
           "a estação meteorológica é em UTC e este arquivo é em hora de {l}"],
    "en": ["the radar is in UTC but the disdrometer keeps {l} time", "the met station runs on UTC, while this file is in {l} time"],
    "es": ["el radar está en UTC, pero el disdrómetro sigue la hora de {l}"]}
CONTRASTE_UTC = {
    "pt": ["o radar está em hora de {l}, mas o disdrômetro está em UTC", "antes gravávamos em hora de {l}; estes arquivos já estão em UTC"],
    "en": ["the radar keeps {l} time but the disdrometer is in UTC", "we used to log {l} time; these files are already in UTC"],
    "es": ["el radar sigue la hora de {l}, pero el disdrómetro está en UTC"]}

APARELHO = {
    "pt": ["Disdrômetro RD-80", "Dados do RD-80", "Arquivo do disdrômetro Joss-Waldvogel", "RD-80 da estação {e}", "Seguem os dados do disdrômetro",
           "Dados brutos do RD-80 da {e}", "Um registro do RD-80 por minuto", "Medidas de gotas de chuva, um arquivo por dia"],
    "en": ["RD-80 disdrometer", "Joss-Waldvogel data", "Impact disdrometer at {e}", "RD-80 one-minute records", "Drop counts from the RD-80",
           "Disdrometer files, one per day"],
    "es": ["Disdrómetro RD-80", "Datos del RD-80 de {e}"]}
SAUDACAO = {"pt": ["Oi,", "Bom dia!", "Boa tarde, pessoal.", "Olá! Tudo bem?", "Eduardo,"], "en": ["Hi,", "Dear all,", "Hello!"], "es": ["Hola,"]}
SOBRA = {
    "pt": ["Altitude de {a} m.", "Número de série {s}.", "Um arquivo por dia.", "Dados brutos, sem correção.", "Quero o NetCDF em UTC.",
           "O sensor tem 50 cm².", "Pode haver falhas quando faltou energia.", "Arquivo exportado em {d}.", "O aparelho foi calibrado em {d}.",
           "Qualquer dúvida, me escreva.", "As colunas são as do programa do fabricante.", "O decimal é vírgula.", "Separado por ponto e vírgula.",
           "Os minutos sem chuva também aparecem.", "O valor -9999 é falta de dado.", "Abraço, Alan", "O RI é do próprio aparelho.",
           "Tem uma linha de unidades depois dos nomes."],
    "en": ["Altitude {a} m.", "Serial number {s}.", "One file per day.", "Raw data, no corrections.", "Please produce the output in UTC.",
           "Sensor area is 50 cm2.", "There may be gaps after power cuts.", "Exported on {d}.", "Contact the site manager with questions.",
           "Comma separated, one header line.", "Missing data are -9999.", "Best regards, Ana", "Rain rate is the one computed by the instrument."],
    "es": ["Altitud {a} m.", "Número de serie {s}.", "Un archivo por día.", "Datos crudos.", "Quiero la salida en UTC.", "Saludos, Pablo"]}
ESTACOES = ["Campina", "T3", "Outeiro", "Sítio B", "torre 2", "Fazenda Santa Rita"]
FUSOS = ["UTC", *LUGARES, *(f"Etc/GMT+{n}" for n in range(1, 9))]
PESOS = [0.34, 0.14, 0.12, 0.03, 0.03, 0.02, 0.02, 0.03, 0.01, 0.01, 0.01, 0.01, *([0.23 / 8] * 8)]


@dataclass
class Descricao:
    texto: str
    fuso: str | None                       # nome da IANA, ou None se a descrição não diz
    marca: str | None                      # "inicio", "fim" ou None
    ordem: str | None                      # "dia", "mes" ou None
    trechos: dict[str, str] = field(default_factory=dict)      # as palavras do texto que dizem cada um


def sortear_fuso(rng) -> str:
    p = [x / sum(PESOS) for x in PESOS]
    return FUSOS[int(rng.choice(len(FUSOS), p=p))]


def _um(rng, opcoes, parte: str | None = None):
    """Uma das opções; das listas com seis ou mais, a 6ª, a 12ª... só saem na validação."""
    if parte and len(opcoes) >= 6:
        opcoes = [x for i, x in enumerate(opcoes) if (i % 6 == 5) == (parte == "validacao")]
    return opcoes[int(rng.integers(len(opcoes)))]


def _frase_do_fuso(rng, fuso: str, i: int, parte: str | None) -> str:
    lingua = LINGUAS[i]
    if fuso == "UTC":
        if rng.random() < 0.08:
            return _um(rng, CONTRASTE_UTC[lingua]).format(l=_um(rng, LUGARES[_um(rng, list(LUGARES))]))
        return _um(rng, UTC[lingua], parte)
    if fuso in LUGARES:
        return _um(rng, (CONTRASTE if rng.random() < 0.1 else LUGAR)[lingua], parte).format(l=_um(rng, LUGARES[fuso]))
    n = int(fuso.split("+")[1])
    frase = _um(rng, ATRAS[lingua], parte).format(n=n, h=HORAS[n][i], m=f"{12 - n:02d}", p=12 + n)
    return frase if n > 1 else frase.replace("horas", "hora").replace("hours", "hour")


def sortear(rng, fuso: str | None = "?", marca: str | None = "?", colunas: str = "", com_armadilhas: bool = True,
            parte: str | None = None) -> Descricao:
    """Uma descrição. Com "?", o fuso e a marca são sorteados, e às vezes faltam (None). `parte`:
    "treino" ou "validacao", que não têm frases em comum nas listas longas."""
    i = int(rng.choice(3, p=PESO_LINGUA))
    lingua = LINGUAS[i]
    if fuso == "?":
        fuso = sortear_fuso(rng) if rng.random() < 0.8 else None
    if marca == "?":
        marca = _um(rng, ["inicio", "fim"]) if rng.random() < 0.78 else None
    ordem = _um(rng, ["dia", "mes"]) if rng.random() < 0.15 else None
    ditos, soltas = {}, []
    if fuso:
        ditos["fuso"] = _frase_do_fuso(rng, fuso, i, parte)
    elif com_armadilhas and rng.random() < 0.75:
        soltas.append(_um(rng, SEM_FUSO[lingua], parte).format(l=_um(rng, LUGARES[_um(rng, list(LUGARES))])))
    if marca:
        ditos["marca"] = _um(rng, MARCA[marca, lingua], parte)
    elif com_armadilhas and rng.random() < 0.6:
        soltas.append(_um(rng, SEM_MARCA[lingua], parte))
    if ordem:
        ditos["ordem"] = _um(rng, ORDEM[ordem, lingua])
    frases = [*ditos.values(), *soltas]
    frases = [frases[int(j)] for j in rng.permutation(len(frases))]
    # algumas frases ficam na mesma sentença, outras viram sentenças
    corpo, junta = "", _um(rng, ["; ", ", ", ". ", ". "])
    for j, f in enumerate(frases):
        nova = junta == ". " or ("." in f or ";" in f)
        corpo += ("" if j == 0 else ". " if nova else junta) + (f[0].upper() + f[1:] if nova and j else f)
    inicio = _um(rng, APARELHO[lingua]).format(e=_um(rng, ESTACOES))
    blocos = [inicio + (_um(rng, ["; ", ". ", ": ", ", "]) + corpo if corpo else "") + "."]
    if rng.random() < 0.3 and corpo:
        blocos = [corpo[0].upper() + corpo[1:] + ".", inicio + "."]
    sobras = [_um(rng, SOBRA[lingua]).format(a=int(rng.integers(5, 1600)), s=int(rng.integers(1000, 9999)),
                                             d=f"{int(rng.integers(1, 29)):02d}/{int(rng.integers(1, 13)):02d}/{int(rng.integers(2015, 2026))}")
              for _ in range(int(rng.choice(5, p=[0.35, 0.3, 0.2, 0.1, 0.05])))]
    blocos += [*([colunas] if colunas else []), *dict.fromkeys(sobras)]
    if rng.random() < 0.3 and len(blocos) > 1:        # o horário nem sempre vem primeiro
        blocos = blocos[1:] + blocos[:1]
    if rng.random() < 0.2:
        blocos.insert(0, _um(rng, SAUDACAO[lingua]))
    texto = (" " if rng.random() < 0.85 else "\n").join(blocos)
    if rng.random() < 0.12:
        texto = texto.lower()
    trechos = {}
    for campo, frase in ditos.items():               # o trecho sai do texto pronto, com as maiúsculas dele
        j = texto.lower().find(frase.lower())
        assert j >= 0, (frase, texto)
        trechos[campo] = texto[j:j + len(frase)]
    return Descricao(texto, fuso, marca, ordem, trechos)


def descrever(rng, fuso: str, marca: str, colunas: str = "") -> str:
    """O texto de uma descrição que diz o fuso e a marca dados."""
    return sortear(rng, fuso, marca, colunas).texto
