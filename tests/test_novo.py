"""Dar o aparelho e receber o NetCDF (python -m geracao_netcdf.novo)."""
import json
from pathlib import Path

import pytest

from geracao_netcdf import bench, novo
from geracao_netcdf.llm import ClienteRoteirizado

RAIZ = Path(__file__).resolve().parents[1]
FICHAS = RAIZ / "benchmarks" / "geracao" / "fichas"
FICHAS_NOVOS = RAIZ / "benchmarks" / "geracao" / "fichas_novos"


@pytest.fixture(scope="module")
def prep(tmp_path_factory):
    return bench.preparar(tmp_path_factory.mktemp("bench"), n_minutos=2880,
                          minutos_por_arquivo=1440)


@pytest.fixture(scope="module")
def controle(prep, tmp_path_factory):
    p = tmp_path_factory.mktemp("controle") / "pontos.csv"
    linhas = ["tempo;variavel;valor"] + [f"{x['tempo']};{x['variavel']};{str(x['valor']).replace('.', ',')}"
                                         for x in prep["pontos_de_controle"]]
    p.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return p


def correto(prep, rel):
    return bench.avaliar(rel["netcdfs"], Path(prep["gabarito"]))["correto"]


def test_pontos_de_controle_em_csv_e_yaml(prep, controle, tmp_path):
    pts = novo.carregar_pontos(controle)
    assert [(p.tempo, p.variavel, p.valor) for p in pts] == \
        [(x["tempo"], x["variavel"], x["valor"]) for x in prep["pontos_de_controle"]]
    y = tmp_path / "pontos.yaml"
    y.write_text("pontos_de_controle:\n  - {tempo: '2024-12-15 18:00:00Z', variavel: rain_rate, "
                 "valor: 2.5, tolerancia: 0.01}\n", encoding="utf-8")
    p, = novo.carregar_pontos(y)
    assert (p.tempo, p.valor, p.tolerancia) == ("2024-12-15 18:00:00", 2.5, 0.01)
    ruim = tmp_path / "ruim.csv"
    ruim.write_text("tempo,valor\n2024-12-15 18:00:00,1\n", encoding="utf-8")
    with pytest.raises(novo.ErroDeUso, match="variavel"):
        novo.carregar_pontos(ruim)


def test_hora_local_sem_modelo_com_controle(prep, controle, tmp_path):
    # os pontos de controle mostram as 4 h de Manaus e a conferência corrige o fuso sozinha
    saida = tmp_path / "netcdf"
    cod = novo.main(["--aparelho", "rd80", "--entrada", *prep["dados"]["hora_local"],
                     "--saida", str(saida), "--controle", str(controle)])
    rel = json.loads((saida / "relatorio.json").read_text(encoding="utf-8"))
    assert cod == 0 and rel["aprovado"] and correto(prep, rel)
    assert sorted(p.name for p in saida.glob("*.nc")) == sorted(Path(a).name for a in rel["netcdfs"])
    assert rel["ficha"]["leitura"]["tempo"]["fuso"] == "Etc/GMT+4"
    md = (saida / "RELATORIO.md").read_text(encoding="utf-8")
    assert "APROVADO" in md and "Ajustes automáticos" in md

    # a ficha aprovada serve para os próximos arquivos, sem detectores nem modelo
    saida2 = tmp_path / "de_novo"
    cod = novo.main(["--aparelho", "rd80", "--entrada", *prep["dados"]["hora_local"],
                     "--saida", str(saida2), "--ficha", str(saida / "ficha.json")])
    rel2 = json.loads((saida2 / "relatorio.json").read_text(encoding="utf-8"))
    assert cod == 0 and correto(prep, rel2) and rel2["origem_da_ficha"].startswith("ficha dada")
    assert "NÃO foram conferidos" in (saida2 / "RELATORIO.md").read_text(encoding="utf-8")


