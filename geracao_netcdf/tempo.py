"""Data e hora dos arquivos de logger: ler com uma ficha e descobrir sem ela.

Um horário aparece de muitos jeitos: numa coluna, em duas, ou em seis (ano, mês, dia, hora, minuto,
segundo); como número de série de planilha; como "início-fim" do intervalo; ou só com a hora na
linha, com a data no nome do arquivo ou no cabeçalho. A ficha descreve qualquer um deles
(`leitura.tempo`):

- `colunas`: de 1 a 7 colunas, juntadas com um espaço;
- `formato`: do strftime, ou "ISO8601", "unix", "unix_ms", "unix_us", "unix_ns", "excel" ou "matlab" (datenum);
- `faixa`: true se a coluna traz o início e o fim do intervalo ("00:00-02:00");
- `base`: onde está a parte da data que a linha não tem: {"de": "nome" ou "cabecalho", "padrao":
  expressão regular com um grupo, "formato": do strftime}. A linha soma as horas (ou os minutos), e
  a virada da meia-noite (ou da hora) avança sozinha.

A descoberta não confia em nomes: experimenta as leituras possíveis e fica com a que faz o relógio
andar de passo em passo em TODOS os arquivos, inclusive de um para o outro. É a virada da meia-noite,
ou do arquivo, que decide entre 03/05 e 05/03; quando nem ela decide, a observação diz.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice

import numpy as np
import pandas as pd

LARGURA = {"Y": 4, "y": 2, "m": 2, "d": 2, "H": 2, "I": 2, "M": 2, "S": 2, "j": 3}
SO_DIGITOS = re.compile(r"(?:%[YymdHIMSj])+")
UNIX = {"unix": 1.0, "epoch": 1.0, "unix_ms": 1e3, "unix_us": 1e6, "unix_ns": 1e9}      # quantos cabem num segundo
ESPECIAIS = ("ISO8601", "unix", "unix_ms", "unix_us", "unix_ns", "excel", "matlab")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}([.,]\d+)?)?\s?([Zz]|[+-]\d{2}(:?\d{2})?)?$")
MESES = {"jan": "jan", "ene": "jan", "fev": "feb", "feb": "feb", "mar": "mar", "abr": "apr", "apr": "apr", "mai": "may",
         "may": "may", "jun": "jun", "jul": "jul", "ago": "aug", "aug": "aug", "set": "sep", "sep": "sep", "out": "oct",
         "oct": "oct", "nov": "nov", "dez": "dec", "dec": "dec", "dic": "dec",
         "fév": "feb", "avr": "apr", "juin": "jun", "juil": "jul", "aoû": "aug", "aou": "aug", "déc": "dec", "mär": "mar", "mae": "mar", "okt": "oct",
         "gen": "jan", "mag": "may", "giu": "jun", "lug": "jul", "ott": "oct"}
UM_MES = re.compile(r"(?<![a-z])(" + "|".join(MESES) + r")[a-zçéûä]*\.?(?![a-z])", re.I)
EM_UTC = re.compile(r"(?:UTC|GMT|(?<!%)[Zz])$")
DESVIO = re.compile(r"(\s?)[+-]\d{2}:?\d{2}$")          # "07:35:00 -0300": o fuso escrito em cada horário
DATAS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d.%m.%Y", "%m.%d.%Y", "%d-%m-%Y", "%m-%d-%Y", "%Y%m%d", "%Y%j",
         "%Y-%j", "%Y/%j", "%d/%m/%y", "%m/%d/%y", "%y/%m/%d", "%d.%m.%y", "%d-%m-%y", "%m-%d-%y", "%y-%m-%d", "%y%m%d",
         "%Y.%m.%d", "%d%m%Y", "%m%d%Y", "%d%m%y", "%m%d%y", "%y%j", "%d:%m:%Y",
         "%d-%b-%Y", "%d %b %Y", "%d/%b/%Y", "%b %d %Y", "%b %d, %Y", "%d-%b-%y", "%d/%b/%y", "%d%b%Y", "%b-%d-%Y", "%Y-%b-%d"]
# e todas as outras ordens com todos os separadores, para nenhuma ficar esquecida: 03.16.26, 2023:07:25, 16.mar.2026
DATAS += [d for o in ("%Y{0}%m{0}%d", "%d{0}%m{0}%Y", "%m{0}%d{0}%Y", "%d{0}%m{0}%y", "%m{0}%d{0}%y", "%y{0}%m{0}%d", "%d{0}%b{0}%Y", "%b{0}%d{0}%Y", "%Y{0}%b{0}%d", "%d{0}%b{0}%y", "%b{0}%d{0}%y")
          for x in "-/._:" if (d := o.format(x)) not in DATAS] + ["%Y %b %d", "%d %b %y", "%b %d %y", "%b %d, %y", "%d. %b %Y"]
HORAS = ["%H:%M:%S", "%H:%M", "%H:%M:%S.%f", "%H%M%S", "%H%M", "%I:%M:%S %p", "%I:%M %p", "%Hh%M", "%Hh%Mm%Ss", "%H.%M", "%H.%M.%S",
         "%H:%M:%S,%f", "%H:%M:%S:%f", "%H-%M-%S", "%H_%M_%S", "%I:%M:%S.%f %p", "%I.%M.%S %p", "%I.%M %p", "%I %p", "%Hh%Mm", "%Hh"]
MINUTOS = ["%M:%S:%f", "%M:%S.%f", "%M:%S"]
MAX_TABELAS = 40


# --------------------------------------------------------------------------
# ler
# --------------------------------------------------------------------------

def _preencher(s: pd.Series, parte: str) -> pd.Series:
    """'5' com %H%M vira '0005', '3.0' com %m vira '03': nem todo logger completa com zeros."""
    if not SO_DIGITOS.fullmatch(parte):
        return s
    s = s.str.replace(r"^(\d+)[.,]0*$", r"\1", regex=True)
    exp = s.str.fullmatch(r"\d[\d.]*[eE][+-]?\d+")
    if exp.any():
        s = s.where(~exp, pd.to_numeric(s.where(exp), errors="coerce").map(lambda v: "" if pd.isna(v) else f"{v:.0f}"))
    largura = sum(LARGURA[c] for c in re.findall(r"%(\w)", parte))
    return s.where(~s.str.fullmatch(r"\d+").fillna(False), s.str.zfill(largura))


def _partes(colunas: list[pd.Series], formato: str) -> list[str] | None:
    """O pedaço do formato que cabe a cada coluna; None se não dá para saber."""
    pedacos = formato.split(" ")
    n = [str(c.iloc[0]).strip().count(" ") + 1 if len(c) else 1 for c in colunas]
    if sum(n) != len(pedacos):
        return None
    saida, i = [], 0
    for k in n:
        saida.append(" ".join(pedacos[i:i + k]))
        i += k
    return saida


def juntar(colunas: list[pd.Series], formato: str) -> tuple[pd.Series, np.ndarray]:
    """(texto da data e hora, linhas em que a hora é 24:00, que é a 00:00 do dia seguinte)."""
    colunas = [c.astype(str).str.strip() for c in colunas]
    vira = np.zeros(len(colunas[0]), dtype=bool)
    partes = _partes(colunas, formato) if formato not in ESPECIAIS else None
    if partes:
        colunas = [_preencher(c, p) for c, p in zip(colunas, partes)]
        for i, (c, p) in enumerate(zip(colunas, partes)):
            if p.startswith("%H"):
                fim = c.str.fullmatch(r"24(?:[:h.]?00)*").fillna(False)
                if fim.any():
                    vira |= fim.to_numpy()
                    colunas[i] = c.where(~fim, "00" + c.str[2:])
    texto = colunas[0]
    for c in colunas[1:]:
        texto = texto + " " + c
    if "%H:%M" in formato:
        fim = texto.str.contains(r"(?<![\d:])24:00(?::00)?(?![:\d])", regex=True).fillna(False)
        if fim.any():
            vira |= fim.to_numpy()
            texto = texto.where(~fim, texto.str.replace(r"(?<![\d:])24:00", "00:00", regex=True))
    return texto, vira


def _numero_de_serie(texto: pd.Series, origem: float) -> pd.DatetimeIndex:
    """Dias desde a origem (planilha ou MATLAB), arredondados ao segundo, ou ao minuto quando as
    casas gravadas não chegam ao segundo."""
    s = texto.str.replace(",", ".", regex=False)
    x = pd.to_numeric(s, errors="raise").to_numpy(float)
    seg = (x - origem) * 86400.0
    casas = int(s.str.extract(r"\.(\d+)$")[0].str.len().fillna(0).max()) if len(s) else 0
    folga = 86400.0 / 10 ** casas
    passo = 60.0 if folga > 0.9 and np.all(np.abs(seg - np.round(seg / 60) * 60) <= folga) else 1.0
    return pd.DatetimeIndex(pd.Timestamp("1970-01-01") + pd.to_timedelta(np.round(seg / passo) * passo, unit="s"))


def ler_texto(texto: pd.Series, formato: str) -> tuple[pd.DatetimeIndex, bool]:
    """(horários, se já estão em UTC). Levanta ValueError se alguma linha não lê."""
    f = formato.strip()
    baixo = f.lower()
    if baixo in UNIX:
        seg = pd.to_numeric(texto, errors="raise")
        return pd.DatetimeIndex(pd.to_datetime(seg / UNIX[baixo], unit="s")).round("ms"), True
    if baixo == "excel":
        return _numero_de_serie(texto, 25569.0), False
    if baixo == "matlab":
        return _numero_de_serie(texto, 719529.0), False
    if f.upper() == "ISO8601":
        texto = texto.str.replace(",", ".", regex=False).str.replace(r"z$", "Z", regex=True)
        t = pd.to_datetime(texto, format="ISO8601", utc=True)
        # se o texto já diz o fuso, não reaplicar o da ficha
        ja = bool(texto.str.contains(r"(?:Z|[+-]\d{2}(?::?\d{2})?)$", regex=True).all())
        return pd.DatetimeIndex(t).tz_localize(None) if t.dt.tz is None else pd.DatetimeIndex(t).tz_convert("UTC").tz_localize(None), ja
    if "%b" in f or "%B" in f:
        f = f.replace("%B", "%b")
        texto = texto.str.replace(r"(?i)\s+d[eo]\s+", " ", regex=True).str.replace(UM_MES, lambda m: MESES[m[1].lower()] + ("." if "%b." in f and m[0].endswith(".") else ""), regex=True)
    if "%p" in f:                                     # "1:00a", "1:00 p.m." e "1:00PM" são "1:00 AM" e "1:00 PM"
        f = re.sub(r"\s*%p", " %p", f)
        texto = texto.str.replace(r"\s*([AaPp])\.?\s?(?:[Mm]\.?)?$", lambda m: f" {m[1].upper()}M", regex=True)
    if f.endswith("%z"):
        return pd.DatetimeIndex(pd.to_datetime(texto, format=f, utc=True)).tz_localize(None), True
    return pd.DatetimeIndex(pd.to_datetime(texto, format=f)), bool(EM_UTC.search(f))


def _forma(x: str) -> str:
    return re.sub(r"\d", "0", x.strip())


def _corte_da_faixa(x: str) -> tuple[int, int] | None:
    """Onde "00:00:000-02:00:000" se divide: as duas metades têm a mesma forma."""
    for m in re.finditer(r"\s*(?:-|\u2013|\u2014|~|/|;|\bto\b|\bat[eé]\b|\ba\b)\s*", x):
        a, b = x[:m.start()], x[m.end():]
        if len(a) >= 4 and _forma(a) == _forma(b) and re.search(r"\d", a):
            return m.start(), m.end()
    return None


def dividir_faixa(s: pd.Series) -> tuple[pd.Series, pd.Series] | None:
    if not len(s):
        return None
    s = s.astype(str).str.strip()
    corte = _corte_da_faixa(s.iloc[0])
    if corte is None:
        return None
    if s.str.len().nunique() == 1:
        a, b = s.str[:corte[0]], s.str[corte[1]:]
    else:
        cortes = [_corte_da_faixa(x) for x in s]
        if any(c is None for c in cortes):
            return None
        a = pd.Series([x[:c[0]] for x, c in zip(s, cortes)], index=s.index)
        b = pd.Series([x[c[1]:] for x, c in zip(s, cortes)], index=s.index)
    # numa tabela por espaços, a data e a hora da faixa vêm coladas: 2024-12-15_13:53
    return a.str.replace("_", " ", regex=False), b.str.replace("_", " ", regex=False)


def data_da_base(base: dict, nome: str, cabecalho: list[str]) -> pd.Timestamp:
    """A data (ou a data e a hora) que o nome do arquivo ou o cabeçalho traz."""
    onde = "o nome do arquivo" if base["de"] == "nome" else "o cabeçalho"
    for x in ([nome] if base["de"] == "nome" else cabecalho):
        m = re.search(base["padrao"], x)
        if m:
            try:
                return ler_texto(pd.Series([m[1].strip()]), base["formato"])[0][0]
            except (ValueError, TypeError) as e:
                raise ValueError(f"{onde} traz {m[1]!r}, que o formato {base['formato']!r} não lê") from e
    raise ValueError(f"{onde} não tem a data no padrão {base['padrao']!r}")


@dataclass
class Horarios:
    inicio: pd.DatetimeIndex                       # como está escrito, sem aplicar fuso nem marca
    ja_utc: bool
    duracao: np.ndarray | None = None              # segundos, quando a coluna traz início e fim


def horarios(colunas: list[pd.Series], t: dict, nome: str = "", cabecalho: list[str] | None = None) -> Horarios:
    """Os horários das linhas de um arquivo, com o `tempo` de uma ficha."""
    formato, fim = t["formato"], None
    if t.get("faixa"):
        partes = dividir_faixa(colunas[0])
        if partes is None:
            raise ValueError(f"{str(colunas[0].iloc[0]) if len(colunas[0]) else ''!r} não é um início e um fim")
        colunas, fim = [partes[0]], partes[1]
    texto, vira = juntar(colunas, formato)
    tempos, ja_utc = ler_texto(texto, formato)
    if vira.any():
        tempos = tempos + pd.to_timedelta(vira.astype(int), unit="D")
    # sem a hora na linha, o que dá a volta é a hora; com ela, o dia
    volta = 86400.0 if re.search(r"%[HI]", formato) else 3600.0
    if t.get("base"):
        base = data_da_base(t["base"], nome, cabecalho or [])
        desl = (tempos - pd.Timestamp("1900-01-01")).total_seconds().to_numpy(float)
        if len(desl) > 1:
            desl = desl + volta * np.concatenate([[0], np.cumsum(np.diff(desl) < -volta / 2)])
        tempos = base + pd.to_timedelta(desl, unit="s")
        ja_utc = ja_utc or bool(EM_UTC.search(t["base"]["formato"]))
    duracao = None
    if fim is not None:
        final, _ = ler_texto(juntar([fim], formato)[0], formato)
        so_hora = t.get("base") or not re.search(r"%[Yyj]", formato) and formato not in ESPECIAIS
        comeco = ler_texto(texto, formato)[0]
        duracao = (final - comeco).total_seconds().to_numpy(float)
        if so_hora:
            duracao = np.where(duracao <= 0, duracao + volta, duracao)
    return Horarios(pd.DatetimeIndex(tempos), ja_utc, duracao)


# --------------------------------------------------------------------------
# descobrir
# --------------------------------------------------------------------------

@dataclass
class Tabela:
    """Um arquivo já dividido em colunas (texto), com o que vem antes dos dados."""
    nome: str
    dados: pd.DataFrame
    cabecalho: list[str]


@dataclass
class Achado:
    colunas: list[int]
    formato: str
    passo: int
    saltos: int                                    # passos diferentes do normal, em todos os arquivos
    tempos: pd.DatetimeIndex                       # de todos os arquivos, na ordem
    base: dict | None = None
    faixa: bool = False
    ja_utc: bool = False
    obs: str = ""
    pista: int = 0                                 # o texto em volta da base diz que ela é uma data?

    def ficha(self, nomes: list[str]) -> dict:
        t: dict = {"colunas": [nomes[j] for j in self.colunas], "formato": self.formato}
        if self.faixa:
            t["faixa"] = True
        if self.base:
            t["base"] = dict(self.base)
        return t


def passo_de(t: pd.DatetimeIndex, minimo: float = 0.9, maximo: int = 3600) -> int | None:
    """O passo do relógio: o intervalo que quase todas as linhas seguem. Um logger que só grava quando
    chove pula minutos, mas os pulos são múltiplos do passo e o relógio nunca anda para trás."""
    if len(t) < 3 or t.hasnans:
        return None
    d = (t[1:] - t[:-1]).total_seconds().to_numpy(float)
    frente = d[d > 0]
    if not len(frente):
        return None
    valores, vezes = np.unique(frente, return_counts=True)
    passo = valores[np.argmax(vezes)]
    if passo != round(passo) or not 1 <= passo <= maximo or 86400 % passo:
        return None
    certos = float(np.mean(d == passo))
    if certos >= minimo or certos >= 0.6 and (d >= 0).all() and np.allclose(d % passo, 0) and d.max() < 30 * 86400:
        return int(passo)
    return None


def _plausivel(t: pd.DatetimeIndex, limite: pd.Timestamp) -> bool:
    return len(t) > 0 and not t.hasnans and t.min().year >= 1990 and t.max() <= limite


def _parece_tempo(s: pd.Series) -> bool:
    a = s.head(40)
    return bool((a.str.len() >= 4).all() and a.str.fullmatch(
        r"[\d:/.,\-_TZz+ h]+(?: ?[AaPp]\.?(?:[Mm]\.?)?)?(?: ?[A-Z]{1,4})?|(?i:.*(?:" + "|".join(MESES) + r")[a-zç]*.*)").all())


UM_CAMPO = {"%Y": r"\d{4}", "%y": r"\d{2}", "%m": r"(?:0?[1-9]|1[0-2])", "%d": r"(?:0?[1-9]|[12]\d|3[01])", "%j": r"\d{1,3}",
            "%H": r"(?:[01]?\d|2[0-4])", "%I": r"(?:0?[1-9]|1[0-2])", "%M": r"[0-5]?\d", "%S": r"[0-5]?\d", "%f": r"\d{1,9}",
            "%p": r"[AaPp]\.?(?:[Mm]\.?)?", "%b": r"[A-Za-zÇçäûéôÄ]{3,}\.?", "%z": r"[+-]\d{2}:?\d{2}"}


@lru_cache(maxsize=None)
def _peneira(formato: str) -> re.Pattern:
    """Expressão regular do que o formato pode ler: descarta quase tudo sem chamar o pandas."""
    if SO_DIGITOS.fullmatch(formato):
        n = sum(LARGURA[c] for c in re.findall(r"%(\w)", formato))
        # uma data colada só perde o zero do ano (40216 é 16/02/2004); 60 não é data, é um intervalo
        menos = n if "%Y" in formato else n - 1 if re.search(r"%[yd].*%[ymdj]|%m%d", formato) else 1
        return re.compile(rf"\d{{{menos},{n}}}(?:[.,]0*)?|\d[\d.]*[eE][+-]?\d+")
    partes = re.split(r"(%\w)", formato)
    # número colado em número tem as casas certas; entre símbolos, o zero à esquerda é opcional
    corpo = ""
    for i, x in enumerate(partes):
        if not re.fullmatch(r"%\w", x):
            corpo += r"\s?" if x == " " and i + 1 < len(partes) and partes[i + 1] == "%p" else re.escape(x)
        elif x[1] in LARGURA and (i + 1 < len(partes) and partes[i + 1] == "" and i + 2 < len(partes) and partes[i + 2][1] in LARGURA
                                  or partes[i - 1] == "" and i >= 2 and partes[i - 2][1] in LARGURA):
            corpo += rf"\d{{{LARGURA[x[1]]}}}"
        else:
            corpo += UM_CAMPO.get(x, ".+")
    return re.compile(corpo, re.I)


def _le(texto: pd.Series, formato: str) -> bool:
    """O formato lê as primeiras linhas e a última? (falha depressa)"""
    if not len(texto):
        return False
    if formato not in ESPECIAIS:
        peneira = _peneira(formato)
        for x in (texto.iat[0], texto.iat[-1], *texto.iloc[1:15]):
            if not peneira.fullmatch(re.sub(r"(?i)\s+d[eo]\s+", " ", x) if "%b" in formato else x):
                return False
    amostra = pd.concat([texto.head(15), texto.tail(3)])
    try:
        ler_texto(juntar([amostra], formato)[0], formato)
        return True
    except (ValueError, TypeError, OverflowError, pd.errors.OutOfBoundsDatetime):
        return False


def _que_comecam(x: str) -> list[str]:
    """Os formatos de data com que este texto pode começar."""
    x = re.sub(r"(?i)\s+d[eo]\s+", " ", x)
    return [d for d in DATAS if _peneira(d).match(x)]


def _sufixo(s: pd.Series) -> str:
    """O que se repete depois da hora: ' UTC', ' BRT', ou o fuso em cada horário, ' -0300', que o strftime chama de %z."""
    a = s.head(40)
    if a.str.contains(r"\d:\d{2}(?::\d{2}(?:[.,]\d+)?)?\s?[+-]\d{2}:?\d{2}$", regex=True).all():
        return DESVIO.search(a.iloc[0])[1] + "%z"
    if a.str.contains(r"\d:\d{2}(?::\d{2}(?:[.,]\d+)?)?[Zz]$", regex=True).all() and a.str[-1].nunique() == 1:
        return a.iloc[0][-1]                          # 2025/05/12T00:01:55z
    fins = a.str.extract(r"\d(\s?[A-Z]{3,4})$")[0]
    return fins.iloc[0] if fins.notna().all() and fins.nunique() == 1 and fins.iloc[0].strip() not in ("AM", "PM") else ""


PAPEIS = {  # nome da coluna, sem acento nem símbolo -> parte da data
    "%Y": ("ano", "year", "yyyy", "aaaa", "yr", "anio", "yy", "aa", "annee", "jahr", "anno"), "%m": ("mes", "month", "mon", "mo", "mois", "monat", "mese"),
    "%d": ("dia", "day", "dd", "dom", "dy", "jour", "tag", "giorno"), "%j": ("diadoano", "doy", "jday", "julian", "julianday", "ddd", "jjj", "dayofyear", "diajuliano", "jd"),
    "%H": ("hora", "hour", "hh", "hr", "h", "horas", "hours", "heure", "stunde", "ora", "hourending", "hourbeginning", "hourofday", "horadodia", "he"), "%M": ("minuto", "min", "minute", "minutos", "minutes", "mn", "mi"),
    "%S": ("segundo", "seg", "sec", "second", "ss", "segundos", "seconds", "s"), "%H%M": ("hhmm", "horamin", "hourmin", "horaminuto", "hourminute")}


def _papel(nome: str) -> str | None:
    import unicodedata
    n = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode().lower()
    n = re.sub(r"[^a-z]", "", re.sub(r"[\[(].*?[\])]", "", n))
    return next((p for p, nomes in PAPEIS.items() if n in nomes), None)


def _inteira(s: pd.Series) -> bool:
    return bool(s.head(40).str.fullmatch(r"\d{1,6}(?:[.,]0*)?|\d[\d.]*[eE][+-]?\d+").all())


def _ate_24(s: pd.Series) -> bool:
    """0, 1, 2... 23, ou 1 a 24. "0005" é 00:05, e não a hora 5."""
    a = s.head(2000).str.replace(r"[.,]0*$", "", regex=True)
    x = pd.to_numeric(a, errors="coerce")
    return bool(len(x) and x.notna().all() and x.between(0, 24).all() and (a.str.len() <= 2).all())


def _por_partes(df: pd.DataFrame, nomes: list[str]):
    """Ano, mês, dia, hora... cada um numa coluna."""
    inteiras = [j for j in df.columns if _inteira(df[j])]
    papel = {j: _papel(nomes[j]) for j in df.columns}
    # pelos nomes, onde quer que estejam
    dos = {p: [j for j in inteiras if papel[j] == p] for p in PAPEIS}
    if any(dos.values()):
        ano = dos["%Y"][:1]
        dia = [("%m", dos["%m"][0]), ("%d", dos["%d"][0])] if dos["%m"] and dos["%d"] else \
            [("%j", dos["%j"][0])] if dos["%j"] else []
        horas = ([("%H", dos["%H"][0]), ("%M", dos["%M"][0])] if dos["%H"] and dos["%M"] else
                 [("%H%M", (dos["%H%M"] or dos["%H"])[0])] if dos["%H%M"] or dos["%H"] else [])
        if horas and dos["%S"] and horas[-1][0] == "%M":
            horas.append(("%S", dos["%S"][0]))
        # uma coluna "hora" que só vai até 24 é a hora cheia: 13 é 13:00, e não 00:13
        varias = [[("%H", horas[0][1])]] if len(horas) == 1 and _ate_24(df[horas[0][1]]) else [horas] if horas else []
        for horas in varias:
            if ano and dia:
                curto = "%y" if (df[ano[0]].head(40).str.replace(r"[.,]0*$", "", regex=True).str.len() <= 2).all() else "%Y"
                partes = [(curto, ano[0]), *dia, *horas]
                yield [j for _, j in partes], " ".join(p for p, _ in partes)
            else:                                     # data numa coluna só, hora em partes
                for j in df.columns:
                    if j in {x for _, x in horas} or not (_parece_tempo(df[j]) or _inteira(df[j])):
                        continue
                    for d in DATAS:
                        if _le(df[j], d):
                            yield [j, *(x for _, x in horas)], " ".join([d, *(p for p, _ in horas)])
    # pela posição: colunas seguidas
    numeros = {j: pd.to_numeric(df[j].str.replace(",", ".", regex=False), errors="coerce") for j in inteiras[:14]}
    faixas = {j: (x.min(), x.max()) for j, x in numeros.items()}
    limites = {"%Y": (1990, 2100), "%y": (0, 99), "%m": (1, 12), "%d": (1, 31), "%j": (1, 366), "%H": (0, 24), "%M": (0, 59),
               "%S": (0, 59), "%H%M": (0, 2400), "%H%M%S": (0, 240000)}

    def cabe(c: int, p: str) -> bool:
        if p == "%b":                                 # 29 Jul 2022 numa tabela por espaços
            return bool(df[c].head(40).str.fullmatch(UM_MES).all())
        if p not in limites:                          # 13:53, ou a data numa coluna só
            return _le(df[c], p)
        return c in faixas and faixas[c][0] >= limites[p][0] and faixas[c][1] <= limites[p][1] \
            and papel[c] in (None, p, "%Y" if p == "%y" else p, "%H" if p == "%H%M" else p)

    datas = [[ano, *x] for ano in ("%Y", "%y") for x in (["%m", "%d"], ["%b", "%d"], ["%j"])] + \
        [[*x, ano] for ano in ("%Y", "%y") for x in (["%d", "%m"], ["%m", "%d"], ["%d", "%b"], ["%b", "%d"], ["%j"])]
    horas = (["%H", "%M", "%S"], ["%H", "%M"], ["%H"], ["%H%M"], ["%H%M%S"], ["%H:%M:%S"], ["%H:%M"])
    ultima = max(df.columns)
    for inicio in list(df.columns)[:12]:
        uma = [[d] for d in DATAS if len(str(df[inicio].iloc[0])) >= 5 and _le(df[inicio], d)]
        for data in [*(datas if inicio in faixas or cabe(inicio, "%b") else []), *uma]:
            if not cabe(inicio, data[0]) or inicio + len(data) > ultima or not all(cabe(inicio + k, p) for k, p in enumerate(data)):
                continue
            for hora in horas:
                partes, cols = data + hora, list(range(inicio, inicio + len(data) + len(hora)))
                if cols[-1] > ultima or not all(cabe(c, p) for c, p in zip(cols[len(data):], hora)):
                    continue
                if hora == ["%H%M"] and _ate_24(df[cols[-1]]) or hora == ["%H"] and not _ate_24(df[cols[-1]]):
                    continue
                if hora[-1] == "%S" and papel[cols[-1]] is None and not _segundos(df[cols[-1]], nomes[cols[-1]]):
                    continue
                if len(partes) > 2 or hora == ["%H"]:
                    yield cols, " ".join(partes)


def _segundos(s: pd.Series, nome: str) -> bool:
    """Uma coluna sem nome de segundo só é segundo se o arquivo não tem nomes e ela nem sempre é zero."""
    x = pd.to_numeric(s.head(200), errors="coerce")
    return bool(re.fullmatch(r"c\d+", nome) and x.notna().all() and (x < 60).all() and (x > 0).any() and x.nunique() <= 6)


def _datas_no_texto(texto: str, com_hora: bool) -> list[tuple[int, int, str]]:
    """(começo, fim, formato) de cada pedaço que pode ser a data. `com_hora`: a linha só tem os
    minutos, e aqui precisa vir a hora."""
    achados: list[tuple[int, int, str]] = []
    compactos = {10: ["%Y%m%d%H"], 9: ["%Y%j%H"], 8: ["%y%m%d%H"], 7: ["%y%j%H"]} if com_hora else \
        {8: ["%Y%m%d", "%d%m%Y", "%m%d%Y"], 7: ["%Y%j"], 6: ["%y%m%d", "%d%m%y", "%m%d%y"], 5: ["%y%j"]}
    for m in re.finditer(r"\d+", texto):
        achados += [(m.start(), m.end(), f) for f in compactos.get(len(m[0]), [])]
        if len(m[0]) > 8 and not com_hora:            # data e hora coladas, ou um código antes da data
            achados += [(m.start() + k.start(), m.start() + k.start() + 8, "%Y%m%d") for k in re.finditer(
                r"(?=((?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])))", m[0])]
    fim, depois = (r"[ T_-]\d{2}(?=[:h]|\D|$)", "{1}%H") if com_hora else (r"(?!\d)", "")
    for padrao, formatos in ((r"(?<!\d)\d{4}([-/._])\d{1,2}\1\d{1,2}", ["%Y{0}%m{0}%d"]),
                             (r"(?<!\d)\d{1,2}([-/._])\d{1,2}\1\d{4}", ["%d{0}%m{0}%Y", "%m{0}%d{0}%Y"]),
                             (r"(?<!\d)\d{1,2}([-/._])\d{1,2}\1\d{2}", ["%d{0}%m{0}%y", "%m{0}%d{0}%y", "%y{0}%m{0}%d"]),
                             (r"(?<!\d)\d{4}([-/._])\d{3}", ["%Y{0}%j"])):
        for m in re.finditer(padrao + fim, texto):
            entre = m[0][-3] if com_hora else ""
            achados += [(m.start(), m.end(), (f + depois).format(m[1], entre)) for f in formatos]
    if not com_hora:
        meses = "|".join(MESES)
        for m in re.finditer(rf"(?i)\b\d{{1,2}}(?:[ \-/]|\s+de\s+)(?:{meses})[a-zç]*\.?(?:[ \-/]|\s+de\s+)\d{{4}}", texto):
            s = re.sub(r"(?i)\s+de\s+", " ", m[0])
            achados.append((m.start(), m.end(), "%d{0}%b{0}%Y".format(re.search(r"\d([ \-/])", s)[1])))
        for m in re.finditer(rf"(?i)\b(?:{meses})[a-z]*\.? \d{{1,2}},? \d{{4}}", texto):
            achados.append((m.start(), m.end(), "%b %d, %Y" if "," in m[0] else "%b %d %Y"))
    return achados


DE_DATA = re.compile(r"(?i)\b(?:date|data|time|hora|hour|dia|day|start|in[ií]cio|begin|from|desde|utc)\b")
DE_OUTRA_COISA = re.compile(r"(?i)\b(?:s/?n|serial|id|vers[aã]o|version|lat\w*|lon\w*|alt\w*|export\w*|created|criado|gerado)\b")
LETRAS = {"YYYY": "%Y", "AAAA": "%Y", "YY": "%y", "AA": "%y", "JJJ": "%j", "DDD": "%j", "MM": "%m", "DD": "%d", "HH": "%H"}


def _pista(texto: str, inicio: int, formato: str) -> int:
    """O que vem antes de um número diz se ele é a data: "(YYJJJHH): 0536500" diz até o formato."""
    antes = texto[:inicio]
    molde = re.search(r"\b([YAJDMH]{4,10})\W*$", antes, re.I)
    if molde:
        lido, resto = "", molde[1].upper()
        while resto:
            k = next((k for k in LETRAS if resto.startswith(k)), None)
            if k is None:
                break
            lido, resto = lido + LETRAS[k], resto[len(k):]
        if lido == formato:
            return 3
    perto = antes[-24:]
    return 1 if DE_DATA.search(perto) else -1 if DE_OUTRA_COISA.search(perto) else 0


def _bases(tabelas: list[Tabela], com_hora: bool):
    """Onde o nome do arquivo ou o cabeçalho pode trazer a data, no jeito da ficha, e a pista."""
    t0, vistos = tabelas[0], set()
    for de, texto in [("cabecalho", x) for x in t0.cabecalho[:40]] + [("nome", t0.nome)]:
        for a, b, f in _datas_no_texto(texto, com_hora):
            # o que vem antes da data, até o número anterior, é o que a acha nos outros arquivos
            antes = re.search(r"\D*$", texto[:a])[0][-24:]
            if a and not antes:                       # colada num código: conta as casas
                if de == "cabecalho":
                    continue
                padrao = rf"^.{{{a}}}({_expressao(texto[a:b])})"
            else:
                padrao = ("^" if a == len(antes) else "") + re.escape(antes) + f"({_expressao(texto[a:b])})" \
                    + ("" if texto[b:b + 1].isdigit() else r"(?!\d)")
            if (de, padrao, f) not in vistos:
                vistos.add((de, padrao, f))
                yield {"de": de, "padrao": padrao, "formato": f}, _pista(texto, a, f)


def _expressao(x: str) -> str:
    """'2024-12-15' -> r'\\d{4}\\-\\d{1,2}\\-\\d{1,2}'."""
    if re.search(r"[A-Za-z]{3}", x):
        return r".{" + f"{max(6, len(x) - 8)},{len(x) + 8}" + "}?" + r"\d{4}"
    partes = re.split(r"(\d+)", x)
    so = sum(p.isdigit() for p in partes) == 1
    return "".join((rf"\d{{{len(p)}}}" if so or len(p) > 2 else r"\d{1,2}") if p.isdigit() else re.escape(p) for p in partes)


def _avaliar(cand: tuple, tabelas: list[Tabela], limite: pd.Timestamp, passo_maximo: int = 3600) -> Achado | None:
    """Lê todos os arquivos com a leitura candidata e conta os saltos do relógio."""
    cols, formato, faixa, base, *pista = cand
    t = {"formato": formato, **({"faixa": True} if faixa else {}), **({"base": base} if base else {})}
    partes, saltos, passos, duracoes, ja = [], 0, Counter(), Counter(), True
    for k, tab in enumerate(tabelas):
        if not len(tab.dados):
            continue
        if max(cols) not in tab.dados.columns:
            return None
        try:
            h = horarios([tab.dados[c] for c in cols], t, tab.nome, tab.cabecalho)
        except (ValueError, TypeError, OverflowError, IndexError, pd.errors.OutOfBoundsDatetime):
            return None
        if not _plausivel(h.inicio, limite):
            return None
        if h.duracao is not None:
            v, n = np.unique(h.duracao, return_counts=True)
            duracoes[float(v[np.argmax(n)])] += len(h.duracao)
        p = passo_de(h.inicio, maximo=passo_maximo)
        if p is None and len(h.inicio) >= 10:
            return None
        if p:
            passos[p] += len(h.inicio)
        partes.append(h.inicio)
        ja &= h.ja_utc
    if not partes or not passos and not duracoes:
        return None
    passo = duracoes.most_common(1)[0][0] if duracoes else passos.most_common(1)[0][0]
    if passo != round(passo) or passo <= 0 or 86400 % passo:
        return None
    # de um arquivo para o outro o relógio também anda: a ordem é a dos horários de cada leitura
    partes.sort(key=lambda x: x[0])
    tudo = partes[0].append(partes[1:]) if len(partes) > 1 else partes[0]
    if len(tudo) > 1:
        d = (tudo[1:] - tudo[:-1]).total_seconds().to_numpy(float)
        saltos = int((d != passo).sum()) + int((d < 0).sum())
    return Achado(list(cols), formato, int(passo), saltos, tudo, base, faixa, ja, pista=pista[0] if pista else 0)


def _candidatos(tabelas: list[Tabela], nomes: list[str]):
    """As leituras possíveis, da que supõe menos para a que supõe mais: (colunas, formato, faixa, base)."""
    df = tabelas[0].dados
    suspeitas = [j for j in df.columns if _parece_tempo(df[j])][:12]
    for j in suspeitas:                               # data e hora juntas
        s = df[j]
        if s.head(40).str.match(ISO).all():
            yield [j], "ISO8601", False, None
            continue
        numeros = pd.to_numeric(s.head(40).str.replace(",", ".", regex=False), errors="coerce")
        if numeros.notna().all():
            for f, a, b in (("unix", 6.3e8, 4.1e9), ("unix_ms", 6.3e11, 4.1e12), ("unix_us", 6.3e14, 4.1e15), ("unix_ns", 6.3e17, 4.1e18), ("matlab", 726800, 775000)):
                if numeros.between(a, b).all():
                    yield [j], f, False, None
            if numeros.between(32000, 80000).all() and s.head(40).str.contains(r"[.,]\d{3,}").any():
                yield [j], "excel", False, None
        fim = _sufixo(s)
        for d in _que_comecam(s.iat[0]):
            for h in (*HORAS, "%H"):
                for sep in (" ", "T", "", "_", "-", "  ", " / ", ", ", " - ", ":"):
                    if not sep and not SO_DIGITOS.fullmatch(d):
                        continue                      # 07/25/2023 é o dia, e não 25/07/20 às 23 h
                    f = f"{d}{sep}{h}{fim}"
                    if _le(s, f):
                        yield [j], f, False, None
    pares = [j for j in df.columns if _parece_tempo(df[j]) or _inteira(df[j])][:12]
    for a, b in zip(suspeitas, suspeitas[1:]):        # o ISO partido em dois pelo espaço: 13:53:00+00:00
        if b == a + 1 and (df[a].head(40) + " " + df[b].head(40)).str.match(ISO).all():
            yield [a, b], "ISO8601", False, None
    datas = [(j, d) for j in pares for d in DATAS if _le(df[j], d)]
    horas = []
    for j in pares:
        fim = _sufixo(df[j])                          # "0100 UTC", "07:35:00 -0300"
        so_hora_ = df[j].str.replace(DESVIO, "", regex=True) if fim.endswith("%z") else df[j].str.slice(stop=-len(fim)) if fim else df[j]
        horas += [(j, h + fim) for h in HORAS if (not SO_DIGITOS.fullmatch(h) or _hora_compacta(so_hora_, h, str(nomes[j]))) and _le(df[j], h + fim)]
    for jd, d in datas:
        for jh, h in horas:
            if jd != jh:
                yield [jd, jh], f"{d} {h}", False, None
    for jp in list(df.columns)[:12]:                  # tabela por espaços: o AM/PM vira uma coluna
        if df[jp].head(200).str.fullmatch(r"[AaPp]\.?[Mm]\.?").all():
            for jd, d in datas:
                for jh in pares:
                    for h in ("%I:%M:%S", "%I:%M"):
                        if jh != jd and _le(df[jh], h):
                            yield [jd, jh, jp], f"{d} {h} %p", False, None
    for cols, f in _por_partes(df, nomes):
        yield cols, f, False, None
    faixas = []
    for j in list(df.columns)[:12]:                   # início-fim do intervalo na mesma coluna
        if len(df) and _corte_da_faixa(str(df[j].iloc[0]).strip()):
            partes = dividir_faixa(df[j].head(40))
            if partes is None:
                continue
            for f in ["ISO8601"] if partes[0].str.match(ISO).all() else [f"{d}{s}{h}" for d in _que_comecam(partes[0].iat[0]) for h in HORAS for s in (" ", "T")]:
                if f == "ISO8601" or _le(partes[0], f):
                    yield [j], f, True, None
            faixas.append((j, partes[0]))
    # só a hora na linha: a data vem do nome ou do cabeçalho
    so_hora = [([j], f, True) for j, a in faixas for f in [*MINUTOS, *HORAS] if _le(a, f)] + \
        [([j], h, False) for j, h in horas] + [([j], m, False) for j in suspeitas for m in MINUTOS if _le(df[j], m)]
    papel = {j: _papel(nomes[j]) for j in df.columns}
    if not so_hora:
        h = [j for j in df.columns if papel[j] == "%H" and _inteira(df[j])]
        m = [j for j in df.columns if papel[j] == "%M" and _inteira(df[j])]
        if h and m:
            so_hora.append(([h[0], m[0]], "%H %M", False))
    for cols, f, faixa in so_hora:
        for b, pista in islice(_bases(tabelas, com_hora=not re.search(r"%[HI]", f)), 60):
            yield cols, f, faixa, b, pista


def _hora_compacta(s: pd.Series, formato: str, nome: str = "hora") -> bool:
    """1353 pode ser 13:53: só se os números andam como um relógio, e não como uma contagem."""
    a = s.head(200)
    if not a.str.fullmatch(r"\d{1,6}").all():
        return False
    casas = s.str.len().max()
    if casas > 4 if formato == "%H%M" else casas < 5:  # 0001 é 00:01, e não um segundo depois da meia-noite
        return False
    x = pd.to_numeric(a)
    if _papel(nome) in ("%Y", "%m", "%d", "%j") or x.max() < 1000 and not re.fullmatch(r"c\d+", nome) and not _papel(nome) and not re.search(r"(?i)time|hora|hour|zeit|heure|hhmm|clock|ora\b", nome):
        return False                                  # 1, 2, 3... numa coluna que não diz ser a hora não são 00:01, 00:02, 00:03
    minutos = x % 100 if formato == "%H%M" else (x // 100) % 100
    return bool((minutos < 60).all() and x.nunique() >= min(3, len(a)) and (len(a) < 5 or x.diff().abs().max() > 0))


_MES = r"(?i:jan|fev|feb|mar|abr|apr|mai|may|jun|jul|ago|aug|set|sep|out|oct|nov|dez|dec|ene|dic)[a-zç]*"
_NUMERO_DO_MES = {x: i for i, xs in enumerate(("jan ene", "fev feb", "mar", "abr apr", "mai may", "jun", "jul", "ago aug", "set sep", "out oct", "nov", "dez dec dic"), 1) for x in xs.split()}


def datas_do_cabecalho(cabecalho: list[str]) -> set[pd.Timestamp]:
    """Os dias que o cabeçalho escreve sem dúvida entre dia e mês: 2026-05-04, "Mon May 04 10:44:01 CEST 2026", "4 de maio de 2026"."""
    texto, fora = "\n".join(cabecalho)[:20000], set()
    partes = [(m[1], m[2], m[3]) for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})(?!\d)", texto)]
    partes += [(m[3], _NUMERO_DO_MES[m[1][:3].lower()], m[2]) for m in re.finditer(rf"\b({_MES})\.? (\d{{1,2}})\b(?:,? |, ?)(?:\d{{1,2}}:\d{{2}}(?::\d{{2}})? ?(?:[AP]M )?(?:[A-Z]{{3,4}} )?)?(\d{{4}})\b", texto)]
    partes += [(m[3], _NUMERO_DO_MES[m[2][:3].lower()], m[1]) for m in re.finditer(rf"\b(\d{{1,2}})(?:[ -]|\s+de\s+)({_MES})\.?(?:[ -]|\s+de\s+|, )(\d{{4}})\b", texto)]
    for ano, mes, dia in partes:
        try:
            fora.add(pd.Timestamp(int(ano), int(mes), int(dia)))
        except ValueError:
            continue
    return fora


def _data_no_cabecalho(tabelas: list[Tabela], a: Achado) -> int:
    """1 se o cabeçalho escreve por extenso o primeiro ou o último dia desta leitura."""
    dias = {d.normalize() for d in (a.tempos[0], a.tempos[-1])}
    return int(any(dias & datas_do_cabecalho(tab.cabecalho) for tab in tabelas[:3]))


def _data_no_nome(tabelas: list[Tabela], a: Achado) -> int:
    """Em quantos arquivos o nome traz a data do começo ou do fim dos dados desta leitura."""
    formas = ("%Y%m%d", "%Y-%m-%d", "%Y_%m_%d", "%d-%m-%Y", "%d_%m_%Y", "%y%m%d", "%Y%j", "%y%j", "%d%m%Y")
    dias = {d.normalize() for d in (a.tempos[0], a.tempos[-1])} | set(a.tempos.normalize().unique()[:60])
    textos = {d.strftime(f) for d in dias for f in formas}
    return sum(any(x in tab.nome for x in textos) for tab in tabelas)


def ordem_do_formato(formato: str) -> str | None:
    """O que vem primeiro num formato com dia e mês em números lado a lado: "dia" ou "mes"."""
    m = re.search(r"%([dm])[/.\- _]?%([dm])", str(formato))
    if not m or m[1] == m[2] or re.search(r"%[Yy]", str(formato)[:m.start()]):
        return None                                   # com o ano na frente, o mês vem sempre antes do dia
    return "dia" if m[1] == "d" else "mes"


OUTRA_COLUNA = "há mais de uma coluna com a data e a hora, e valeu a primeira: confira"


def descobrir(tabelas: list[Tabela], nomes: list[str], preferido: str | None = None, ordem: str | None = None,
              agora: pd.Timestamp | None = None, passo_maximo: int = 3600) -> list[Achado]:
    """As leituras que fazem o relógio andar, da melhor para a pior. A primeira traz em `obs` o que a
    decidiu ou a dúvida que ficou."""
    tabelas = [t for t in tabelas if len(t.dados)][:MAX_TABELAS]
    if not tabelas:
        return []
    limite = (agora or pd.Timestamp.now()) + pd.Timedelta(2, "D")     # medida do futuro não existe
    achados, vistos = [], set()
    for cand in _candidatos(tabelas, nomes):
        chave = (tuple(cand[0]), cand[1], cand[2], str(cand[3]))
        if chave in vistos:
            continue
        vistos.add(chave)
        if cand[3] and any(a.base is None for a in achados):
            break                                     # a linha já tem a data
        a = _avaliar(cand, tabelas, limite, passo_maximo)
        if a:
            achados.append(a)
    if not achados:
        return []
    menos = min(a.saltos for a in achados)
    resto = sorted((a for a in achados if a.saltos > menos), key=lambda a: a.saltos)
    # leituras que dão os mesmos horários são uma só: fica a de menos colunas, mas "mês 1, dia 9" vale mais que
    # "dia 9 do ano", que dá a mesma data em janeiro e perde na escolha logo abaixo
    bons: list[Achado] = []
    for a in sorted((a for a in achados if a.saltos == menos),
                    key=lambda a: (-a.pista, "%y" in _da_data(a), "%j" in _da_data(a), len(a.colunas), a.base is not None)):
        if not any(a.tempos.equals(b.tempos) for b in bons):
            bons.append(a)
    # um número de série também pode parecer data: vale a base que o texto diz que é; o ano de 4
    # algarismos vale mais que o de 2, que qualquer número pequeno imita; dia, mês e ano valem mais que
    # dia do ano e ano, que é o que sobra quando se esquece a 1ª coluna; e uma coluna de segundos que
    # muda o horário não pode ficar de fora
    for nota in (lambda a: a.pista, lambda a: "%y" not in _da_data(a), lambda a: "%j" not in _da_data(a),
                 lambda a: "%S" in a.formato.split(" ")):
        melhor = max(nota(a) for a in bons)
        resto = [a for a in bons if nota(a) < melhor] + resto
        bons = [a for a in bons if nota(a) == melhor]
    if len(bons) == 1:
        return bons + resto
    # sobrou o dia e o mês: a descrição, a ficha que veio, o nome do arquivo ou o costume daqui
    motivo = ""
    no_nome = {id(a): _data_no_nome(tabelas, a) for a in bons}
    no_cabecalho = {id(a): _data_no_cabecalho(tabelas, a) for a in bons}
    if ordem and any(ordem_do_formato(_da_data(a)) == ordem for a in bons):
        bons.sort(key=lambda a: ordem_do_formato(_da_data(a)) != ordem)
    elif preferido and any(a.formato == preferido for a in bons):
        bons.sort(key=lambda a: a.formato != preferido)
    else:
        bons.sort(key=lambda a: (-no_cabecalho[id(a)], -no_nome[id(a)], ordem_do_formato(_da_data(a)) == "mes"))
        if _da_data(bons[0]) == _da_data(bons[1]) and bons[0].colunas != bons[1].colunas:
            motivo = OUTRA_COLUNA
        elif no_cabecalho[id(bons[0])] > no_cabecalho[id(bons[1])]:
            motivo = "a data por extenso no cabeçalho decidiu entre dia e mês"
        elif no_nome[id(bons[0])] > no_nome[id(bons[1])]:
            motivo = "a data no nome do arquivo decidiu entre dia e mês"
        else:
            motivo = (f"os dados não decidem entre {_da_data(bons[0])!r} e {_da_data(bons[1])!r}; "
                      "supus o primeiro: confira")
    bons[0].obs = motivo
    return bons + resto


def algarismos_batem(a: Achado, tab: Tabela) -> bool:
    """A prova da leitura: o ano, o mês, o dia, a hora e o minuto lidos têm de estar escritos na linha, cada um inteiro. Uma leitura que parte 2023 em
    "20" e "23 horas" anda sem saltos, e está errada. Datas coladas, números de série e a data que vem de fora da linha não têm esta prova."""
    if a.base or a.faixa or a.formato in (*UNIX, "excel", "matlab") or re.search(r"%j|%[HI]%M|%M%S|%[mdyY]%[mdyY]", a.formato) or not len(tab.dados):
        return True
    linhas = np.unique(np.linspace(0, len(tab.dados) - 1, 40).astype(int))
    df = tab.dados.iloc[linhas]
    h = horarios([df[c] for c in a.colunas], {"formato": a.formato}, tab.nome, tab.cabecalho)
    vira = juntar([df[c] for c in a.colunas], a.formato)[1]                    # as linhas das 24:00, que são as 00:00 do dia seguinte
    for k, t in enumerate(h.inicio):
        texto = " ".join(str(df[c].iloc[k]) for c in a.colunas).strip()
        if m := re.search(r"([+-])(\d{2}):?(\d{2})$", texto) if h.ja_utc and re.search(r"\d:\d{2}", texto) else None:
            t, texto = t + (1 if m[1] == "+" else -1) * pd.Timedelta(int(m[2]) * 60 + int(m[3]), "min"), texto[:m.start()]
        numeros, meia_noite = {int(g) for g in re.findall(r"\d+", texto)}, bool(vira[k])
        dia = t - pd.Timedelta(1, "D") if meia_noite else t
        if not ({dia.year, dia.year % 100} & numeros and dia.day in numeros and (dia.month in numeros or UM_MES.search(texto))
                and (t.hour in numeros or meia_noite or (t.hour - 1) % 12 + 1 in numeros or a.formato == "ISO8601" and t.hour == 0) and (t.minute in numeros or t.minute == 0)):
            return False
    return True


def _da_data(a: Achado) -> str:
    return a.base["formato"] if a.base else a.formato


def descobrir_sem_passo(tabelas: list[Tabela], nomes: list[str], ordem: str | None = None, agora: pd.Timestamp | None = None) -> list[Achado]:
    """Para o registrador que só grava quando acontece alguma coisa, e para o arquivo fora de ordem: não há passo a seguir, e
    vale a leitura em que o relógio menos anda para trás. `passo` é 0 se nem em ordem os horários têm um."""
    tabelas = [t for t in tabelas if len(t.dados)][:MAX_TABELAS]
    if not tabelas:
        return []
    limite = (agora or pd.Timestamp.now()) + pd.Timedelta(2, "D")
    achados, vistos = [], set()
    for cols, formato, faixa, base, *_ in _candidatos(tabelas, nomes):
        chave = (tuple(cols), formato, faixa)
        if faixa or base or chave in vistos or formato not in ESPECIAIS and not re.search(r"%[MHI]", formato):
            continue                                  # sem a hora na linha não há o que pôr num minuto
        vistos.add(chave)
        partes, ja = [], True
        try:
            for tab in tabelas:
                h = horarios([tab.dados[c] for c in cols], {"formato": formato}, tab.nome, tab.cabecalho)
                partes.append(h.inicio)
                ja &= h.ja_utc
        except (ValueError, TypeError, OverflowError, IndexError, KeyError, pd.errors.OutOfBoundsDatetime):
            continue
        partes.sort(key=lambda x: x.min())
        tudo = partes[0].append(partes[1:]) if len(partes) > 1 else partes[0]
        if not _plausivel(tudo, limite) or tudo.nunique() < 3:
            continue
        d = (tudo[1:] - tudo[:-1]).total_seconds().to_numpy(float)
        atras = int(min((d < 0).sum(), (d > 0).sum()))   # do mais novo para o mais velho também é ordem
        em_ordem = pd.DatetimeIndex(np.unique(tudo))
        achados.append(Achado(list(cols), formato, passo_de(em_ordem, maximo=86400) or 0, atras, em_ordem, None, False, ja))
    if not achados:
        return []
    # uma contagem de segundos pode ter outra época que não a do Unix: a data escrita por extenso vem antes
    achados.sort(key=lambda a: (a.saltos, not a.passo, a.formato in UNIX, -_data_no_cabecalho(tabelas, a), -_data_no_nome(tabelas, a), "%y" in a.formato, "%j" in a.formato, "%S" not in a.formato and a.formato not in ESPECIAIS,
                                len(a.colunas), a.tempos[-1] - a.tempos[0], ordem_do_formato(a.formato) != (ordem or "dia") if ordem_do_formato(a.formato) else False))
    melhor = achados[0]
    outra = next((a for a in achados[1:] if a.saltos == melhor.saltos and bool(a.passo) == bool(melhor.passo) and _data_no_cabecalho(tabelas, a) == _data_no_cabecalho(tabelas, melhor)
                  and _data_no_nome(tabelas, a) == _data_no_nome(tabelas, melhor) and ordem_do_formato(a.formato)
                  and ordem_do_formato(a.formato) != ordem_do_formato(melhor.formato) and not a.tempos.equals(melhor.tempos)), None)
    if outra is not None and ordem is None:
        melhor.obs = f"os dados não decidem entre {melhor.formato!r} e {outra.formato!r}; supus o primeiro: confira"
    return achados
