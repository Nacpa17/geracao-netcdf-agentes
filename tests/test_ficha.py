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


TOA5_MINI = ('"TOA5","EST","CR1000"\n"TIMESTAMP","RECORD","n1","RI"\n"TS","RN","","mm/h"\n'
             '"2024-12-15 13:54:00",0,5,1.2\n"2024-12-15 13:55:00",1,3,0.8\n')


def _leitura(**kw):
    ficha = {"aparelho": "rd80", "leitura": {
        "separador": ",", "decimal": ".", "linha_dos_nomes": 0, "linhas_depois_dos_nomes": 2,
        "tempo": {"colunas": ["TIMESTAMP"], "formato": "%Y-%m-%d %H:%M:%S"},
        "colunas": {"contagens": "n1..n20", "RI": "RI"}}}
    ficha["leitura"].update(kw)
    return F.normalizar(ficha)["leitura"]


def test_cabecalho_na_linha_errada_mostra_as_linhas_numeradas(tmp_path):
    # o erro do 7B no TOA5: linha_dos_nomes 0 (a linha do logger). O retorno mostra cada linha
    # com o número de campos, e dá para ver que os nomes estão na linha 1
    arq = tmp_path / "toa5.dat"
    arq.write_text(TOA5_MINI, encoding="utf-8")
    with pytest.raises(F.FichaInvalida) as e:
        F.tabela_bruta(_leitura(), arq)
    msg = str(e.value)
    assert "o cabeçalho (linha_dos_nomes=0) tem 3 coluna(s) e os dados têm 4" in msg
    assert "linha 0 (nomes, pela ficha): 3 campo(s)" in msg
    assert "linha 1: 4 campo(s): '\"TIMESTAMP\"" in msg
    assert "linha 3 (1ª de dados, pela ficha): 4 campo(s)" in msg
    assert "[0] '2024-12-15 13:54:00' [1] '0' [2] '5' [3] '1.2'" in msg


def test_lista_de_nomes_curta_mostra_os_campos_da_linha(tmp_path):
    # sem cabeçalho: a lista 'nomes' com uma coluna a menos que os dados
    arq = tmp_path / "espacos.txt"
    arq.write_text("2024/12/15  13:53:00    60    5   1.2000\n", encoding="utf-8")
    L = _leitura(separador="espacos", linha_dos_nomes=None, linhas_depois_dos_nomes=0,
                 nomes=["data", "hora", "n1", "RI"])
    with pytest.raises(F.FichaInvalida) as e:
        F.tabela_bruta(L, arq)
    msg = str(e.value)
    assert "a lista 'nomes' tem 4 nome(s) e os dados têm 5" in msg
    assert "[2] '60' [3] '5' [4] '1.2000'" in msg


def test_coluna_que_falta_mostra_o_valor_de_cada_coluna(tmp_path):
    arq = tmp_path / "toa5.dat"
    arq.write_text(TOA5_MINI, encoding="utf-8")
    ficha = {"aparelho": "rd80", "leitura": _leitura(linha_dos_nomes=1, linhas_depois_dos_nomes=1)}
    from geracao_netcdf.sintetico import constantes_rd80
    with pytest.raises(F.FichaInvalida) as e:
        F.ler(ficha, [arq], F.receita("rd80", constantes_rd80()))
    msg = str(e.value)
    assert "'TIMESTAMP'='2024-12-15 13:54:00', 'RECORD'='0', 'n1'='5', 'RI'='1.2'" in msg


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
