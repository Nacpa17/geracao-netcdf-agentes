"""O que uma coluna diz da outra: contas entre colunas, para saber o que cada uma é.

Um arquivo de logger quase sempre traz a mesma informação duas vezes. O atraso total é a soma do seco com o
úmido; a massa no filtro cresce com a concentração vezes a vazão; o relógio aparece também em segundos.
Quando a conta fecha, as colunas e as unidades estão certas, com ou sem nome no cabeçalho. Quando não fecha,
alguma está trocada, e isso as faixas válidas nem sempre pegam.

Duas coisas aqui:

- `conferir`: as contas que a ficha da física declara em `conferencias`, em todas as linhas:

      {"nome": "a massa cresce com a concentração e a vazão",
       "a": "variacao({massa})", "b": "{bc} * {vazao} / 1000 * dt / 3600",
       "tolerancia": 0.02, "fracao_min": 0.9, "quando": ["variacao({massa}) >= 0", "dt < 400"]}

- `relacoes`: procura sozinho iguais, somas, proporcionais, acumulados e relógios entre as colunas de um
  arquivo desconhecido, e diz em palavras o que achou.

As expressões não são código: só números, colunas entre chaves, + - * / **, comparações e as funções de
FUNCOES. Qualquer outra coisa é recusada antes de olhar o dado.
"""
from __future__ import annotations

import ast
import re

import numpy as np
import pandas as pd

_COLUNA = re.compile(r"\{([^{}]+)\}")
FUNCOES = {"abs": np.abs, "exp": np.exp, "log": np.log, "raiz": np.sqrt, "minimo": np.minimum, "maximo": np.maximum,
           "variacao": lambda x: np.r_[np.nan, np.diff(np.asarray(x, dtype=float))]}
_CONTAS = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide, ast.Pow: np.power}
_COMPARA = {ast.Lt: np.less, ast.LtE: np.less_equal, ast.Gt: np.greater, ast.GtE: np.greater_equal, ast.Eq: np.equal}
# `dt`: segundos desde a linha anterior; `tempo`: segundos desde 1970 no horário da linha, como está no arquivo
RELOGIO = ("dt", "tempo")


class ExpressaoInvalida(ValueError):
    pass


def colunas(expressao: str) -> list[str]:
    return list(dict.fromkeys(_COLUNA.findall(str(expressao))))


def analisar(expressao: str) -> tuple[ast.expr, list[str]]:
    """Confere a expressão sem executar nada. Devolve a árvore, com as colunas trocadas por _0, _1..."""
    if not isinstance(expressao, str) or not expressao.strip():
        raise ExpressaoInvalida("expressão vazia")
    nomes = colunas(expressao)
    try:
        arvore = ast.parse(_COLUNA.sub(lambda m: f"_{nomes.index(m.group(1))}", expressao), mode="eval").body
    except SyntaxError as e:
        raise ExpressaoInvalida(f"{expressao!r} não é uma conta ({e.msg}); as colunas vão entre chaves, como {{ZTD}}") from None
    livres = {f"_{i}" for i in range(len(nomes))} | set(RELOGIO)

    def ver(no) -> None:
        if isinstance(no, ast.BinOp) and type(no.op) in _CONTAS:
            ver(no.left)
            ver(no.right)
        elif isinstance(no, ast.UnaryOp) and isinstance(no.op, (ast.USub, ast.UAdd)):
            ver(no.operand)
        elif isinstance(no, ast.Compare) and len(no.ops) == 1 and type(no.ops[0]) in _COMPARA:
            ver(no.left)
            ver(no.comparators[0])
        elif isinstance(no, ast.Call) and isinstance(no.func, ast.Name) and no.func.id in FUNCOES and not no.keywords and no.args:
            for a in no.args:
                ver(a)
        elif isinstance(no, ast.Constant) and isinstance(no.value, (int, float)) and not isinstance(no.value, bool):
            pass
        elif isinstance(no, ast.Name) and no.id in livres:
            pass
        else:
            trecho = ast.unparse(no) if hasattr(ast, "unparse") else type(no).__name__
            raise ExpressaoInvalida(f"{expressao!r}: {trecho!r} não é permitido; use números, colunas entre chaves, + - * / **, "
                                    f"{', '.join(sorted(FUNCOES))}, {' e '.join(RELOGIO)}")
    ver(arvore)
    return arvore, nomes


