"""Do NetCDF ao arquivo bruto e à URL de origem, conferindo cada passo.

    atto-campina --rastrear netcdf_atto/rd80/attrd80CA.b1.20261207.000000.nc

1. lê no NetCDF o SHA-256 de cada bruto (atributo input_sha256);
2. acha cada um no manifesto da coleta: a URL, a data no servidor e quando foi baixado;
3. confere se a cópia local ainda é a mesma;
4. gera o NetCDF de novo, dos mesmos brutos e com as mesmas decisões das pessoas (atributo
   quality_decisions), e compara variável por variável.

Se tudo confere, o número que está no NetCDF pode ser refeito por qualquer pessoa, a partir
dos arquivos do FTP.
"""
from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import coleta as C, decisoes as DE
from geracao_netcdf.aparelhos import caminho_do_aparelho, listar as listar_aparelhos
from geracao_netcdf.esquema import carregar_esquema
from geracao_netcdf.utils import abrir_nc


@dataclass
class Bruto:
    nome: str
    sha256: str
    situacao: str = "sem registro"        # confere | mudou | sem cópia | sem registro
    registro: dict = field(default_factory=dict)
    local: Path | None = None


@dataclass
class Rastro:
    arquivo: Path
    aparelho: str | None
    dia: pd.Timestamp
    atributos: dict
    brutos: list[Bruto]
    refeito: str = ""                      # "igual", as variáveis diferentes ou por que não deu
    igual: bool | None = None

    @property
    def completo(self) -> bool:
        return bool(self.brutos) and all(b.situacao == "confere" for b in self.brutos)

    @property
    def ok(self) -> bool:
        return self.completo and self.igual is True


def _aparelho_do_datastream(datastream: str) -> str | None:
    for nome in listar_aparelhos():
        p = caminho_do_aparelho(nome) / "netCDF_info.json"
        if p.exists() and carregar_esquema(p).datastream == datastream:
            return nome
    return None


def rastrear(arquivo: str | Path, dados: str | Path, refazer: bool = True) -> Rastro:
    arquivo = Path(arquivo)
    with abrir_nc(arquivo) as nc:
        atributos = {k: nc.getncattr(k) for k in nc.ncattrs()}
        dia = pd.Timestamp(int(nc["base_time"][...]), unit="s").normalize()
    try:
        shas = json.loads(atributos.get("input_sha256", "{}"))
    except json.JSONDecodeError:
        shas = {}
    espelho = C.Espelho(dados)
    por_sha: dict[str, dict] = {}
    for r in espelho.registros():
        por_sha[r["sha256"]] = r
    brutos = []
    for nome, sha in shas.items():
        b = Bruto(nome, sha)
        r = por_sha.get(sha)
        if r:
            b.registro, b.local = r, espelho.raiz / r["arquivo"]
            b.situacao = "sem cópia" if not b.local.exists() else \
                "confere" if espelho.sha(b.local) == sha else "mudou"
        brutos.append(b)
    rastro = Rastro(arquivo, _aparelho_do_datastream(str(atributos.get("datastream", ""))), dia, atributos,
                    brutos)
    if refazer:
        _refazer(rastro, espelho)
    return rastro


def _refazer(r: Rastro, espelho: C.Espelho) -> None:
    """Gera de novo, dos mesmos brutos, e compara os valores de todas as variáveis."""
    from geracao_netcdf.atto import processar_dia
    if r.aparelho is None:
        r.refeito = f"não sei de que aparelho é o datastream {r.atributos.get('datastream')!r}"
        return
    if not r.completo:
        r.refeito = "faltam brutos iguais aos que geraram o arquivo"
        return
    origem = [b.local for b in r.brutos]
    leitura = []
    for p in origem:                       # um bloco do Parsivel² é lido pelos dias recortados dele
        if r.aparelho == "parsivel2" and p.parent.name == "Parsivel":
            recortes = C.recortar_bloco(p, [r.dia, r.dia + pd.Timedelta(1, unit="D")], espelho)
            leitura += [x for x, _ in recortes.values()]
        else:
            leitura.append(p)
    with abrir_nc(r.arquivo) as nc:            # só o esquema da proposta tem esta variável
        proposta = r.aparelho == "rd80" and "calibration_period" in nc.variables
    pasta = r.arquivo.resolve().parent
    saida = (pasta.parent if pasta.name == "reprovados" else pasta).parent
    with tempfile.TemporaryDirectory() as tmp:
        registro, _ = processar_dia(r.aparelho, r.dia, C.Brutos(origem, leitura), Path(tmp), None,
                                    "atto-campina --rastrear", proposta, DE.aceitas(saida, r.aparelho))
        achados = list(Path(tmp).rglob("*.nc"))
        if not achados or not registro["passos_com_dado"]:
            r.refeito = "os brutos não geraram o arquivo de novo"
            r.igual = False
            return
        diferentes, n = _comparar(r.arquivo, achados[0])
        with abrir_nc(achados[0]) as nc:
            decidido = getattr(nc, "quality_decisions", DE.NENHUMA)
    r.igual = not diferentes
    r.refeito = (f"idêntico nas {n} variáveis" if r.igual else
                 f"diferente em {len(diferentes)} de {n} variáveis: {', '.join(diferentes[:6])}")
    if decidido != r.atributos.get("quality_decisions", DE.NENHUMA):
        r.refeito += (f"; as decisões que o arquivo cita não são as que estão em {saida / 'validacao'} "
                      "(atto-campina --aplicar-decisoes refaz as marcas)")


def _comparar(a: Path, b: Path) -> tuple[list[str], int]:
    with abrir_nc(a) as x, abrir_nc(b) as y:
        x.set_auto_mask(False)
        y.set_auto_mask(False)
        nomes = sorted(set(x.variables) | set(y.variables))
        diferentes = []
        for n in nomes:
            if n not in x.variables or n not in y.variables:
                diferentes.append(n)
                continue
            u, v = np.asarray(x[n][...]), np.asarray(y[n][...])
            if u.shape != v.shape or not np.array_equal(u, v, equal_nan=u.dtype.kind == "f"):
                diferentes.append(n)
    return diferentes, len(nomes)


SINAL = {"confere": "ok", "mudou": "MUDOU", "sem cópia": "SEM CÓPIA", "sem registro": "SEM REGISTRO"}


def texto(r: Rastro) -> str:
    a = r.atributos
    linhas = [f"{r.arquivo.name}", f"  aparelho: {r.aparelho or '?'}; dia: {r.dia:%d/%m/%Y} (UTC)",
              f"  gerado: {a.get('history', '?')}", f"  comando: {a.get('command_line', '?')}", "",
              f"  {len(r.brutos)} arquivo(s) bruto(s):"]
    for b in r.brutos:
        linhas.append(f"  [{SINAL[b.situacao]}] {b.nome}  sha256 {b.sha256[:16]}…")
        if b.registro:
            linhas.append(f"       {b.registro['url']}")
            data = b.registro.get("modificado_no_servidor") or b.registro.get("last_modified") or "?"
            linhas.append(f"       no servidor em {data}; baixado em {b.registro['baixado_em']}")
    if not r.brutos:
        linhas.append("  o arquivo não traz input_sha256: não foi gerado por esta ferramenta?")
    linhas.append("")
    if r.refeito:
        linhas.append(f"  gerado de novo dos mesmos brutos: {r.refeito}")
    linhas.append("  CONFERE: do NetCDF ao FTP, cada passo bate." if r.ok else
                  "  NÃO CONFERE: veja acima o que falta ou mudou.")
    return "\n".join(linhas)
