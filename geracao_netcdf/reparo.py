"""Correção da ficha pela estrutura do arquivo e pela física do aparelho, sem modelo.

Quando a ficha (dos detectores ou do modelo) é reprovada na leitura, na prévia ou na
coerência, o próprio arquivo ainda tem quase tudo o que falta:

1. estrutura: o separador é o que divide os dados em linhas do mesmo tamanho; as linhas
   de cabeçalho são as que vêm antes dos dados; a dos nomes é a que tem um nome diferente
   para cada coluna;
2. tempo: das colunas que podem ser data e hora, o formato certo é o que lê todas as linhas
   e faz o relógio andar de um em um minuto;
3. colunas: no RD-80, a chuva calculada de 20 colunas de contagem tem de bater com a coluna
   RI do próprio aparelho. Uma coluna de deslocamento já muda a conta em 20% a 50%: só o
   conjunto certo passa. Daí saem também o RA (RI x duração), o acumulado (soma do RA) e a
   duração do intervalo. Os nomes das colunas não entram nessa conta.

O que o arquivo não mostra (o fuso e se o horário marca o início ou o fim do intervalo)
fica como estava na ficha: vem da descrição ou dos pontos de controle. A ficha corrigida
passa pela mesma conferência de qualquer outra; se nada serve, a ficha volta reprovada.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import conferencia as C, descricao as DE, ficha as F
from geracao_netcdf.deteccao import detectar_ausentes

SEPARADORES = [",", ";", "\t", "|", "espacos"]
COMENTARIOS = ("#", "%", "//", "!", "*")
DATAS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d.%m.%Y", "%d-%m-%Y", "%Y%m%d", "%Y%j",
         "%d-%b-%Y", "%d %b %Y", "%d/%m/%y", "%m/%d/%y", "%y%m%d", "%y/%m/%d", "%d.%m.%y", "%Y.%m.%d",
         "%Y-%j", "%d%m%Y"]
HORAS = ["%H:%M:%S", "%H:%M", "%H%M%S", "%H%M", "%I:%M:%S %p", "%I:%M %p", "%H:%M:%S.%f"]
MAX_LINHAS = 20000             # bastam para reconhecer o formato
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")


@dataclass
class Estrutura:
    """Um jeito de dividir o arquivo em colunas que faz sentido."""
    separador: str
    comentario: str | None
    linha_dos_nomes: int | None
    linhas_depois: int
    nomes: list[str]
    dados: pd.DataFrame                   # tudo texto, colunas 0..n-1


# --------------------------------------------------------------------------
# 1. estrutura
# --------------------------------------------------------------------------

def estruturas(texto: str, minimo: int) -> list[Estrutura]:
    """As divisões possíveis do arquivo, com pelo menos `minimo` colunas, da mais provável
    para a menos: a que explica mais linhas; no empate, um separador escrito vale mais que os
    espaços (que também cortam uma data com a hora) e, depois, a de mais colunas."""
    todas = [x for x in texto.splitlines() if x.strip()]
    if not todas:
        return []
    comeco = todas[0].lstrip()
    comentario = next((c for c in COMENTARIOS if comeco.startswith(c)), None)
    linhas = F._linhas_uteis(texto, comentario)[:MAX_LINHAS]
    achadas = []
    for nome in SEPARADORES:
        sep = F.SEPARADORES[nome]
        campos = [F.nomes_da_linha(x, sep) for x in linhas]
        if len(campos) < 3:
            continue
        # o tamanho mais comum, do meio para o fim: o cabeçalho não atrapalha
        k, _ = Counter(len(c) for c in campos[len(campos) // 3:]).most_common(1)[0]
        if k < minimo:
            continue
        serve = [len(c) == k and F.parece_dado(c) for c in campos]
        inicio = next((i for i in range(len(serve)) if all(serve[i:i + 5])), None)
        if inicio is None or not F.poucas(serve[inicio:].count(False), len(serve) - inicio):
            continue
        cabecalho = [i for i in range(inicio) if len(campos[i]) == k and len(set(campos[i])) == k
                     and all(campos[i]) and sum(bool(re.search(r"[A-Za-zÀ-ÿ]", c)) for c in campos[i]) >= 0.5 * k]
        i_nomes = cabecalho[0] if cabecalho else None
        achadas.append((sum(serve[inicio:]), nome != "espacos", k, Estrutura(
            separador=nome, comentario=comentario, linha_dos_nomes=i_nomes,
            linhas_depois=inicio if i_nomes is None else inicio - i_nomes - 1,
            nomes=campos[i_nomes] if i_nomes is not None else [f"c{j}" for j in range(k)],
            dados=pd.DataFrame([c for c, bom in zip(campos[inicio:], serve[inicio:]) if bom]))))
    achadas.sort(key=lambda x: x[:3], reverse=True)
    return [e for *_, e in achadas]


# --------------------------------------------------------------------------
# 2. data e hora
# --------------------------------------------------------------------------

def _anda_certo(t: pd.DatetimeIndex, passo: float) -> bool:
    """O que a prévia da conferência pede: datas plausíveis, andando de passo em passo."""
    if t.isna().any() or len(t) < 3 or t.min().year < 1990 or t.max() > pd.Timestamp.now() + pd.Timedelta(400, "D"):
        return False
    return float(np.mean((t[1:] - t[:-1]).total_seconds().to_numpy() == passo)) >= 0.9


def _ler_tempo(texto: pd.Series, formato: str) -> pd.DatetimeIndex | None:
    try:
        if formato == "unix":
            seg = pd.to_numeric(texto, errors="coerce")
            if seg.isna().any() or not seg.between(6.3e8, 4.1e9).all():        # de 1990 a 2100
                return None
            return pd.DatetimeIndex(pd.to_datetime(seg, unit="s"))
        if formato == "ISO8601":
            if not texto.head(50).map(lambda x: bool(ISO.match(x))).all():
                return None
            return pd.DatetimeIndex(pd.to_datetime(texto, format="ISO8601", utc=True)).tz_localize(None)
        pd.to_datetime(texto.head(20), format=formato)             # falha depressa
        return pd.DatetimeIndex(pd.to_datetime(texto, format=formato))
    except (ValueError, TypeError, OverflowError):
        return None


def _data_no_nome(arquivo: Path, t: pd.DatetimeIndex) -> bool:
    """O nome do arquivo traz a data do começo ou do fim dos dados?"""
    formas = ("%Y%m%d", "%Y-%m-%d", "%Y_%m_%d", "%d-%m-%Y", "%y%m%d", "%Y%j")
    return any(d.strftime(f) in arquivo.name for d in (t[0], t[-1]) for f in formas)


def achar_tempo(e: Estrutura, passo: float, arquivo: Path, preferido: str | None = None,
                agora: pd.Timestamp | None = None, ordem: str | None = None) -> tuple[list[int], str, str] | None:
    """(colunas, formato, observação). Dia e mês que os dados não decidem: vale o formato que
    a ficha já tinha, se também serve (o modelo leu a descrição); depois, a `ordem` que a
    descrição diz ("dia" ou "mes") e o nome do arquivo; senão, dia antes do mês, como no
    Brasil, e a observação diz."""
    df = e.dados
    amostra = df.head(50)
    suspeitas = [j for j in df.columns if (amostra[j].str.len() >= 4).all()
                 and amostra[j].str.fullmatch(r"[\d:/.\-TZ+ ]+( ?[AaPp][Mm])?|\d{1,2}[- ][A-Za-z]{3}[- ]\d{2,4}.*").all()]
    certos: list[tuple[list[int], str, pd.DatetimeIndex]] = []
    for j in suspeitas:
        for f in ("ISO8601", "unix", *[f"{d}{s}{h}" for d in DATAS for h in HORAS for s in (" ", "T", "", "_")]):
            t = _ler_tempo(df[j], f)
            if t is not None and _anda_certo(t, passo):
                certos.append(([j], f, t))
    datas = [(j, d) for j in suspeitas for d in DATAS if _ler_tempo(df[j].head(20), d) is not None]
    horas = [(j, h) for j in suspeitas for h in HORAS if _ler_tempo(df[j].head(20), h) is not None]
    for jd, d in datas:
        for jh, h in horas:
            if jd == jh or certos and len(certos[0][0]) == 1:
                continue
            t = _ler_tempo(df[jd] + " " + df[jh], f"{d} {h}")
            if t is not None and _anda_certo(t, passo):
                certos.append(([jd, jh], f"{d} {h}", t))
    # medida do futuro não existe: em janeiro, 05/01 lido como 1º de maio já se denuncia
    limite = (agora or pd.Timestamp.now()) + pd.Timedelta(2, "D")
    certos = [c for c in certos if c[2].max() <= limite] or certos
    if not certos:
        return None
    outras = [c for c in certos if not c[2].equals(certos[0][2])]
    if not outras:
        return certos[0][0], certos[0][1], ""
    da_ficha = [c for c in certos if c[1] == preferido] if not ordem else \
        [c for c in certos if DE.ordem_do_formato(c[1]) == ordem]
    if da_ficha:
        return da_ficha[0][0], da_ficha[0][1], ""
    pelo_nome = [c for c in certos if _data_no_nome(arquivo, c[2])]
    if pelo_nome:
        return pelo_nome[0][0], pelo_nome[0][1], "a data no nome do arquivo decidiu entre dia e mês"
    return certos[0][0], certos[0][1], (f"os dados não decidem entre {certos[0][1]!r} e {outras[0][1]!r}; "
                                        "supus o primeiro: confira")


# --------------------------------------------------------------------------
# 3. colunas pela física (RD-80)
# --------------------------------------------------------------------------

def _decimal(df: pd.DataFrame, separador: str) -> str:
    if separador == ",":
        return "."
    texto = df.head(400).stack()
    virgula = texto.str.fullmatch(r"[-+]?\d+,\d+").sum()
    ponto = texto.str.fullmatch(r"[-+]?\d+\.\d+").sum()
    return "," if virgula > ponto else "."


def colunas_pela_fisica(numeros: np.ndarray, livres: list[int], const: dict,
                        passo: float) -> tuple[dict, str] | None:
    """Acha as 20 colunas de contagem e o RI pela conta da chuva, e daí RA, RAT e Interval.
    Devolve ({papel: índice ou lista de índices}, explicação); None se nada bate ou se há
    chuva de menos para decidir."""
    D3 = np.asarray(const["drop_mean_diam"], float) ** 3
    n_classes = len(D3)
    fator = (np.pi / 6.0) * 3.6e-3 / (float(const["sensor_area"]) * passo)
    # os minutos sem medição (NAN, -9999) não entram na conta
    X = numeros[np.isfinite(numeros[:, livres]).mean(axis=1) > 0.8] if livres else numeros
    if len(X) < 5:
        return None
    with np.errstate(invalid="ignore"):
        inteira = np.isfinite(X).all(axis=0) & (X >= 0).all(axis=0) & (X == np.round(X)).all(axis=0)
        finita = np.isfinite(X).mean(axis=0) > 0.99
    # a duração do intervalo: a coluna que vale o passo quase sempre
    intervalos = [j for j in livres if inteira[j] and abs(np.median(X[:, j]) - passo) <= 1
                  and np.mean(np.abs(X[:, j] - passo) <= 1) > 0.9]
    dur = X[:, intervalos[0]] if intervalos else np.full(len(X), passo)
    dur = np.where(dur > 0, dur, passo)
    achados = []
    for i in range(len(livres) - n_classes + 1):
        janela = livres[i:i + n_classes]
        if janela[-1] - janela[0] != n_classes - 1 or not inteira[janela].all():
            continue
        for ordem in (janela, janela[::-1]):               # da menor classe para a maior, ou ao contrário
            calc = fator * (X[:, ordem] * D3).sum(axis=1) * passo / dur
            for j in livres:
                if j in janela or not finita[j] or j in intervalos:
                    continue
                ri = X[:, j]
                ok = np.isfinite(ri) & (ri > 0.1) & (calc > 0.1)
                if ok.sum() < 5:
                    continue
                razao = float(np.median(calc[ok] / ri[ok]))
                corr = float(np.corrcoef(calc[ok], ri[ok])[0, 1]) if ri[ok].std() > 0 else 0.0
                if abs(razao - 1) <= 0.05 and corr >= 0.98:
                    achados.append((abs(razao - 1) + 1 - corr, ordem, j, razao, corr, int(ok.sum())))
    if not achados:
        return None
    achados.sort(key=lambda x: x[0])
    _, contagens, j_ri, razao, corr, n = achados[0]
    papeis: dict = {"contagens": contagens, "RI": j_ri}
    if intervalos:
        papeis["Interval"] = intervalos[0]
    resto = [j for j in livres if j not in contagens and j != j_ri and j not in intervalos and finita[j]]
    ri = np.nan_to_num(X[:, j_ri])
    ra = ri * dur / 3600.0
    for j in resto:                                       # RA: a chuva do intervalo
        if ra.sum() > 0 and np.abs(X[:, j] - ra).max() <= max(2e-3, 0.02 * ra.max()) \
                and abs(np.nansum(X[:, j]) / ra.sum() - 1) < 0.05:
            papeis["RA"] = j
            break
    for j in resto:                                       # RAT: o acumulado, que só cresce
        if j == papeis.get("RA"):
            continue
        d = np.diff(X[:, j])
        if (d >= -1e-6).mean() > 0.999 and ra.sum() > 0 and \
                abs(d[d > 0].sum() / ra[1:].sum() - 1) < 0.05 and np.corrcoef(d, ra[1:])[0, 1] > 0.9:
            papeis["RAT"] = j
            break
    return papeis, (f"a chuva calculada das contagens bate com ela em {n} minutos (razão "
                    f"{razao:.3f}, correlação {corr:.4f})")


# --------------------------------------------------------------------------
# tudo junto
# --------------------------------------------------------------------------

def _nome_ou_intervalo(nomes: list[str]):
    faixa = f"{nomes[0]}..{nomes[-1]}"
    return faixa if F.expandir_intervalo(faixa) == nomes else nomes


def _candidatas(ficha: dict, arquivo: Path, rec: F.Receita, const: dict, passo: float, fuso: str, marca: str,
                ordem: str | None = None):
    """As fichas que este arquivo sustenta, da mais provável para a menos, com o porquê."""
    L0 = ficha.get("leitura") if isinstance(ficha.get("leitura"), dict) else {}
    t0 = L0.get("tempo") if isinstance(L0.get("tempo"), dict) else {}
    codificacao = L0.get("codificacao") or "utf-8"
    try:
        texto = F._texto(arquivo, codificacao)
    except LookupError:                               # codificação inventada
        codificacao, texto = "utf-8", F._texto(arquivo, "utf-8")
    for e in estruturas(texto, minimo=len(rec.contagens) + 2):
        tempo = achar_tempo(e, passo, arquivo, t0.get("formato"), ordem=ordem)
        if tempo is None:
            continue
        cols_t, formato, obs = tempo
        decimal = _decimal(e.dados, e.separador)
        ausentes = L0.get("ausentes") or detectar_ausentes(e.dados.to_numpy().tolist())
        numeros = np.column_stack([F._numero(e.dados[j], decimal, ausentes).to_numpy(float)
                                   for j in e.dados.columns])
        fisica = colunas_pela_fisica(numeros, [j for j in e.dados.columns if j not in cols_t], const, passo)
        if fisica is None:
            continue
        papeis, porque = fisica
        nomes = list(e.nomes)
        leitura = {
            "codificacao": codificacao, "comentario": e.comentario, "separador": e.separador, "decimal": decimal,
            "linha_dos_nomes": e.linha_dos_nomes, "linhas_depois_dos_nomes": e.linhas_depois,
            "tempo": {"colunas": [nomes[j] for j in cols_t], "formato": formato, "fuso": fuso, "marca": marca},
            "colunas": {k: _nome_ou_intervalo([nomes[j] for j in v]) if k == "contagens" else nomes[v]
                        for k, v in papeis.items()}}
        if e.linha_dos_nomes is None:
            leitura["nomes"] = nomes
        if ausentes:
            leitura["ausentes"] = list(ausentes)
        cab = (f"nomes na linha {e.linha_dos_nomes}" if e.linha_dos_nomes is not None else "sem linha de nomes")
        notas = [f"correção pela física: separador {e.separador!r}, {cab}, {e.linhas_depois} linha(s) entre "
                 f"{'os nomes' if e.linha_dos_nomes is not None else 'o começo'} e os dados; tempo em "
                 f"{leitura['tempo']['colunas']} como {formato!r}",
                 f"contagens em {F._resumo([nomes[j] for j in papeis['contagens']], 2)}, RI em "
                 f"{nomes[papeis['RI']]!r}: {porque}"]
        if obs:
            notas.append(f"tempo: {obs}")
        if t0.get("fuso") not in (None, fuso) or t0.get("marca") not in (None, marca):
            notas.append(f"fuso {t0.get('fuso')!r} e marca {t0.get('marca')!r} lidos como {fuso!r} e {marca!r}")
        yield {"aparelho": rec.nome, "leitura": leitura}, notas


# o que o modelo escreve no lugar do nome da IANA e de inicio/fim
FUSOS = {"gmt": "UTC", "z": "UTC", "utc": "UTC", "brasilia": "America/Sao_Paulo", "brt": "America/Sao_Paulo",
         "sao paulo": "America/Sao_Paulo", "manaus": "America/Manaus", "amazonas": "America/Manaus"}
FINS = ("fim", "final", "end", "termino")
INICIOS = ("inicio", "comeco", "start", "begin")


def _simples(x) -> str:
    return unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode().strip().lower().replace("_", " ")


def fuso_e_marca(tempo: dict | None) -> tuple[str, str] | None:
    """O fuso e a marca de uma ficha, que só a descrição diz: o arquivo não serve para
    corrigi-los. "UTC-4" e "Brasília" têm uma leitura só; o que não dá para entender devolve
    None, e a ficha volta ao modelo em vez de virar UTC calada."""
    tempo = tempo if isinstance(tempo, dict) else {}
    fuso, marca = tempo.get("fuso") or "UTC", tempo.get("marca") or "inicio"
    simples = _simples(fuso)
    achado = re.fullmatch(r"(?:utc|gmt)?\s*([-+])\s*0?(\d{1,2})(?::?00)?", str(fuso).lower().replace("\u2212", "-").strip())
    if achado:                                        # na IANA o sinal é ao contrário
        horas = int(achado[2])
        fuso = f"Etc/GMT{'+' if achado[1] == '-' else '-'}{horas}" if horas else "UTC"
    else:
        fuso = FUSOS.get(simples, str(fuso))
    try:
        pd.Timestamp("2024-01-01").tz_localize(fuso)
    except Exception:                                 # noqa: BLE001 - nome que não é da IANA
        return None
    m = _simples(marca)
    marca = "fim" if m.startswith(FINS) else "inicio" if m.startswith(INICIOS) else None
    return (fuso, marca) if marca else None


def _maiores(arquivos, n: int) -> list[Path]:
    """Os maiores primeiro: têm mais minutos, e mais chance de chuva."""
    return sorted((Path(a) for a in arquivos), key=lambda a: -a.stat().st_size)[:n]


def reparar(ficha: dict, arquivos: list[Path], rec: F.Receita, const: dict,
            max_arquivos: int = 5, ordem: str | None = None) -> tuple[dict, list[str]] | None:
    """Uma ficha que passa na leitura, na prévia e na coerência em TODOS os arquivos, com o
    que mudou; None se não há. Um arquivo sem chuva não serve para achar as colunas: tenta os
    seguintes."""
    if rec.nome not in C.COERENCIA or not rec.contagens:
        return None                                   # sem a física para conferir, seria adivinhar
    lidos = fuso_e_marca((ficha.get("leitura") if isinstance(ficha.get("leitura"), dict) else {}).get("tempo"))
    if lidos is None:
        return None
    passo = float(const.get("integration_time", 60))
    for arquivo in _maiores(arquivos, max_arquivos):
        for nova, notas in _candidatas(ficha, arquivo, rec, const, passo, *lidos, ordem):
            reprovada, _, avisos = C.conferir_leitura(nova, list(arquivos), rec, const)
            if reprovada is None and not any("poucos minutos" in a for a in avisos):
                return deepcopy(nova), notas
    return None


def conferir_sem_ri(ficha: dict, arquivos: list[Path], rec: F.Receita, const: dict,
                    max_arquivos: int = 5) -> tuple[str | None, str | None]:
    """Coerência de uma ficha que não aponta a coluna RI: (problema, aviso). Alguma coluna do
    arquivo pode ser o RI mesmo assim. Se 20 outras colunas batem com ela, e não as da ficha,
    as contagens estão trocadas: sem esta conferência, a ficha passaria errada."""
    f = F.normalizar(ficha)
    L, cols = f["leitura"], f["leitura"]["colunas"]
    passo = float(const.get("integration_time", 60))
    lista = cols.get("contagens")
    lista = F.expandir_intervalo(lista) if isinstance(lista, str) else [str(x) for x in lista or []]
    for arquivo in _maiores(arquivos, max_arquivos):
        if arquivo.stat().st_size == 0:
            continue
        df, nomes = F.tabela_bruta(L, arquivo)
        if len(df) < 5:
            continue
        df = df.head(MAX_LINHAS)
        numeros = np.column_stack([F._numero(df.iloc[:, j], L["decimal"], L.get("ausentes")).to_numpy(float)
                                   for j in range(len(nomes))])
        tempo = {F._achar(c, nomes) for c in f["leitura"]["tempo"]["colunas"]}
        fisica = colunas_pela_fisica(numeros, [j for j, n in enumerate(nomes) if n not in tempo], const, passo)
        if fisica is None:
            continue
        papeis, porque = fisica
        certas = [nomes[j] for j in papeis["contagens"]]
        ri = nomes[papeis["RI"]]
        if certas == [F._achar(str(n), nomes) for n in lista or []]:
            return None, f"a coluna {ri!r} é o RI do aparelho ({porque}); a ficha não a apontava"
        return (f"as contagens apontadas ({F._resumo(lista or [], 2)}) não batem com nenhuma coluna de chuva do "
                f"arquivo; as de {F._resumo(certas, 2)} batem com {ri!r}, que é o RI ({porque}): corrija "
                "'contagens' e aponte o RI"), None
    return None, None
