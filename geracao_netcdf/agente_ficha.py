"""Agente da ficha: o modelo confere e corrige a ficha proposta pelos detectores.

    arquivos ──> detectores ──> ficha proposta (+ notas do que ficou suposto)
                                     │
    descrição da pessoa ──> modelo de linguagem (só JSON, nada de código)
                                     │
                         ficha ──> conferência (leitura, prévia, coerência física,
                                     │          validador, pontos de controle)
                     falhou? retorno preciso ao modelo; deslocamento de tempo nos
                     pontos de controle? a própria conferência ajusta fuso e início/fim
                                     │
                         ficha aprovada + NetCDFs + relatório

Sem modelo (`cliente=None`), fica a ficha dos detectores, conferida do mesmo jeito.
Nenhum código escrito por modelo é executado.
"""
from __future__ import annotations

import json
import re
import time
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from geracao_netcdf import conferencia as C
from geracao_netcdf import deteccao as D
from geracao_netcdf import ficha as F
from geracao_netcdf.agente import amostra_de_arquivo
from geracao_netcdf.esquema import Esquema
from geracao_netcdf.llm import ClienteLLM

CAMPOS = """\
- separador: "\\t", ";", ",", "|", " " ou "espacos"
- decimal: "." ou ","
- comentario: texto que inicia as linhas de comentário (ex.: "#") ou null
- linha_dos_nomes: posição da linha com os nomes das colunas, contando só as linhas que não são comentário (0 = a primeira)
- linhas_depois_dos_nomes: quantas linhas pular depois dos nomes (ex.: 1 para uma linha de unidades)
- tempo.colunas: a coluna de data e hora, ou as duas (data e hora), com os nomes exatos do arquivo
- tempo.formato: formato do strftime da data e hora juntas por um espaço (ex.: "%d/%m/%Y %H:%M"), "ISO8601" ou "unix" (segundos desde 1970 em UTC)
- tempo.fuso: "UTC" ou o fuso em que o relógio estava, como nome da IANA (ex.: "America/Manaus")
- tempo.marca: "inicio" se o horário marca o começo do intervalo de integração, "fim" se marca o fim
- colunas: para cada coluna do aparelho, o nome exato dela no arquivo; "contagens" aceita um intervalo como "n01..n20\""""


@dataclass
class TentativaFicha:
    n: int
    etapa: str
    problemas: list[str]
    duracao_llm_s: float = 0.0
    ajustes: list[str] = field(default_factory=list)


@dataclass
class ResultadoFicha:
    sucesso: bool
    iteracoes: int
    etapa_final: str
    ficha: dict
    arquivos_finais: list[str]
    tentativas: list[TentativaFicha]
    notas_detectores: list[str]
    avisos: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def montar_pedido(descricao: str, arquivos: list[Path], rec: F.Receita, proposta: dict,
                  notas: list[str]) -> str:
    return "\n".join([
        "Você vai conferir a FICHA DE LEITURA dos arquivos de um aparelho. Não escreva código: "
        "responda só com a ficha em JSON.",
        "", "## Aparelho", rec.descricao,
        "", "## Descrição dos arquivos (de quem conhece o aparelho)", descricao or "(sem descrição)",
        "", "## Amostra", amostra_de_arquivo(Path(arquivos[0])),
        "", "## Ficha proposta pelos detectores automáticos",
        "```json", json.dumps(proposta, ensure_ascii=False, indent=2), "```",
        "O que os detectores não tinham como saber pelo arquivo:",
        *([f"- {n}" for n in notas] or ["- (nada)"]),
        "", "## Campos da ficha", CAMPOS,
        "", "## O que fazer",
        "Confira cada campo contra a descrição e a amostra. Corrija o que estiver errado; o fuso e "
        "o início ou fim do intervalo, em geral, só a descrição diz. Se a descrição diz que o "
        "relógio estava em hora local, use o fuso da IANA dessa hora local. "
        "Responda com a ficha COMPLETA num único bloco ```json, sem comentários dentro do JSON.",
    ])


def montar_retorno(conf: C.Conferencia) -> str:
    return "\n".join([
        f"A ficha não passou na conferência (etapa: {conf.etapa}).",
        *[f"- {p}" for p in conf.problemas[:12]],
        "", "Corrija a ficha e responda de novo com ela COMPLETA num único bloco ```json."])


