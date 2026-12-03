"""Agente da ficha: modelo (roteirizado) por cima dos detectores, com conferência."""
import json
from pathlib import Path

import pytest

from geracao_netcdf import agente_ficha as A
from geracao_netcdf import bench
from geracao_netcdf import ficha as F
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.llm import ClienteRoteirizado

FICHAS = Path(__file__).resolve().parents[1] / "benchmarks" / "geracao" / "fichas"


@pytest.fixture(scope="module")
def prep(tmp_path_factory):
    return bench.preparar(tmp_path_factory.mktemp("bench"), n_minutos=2880,
                          minutos_por_arquivo=1440)


def test_extrair_json_de_bloco_e_de_texto_solto():
    assert A.extrair_json('Segue:\n```json\n{"a": {"b": 1}}\n```\nfim') == {"a": {"b": 1}}
    assert A.extrair_json('ficha: {"a": 1} pronto') == {"a": 1}
    assert A.extrair_json("sem json aqui") is None


def test_mesclar_so_o_que_o_modelo_mandou():
    base = {"aparelho": "rd80", "leitura": {"separador": "\t", "tempo": {"fuso": "UTC", "marca": "inicio"},
                                            "colunas": {"contagens": "n1..n20", "RI": "RI"}}}
    m = A.mesclar(base, {"tempo": {"fuso": "America/Manaus"}, "colunas": {"RI": None}})
    assert m["leitura"]["tempo"] == {"fuso": "America/Manaus", "marca": "inicio"}
    assert m["leitura"]["separador"] == "\t"
    assert m["leitura"]["colunas"] == {"contagens": "n1..n20", "RI": None}


def test_modelo_le_o_fuso_na_descricao(prep, tmp_path):
    # sem pontos de controle, só a descrição diz que o relógio estava em hora de Manaus
    const = carregar_constantes(prep["constantes"]["hora_local"])
    cli = ClienteRoteirizado(['Pela descrição, o relógio estava em hora local:\n```json\n'
                              '{"leitura": {"tempo": {"fuso": "America/Manaus"}}}\n```'])
    res = A.rodar([Path(a) for a in prep["dados"]["hora_local"]], F.receita("rd80", const),
                  carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path,
                  descricao=bench.VARIANTES["hora_local"].descricao, cliente=cli, log=lambda *a: None)
    assert res.sucesso and bench.avaliar(res.arquivos_finais, Path(prep["gabarito"]))["correto"]
    pedido = cli.chamadas[0][0]["content"]
    assert "America/Manaus" in pedido and "fuso" in pedido and "```json" in pedido


def test_erro_volta_ao_modelo_com_o_problema(prep, tmp_path):
    const = carregar_constantes(prep["constantes"]["iso_utc"])
    errada = '```json\n{"leitura": {"colunas": {"contagens": "n1..n20"}}}\n```'
    certa = '```json\n{"leitura": {"colunas": {"contagens": "n01..n20"}}}\n```'
    cli = ClienteRoteirizado([errada, certa])
    res = A.rodar([Path(a) for a in prep["dados"]["iso_utc"]], F.receita("rd80", const),
                  carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path, cliente=cli,
                  log=lambda *a: None)
    assert res.sucesso and res.iteracoes == 2 and res.tentativas[0].etapa == "leitura"
    retorno = cli.chamadas[1][-1]["content"]
    assert "n01" in retorno and "JSON" in retorno.upper()


def test_resposta_sem_json_pede_de_novo(prep, tmp_path):
    const = carregar_constantes(prep["constantes"]["original"])
    cli = ClienteRoteirizado(["Acho que está tudo certo.", '```json\n{"leitura": {}}\n```'])
    res = A.rodar([Path(a) for a in prep["dados"]["original"]], F.receita("rd80", const),
                  carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path, cliente=cli,
                  log=lambda *a: None)
    assert res.sucesso and [t.etapa for t in res.tentativas] == ["json", "ok"]


def test_relatorio_e_ficha_gravados(prep, tmp_path):
    const = carregar_constantes(prep["constantes"]["original"])
    res = A.rodar([Path(a) for a in prep["dados"]["original"]], F.receita("rd80", const),
                  carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path, log=lambda *a: None)
    assert res.sucesso
    rel = json.loads((tmp_path / "relatorio.json").read_text(encoding="utf-8"))
    assert rel["sucesso"] and F.carregar(tmp_path / "ficha.json") == res.ficha


@pytest.mark.parametrize("modo,controle,llm,corretas", [
    ("ficha_sem_modelo", True, "nenhum", 7),
    ("ficha_sem_modelo", False, "nenhum", 6),        # hora_local: só a descrição diz o fuso
    ("ficha", False, f"roteiro:{FICHAS}", 7),         # um modelo que lê a descrição resolve
])
def test_bench_modos_da_ficha(modo, controle, llm, corretas, tmp_path):
    r = bench.rodar(llm, modo, pasta=tmp_path, controle=controle, log=lambda *a: None)
    assert r["corretas"] == corretas, [(x["variante"], x["etapa_final"]) for x in r["linhas"]]