def _relogio(indice: pd.DatetimeIndex) -> dict[str, np.ndarray]:
    t = (pd.DatetimeIndex(indice) - pd.Timestamp(0)).total_seconds().to_numpy(dtype=float)
    return {"dt": np.r_[np.nan, np.diff(t)], "tempo": t}


def avaliar(expressao: str, tabela: pd.DataFrame) -> np.ndarray:
    """O valor da expressão em cada linha. A tabela tem o horário no índice."""
    arvore, nomes = analisar(expressao)
    faltam = [n for n in nomes if n not in tabela]
    if faltam:
        raise ExpressaoInvalida(f"{expressao!r}: a coluna {faltam[0]!r} não existe")
    valores = {f"_{i}": tabela[n].to_numpy(dtype=float) for i, n in enumerate(nomes)}
    if isinstance(tabela.index, pd.DatetimeIndex):
        valores |= _relogio(tabela.index)

    def conta(no):
        if isinstance(no, ast.BinOp):
            return _CONTAS[type(no.op)](conta(no.left), conta(no.right))
        if isinstance(no, ast.UnaryOp):
            return -conta(no.operand) if isinstance(no.op, ast.USub) else conta(no.operand)
        if isinstance(no, ast.Compare):
            return _COMPARA[type(no.ops[0])](conta(no.left), conta(no.comparators[0]))
        if isinstance(no, ast.Call):
            return FUNCOES[no.func.id](*[conta(a) for a in no.args])
        if isinstance(no, ast.Constant):
            return float(no.value)
        return valores[no.id]
    with np.errstate(all="ignore"):
        return np.broadcast_to(np.asarray(conta(arvore)), (len(tabela),)).copy()


def _condicoes(c: dict) -> list[str]:
    q = c.get("quando") or []
    return [q] if isinstance(q, str) else list(q)


def usadas(conferencias) -> list[str]:
    """As colunas que as conferências usam."""
    return list(dict.fromkeys(x for c in conferencias or [] for conta in (c["a"], c["b"], *_condicoes(c)) for x in colunas(conta)))


def problemas(conferencias) -> list[str]:
    """O que está errado na escrita das conferências, para a ficha ser recusada antes de ler dado."""
    if not isinstance(conferencias, list):
        return ["'conferencias' deve ser uma lista"]
    p = []
    for i, c in enumerate(conferencias):
        nome = c.get("nome", f"conferência {i + 1}") if isinstance(c, dict) else f"conferência {i + 1}"
        if not isinstance(c, dict) or not c.get("a") or not c.get("b"):
            p.append(f"{nome}: precisa de 'a' e 'b', as duas contas que devem dar o mesmo valor")
            continue
        for conta in (c["a"], c["b"], *_condicoes(c)):
            try:
                analisar(conta)
            except ExpressaoInvalida as e:
                p.append(f"{nome}: {e}")
        if not any(isinstance(c.get(k), (int, float)) for k in ("tolerancia", "tolerancia_rel")):
            p.append(f"{nome}: diga a 'tolerancia' (na unidade da conta) ou a 'tolerancia_rel' (fração)")
    return p


