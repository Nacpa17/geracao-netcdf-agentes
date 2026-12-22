"""Mede a correção da ficha pela física em formatos aleatórios de arquivo, sem modelo.

Os formatos saem do gerador de treino (`geracao_netcdf.treino`), cada um com a ficha certa por
construção. Para cada arquivo: a ficha dos detectores e, se ela é reprovada, a correção
(`geracao_netcdf.reparo`). O fuso e a marca do intervalo entram certos, porque só a descrição
os diz; mede-se o resto: estrutura, data e hora, colunas.

    python scripts/avaliar_reparo.py --n 300 --semente 1
    python scripts/avaliar_reparo.py --n 300 --semente 1 --estragos   # códigos de ausente, linha
                                          # cortada, cabeçalho repetido no meio, arquivo vazio junto

"certo" é a tabela igual à que gerou o arquivo: horários, contagens e duração do intervalo. Um
erro "com aviso" é o dia trocado com o mês num arquivo que lê dos dois jeitos, e o relatório avisa.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections import Counter
from copy import deepcopy
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from geracao_netcdf import conferencia as C, deteccao as D, ficha as F, reparo as R, treino as T  # noqa: E402

CODIGOS = ["-9999", "-999", "NAN", "", "-99,9"]


def estragar(arq: Path, certa: dict, df, rng) -> tuple[list[Path], list, list[str]]:
    """O que o campo faz com o arquivo. Devolve os arquivos, os minutos sem medição e o que mudou."""
    L = certa["leitura"]
    cod, sep, comentario = L["codificacao"], F.SEPARADORES[L["separador"]], L.get("comentario")
    try:
        linhas = arq.read_bytes().decode(cod).splitlines()
    except UnicodeDecodeError:
        cod = "latin-1"
        linhas = arq.read_bytes().decode(cod).splitlines()
    uteis = [j for j, x in enumerate(linhas) if x.strip() and not (comentario and x.lstrip().startswith(comentario))]
    dados = uteis[F._primeira_de_dados(L):]
    i_nomes = L["linha_dos_nomes"]
    nomes = L["nomes"] if i_nomes is None else F.nomes_da_linha(linhas[uteis[i_nomes]], sep)
    do_tempo = {nomes.index(F._achar(c, nomes)) for c in L["tempo"]["colunas"]}
    feito, ausentes, arquivos = [], [], [arq]
    if rng.random() < 0.5 and sep != r"\s+" and '"' not in linhas[dados[0]]:
        codigo = str(rng.choice(CODIGOS))
        codigo = codigo.replace(",", ".") if L["decimal"] == "." else codigo
        for k in rng.choice(len(dados) - 5, 6, replace=False) + 2:
            campos = linhas[dados[k]].split(sep)
            linhas[dados[k]] = sep.join(x if j in do_tempo else codigo for j, x in enumerate(campos))
            ausentes.append(df.index[k])
        feito.append(f"ausente {codigo!r}")
    if rng.random() < 0.4:
        linhas[dados[-1]] = linhas[dados[-1]][:len(linhas[dados[-1]]) // 2]
        feito.append("última linha cortada")
    if rng.random() < 0.3 and i_nomes is not None:
        linhas.insert(dados[len(dados) // 2], linhas[uteis[i_nomes]])
        feito.append("cabeçalho repetido")
    arq.write_bytes("\n".join(linhas).encode(cod))
    if rng.random() < 0.3:
        vazio = arq.with_name("0" + arq.name)
        vazio.write_text("", encoding="utf-8")
        arquivos.insert(0, vazio)
        feito.append("arquivo vazio junto")
    return arquivos, ausentes, feito


def erro(ficha: dict, arquivos: list[Path], df, rec, const, ausentes: list, estragos: bool) -> str:
    """"" se a leitura dá a tabela que gerou o arquivo; senão, o que está errado."""
    try:
        t = F.ler(ficha, arquivos, rec, const)
    except F.FichaInvalida as e:
        return f"não lê: {e.problemas[0][:120]}"
    if len(t) < len(df) - (1 if estragos else 0):
        return f"faltam {len(df) - len(t)} minutos"
    if not t.index.isin(df.index).all():
        return "horários errados"
    a = t[~t.index.duplicated(keep=False)]
    b = df[~df.index.duplicated(keep=False)]
    a = a[a.index.isin(b.index)]
    b = b.loc[a.index]
    sem = np.isin(a.index, ausentes)
    ca, cb = a[T.CONTAGENS].to_numpy(float), b[T.CONTAGENS].to_numpy(float)
    if not np.isnan(ca[sem]).all():
        return "código de ausente virou medida"
    if not (ca[~sem] == cb[~sem]).all():
        return "contagens erradas"
    if not (a["Interval"].to_numpy(float)[~sem] == b["Interval"].to_numpy(float)[~sem]).all():
        return "duração do intervalo errada"
    return ""


def avaliar(n: int, semente: int, minutos: int, estragos: bool, log=print) -> dict:
    rng = np.random.default_rng(semente)
    const = T.constantes_rd80()
    rec = F.receita("rd80", const)
    c: Counter = Counter()
    falhas = []
    inicio = time.time()
    with tempfile.TemporaryDirectory(prefix="reparo_") as tmp:
        i = 0
        while c["formatos"] < n:
            pasta = Path(tmp) / f"f{i}"
            pasta.mkdir()
            i += 1
            df = T._tabela(rng, minutos)
            fmt = T.formato(rng)
            arq, certa, _ = T.escrever(df, pasta, fmt)
            if not T.confere(certa, arq, df, rec, const):
                continue
            c["formatos"] += 1
            arquivos, ausentes, feito = estragar(arq, certa, df, rng) if estragos else ([arq], [], [])
            c["com estrago"] += bool(feito)
            tempo = certa["leitura"]["tempo"]

            def certo_e_aviso(ficha, arquivos=arquivos, df=df, ausentes=ausentes, tempo=tempo) -> tuple[str, bool]:
                g = deepcopy(ficha)
                g["leitura"]["tempo"].update(fuso=tempo["fuso"], marca=tempo["marca"])
                try:
                    aviso = C.dia_ou_mes(ficha, F.ler(ficha, arquivos, rec, const))
                except F.FichaInvalida:
                    aviso = False
                return erro(g, arquivos, df, rec, const, ausentes, estragos), aviso

            proposta, _ = D.propor_ficha(arquivos, rec)
            reprovada, _, _ = C.conferir_leitura(proposta, arquivos, rec, const)
            if reprovada is None:
                e, aviso = certo_e_aviso(proposta)
                chave = "certos" if not e else "errados com aviso" if aviso else "errados sem aviso"
                c[f"detectores: {chave}"] += 1
                c[f"com a correção: {chave}"] += 1
            else:
                c["detectores: reprovados"] += 1
                achada = R.reparar(proposta, arquivos, rec, const)
                e, aviso = certo_e_aviso(achada[0]) if achada else (f"reprovado na {reprovada.etapa}", False)
                chave = "reprovados" if not achada else "certos" if not e else \
                    "errados com aviso" if aviso else "errados sem aviso"
                c[f"com a correção: {chave}"] += 1
            if e:
                falhas.append({"formato": i - 1, "erro": e, "aviso": aviso, "estragos": feito,
                               **{k: fmt[k] for k in ("nome_sep", "data", "hora", "sem_cabecalho", "decimal")}})
    r = {"semente": semente, "minutos_por_arquivo": minutos, "estragos": estragos, **dict(sorted(c.items())),
         "segundos": round(time.time() - inicio, 1), "falhas": falhas}
    log(json.dumps({k: v for k, v in r.items() if k != "falhas"}, ensure_ascii=False))
    for f in falhas[:10]:
        log("  " + json.dumps(f, ensure_ascii=False))
    return r


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=300, help="formatos aleatórios (padrão: 300)")
    ap.add_argument("--semente", type=int, default=1)
    ap.add_argument("--minutos", type=int, default=720, help="minutos por arquivo (padrão: 720)")
    ap.add_argument("--estragos", action="store_true", help="estraga os arquivos como acontece no campo")
    ap.add_argument("--saida", help="grava o resultado em JSON")
    a = ap.parse_args(argv)
    r = avaliar(a.n, a.semente, a.minutos, a.estragos)
    if a.saida:
        Path(a.saida).parent.mkdir(parents=True, exist_ok=True)
        Path(a.saida).write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
