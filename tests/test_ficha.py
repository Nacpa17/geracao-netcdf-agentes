"""Ficha do aparelho: o leitor genérico e as mensagens de erro que voltam ao modelo."""
import json
from pathlib import Path

import pytest

from geracao_netcdf import bench
from geracao_netcdf import ficha as F
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.gerar import gerar

RAIZ = Path(__file__).resolve().parents[1]
FICHAS = RAIZ / "benchmarks" / "geracao" / "fichas"


@pytest.fixture(scope="module")
def prep(tmp_path_factory):
    return bench.preparar(tmp_path_factory.mktemp("bench"), n_minutos=2880,
                          minutos_por_arquivo=1440)


def test_expandir_intervalo():
    assert F.expandir_intervalo("n1..n20") == [f"n{i}" for i in range(1, 21)]
    assert F.expandir_intervalo("n01..n03") == ["n01", "n02", "n03"]
    assert F.expandir_intervalo("n1..m3") is None
    assert F.expandir_intervalo("RI") is None


@pytest.mark.parametrize("variante", list(bench.VARIANTES))
def test_ficha_de_cada_formato_gera_o_gabarito(prep, variante, tmp_path):
    # a ficha escrita à mão + o leitor genérico + a física validada do RD-80 dão
    # exatamente o gabarito: a ficha cobre os 7 formatos do benchmark
    const = carregar_constantes(prep["constantes"][variante])
    rec = F.receita("rd80", const)
    fi = F.carregar(FICHAS / f"{variante}.json")
    rels = gerar(F.plugin(fi, rec), [Path(a) for a in prep["dados"][variante]],
                 carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path, linha_de_comando="teste")
    av = bench.avaliar([r["arquivo"] for r in rels], Path(prep["gabarito"]))
    assert av["correto"], av


def _ler(prep, variante, ficha):
    const = carregar_constantes(prep["constantes"][variante])
    return F.ler(ficha, [Path(a) for a in prep["dados"][variante]], F.receita("rd80", const), const)


def test_separador_errado_diz_quantas_colunas(prep):
    fi = F.carregar(FICHAS / "original.json")
    fi["leitura"]["separador"] = ";"
    with pytest.raises(F.FichaInvalida) as e:
        _ler(prep, "original", fi)
    assert "separador" in str(e.value)


def test_coluna_inexistente_lista_as_do_arquivo(prep):
    fi = F.carregar(FICHAS / "iso_utc.json")
    fi["leitura"]["colunas"]["contagens"] = "n1..n20"        # o arquivo usa n01..n20
    with pytest.raises(F.FichaInvalida) as e:
        _ler(prep, "iso_utc", fi)
    msg = str(e.value)
    assert "'n1'" in msg and "n01" in msg                       # diz o que achou no arquivo


def test_formato_de_tempo_errado_mostra_o_texto(prep):
    fi = F.carregar(FICHAS / "cabecalho_longo.json")
    fi["leitura"]["tempo"]["formato"] = "%Y-%m-%d %H:%M:%S"
    with pytest.raises(F.FichaInvalida) as e:
        _ler(prep, "cabecalho_longo", fi)
    assert "15/12/2024 13:53" in str(e.value)


def test_ficha_incompleta_junta_todos_os_problemas():
    with pytest.raises(F.FichaInvalida) as e:
        F.normalizar({"leitura": {"separador": "?", "decimal": ":", "tempo": {"colunas": []},
                                  "colunas": {}}})
    assert len(e.value.problemas) >= 4


def test_fuso_e_marca_de_fim(prep):
    base = _ler(prep, "original", F.carregar(FICHAS / "original.json"))
    local = _ler(prep, "hora_local", F.carregar(FICHAS / "hora_local.json"))
    fim = _ler(prep, "fim_do_intervalo", F.carregar(FICHAS / "fim_do_intervalo.json"))
    assert local.index.equals(base.index) and fim.index.equals(base.index)


def test_aparelho_sem_fisica_validada_e_recusado():
    with pytest.raises(F.FichaInvalida) as e:
        F.receita("aparelho_novo")
    assert "física" in str(e.value)


def test_salvar_e_carregar(tmp_path):
    fi = F.carregar(FICHAS / "original.json")
    p = F.salvar(fi, tmp_path / "f.json")
    assert F.carregar(p) == fi and json.loads(p.read_text(encoding="utf-8"))["aparelho"] == "rd80"
