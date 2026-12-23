"""Agente da ficha: o modelo confere e corrige a ficha proposta pelos detectores.

    arquivos ──> detectores ──> ficha proposta (+ notas do que ficou suposto)
                                     │   a estrutura do arquivo, o relógio e a física a conferem
                                     │   e corrigem antes de o modelo a ver (`reparo`)
    descrição da pessoa ──> modelo de linguagem (só JSON, nada de código)
                                     │
                         ficha ──> conferência (leitura, prévia, coerência física,
                                     │          validador, pontos de controle)
                     falhou na leitura, na prévia ou na coerência? correção pela estrutura
                     do arquivo e pela física (`reparo`), sem gastar outra tentativa
                     deslocamento de tempo nos pontos de controle? a própria conferência
                     ajusta fuso e início/fim
                     ainda falhou? retorno preciso ao modelo
                                     │
                         ficha aprovada + NetCDFs + relatório

Sem modelo (`cliente=None`), fica a ficha dos detectores, conferida e corrigida do mesmo
jeito. Nenhum código escrito por modelo é executado.

Quatro proteções, ligadas no comando `novo` e desligadas no benchmark (que mede o modelo
sozinho; `--agente-completo` liga as três primeiras):

- `reparo`: a correção pela física, na proposta que o modelo recebe e na ficha que ele devolve;
  se nenhuma ficha do modelo passar, a ficha dos detectores com o fuso e a marca que ele leu;
- `ler_descricao`: o fuso, o início ou fim do intervalo e a ordem do dia e do mês que a
  descrição diz sem ambiguidade, lidos com regras (`descricao`): completam a proposta e, sem
  pontos de controle, valem mais que a leitura do modelo, com um aviso;
- `anti_repeticao`: ficha igual à de uma tentativa que falhou volta com o aviso, e o modelo
  passa a amostrar (0,7; na segunda repetição, 1,0);
- `seguir_sem_modelo`: modelo fora do ar não derruba o processo; o relatório avisa que a
  descrição não foi lida.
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
from geracao_netcdf import descricao as DE
from geracao_netcdf import deteccao as D
from geracao_netcdf import ficha as F
from geracao_netcdf import reparo as R
from geracao_netcdf.agente import amostra_de_arquivo, subir_temperatura
from geracao_netcdf.esquema import Esquema
from geracao_netcdf.llm import ClienteLLM, por_que_caiu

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
# só entra no pedido quando o arquivo tem um código desses: o modelo treinado não o conhece
CAMPOS_RAROS = {
    "faixa": "- tempo.faixa: true quando a coluna de tempo traz o início e o fim do intervalo; não mude",
    "base": "- tempo.base: onde está a parte da data que a linha não tem (o nome do arquivo ou o cabeçalho); não mude",
    "integracao_s": "- integracao_s: quantos segundos dura cada registro deste arquivo; não mude",
    "formato": "- formato: \"gotas\" é o dado cru do RD-80, que tem leitor próprio; não mude, só confira o fuso e a marca"}
CAMPO_AUSENTES = """\
- ausentes: os códigos com que o logger marca a falta de medição (ex.: ["-9999"]); tire da lista o que for valor de verdade"""


@dataclass
class TentativaFicha:
    n: int
    etapa: str
    problemas: list[str]
    duracao_llm_s: float = 0.0
    ajustes: list[str] = field(default_factory=list)
    corrigida_de: str = ""               # a etapa em que falhou antes da correção pela física
    repete: int | None = None            # tentativa anterior com a mesma ficha
    ficha_de: str = ""                   # modelo | detectores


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
    problemas: list[str] = field(default_factory=list)      # os da tentativa que ficou; vazio se passou

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def montar_pedido(descricao: str, arquivos: list[Path], rec: F.Receita, proposta: dict,
                  notas: list[str]) -> str:
    return "\n".join([
        "Você vai conferir a FICHA DE LEITURA dos arquivos de um aparelho. Não escreva código: "
        "responda só com a ficha em JSON.",
        "", "## Aparelho", rec.descricao,
        "", "## Descrição dos arquivos (de quem conhece o aparelho)", descricao or "(sem descrição)",
        "", "## Amostra", amostra_de_arquivo(D.arquivo_de_amostra(arquivos)),
        "", "## Ficha proposta pelos detectores automáticos",
        "```json", json.dumps(proposta, ensure_ascii=False, indent=2), "```",
        "O que os detectores não tinham como saber pelo arquivo:",
        *([f"- {n}" for n in notas] or ["- (nada)"]),
        "", "## Campos da ficha", CAMPOS,
        *([CAMPO_AUSENTES] if proposta.get("leitura", {}).get("ausentes") else []),
        *[texto for campo, texto in CAMPOS_RAROS.items()
          if campo in proposta.get("leitura", {}) or campo in (proposta.get("leitura", {}).get("tempo") or {})],
        "", "## O que fazer",
        "Confira cada campo contra a descrição e a amostra. Corrija o que estiver errado; o fuso e "
        "o início ou fim do intervalo, em geral, só a descrição diz. Se a descrição diz que o "
        "relógio estava em hora local, use o fuso da IANA dessa hora local. "
        "Responda com a ficha COMPLETA num único bloco ```json, sem comentários dentro do JSON.",
    ])


AVISO_REPETICAO = ("ATENÇÃO: esta ficha é igual à da tentativa {k}, que já tinha falhado. Repetir a mesma "
                   "resposta não resolve: leia o erro abaixo e mude o campo que o causa.\n\n")


def montar_retorno(conf: C.Conferencia, corrigida: dict | None = None) -> str:
    return "\n".join([
        f"A ficha não passou na conferência (etapa: {conf.etapa}).",
        *[f"- {p}" for p in conf.problemas[:12]],
        *(["", "A leitura já foi corrigida pela estrutura do arquivo e pela física do aparelho. Parta desta "
           "ficha e mude só o que ainda falha:", "```json", json.dumps(corrigida, ensure_ascii=False, indent=2),
           "```"] if corrigida else []),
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
          max_iteracoes: int = 3, log=print, reparo: bool = False, anti_repeticao: bool = False,
          seguir_sem_modelo: bool = False, ler_descricao: bool = False) -> ResultadoFicha:
    temperatura_original = getattr(cliente, "temperatura", None)
    try:
        return _laco(arquivos, rec, esquema, const, pasta, descricao, cliente, pontos, max_iteracoes, log,
                     reparo, anti_repeticao, seguir_sem_modelo, ler_descricao)
    finally:
        if hasattr(cliente, "temperatura"):           # o cliente é reaproveitado no benchmark
            cliente.temperatura = temperatura_original


def _laco(arquivos, rec, esquema, const, pasta, descricao, cliente, pontos, max_iteracoes, log,
          reparo, anti_repeticao, seguir_sem_modelo, ler_descricao) -> ResultadoFicha:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    arquivos = [Path(a) for a in arquivos]
    proposta, notas = D.propor_ficha(arquivos, rec)
    F.salvar(proposta, pasta / "ficha_proposta.json")
    dito = DE.ler(descricao) if ler_descricao else {}
    com_o_dito, notas_da_descricao = DE.aplicar(proposta, dito)
    crua = com_o_dito                                 # a dos detectores, sem correção
    if reparo:
        melhor = _melhorar(com_o_dito, arquivos, rec, const, dito.get("ordem"))
        if melhor:                                    # o arquivo mostra que a proposta lê errado, ou não lê
            com_o_dito, porque = melhor
            notas = [n for n in notas if n.startswith(("fuso:", "início ou fim"))] + porque
            F.salvar(com_o_dito, pasta / "ficha_proposta_corrigida.json")
    (pasta / "notas_detectores.txt").write_text("\n".join(notas) + "\n", encoding="utf-8")
    tentativas: list[TentativaFicha] = []
    vistas: dict[str, tuple] = {}                     # ficha -> (tentativa, resultado da conferência)
    ultima = [0]                                      # a tentativa que gravou os NetCDFs em saida/
    avisos_do_agente: list[str] = []

    def tentar(ficha: dict, dur: float, de: str) -> tuple[dict, C.Conferencia, TentativaFicha]:
        """Confere (e corrige pela física) e registra a tentativa."""
        n = len(tentativas) + 1
        F.salvar(ficha, pasta / f"ficha_{n}.json")
        chave = json.dumps(ficha, sort_keys=True, default=str)
        k, feita = vistas.get(chave, (None, None))
        if feita and (k == ultima[0] or not feita[1].arquivos):       # já se sabe no que dá
            final, conf, ajustes, corrigida_de = feita
        else:
            corrigida_de, ultima[0] = "", n
            final, conf, ajustes = C.conferir_e_ajustar(ficha, arquivos, rec, esquema, const,
                                                        pasta / "saida", pontos, log=log)
            achada = R.reparar(final, arquivos, rec, const, ordem=dito.get("ordem")) \
                if reparo and conf.etapa in ("leitura", "previa", "coerencia") else None
            if achada:
                corrigida_de, (nova, porque) = conf.etapa, achada
                final, conf, mais = C.conferir_e_ajustar(nova, arquivos, rec, esquema, const,
                                                         pasta / "saida", pontos, log=log)
                ajustes = [*ajustes, *porque, *mais]
                F.salvar(final, pasta / f"ficha_{n}_corrigida.json")
            vistas.setdefault(chave, (n, (final, conf, ajustes, corrigida_de)))
        t = TentativaFicha(n, conf.etapa, list(conf.problemas), dur, list(ajustes), corrigida_de, k, de)
        tentativas.append(t)
        log(f"[ficha] tentativa {n}: {conf.etapa}"
            + (f" ({len(conf.problemas)} problema(s))" if conf.problemas else "")
            + (f"; falhava na {corrigida_de} e foi corrigida pela física" if corrigida_de else "")
            + (f"; repete a {k}" if k else ""))
        return final, conf, t

    ficha, conf, lida = proposta, None, False
    if ler_descricao:                                 # o que a descrição já respondeu não é mais dúvida
        notas = [n for n in notas if not ("fuso" in dito and n.startswith("fuso:"))
                 and not ("marca" in dito and n.startswith("início ou fim"))] + notas_da_descricao
    if cliente is None:
        # a dos detectores, se ela nem passa na conferência: a correção fica registrada na tentativa
        reprova = com_o_dito is not crua and C.conferir_leitura(crua, arquivos, rec, const)[0] is not None
        ficha, conf, fim = tentar(crua if reprova else com_o_dito, 0.0, "detectores")
    else:
        if reparo or ler_descricao:
            ficha = proposta = com_o_dito
        mensagens = [{"role": "user", "content": montar_pedido(descricao, arquivos, rec, proposta, notas)}]
        (pasta / "pedido.md").write_text(mensagens[0]["content"], encoding="utf-8")
        for _ in range(max_iteracoes):
            n, t0 = len(tentativas) + 1, time.time()
            try:
                resposta = cliente.conversar(mensagens)
            except Exception as e:                    # noqa: BLE001 - servidor fora do ar, memória da placa...
                if not seguir_sem_modelo:
                    raise
                problema = f"o modelo não respondeu ({por_que_caiu(e)})"
                tentativas.append(TentativaFicha(n, "modelo", [problema], time.time() - t0, ficha_de="modelo"))
                avisos_do_agente.append(problema)
                log(f"[ficha] tentativa {n}: {problema}")
                break
            dur = time.time() - t0
            (pasta / f"resposta_{n}.md").write_text(resposta, encoding="utf-8")
            mensagens.append({"role": "assistant", "content": resposta})
            obj = extrair_json(resposta)
            if obj is None:
                problema = ("não achei a ficha em JSON na resposta; responda com a ficha "
                            "completa num único bloco ```json")
                tentativas.append(TentativaFicha(n, "json", [problema], dur, ficha_de="modelo"))
                log(f"[ficha] tentativa {n}: resposta sem JSON")
                mensagens.append({"role": "user", "content": problema})
                continue
            ficha = mesclar(ficha, obj)
            ficha["aparelho"] = rec.nome
            contra = [] if pontos else DE.conflitos(ficha, dito)      # com pontos de controle, os dados decidem
            if contra:
                ficha = DE.aplicar(ficha, dito)[0]
            ficha, conf, t = tentar(ficha, dur, "modelo")
            t.ajustes[:0] = contra
            lida = True
            if conf.ok:
                break
            retorno = montar_retorno(conf, ficha if t.corrigida_de else None)
            if anti_repeticao and t.repete:
                retorno = AVISO_REPETICAO.format(k=t.repete) + retorno
                subir_temperatura(cliente, sum(1 for x in tentativas if x.repete))
            (pasta / f"retorno_{n}.md").write_text(retorno, encoding="utf-8")
            mensagens = [mensagens[0], mensagens[-1], {"role": "user", "content": retorno}]
        # a tentativa que diz o que falhou: a última, menos a do modelo que não respondeu
        fim = next((t for t in reversed(tentativas) if t.etapa != "modelo"), tentativas[-1])
        if not (conf and conf.ok) and (reparo or conf is None and seguir_sem_modelo):
            # nenhuma ficha do modelo passou: a dos detectores, com o que ele leu na descrição
            for outra, de_onde in _ultimas_fichas(proposta, ficha if lida else None, pontos, com_o_dito, dito):
                if json.dumps(outra, sort_keys=True, default=str) in vistas:
                    continue
                f2, c2, t2 = tentar(outra, 0.0, "detectores")
                if c2.ok or conf is None:
                    ficha, conf, fim = f2, c2, t2
                if c2.ok:
                    avisos_do_agente.append("nenhuma ficha do modelo passou; valeu a dos detectores" + de_onde)
                    break
        if conf and conf.ok and fim.ficha_de == "modelo":
            avisos_do_agente += [a for a in fim.ajustes if a.startswith("a descrição ")]
    F.salvar(ficha, pasta / "ficha.json")
    if reparo and fim.etapa in ("leitura", "previa") and not (conf and conf.ok):
        faltou = R.por_que_nao(arquivos, rec, const)
        if faltou:
            fim.problemas.insert(0, faltou)
    res = ResultadoFicha(
        sucesso=bool(conf and conf.ok), iteracoes=len(tentativas),
        etapa_final=fim.etapa, ficha=ficha,
        arquivos_finais=list(conf.arquivos) if conf else [], tentativas=tentativas,
        notas_detectores=notas, avisos=avisos_do_agente + (list(conf.avisos) if conf else []),
        problemas=[] if conf and conf.ok else list(fim.problemas))
    (pasta / "relatorio.json").write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2,
                                                     default=str), encoding="utf-8")
    return res


def _melhorar(proposta: dict, arquivos: list[Path], rec: F.Receita, const: dict, ordem: str | None
              ) -> tuple[dict, list[str]] | None:
    """A ficha que o próprio arquivo sustenta (estrutura, relógio e física), se ela lê uma tabela
    diferente da proposta; None se a proposta já está certa ou se não há outra."""
    achada = R.reparar(proposta, arquivos, rec, const, ordem=ordem)
    if achada is None:
        return None
    reprovada, tabela, _ = C.conferir_leitura(proposta, arquivos, rec, const)
    if reprovada is None:
        outra = F.ler(achada[0], arquivos, rec, const)
        colunas = [c for c in [*rec.contagens, "Interval"] if c in tabela and c in outra]
        if tabela.index.equals(outra.index) and tabela[colunas].equals(outra[colunas]):
            return None
    return achada


def lido_sem_modelo(dito: dict) -> str:
    """O que dizer do horário quando nenhum modelo leu a descrição."""
    nomes = {"fuso": "o fuso", "marca": "o início/fim do intervalo"}
    lidos = [f"{nomes[k]} ({dito[k]})" for k in nomes if k in dito]
    faltam = [nomes[k] for k in nomes if k not in dito]
    if not lidos:
        return ("a descrição não diz o fuso nem o início/fim do intervalo de um jeito que se leia sem modelo: "
                "ficou o suposto pelos detectores; confira")
    return ("da descrição, sem modelo, " + ("foi lido " if len(lidos) == 1 else "foram lidos ") + " e ".join(lidos)
            + (f"; {faltam[0]} ela não diz: ficou o suposto pelos detectores; confira" if faltam else ""))


def _ultimas_fichas(proposta: dict, do_modelo: dict | None, pontos: list | None, com_o_dito: dict, dito: dict):
    """As fichas dos detectores que valem quando nenhuma do modelo passa, e o que dizer de cada
    uma: com o fuso e a marca que ele leu na descrição; com o que as regras leem nela; e a pura,
    se há pontos de controle para decidir."""
    if do_modelo is not None:
        L = do_modelo.get("leitura")
        lidos = R.fuso_e_marca(L.get("tempo") if isinstance(L, dict) else None)
        if lidos:
            com = deepcopy(proposta)
            com["leitura"]["tempo"].update(fuso=lidos[0], marca=lidos[1])
            yield com, ", com o fuso e a marca que o modelo leu"
    if do_modelo is None or pontos:
        yield deepcopy(com_o_dito), "" if pontos else "; " + lido_sem_modelo(dito)
        yield deepcopy(proposta), ""