def conferir(conferencias: list[dict], tabela: pd.DataFrame) -> list[dict]:
    """Cada conta em todas as linhas: em que fração delas `a` e `b` batem dentro da tolerância."""
    fora = []
    for c in conferencias or []:
        a, b = avaliar(c["a"], tabela), avaliar(c["b"], tabela)
        vale = np.isfinite(a) & np.isfinite(b)
        for condicao in _condicoes(c):
            vale &= np.nan_to_num(avaliar(condicao, tabela)).astype(bool)
        folga = float(c.get("tolerancia", 0.0)) + float(c.get("tolerancia_rel", 0.0)) * np.abs(b)
        bate = np.abs(a - b) <= folga + 1e-9
        n = int(vale.sum())
        fracao = float(bate[vale].mean()) if n else None
        fora.append({"nome": c.get("nome") or f"{c['a']} = {c['b']}", "linhas": n, "fracao": fracao,
                     "diferenca_mediana": float(np.median(np.abs(a - b)[vale])) if n else None,
                     "ok": n > 0 and fracao >= float(c.get("fracao_min", 0.95))})
    return fora


# --------------------------------------------------------------------------
# procurar as relações sozinho
# --------------------------------------------------------------------------

EPOCAS = {"1970-01-01": "segundos desde 1970 (Unix)", "1980-01-06": "segundos desde 06/01/1980 (GPS)",
          "2000-01-01 12:00": "segundos desde 01/01/2000, 12 h (J2000)", "1904-01-01": "segundos desde 1904 (LabVIEW)"}