def extrair_json(texto: str) -> dict | None:
    blocos = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", texto, re.S)
    candidatos = blocos or []
    if not candidatos:                                # o primeiro {...} balanceado
        i = texto.find("{")
        while i != -1:
            nivel = 0
            for j in range(i, len(texto)):
                nivel += {"{": 1, "}": -1}.get(texto[j], 0)
                if nivel == 0:
                    candidatos.append(texto[i:j + 1])
                    break
            i = texto.find("{", i + 1) if not candidatos else -1
    for c in candidatos:
        try:
            obj = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def mesclar(base: dict, nova: dict) -> dict:
    """A resposta do modelo por cima da proposta: um campo que ele não mandou fica como
    estava (modelo pequeno às vezes devolve só o que mudou)."""
    if "leitura" not in nova and any(k in nova for k in ("separador", "tempo", "colunas")):
        nova = {"leitura": nova}                 # o modelo mandou só a parte de leitura
    return _mesclar_dict(base, nova)


def _mesclar_dict(base: dict, nova: dict) -> dict:
    out = deepcopy(base)
    for k, v in nova.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _mesclar_dict(out[k], v)    # null numa coluna tira o mapeamento
        else:
            out[k] = deepcopy(v)
    return out


def rodar(arquivos: list[Path], rec: F.Receita, esquema: Esquema, const: dict, pasta: Path,
          descricao: str = "", cliente: ClienteLLM | None = None, pontos: list | None = None,
          max_iteracoes: int = 3, log=print) -> ResultadoFicha:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    arquivos = [Path(a) for a in arquivos]
    proposta, notas = D.propor_ficha(arquivos, rec)
    F.salvar(proposta, pasta / "ficha_proposta.json")
    (pasta / "notas_detectores.txt").write_text("\n".join(notas) + "\n", encoding="utf-8")
    tentativas: list[TentativaFicha] = []
    ficha, conf = proposta, None
    mensagens: list[dict] = []
    for n in range(1, (max_iteracoes if cliente else 1) + 1):
        dur = 0.0
        if cliente is not None:
            if n == 1:
                mensagens = [{"role": "user",
                              "content": montar_pedido(descricao, arquivos, rec, proposta, notas)}]
                (pasta / "pedido.md").write_text(mensagens[0]["content"], encoding="utf-8")
            t0 = time.time()
            resposta = cliente.conversar(mensagens)
            dur = time.time() - t0
            (pasta / f"resposta_{n}.md").write_text(resposta, encoding="utf-8")
            mensagens.append({"role": "assistant", "content": resposta})
            obj = extrair_json(resposta)
            if obj is None:
                problema = ("não achei a ficha em JSON na resposta; responda com a ficha "
                            "completa num único bloco ```json")
                tentativas.append(TentativaFicha(n, "json", [problema], dur))
                log(f"[ficha] tentativa {n}: resposta sem JSON")
                mensagens.append({"role": "user", "content": problema})
                continue
            ficha = mesclar(ficha, obj)
            ficha["aparelho"] = rec.nome
        F.salvar(ficha, pasta / f"ficha_{n}.json")
        ficha, conf, ajustes = C.conferir_e_ajustar(ficha, arquivos, rec, esquema, const,
                                                    pasta / "saida", pontos, log=log)
        tentativas.append(TentativaFicha(n, conf.etapa, conf.problemas, dur, ajustes))
        log(f"[ficha] tentativa {n}: {conf.etapa}" + (f" ({len(conf.problemas)} problema(s))"
                                                      if conf.problemas else ""))
        if conf.ok:
            break
        retorno = montar_retorno(conf)
        (pasta / f"retorno_{n}.md").write_text(retorno, encoding="utf-8")
        if cliente is not None:
            mensagens = [mensagens[0], mensagens[-1], {"role": "user", "content": retorno}]
    F.salvar(ficha, pasta / "ficha.json")
    res = ResultadoFicha(
        sucesso=bool(conf and conf.ok), iteracoes=len(tentativas),
        etapa_final=tentativas[-1].etapa if tentativas else "nenhuma", ficha=ficha,
        arquivos_finais=list(conf.arquivos) if conf else [], tentativas=tentativas,
        notas_detectores=notas, avisos=list(conf.avisos) if conf else [])
    (pasta / "relatorio.json").write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2,
                                                     default=str), encoding="utf-8")
    return res
