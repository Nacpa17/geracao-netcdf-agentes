"""Dar o aparelho e receber o NetCDF.

    python -m geracao_netcdf.novo --aparelho rd80 --entrada dados/ --saida netcdf/ \\
        --descricao "Arquivos do datalogger; relógio em hora de Manaus; horário no fim do minuto" \\
        --controle pontos.csv --llm hf:Qwen/Qwen2.5-Coder-32B-Instruct

O que acontece:

1. os detectores leem os arquivos e propõem a FICHA DE LEITURA: separador, decimal,
   cabeçalho, colunas de data e hora, fuso, início ou fim do intervalo e as colunas
   do aparelho;
2. regras simples leem na descrição o fuso ("hora de Manaus", "UTC-4"), o início ou fim do
   intervalo e a ordem do dia e do mês. Com um modelo (--llm), ele lê as mesmas três
   coisas e copia o trecho em que se apoiou, que o programa confere: completa o que as
   regras não leram, e o relatório avisa se os dois discordam. O modelo não vê os dados,
   não mexe na ficha nem escreve código;
3. a conferência lê os dados com a ficha e confere a prévia (passo de tempo, datas,
   contagens), a coerência física (no RD-80, a chuva calculada das contagens contra a
   coluna RI do próprio aparelho), o validador do esquema e os pontos de controle. Se
   os pontos de controle aparecem deslocados de horas inteiras ou de um intervalo, ela
   corrige sozinha o fuso ou o início/fim e confere de novo;
4. ficha reprovada na leitura, na prévia ou na coerência: a correção pela física acha a
   divisão do arquivo que faz sentido, o formato de data que faz o relógio andar de um em
   um minuto e as 20 colunas de contagem cuja chuva bate com o RI do aparelho. Só entra
   uma ficha que passa na mesma conferência (--sem-reparo desliga);
5. se nem a correção acha uma leitura que passe, e só então, o modelo recebe a ficha
   inteira, com uma amostra do arquivo, e tenta corrigi-la (em JSON);
6. modelo que não responde não para o processo: segue sem ele, e o relatório avisa;
7. aprovada: os NetCDFs vão para --saida, com a ficha (ficha.json) e o RELATORIO.md.
   Reprovada: nenhum NetCDF é entregue; o RELATORIO.md diz o que falhou, e a ficha
   pode ser corrigida à mão e usada de novo com --ficha.

Com uma ficha já aprovada (--ficha), o aparelho é processado de novo sem modelo e sem
detectores, passando pela mesma conferência.

Pontos de controle (--controle, CSV ou YAML): alguns valores que você conhece, por
exemplo a taxa de chuva que o próprio aparelho mostrou em dois ou três minutos de
chuva forte. Colunas: tempo (UTC, início do intervalo, "aaaa-mm-dd hh:mm:ss"),
variavel (o nome no NetCDF, ex.: rain_rate), valor e, opcionais, tolerancia e
tolerancia_rel. São eles que conferem o fuso e o início/fim do intervalo nos dados;
sem eles, esses dois vêm só da ficha, e o relatório avisa.

Aparelhos com física validada: rd80. Para outro aparelho, a física (dimensões e
cálculos) precisa ser escrita e validada antes (ver docs/ficha.md).

Códigos de saída: 0 aprovado, 1 reprovado, 2 problema na chamada.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from geracao_netcdf import agente_ficha as A
from geracao_netcdf import conferencia as C
from geracao_netcdf import descricao as DE
from geracao_netcdf import ficha as F
from geracao_netcdf.agente import PontoControle
from geracao_netcdf.aparelhos import caminho_do_aparelho
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.gerar import listar_arquivos
from geracao_netcdf.llm import ClienteLLM, criar_cliente


class ErroDeUso(ValueError):
    """Problema na chamada (aparelho sem física, entrada ou saída inválida): código 2."""


# --------------------------------------------------------------------------
# pontos de controle
# --------------------------------------------------------------------------

def _numero(x: Any) -> float:
    return float(str(x).strip().replace(",", ".")) if isinstance(x, str) else float(x)


def carregar_pontos(caminho: str | Path) -> list[PontoControle]:
    """Pontos de controle de um CSV (vírgula ou ponto e vírgula) ou de um YAML/JSON
    (lista, ou objeto com `pontos_de_controle`)."""
    p = Path(caminho)
    if not p.exists():
        raise ErroDeUso(f"arquivo de pontos de controle não encontrado: {p}")
    texto = p.read_text(encoding="utf-8-sig")
    if p.suffix.lower() in (".yaml", ".yml", ".json"):
        import yaml
        dados = yaml.safe_load(texto) or []
        if isinstance(dados, dict):
            dados = dados.get("pontos_de_controle") or []
        linhas = list(dados)
    else:
        primeira = texto.splitlines()[0] if texto.strip() else ""
        sep = ";" if primeira.count(";") > primeira.count(",") else ","
        linhas = list(csv.DictReader(io.StringIO(texto), delimiter=sep))
    pontos, problemas = [], []
    for i, d in enumerate(linhas, start=1):
        d = {str(k).strip().lower(): v for k, v in dict(d).items() if k is not None}
        try:
            tempo = pd.Timestamp(str(d["tempo"]).strip())
            if tempo.tzinfo is not None:            # já em UTC, sem fuso no texto
                tempo = tempo.tz_convert("UTC").tz_localize(None)
            ponto = PontoControle(tempo=f"{tempo:%Y-%m-%d %H:%M:%S}",
                                  variavel=str(d["variavel"]).strip(),
                                  valor=_numero(d["valor"]))
            for k in ("tolerancia", "tolerancia_rel"):
                if d.get(k) not in (None, ""):
                    setattr(ponto, k, _numero(d[k]))
            pontos.append(ponto)
        except (KeyError, ValueError, TypeError) as e:
            problemas.append(f"ponto {i}: {type(e).__name__}: {e} (precisa de tempo, "
                             "variavel e valor)")
    if problemas:
        raise ErroDeUso(f"{p}: " + "; ".join(problemas))
    if not pontos:
        raise ErroDeUso(f"{p}: nenhum ponto de controle")
    return pontos


# --------------------------------------------------------------------------
# o processo todo
# --------------------------------------------------------------------------

def _pasta_de_saida(saida: Path) -> None:
    if saida.exists() and any(saida.iterdir()):
        raise ErroDeUso(f"a pasta de saída {saida} já tem arquivos; use uma pasta nova ou vazia")
    saida.mkdir(parents=True, exist_ok=True)


def processar(aparelho: str, entradas: list[str], saida: str | Path, descricao: str = "",
              pontos: list[PontoControle] | None = None, cliente: ClienteLLM | None = None,
              ficha: str | Path | dict | None = None, esquema: str | Path | None = None,
              constantes: str | Path | None = None, extensao: str | None = None,
              max_iteracoes: int = 3, log=print, reparo: bool = True) -> dict[str, Any]:
    """Faz tudo e devolve o relatório (também gravado em <saida>/relatorio.json).
    Levanta ErroDeUso quando não dá nem para começar."""
    saida = Path(saida)
    pasta_ap = caminho_do_aparelho(aparelho)
    const_p = Path(constantes) if constantes else pasta_ap / "variables_info.json"
    esquema_p = Path(esquema) if esquema else pasta_ap / "netCDF_info.json"
    try:
        rec_teste = F.receita(aparelho)         # aparelho sem física validada: para aqui
    except F.FichaInvalida as e:
        raise ErroDeUso("; ".join(e.problemas)) from None
    for nome, p in (("constantes", const_p), ("esquema", esquema_p)):
        if not p.exists():
            raise ErroDeUso(f"{nome} não encontrado: {p}")
    const = carregar_constantes(const_p)
    rec = F.receita(rec_teste.nome, const)
    esq = carregar_esquema(esquema_p)
    try:
        arquivos = listar_arquivos(entradas, extensao)
    except FileNotFoundError as e:
        raise ErroDeUso(str(e)) from None
    if not arquivos:
        raise ErroDeUso("nenhum arquivo de entrada" + (f" com a extensão {extensao}" if extensao else ""))
    if not any(Path(a).stat().st_size for a in arquivos):
        raise ErroDeUso("todos os arquivos de entrada estão vazios")
    ficha_dada = None
    if ficha is not None:
        ficha_dada = dict(ficha) if isinstance(ficha, dict) else F.carregar(ficha)
        if ficha_dada.get("aparelho", aparelho) != aparelho:
            raise ErroDeUso(f"a ficha é do aparelho {ficha_dada['aparelho']!r}, não de {aparelho!r}")
        ficha_dada["aparelho"] = aparelho
    _pasta_de_saida(saida)
    trabalho = saida / "conferencia"
    pontos = list(pontos or [])

    if ficha_dada is not None:
        log("[novo] conferindo a ficha dada (sem detectores e sem modelo)")
        final, conf, ajustes = C.conferir_e_ajustar(ficha_dada, arquivos, rec, esq, const,
                                                    trabalho / "saida", pontos, log=log)
        F.salvar(final, trabalho / "ficha.json")
        origem = "ficha dada (--ficha)"
        tentativas = [{"n": 1, "etapa": conf.etapa, "problemas": conf.problemas,
                       "ajustes": ajustes, "corrigida_de": "", "ficha_de": "dada"}]
        notas: list[str] = []
        lido: list[str] = []
        sucesso, etapa, avisos = conf.ok, conf.etapa, list(conf.avisos)
        problemas, nc_aprovados = list(conf.problemas), list(conf.arquivos)
    else:
        res = A.rodar(arquivos, rec, esq, const, trabalho, descricao=descricao, cliente=cliente,
                      pontos=pontos, max_iteracoes=max_iteracoes, log=log, reparo=reparo,
                      anti_repeticao=True, seguir_sem_modelo=True, ler_descricao=True)
        final = res.ficha
        do_modelo = any(t.ficha_de == "modelo" and t.etapa not in ("modelo", "json") for t in res.tentativas)
        fora_do_ar = any(t.etapa == "modelo" for t in res.tentativas)
        nome = getattr(cliente, "nome", "") or "de linguagem"
        origem = "detectores" + (" (sem modelo)" if cliente is None else f" + modelo {nome}" if do_modelo else
                                 " (o modelo não respondeu)" if fora_do_ar else f" + descrição lida com o modelo {nome}")
        if res.sucesso and res.tentativas[-1].corrigida_de:
            origem += " + correção pela física"
        tentativas = [{"n": t.n, "etapa": t.etapa, "problemas": t.problemas, "ajustes": t.ajustes,
                       "corrigida_de": t.corrigida_de, "ficha_de": t.ficha_de} for t in res.tentativas]
        notas = list(res.notas_detectores)
        sucesso, etapa, avisos = res.sucesso, res.etapa_final, list(res.avisos)
        problemas, lido = list(res.problemas), list(res.lido_na_descricao)
        nc_aprovados = list(res.arquivos_finais)

    entregues: list[str] = []
    if sucesso:
        for a in nc_aprovados:                   # só sai da conferência o que passou em tudo
            destino = saida / Path(a).name
            shutil.move(a, destino)
            entregues.append(str(destino))
        F.salvar(final, saida / "ficha.json")
    if cliente is None and ficha_dada is None and descricao.strip():
        avisos.append(A.lido_sem_modelo(DE.ler(descricao))
                      + (" (os pontos de controle já conferem os dois)" if pontos else ""))
    rel = {
        "aparelho": aparelho, "aprovado": sucesso, "etapa_final": etapa,
        "quando": datetime.now().isoformat(timespec="seconds"),
        "origem_da_ficha": origem, "entradas": [str(a) for a in arquivos],
        "pontos_de_controle": len(pontos), "netcdfs": entregues, "ficha": final,
        "tentativas": tentativas, "notas_dos_detectores": notas, "lido_na_descricao": lido, "avisos": avisos,
        "problemas": [] if sucesso else problemas,
        "esquema": str(esquema_p), "constantes": str(const_p),
    }
    (saida / "relatorio.json").write_text(json.dumps(rel, ensure_ascii=False, indent=2,
                                                     default=str), encoding="utf-8")
    (saida / "RELATORIO.md").write_text(relatorio_md(rel, saida), encoding="utf-8")
    return rel


def relatorio_md(rel: dict[str, Any], saida: Path) -> str:
    L = rel["ficha"].get("leitura", {}) if isinstance(rel.get("ficha"), dict) else {}
    t = L.get("tempo", {}) if isinstance(L, dict) else {}
    ok = rel["aprovado"]
    linhas = [f"# NetCDF do aparelho {rel['aparelho']}", "",
              f"**{'APROVADO' if ok else 'REPROVADO'}**" +
              ("" if ok else f" na etapa `{rel['etapa_final']}`: nenhum NetCDF foi entregue."),
              "", f"- Gerado em: {rel['quando']}",
              f"- Arquivos de entrada: {len(rel['entradas'])}",
              f"- Ficha: {rel['origem_da_ficha']}; {len(rel['tentativas'])} tentativa(s)",
              ("- Dado cru do RD-80 (um código por gota), " if L.get("formato") == "gotas" else
               f"- Tempo lido: colunas {t.get('colunas')}, formato `{t.get('formato')}`, ")
              + (f"data do {'nome do arquivo' if t['base'].get('de') == 'nome' else 'cabeçalho'}, " if t.get("base") else "")
              + f"fuso {t.get('fuso')}, horário no {'FIM' if t.get('marca') == 'fim' else 'INÍCIO'} "
              "do intervalo"]
    if rel["pontos_de_controle"]:
        linhas.append(f"- Pontos de controle: {rel['pontos_de_controle']} "
                      f"({'todos conferem' if ok else 'ver abaixo'})")
    else:
        linhas.append("- Pontos de controle: nenhum. O fuso e o início/fim do intervalo NÃO "
                      "foram conferidos nos dados; vêm só da ficha. Confira-os.")
    if rel.get("lido_na_descricao"):
        linhas += ["", "## Lido na descrição e no cabeçalho", *[f"- {x}" for x in rel["lido_na_descricao"]]]
    ajustes = [a for x in rel["tentativas"] for a in x.get("ajustes", [])]
    if ajustes:
        linhas += ["", "## Ajustes automáticos", *[f"- {a}" for a in ajustes]]
    if ok:
        linhas += ["", "## Entregue",
                   *[f"- {Path(a).name}" for a in rel["netcdfs"]],
                   "- ficha.json: a ficha aprovada. Para os próximos arquivos do mesmo "
                   "aparelho, sem modelo: `--ficha ficha.json`"]
    else:
        falhas = [f"- {p}" for p in rel["problemas"]] or ["- (sem detalhe)"]
        linhas += ["", "## O que falhou", *falhas,
                   "", "## Para corrigir",
                   "- A última ficha tentada está em `conferencia/ficha.json`. Corrija o campo "
                   "indicado e rode de novo com `--ficha conferencia/ficha.json` (numa pasta de "
                   "saída nova).",
                   "- Ou descreva melhor os arquivos em `--descricao` e rode com um modelo (`--llm`).",
                   "- Os NetCDFs da última tentativa, se houver, ficam em `conferencia/saida` só "
                   "para diagnóstico: eles NÃO passaram na conferência."]
    if rel["avisos"]:
        linhas += ["", "## Avisos", *[f"- {a}" for a in rel["avisos"]]]
    if rel["notas_dos_detectores"]:
        linhas += ["", "## O que os detectores supuseram", *[f"- {n}" for n in rel["notas_dos_detectores"]]]
    linhas += ["", "## Tentativas"]
    for x in rel["tentativas"]:
        de = {"modelo": "ficha do modelo", "detectores": "ficha dos detectores", "dada": "ficha dada"}
        linhas.append(f"- {x['n']} ({de.get(x.get('ficha_de'), 'ficha')}): {x['etapa']}"
                      + (f"; falhava na etapa `{x['corrigida_de']}` e foi corrigida pela física"
                         if x.get("corrigida_de") else "")
                      + "".join(f"\n  - {p}" for p in x["problemas"][:5]))
    linhas += ["", f"Esquema: `{rel['esquema']}`  ", f"Constantes: `{rel['constantes']}`", ""]
    return "\n".join(linhas)


# --------------------------------------------------------------------------
# linha de comando
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m geracao_netcdf.novo", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--aparelho", required=True, help="tipo do aparelho (com física validada: rd80)")
    ap.add_argument("--entrada", nargs="+", required=True, help="arquivos ou pastas com os dados brutos")
    ap.add_argument("--saida", required=True, help="pasta nova (ou vazia) para os NetCDFs e o relatório")
    desc = ap.add_mutually_exclusive_group()
    desc.add_argument("--descricao", default="", help="como os arquivos foram gravados, em texto livre")
    desc.add_argument("--descricao-arquivo", help="o mesmo, num arquivo de texto")
    ap.add_argument("--controle", help="pontos de controle (CSV ou YAML)")
    ap.add_argument("--ficha", help="ficha já aprovada: pula detectores e modelo")
    ap.add_argument("--llm", default="nenhum",
                    help="modelo que confere a ficha: hf:<modelo>, openai:<modelo>[@url], "
                         "anthropic:<modelo>, roteiro:<arq> ou nenhum (padrão: só os detectores)")
    ap.add_argument("--max-iteracoes", type=int, default=3)
    ap.add_argument("--sem-reparo", action="store_true",
                    help="não corrige pela física uma ficha reprovada na leitura, na prévia ou na coerência")
    ap.add_argument("--esquema", help="netCDF_info.json (padrão: o do aparelho)")
    ap.add_argument("--constantes", help="variables_info.json (padrão: o do aparelho)")
    ap.add_argument("--extensao", help="nas pastas, usa só arquivos com esta terminação (ex.: .dat)")
    ap.add_argument("--temperatura", type=float, default=None)
    ap.add_argument("--max-tokens", type=int, default=None)
    ap.add_argument("--4bit", dest="quatro_bits", action="store_true",
                    help="hf: carrega o modelo em 4 bits (GPU pequena, ex. T4)")
    a = ap.parse_args(argv)
    try:
        descricao = a.descricao
        if a.descricao_arquivo:
            descricao = Path(a.descricao_arquivo).read_text(encoding="utf-8")
        pontos = carregar_pontos(a.controle) if a.controle else []
        cliente = None
        if a.llm != "nenhum" and not a.ficha:
            cliente = criar_cliente(a.llm, temperatura=a.temperatura, max_tokens=a.max_tokens,
                                    quantizar_4bit=a.quatro_bits)
        rel = processar(a.aparelho, a.entrada, a.saida, descricao=descricao, pontos=pontos,
                        cliente=cliente, ficha=a.ficha, esquema=a.esquema,
                        constantes=a.constantes, extensao=a.extensao,
                        max_iteracoes=a.max_iteracoes, reparo=not a.sem_reparo)
    except (ErroDeUso, OSError) as e:
        print(f"Não deu para começar: {e}", file=sys.stderr)
        return 2
    saida = Path(a.saida)
    if rel["aprovado"]:
        print(f"APROVADO: {len(rel['netcdfs'])} NetCDF(s) em {saida}. Ficha: {saida / 'ficha.json'}")
    else:
        print(f"REPROVADO na etapa {rel['etapa_final']}: nenhum NetCDF entregue.")
        for p in rel["problemas"][:5]:
            print(f"  - {p}")
    for av in rel["avisos"]:
        print(f"Aviso: {av}")
    print(f"Relatório: {saida / 'RELATORIO.md'}")
    return 0 if rel["aprovado"] else 1


if __name__ == "__main__":
    sys.exit(main())
