"""Conferência de uma ficha antes de entregar o NetCDF.

1. prévia da tabela lida: passo de tempo, datas plausíveis, contagens inteiras e >= 0,
   intervalo de integração;
2. coerência física com o que o próprio aparelho grava (no RD-80: a taxa de chuva
   calculada das contagens contra a coluna RI) — pega coluna trocada sem gabarito;
3. NetCDF gerado pelo núcleo e conferido pelo validador do esquema;
4. pontos de controle (valores conhecidos). Se o valor esperado aparece deslocado
   no tempo, a ficha é corrigida sozinha: horas inteiras viram fuso, um intervalo
   vira início/fim. Nada é entregue sem passar por tudo o que houver para conferir.
"""
from __future__ import annotations

import re
import shutil
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from geracao_netcdf import ficha as F
from geracao_netcdf.esquema import Esquema
from geracao_netcdf.gerar import gerar
from geracao_netcdf.tempo import ordem_do_formato
from geracao_netcdf.utils import abrir_nc
from geracao_netcdf.validador import validar


@dataclass
class Conferencia:
    ok: bool
    etapa: str                                   # leitura | previa | coerencia | validador | controle | ok
    problemas: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    arquivos: list[str] = field(default_factory=list)
    deslocamento: pd.Timedelta | None = None     # dos pontos de controle, se houver
    linhas: int = 0

    def texto(self) -> str:
        partes = [f"etapa: {self.etapa}"] + [f"- {p}" for p in self.problemas]
        if self.avisos:
            partes += ["avisos:"] + [f"- {a}" for a in self.avisos]
        return "\n".join(partes)


# --------------------------------------------------------------------------
# 1. prévia
# --------------------------------------------------------------------------

def previa(tabela: pd.DataFrame, rec: F.Receita, const: dict) -> tuple[list[str], list[str]]:
    problemas, avisos = [], []
    passo = float(const.get("integration_time", 60))
    if tabela.empty:
        return ["a leitura não trouxe nenhuma linha de dados"], avisos
    idx = tabela.index.sort_values()
    anos = idx.year
    agora = datetime.now().year + 1
    if (anos < 1990).any() or (anos > agora).any():
        problemas.append(f"datas fora do plausível ({idx.min()} a {idx.max()}): confira o "
                         "formato de data (dia e mês trocados? ano com 2 dígitos?)")
    dt = (idx[1:] - idx[:-1]).total_seconds().to_numpy() if len(idx) > 1 else np.array([])
    if len(dt):
        certos = float(np.mean(dt == passo))
        # um logger que só grava quando chove pula minutos, mas de passo em passo
        so_chuva = certos >= 0.6 and bool(np.allclose(dt % passo, 0))
        if certos < 0.9 and not so_chuva:
            comuns = pd.Series(dt).value_counts().head(3)
            problemas.append(
                f"só {certos:.0%} dos passos de tempo são de {passo:g} s (os mais comuns: "
                + ", ".join(f"{v:g} s ({c}x)" for v, c in comuns.items())
                + "): confira o formato de data e hora")
    cont = tabela[[c for c in rec.contagens if c in tabela]].to_numpy(dtype=float)
    finitas = np.isfinite(cont)
    # um minuto sem nenhuma contagem é falta de medição (NAN, -9999); contagem faltando no meio
    # de outras é leitura errada
    sem_medicao = ~finitas.any(axis=1) if cont.size else np.zeros(len(tabela), dtype=bool)
    quebradas = 1 - finitas[~sem_medicao].mean() if (~sem_medicao).any() and cont.size else 0.0
    if sem_medicao.mean() > 0.5 or quebradas > 0.01:
        problemas.append(f"{1 - finitas.mean():.1%} das contagens não são números: confira o "
                         "separador, o decimal e as colunas de contagem")
    elif sem_medicao.any():
        avisos.append(f"{int(sem_medicao.sum())} minuto(s) sem medição (código de ausente no arquivo)")
    validas = cont[finitas]
    if validas.size and ((validas < 0).any() or (np.abs(validas - np.round(validas)) > 1e-9).any()):
        problemas.append("há contagens negativas ou não inteiras: as colunas de contagem devem "
                         "ser outras (ou o decimal está trocado)")
    if "Interval" in tabela:
        iv = tabela["Interval"].to_numpy(dtype=float)
        med = np.nanmedian(iv) if np.isfinite(iv).any() else np.nan
        if not np.isfinite(med) or abs(med - passo) > 1:
            problemas.append(f"o intervalo de integração mediano é {med:g} s, e o aparelho "
                             f"integra {passo:g} s: a coluna 'Interval' deve ser outra")
    return problemas, avisos


# --------------------------------------------------------------------------
# 2. coerência física
# --------------------------------------------------------------------------