def test_modelo_le_a_descricao_sem_controle(prep, tmp_path):
    # sem pontos de controle, só a descrição diz o fuso: o modelo confere a ficha contra ela
    ficha = (FICHAS_NOVOS / "brasilia_ingles.json").read_text(encoding="utf-8")
    cli = ClienteRoteirizado([f"Pela descrição, hora de Brasília:\n```json\n{ficha}\n```"])
    rel = novo.processar("rd80", prep["dados"]["brasilia_ingles"], tmp_path / "nc",
                         descricao=bench.VARIANTES_NOVAS["brasilia_ingles"].descricao,
                         cliente=cli, log=lambda *a: None)
    assert rel["aprovado"] and correto(prep, rel)
    assert "Brasília" in cli.chamadas[0][0]["content"]          # a descrição foi ao modelo
    assert any("sem pontos de controle" in a for a in rel["avisos"])


def test_reprovado_nao_entrega_nada(prep, tmp_path):
    # época unix sem modelo e sem a correção pela física: os detectores não acham a coluna de tempo
    saida = tmp_path / "netcdf"
    cod = novo.main(["--aparelho", "rd80", "--entrada", *prep["dados"]["epoca_unix"],
                     "--saida", str(saida), "--sem-reparo"])
    rel = json.loads((saida / "relatorio.json").read_text(encoding="utf-8"))
    assert cod == 1 and not rel["aprovado"] and rel["etapa_final"] == "leitura"
    assert not list(saida.glob("*.nc")) and not (saida / "ficha.json").exists()
    md = (saida / "RELATORIO.md").read_text(encoding="utf-8")
    assert "REPROVADO" in md and "--ficha conferencia/ficha.json" in md
    # corrigida à mão (aqui: a ficha certa), passa
    saida2 = tmp_path / "corrigida"
    assert novo.main(["--aparelho", "rd80", "--entrada", *prep["dados"]["epoca_unix"],
                      "--saida", str(saida2), "--ficha", str(FICHAS_NOVOS / "epoca_unix.json")]) == 0


def test_problemas_na_chamada(prep, tmp_path, capsys):
    dados = prep["dados"]["original"]
    assert novo.main(["--aparelho", "pluviometro", "--entrada", *dados, "--saida", str(tmp_path / "a")]) == 2
    assert "física validada" in capsys.readouterr().err
    assert novo.main(["--aparelho", "parsivel2", "--entrada", *dados, "--saida", str(tmp_path / "a")]) == 2
    assert "geracao_netcdf.atto" in capsys.readouterr().err       # o Parsivel² tem leitor próprio
    cheia = tmp_path / "cheia"
    cheia.mkdir()
    (cheia / "outro.nc").write_text("x", encoding="utf-8")
    assert novo.main(["--aparelho", "rd80", "--entrada", *dados, "--saida", str(cheia)]) == 2
    assert "já tem arquivos" in capsys.readouterr().err
    assert (cheia / "outro.nc").read_text(encoding="utf-8") == "x"        # nada apagado
    assert novo.main(["--aparelho", "rd80", "--entrada", str(tmp_path / "nao_existe"),
                      "--saida", str(tmp_path / "b")]) == 2


@pytest.mark.parametrize("controle", [True, False])
def test_formatos_novos_com_a_ficha_certa(controle, tmp_path):
    # a linguagem da ficha cobre os 6 formatos que não serviram para criar os detectores
    r = bench.rodar(f"roteiro:{FICHAS_NOVOS}", "ficha", pasta=tmp_path, controle=controle,
                    conjunto="novos", log=lambda *a: None)
    assert r["corretas"] == 6, [(x["variante"], x["etapa_final"]) for x in r["linhas"]]


def test_formatos_novos_sem_modelo_com_controle_nunca_aprova_errado(tmp_path):
    # sem modelo, os detectores não dão conta de todos os formatos novos; mas, com pontos
    # de controle, o que a conferência aprova está certo e o que está errado é reprovado
    r = bench.rodar("nenhum", "ficha_sem_modelo", pasta=tmp_path, controle=True,
                    conjunto="novos", log=lambda *a: None)
    assert all(x["agente_ok"] == x["correto"] for x in r["linhas"]), \
        [(x["variante"], x["agente_ok"], x["correto"]) for x in r["linhas"]]