def _casas(x: np.ndarray) -> float:
    """O passo com que a coluna foi escrita: 0,01 numa coluna com duas casas. O zero não diz: 0.0000 e 0 são o mesmo número."""
    x = x[np.isfinite(x) & (x != 0)]
    if not len(x):
        return 1e-9
    x = x[:: max(1, len(x) // 400)]
    for casas in range(0, 9):
        if np.allclose(x, np.round(x, casas), rtol=0, atol=10.0**-casas * 1e-3):
            return 10.0**-casas
    return 1e-9


def relacoes(tabela: pd.DataFrame, max_colunas: int = 40) -> list[dict]:
    """As relações exatas entre as colunas numéricas. Cada uma: {tipo, colunas, texto}."""
    t = tabela.iloc[:: max(1, len(tabela) // 4000)] if len(tabela) > 4000 else tabela
    cols = [c for c in t.columns if pd.api.types.is_numeric_dtype(t[c]) and np.isfinite(t[c].to_numpy(float)).mean() > 0.5][:max_colunas]
    x = {c: t[c].to_numpy(float) for c in cols}
    varia = [c for c in cols if np.nanstd(x[c]) > 0]
    achadas: list[dict] = []
    explicadas: set[str] = set()

    def anota(tipo, quais, texto):
        achadas.append({"tipo": tipo, "colunas": list(quais), "texto": texto})
        explicadas.add(quais[0])

    if isinstance(t.index, pd.DatetimeIndex) and len(t) > 10:
        seg = _relogio(t.index)["tempo"]
        for c in varia:
            ok = np.isfinite(x[c])
            k, c0 = np.polyfit(seg[ok] - seg[0], x[c][ok], 1)
            if k > 0 and np.max(np.abs(x[c][ok] - (k * (seg[ok] - seg[0]) + c0))) / k < 2.0 and np.ptp(seg) > 100:
                anota("relogio", (c,), f"{c!r} cresce com o relógio: {k * 86400:.6g} por dia")
            for epoca, nome in EPOCAS.items():
                dif = x[c] - (t.index - pd.Timestamp(epoca)).total_seconds().to_numpy(float)
                if np.nanmax(np.abs(dif - np.nanmedian(dif))) < 60 and abs(np.nanmedian(dif)) < 60:
                    achadas = [r for r in achadas if r["colunas"] != [c]]
                    anota("relogio", (c,), f"{c!r} é o mesmo relógio, em {nome}")
                    break
    livres = [c for c in varia if c not in explicadas]
    for i, a in enumerate(livres):
        for b in livres[:i]:
            if a in explicadas or b in explicadas:
                continue
            ok = np.isfinite(x[a]) & np.isfinite(x[b])
            if ok.sum() < 20:
                continue
            u, v = x[a][ok], x[b][ok]
            passo = max(_casas(u), 1e-9)
            if np.max(np.abs(u - v)) <= passo * 1e-3:
                anota("igual", (a, b), f"{a!r} e {b!r} são a mesma coluna")
                continue
            if np.unique(v).size < 5 or np.unique(u).size < 5:
                continue
            k, c0 = np.polyfit(v, u, 1)
            resto = np.max(np.abs(u - (k * v + c0)))
            if resto <= max(passo, abs(k) * _casas(v)) * 1.01 and resto < 1e-3 * np.std(u):
                desloca = "" if abs(c0) <= passo + 1e-6 * np.max(np.abs(u)) else f" {'+' if c0 > 0 else '-'} {abs(c0):.6g}"
                anota("proporcional", (a, b), f"{a!r} = {k:.6g} x {b!r}{desloca}: a mesma grandeza em outra unidade")
    livres = [c for c in varia if c not in explicadas]
    for a in livres:
        achou = None
        for i, b in enumerate(livres):
            for c in livres[:i]:
                if a in (b, c) or achou:
                    continue
                r = x[a] - x[b] - x[c]
                folga = _casas(x[a]) / 2 + _casas(x[b]) / 2 + _casas(x[c]) / 2
                ok = np.isfinite(r)
                # a soma só diz algo se as duas parcelas mexem com o total
                mexe = min(np.nanstd(x[b]), np.nanstd(x[c])) > 3 * folga
                if ok.sum() >= 20 and mexe and np.mean(np.abs(r[ok]) <= folga * 1.01) > 0.99:
                    achou = (a, b, c)
        if achou:
            anota("soma", achou, f"{a!r} = {achou[1]!r} + {achou[2]!r} em todas as linhas")
    if isinstance(tabela.index, pd.DatetimeIndex) and len(tabela) > 50:
        achadas += _acumulados(tabela, [c for c in varia if c not in explicadas])
    return achadas


def _acumulados(tabela: pd.DataFrame, cols: list[str]) -> list[dict]:
    """Uma coluna que só sobe (e às vezes volta a zero) e cresce com outra, ou com o produto de duas."""
    dt = _relogio(tabela.index)["dt"]
    achadas = []
    # o acumulado costuma ter poucas casas para o que cresce em um passo: em blocos, o arredondamento some
    bloco = np.arange(len(tabela)) // (10 if len(tabela) >= 400 else 1)

    def em_blocos(v, vale):
        return np.bincount(bloco[vale], v[vale], minlength=bloco[-1] + 1)[np.bincount(bloco[vale], minlength=bloco[-1] + 1) > 0]
    cols = [c for c in cols if np.nanstd(tabela[c].to_numpy(float)) > 0]
    for a in cols:
        d = FUNCOES["variacao"](tabela[a].to_numpy(float))
        ok = np.isfinite(d) & (dt > 0) & (dt <= 1.5 * np.nanmedian(dt))
        if ok.sum() < 50 or np.mean(d[ok] >= -1e-9) < 0.97 or np.nanstd(d[ok]) == 0:
            continue
        ok &= d >= 0
        melhor = None
        candidatos = [(b,) for b in cols if b != a] + [(b, c) for i, b in enumerate(cols) for c in cols[:i] if a not in (b, c)]
        for quais in candidatos:
            y = dt / 3600 * np.prod([tabela[q].to_numpy(float) for q in quais], axis=0)
            q = ok & np.isfinite(y)
            if q.sum() < 50:
                continue
            db, yb = em_blocos(d, q), em_blocos(y, q)
            if len(db) < 20 or np.std(yb) == 0 or np.std(db) == 0 or np.mean(db > 0) < 0.5:
                continue
            r = float(np.corrcoef(db, yb)[0, 1])
            if r > 0.95 and (melhor is None or r > melhor[0] + 0.002):
                melhor = (r, quais, float(d[q].sum() / y[q].sum()))
        if melhor:
            r, quais, k = melhor
            produto = " x ".join(repr(q) for q in quais)
            achadas.append({"tipo": "acumulado", "colunas": [a, *quais],
                            "texto": f"{a!r} acumula {produto}: cresce {k:.4g} vezes o produto por hora (correlação {r:.2f})"})
    return achadas