def coerencia_rd80(tabela: pd.DataFrame, const: dict) -> tuple[list[str], list[str]]:
    """Taxa de chuva das contagens (fórmula do fabricante) contra o RI do aparelho."""
    if "RI" not in tabela:
        return [], ["sem a coluna RI, a coerência das contagens não foi conferida"]
    D = np.asarray(const["drop_mean_diam"], dtype=float)
    A = float(const["sensor_area"])
    n = tabela[list(const["drop_col"])].to_numpy(dtype=float)
    dt = tabela["Interval"].to_numpy(dtype=float)
    calc = (np.pi / 6.0) * (3.6e-3) / (A * dt) * (n * D**3).sum(axis=1)
    ri = tabela["RI"].to_numpy(dtype=float)
    ok = np.isfinite(calc) & np.isfinite(ri) & (ri > 0.1) & (calc > 0.1)
    if ok.sum() < 5:
        return [], [f"poucos minutos com chuva ({int(ok.sum())}) para conferir contagens x RI"]
    razao = float(np.median(calc[ok] / ri[ok]))
    corr = float(np.corrcoef(calc[ok], ri[ok])[0, 1])
    if abs(razao - 1) > 0.05 or corr < 0.98:
        return [f"a taxa de chuva calculada das contagens não bate com a coluna RI do próprio "
                f"aparelho (razão mediana {razao:.3g}, correlação {corr:.3f}, {int(ok.sum())} "
                "minutos com chuva): as colunas de contagem, o Interval ou o RI estão trocados"], []
    return [], []


COERENCIA = {"rd80": coerencia_rd80}


# --------------------------------------------------------------------------
# 4. pontos de controle
# --------------------------------------------------------------------------

def _serie(arquivos: list[str], var: str) -> pd.Series | None:
    from geracao_netcdf.agente import _tempos_do_arquivo
    partes = []
    for f in arquivos:
        with abrir_nc(f) as nc:
            if var not in nc.variables:
                continue
            v = nc[var]
            v.set_auto_mask(False)
            x = np.asarray(v[:], dtype=float)
            if x.ndim != 1:
                continue
            mv = getattr(v, "missing_value", None)
            if mv is not None:
                x = np.where(np.isclose(x, float(mv)), np.nan, x)
            partes.append(pd.Series(x, index=_tempos_do_arquivo(nc)))
    return pd.concat(partes).sort_index() if partes else None


def conferir_controle(arquivos: list[str], pontos: list) -> tuple[list[str], pd.Timedelta | None]:
    """Falhas dos pontos de controle e o deslocamento de tempo comum a elas (se houver)."""
    falhas, desl = [], []
    cache: dict[str, pd.Series | None] = {}
    for c in pontos:
        s = cache.setdefault(c.variavel, _serie(arquivos, c.variavel))
        quando = pd.Timestamp(c.tempo)
        if s is None:
            falhas.append(f"{c.variavel}: variável ausente nos arquivos")
            continue
        tol = max(c.tolerancia, c.tolerancia_rel * abs(c.valor))
        obtido = s.get(quando, np.nan)
        if isinstance(obtido, pd.Series):
            obtido = obtido.iloc[0]
        if np.isfinite(obtido) and abs(obtido - c.valor) <= tol:
            continue
        janela = s[(s.index >= quando - pd.Timedelta(1, unit="D")) & (s.index <= quando + pd.Timedelta(1, unit="D"))]
        perto = janela[np.isfinite(janela) & (np.abs(janela - c.valor) <= tol)]
        msg = (f"{c.variavel} em {quando} UTC: esperado {c.valor}, obtido "
               f"{'ausente' if not np.isfinite(obtido) else f'{obtido:.6g}'}")
        if len(perto):
            d = sorted(perto.index - quando, key=abs)[0]
            desl.append(d)
            msg += f"; o valor esperado aparece {d} deste horário"
        falhas.append(msg)
    comum = None
    if desl:
        contagem = pd.Series(desl).value_counts()
        if int(contagem.iloc[0]) >= max(1, len(falhas) // 2):
            comum = contagem.index[0]
    return falhas, comum


def corrigir_tempo(ficha: dict, desloc: pd.Timedelta, passo_s: float) -> tuple[dict | None, str]:
    """Ficha com fuso e início/fim ajustados para anular o deslocamento visto nos
    pontos de controle. Deslocamento d: o valor certo aparece d depois do horário
    esperado, então os horários lidos estão d adiantados."""
    f = deepcopy(ficha)
    t = f["leitura"]["tempo"]
    seg = desloc.total_seconds()
    horas = round(seg / 3600.0)
    resto = seg - horas * 3600.0
    mudou = []
    if abs(resto) > 1:
        if abs(abs(resto) - passo_s) > 1:
            return None, f"deslocamento de {desloc} não é fuso nem início/fim do intervalo"
        if resto > 0 and t.get("marca", "inicio") == "inicio":
            t["marca"] = "fim"
            mudou.append("o horário marca o FIM do intervalo")
        elif resto < 0 and t.get("marca") == "fim":
            t["marca"] = "inicio"
            mudou.append("o horário marca o INÍCIO do intervalo")
        else:
            return None, f"deslocamento de {desloc} não se explica por início/fim"
    if horas:
        atual = str(t.get("fuso", "UTC"))
        base = pd.Timestamp("2024-06-01 12:00")
        offset_atual = 0.0 if atual.upper() == "UTC" else \
            base.tz_localize(atual).utcoffset().total_seconds() / 3600.0
        # Lido como UTC+offset_atual, o valor certo aparece `horas` depois do horário
        # esperado (horas < 0: antes). Ex.: relógio em hora de Manaus (UTC-4) lido como
        # UTC -> cada minuto fica carimbado 4 h antes -> o valor aparece 4 h antes
        # (horas = -4) -> o relógio estava em UTC+(0 + -4) = UTC-4.
        novo = offset_atual + horas
        if abs(novo - round(novo)) > 1e-9 or not -12 <= novo <= 14:
            return None, f"deslocamento de {desloc} não leva a um fuso válido"
        novo = int(round(novo))
        t["fuso"] = "UTC" if novo == 0 else f"Etc/GMT{'+' if novo < 0 else '-'}{abs(novo)}"
        mudou.append(f"o relógio estava em UTC{novo:+d} (fuso {t['fuso']})")
    return f, "; ".join(mudou)


def trocar_dia_e_mes(ficha: dict) -> dict | None:
    """A mesma ficha com %d e %m trocados, se o formato os tem lado a lado, sem o ano na frente
    (aaaa-mm-dd só se lê de um jeito)."""
    f = deepcopy(ficha)
    t = f["leitura"]["tempo"]
    onde = t["base"] if isinstance(t.get("base"), dict) else t
    if ordem_do_formato(onde.get("formato")) is None:
        return None
    onde["formato"] = re.sub(r"%([dm])([/.\- _]?)%([dm])",
                             lambda m: f"%{m.group(3)}{m.group(2)}%{m.group(1)}", str(onde["formato"]), count=1)
    return f


def saltos(tabela: pd.DataFrame, passo: float) -> int:
    """Quantas vezes o relógio não andou um passo, na ordem do tempo."""
    d = tabela.index.sort_values()
    return int(((d[1:] - d[:-1]).total_seconds().to_numpy(float) != passo).sum()) if len(d) > 1 else 0


def dia_ou_mes(ficha: dict, tabela: pd.DataFrame) -> bool:
    """O formato tem dia e mês em números, nenhum dia passa de 12 e, trocados, os dados não
    ficariam no futuro: os dois jeitos leem."""
    if trocar_dia_e_mes(ficha) is None or len(tabela) == 0:
        return False
    d = tabela.index
    if not (d.day <= 12).all() or not (d.day != d.month).any():
        return False
    ultimo = d.max()
    return pd.Timestamp(ultimo.year, ultimo.day, ultimo.month) <= pd.Timestamp.now() + pd.Timedelta(2, "D")


# --------------------------------------------------------------------------
# tudo junto
# --------------------------------------------------------------------------

def conferir_leitura(ficha: dict, arquivos: list[Path], rec: F.Receita, const: dict
                     ) -> tuple[Conferencia | None, pd.DataFrame | None, list[str]]:
    """As etapas que não gravam NetCDF: leitura, prévia e coerência física. Devolve a
    reprovação (None, se passou), a tabela lida e os avisos."""
    const = F.constantes(ficha, const)
    try:
        tabela = F.ler(ficha, arquivos, rec, const)
    except F.FichaInvalida as e:
        return Conferencia(False, "leitura", e.problemas), None, []
    probs, avisos = previa(tabela, rec, const)
    avisos += tabela.attrs.get("avisos", [])
    if not probs and dia_ou_mes(ficha, tabela):
        # os dois jeitos leem: a virada da meia-noite, ou de um arquivo para o outro, diz qual é
        passo, trocada = float(const.get("integration_time", 60)), trocar_dia_e_mes(ficha)
        try:
            agora, outros = saltos(tabela, passo), saltos(F.ler(trocada, arquivos, rec, const), passo)
        except F.FichaInvalida:
            agora = outros = 0
        tabela.attrs["dia_ou_mes"] = outros <= agora      # senão, o relógio já decidiu
        if outros < agora:
            t = trocada["leitura"]["tempo"]
            probs = [f"o dia e o mês estão trocados: o relógio dá {agora} salto(s) com este formato e {outros} com "
                     f"{(t.get('base') or t)['formato']!r}"]
    if probs:
        return Conferencia(False, "previa", probs, avisos, linhas=len(tabela)), tabela, avisos
    coer = COERENCIA.get(rec.nome)
    if coer:
        p2, a2 = coer(tabela, const)
        if "RI" not in tabela:                 # o arquivo pode ter o RI sem a ficha apontar
            from geracao_netcdf.reparo import conferir_sem_ri
            problema, achado = conferir_sem_ri(ficha, arquivos, rec, const)
            p2 = [problema] if problema else []
            a2 = [] if problema else [achado] if achado else a2
        avisos += a2
        if p2:
            return (Conferencia(False, "coerencia", p2, avisos, linhas=len(tabela)), tabela,
                    avisos)
    return None, tabela, avisos


def conferir(ficha: dict, arquivos: list[Path], rec: F.Receita, esquema: Esquema, const: dict,
             saida: Path, pontos: list | None = None) -> Conferencia:
    const = F.constantes(ficha, const)
    reprovada, tabela, avisos = conferir_leitura(ficha, arquivos, rec, const)
    if reprovada:
        return reprovada
    shutil.rmtree(saida, ignore_errors=True)
    lida = SimpleNamespace(ler=lambda _a, _c: tabela, dimensoes=rec.dimensoes, calcular=rec.calcular)
    try:                                         # a tabela já foi lida: não lê de novo
        rels = gerar(lida, list(arquivos), esquema, const, saida,
                     linha_de_comando="geracao_netcdf.novo (ficha)")
    except Exception as e:                       # o núcleo recusou a tabela
        return Conferencia(False, "geracao", [f"o gerador falhou: {type(e).__name__}: {e}"],
                           avisos, linhas=len(tabela))
    arquivos_nc = [r["arquivo"] for r in rels]
    if not arquivos_nc:
        return Conferencia(False, "geracao", ["nenhum dia com dados para gravar"], avisos)
    erros_val = []
    for a in arquivos_nc:
        res = validar(a, esquema)
        erros_val += [f"{Path(a).name}: {p.mensagem}" for p in res.erros]
    if erros_val:
        return Conferencia(False, "validador", erros_val[:10], avisos, arquivos_nc, linhas=len(tabela))
    if pontos:
        falhas, desl = conferir_controle(arquivos_nc, pontos)
        if falhas:
            return Conferencia(False, "controle", falhas, avisos, arquivos_nc, desl, len(tabela))
    else:
        avisos.append("sem pontos de controle: fuso e início/fim do intervalo não foram "
                      "conferidos nos dados (vêm da ficha)")
        if tabela.attrs.get("dia_ou_mes"):
            t = ficha["leitura"]["tempo"]
            avisos.append("o dia e o mês podem estar trocados: os dados leem dos dois jeitos com o formato "
                          f"{(t.get('base') or t)['formato']!r}; confira uma data conhecida")
    return Conferencia(True, "ok", [], avisos, arquivos_nc, linhas=len(tabela))


def conferir_e_ajustar(ficha: dict, arquivos: list[Path], rec: F.Receita, esquema: Esquema,
                       const: dict, saida: Path, pontos: list | None = None,
                       max_ajustes: int = 2, log=print) -> tuple[dict, Conferencia, list[str]]:
    """Confere; se os pontos de controle mostram um deslocamento de fuso ou de
    início/fim, ou o dia trocado com o mês, corrige a ficha e confere de novo."""
    ajustes: list[str] = []
    res = conferir(ficha, arquivos, rec, esquema, const, saida, pontos)
    passo = float(F.constantes(ficha, const).get("integration_time", 60))
    if not res.ok and res.etapa == "controle" and res.deslocamento is None:
        # nenhum valor esperado por perto: com dias até 12, trocar dia e mês passa na prévia
        trocada = trocar_dia_e_mes(ficha)
        if trocada is not None:
            outra = conferir(trocada, arquivos, rec, esquema, const, saida, pontos)
            if outra.ok or outra.deslocamento is not None:
                t = trocada["leitura"]["tempo"]
                ajustes.append("ajuste pelos pontos de controle: dia e mês estavam trocados (formato "
                               f"{(t.get('base') or t)['formato']!r})")
                log(ajustes[-1])
                ficha, res = trocada, outra
                max_ajustes += 1
            else:                              # não era isso: os NetCDFs voltam a ser os da ficha
                res = conferir(ficha, arquivos, rec, esquema, const, saida, pontos)
    while not res.ok and res.etapa == "controle" and res.deslocamento is not None \
            and len(ajustes) < max_ajustes:
        nova, motivo = corrigir_tempo(ficha, res.deslocamento, passo)
        if nova is None:
            res.problemas.append(motivo)
            break
        ajustes.append(f"ajuste pelos pontos de controle: {motivo}")
        log(ajustes[-1])
        ficha = nova
        res = conferir(ficha, arquivos, rec, esquema, const, saida, pontos)
    return ficha, res, ajustes
