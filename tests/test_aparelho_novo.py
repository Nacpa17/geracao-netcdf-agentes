"""Ficha da física, estação meteorológica do ATTO e o agente de aparelho novo."""
import json
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import aparelho_novo as AN, chat_dados as CD, fisica_ficha as FF
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar, listar
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.gerar import gerar
from geracao_netcdf.llm import ClienteRoteirizado
from geracao_netcdf.validador import validar

DADOS = Path(__file__).resolve().parent / "dados" / "atto"
MET = DADOS / "DADOS_ATTO_2024_01_20_0001.dat"
RD80 = DADOS / "RD-20240120-193000.trf"


def chuva_rd80():
    rd = carregar("rd80")
    return rd.ler([RD80], carregar_constantes(caminho_do_aparelho("rd80") / "variables_info.json"))["RI"]


def test_ficha_da_fisica_confere_tudo_de_uma_vez():
    with pytest.raises(FF.FichaFisicaInvalida) as e:
        FF.normalizar({"aparelho": "x", "variaveis": {
            "p": {"coluna": "Pressao", "de": "mbar", "para": "psi", "long_name": "P"},
            "r": {"coluna": "Chuva", "de": "mm", "para": "mm/hr", "long_name": "R"},
            "t": {"de": "graus c", "para": "K", "long_name": "T", "valid_max": "50"}}})
    texto = " | ".join(e.value.problemas)
    assert "não sei converter 'hPa' em 'psi'" in texto           # mbar = hPa
    assert "só com operacao 'taxa'" in texto
    assert "falta 'coluna'" in texto and "valid_max deve ser um número" in texto
    ok = FF.normalizar({"aparelho": "x", "variaveis": {
        "t": {"coluna": "T", "de": "graus c", "para": "K", "long_name": "T"}}})
    assert ok["variaveis"]["t"]["de"] == "degC"


def test_estacao_meteorologica_registrada_e_netcdf_aprovado(tmp_path):
    assert "met_campina" in listar()
    pasta = caminho_do_aparelho("met_campina")
    esq = carregar_esquema(pasta / "netCDF_info.json")
    rel = gerar(carregar("met_campina"), [MET], esq, carregar_constantes(pasta / "variables_info.json"),
                tmp_path, dias=["2024-01-20"])
    nc = Path(rel[0]["arquivo"])
    assert nc.name == "attmetCA.b1.20240120.000000.nc" and rel[0]["passos_com_dado"] == 40
    assert validar(nc, esquema=esq, padrao="arm").nota == 100
    with netCDF4.Dataset(nc) as ds:
        # 19:53:00 no arquivo marca o fim do minuto que começou 19:52 (1,27 mm = 5 básculas de 0,254)
        i = 19 * 60 + 52
        assert float(ds["tbrg_precip_total"][i]) == pytest.approx(1.27)
        assert float(ds["tbrg_precip_rate"][i]) == pytest.approx(76.2)
        assert ds["atmos_pressure"].units == "kPa" and 100 < float(ds["atmos_pressure"][i]) < 101
        assert ds.getncattr("serial_number").startswith("16840")


def test_agente_de_aparelho_novo_sem_modelo(tmp_path):
    rel = AN.rodar("met_teste", [MET], tmp_path, referencia=chuva_rd80(), log=lambda *a: None)
    assert rel["aprovado"], rel["tentativas"]
    pasta = Path(rel["aparelho"])
    fisica = json.loads((pasta / "ficha_fisica.json").read_text(encoding="utf-8"))
    v = fisica["variaveis"]
    assert v["atmos_pressure"]["de"] == "hPa" and v["atmos_pressure"]["para"] == "kPa"
    assert v["temp_mean"]["de"] == "degC"                            # "graus" numa coluna de temperatura
    assert v["tbrg_precip_rate"]["operacao"] == "taxa" and fisica["chuva"] == "tbrg_precip_rate"
    esq = json.loads((pasta / "netCDF_info.json").read_text(encoding="utf-8"))
    assert esq["global attributes"]["datastream"]["value"] == "attmetteste" + "CA.b1"
    # o relógio foi conferido contra o RD-80 (o pluviômetro chega 1 min depois)
    assert any("relógios" in a for t in rel["tentativas"] for a in t["avisos"])
    assert (tmp_path / "RELATORIO.md").read_text(encoding="utf-8").count("APROVADO") == 1


def test_unidade_errada_reprovada_e_o_modelo_corrige(tmp_path):
    leitura, cab, _ = AN.propor_leitura([MET], "met_teste")
    fisica, _ = AN.propor_fisica("met_teste", cab)
    errada = json.loads(json.dumps(fisica))
    errada["variaveis"]["atmos_pressure"]["de"] = "kPa"             # 1002 kPa: fora da faixa
    respostas = [f"```json\n{json.dumps({'leitura': leitura, 'fisica': errada})}\n```",
                 f"Pressão em mbar:\n```json\n{json.dumps({'leitura': leitura, 'fisica': fisica})}\n```"]
    cli = ClienteRoteirizado(respostas)
    rel = AN.rodar("met_teste", [MET], tmp_path, descricao="pressão em mbar", cliente=cli,
                   log=lambda *a: None)
    assert rel["aprovado"] and [t["etapa"] for t in rel["tentativas"]] == ["conferencia", "ok"]
    assert "atmos_pressure" in rel["tentativas"][0]["problemas"][0]
    assert "pressão em mbar" in cli.chamadas[0][0]["content"]          # a descrição foi ao modelo
    assert "fora de [80" in cli.chamadas[1][-1]["content"]             # e o retorno da conferência


def test_sensor_que_ja_esta_registrado_e_reconhecido(tmp_path):
    # no FTP há um CSV de pluviômetro com os mesmos valores da estação: é o mesmo sensor
    t = pd.date_range("2024-01-20 10:00", periods=600, freq="min")
    caiu = np.cumsum(0.25 * np.exp(-((np.arange(600) - 300) / 60.0) ** 2))             # um evento de chuva, mm

    def csv(nome, acumulado, adianta=0):
        """Pluviômetro de báscula (0,254 mm) debaixo desta chuva; `adianta`: minutos no relógio."""
        basculas = np.diff(np.floor(acumulado / 0.254), prepend=0) * 0.254
        arq = tmp_path / f"{nome}.csv"
        arq.write_text("data;hora;chuva_mm\n" + "".join(
            f"{x + pd.Timedelta(adianta, 'min'):%Y-%m-%d;%H:%M:%S};{y:.3f}\n" for x, y in zip(t, basculas)),
            encoding="utf-8")
        return arq
    registrados = tmp_path / "netcdf_atto"
    AN.rodar("pluv1", [csv("a", caiu)], registrados / "pluv1", log=lambda *a: None)
    vazio = tmp_path / "000.csv"
    vazio.write_text("", encoding="utf-8")
    # o mesmo arquivo, com o horário do fim do minuto no lugar do começo, ao lado de um vazio
    rel = AN.rodar("pluv2", [vazio, csv("b", caiu, adianta=1)], tmp_path / "b", registrados=registrados,
                   log=lambda *a: None)
    assert rel["aprovado"], rel["tentativas"]
    assert len(rel["mesmo_sensor"]) == 1 and "'chuva_mm' é pluv1/tbrg_precip_total em 100.0%" in rel["mesmo_sensor"][0]
    md = (tmp_path / "b" / "RELATORIO.md").read_text(encoding="utf-8")
    assert md.index("MESMO SENSOR") < md.index("Aparelho gravado")
    assert "sem nenhuma linha de dados, pulado(s): 000.csv" in md
    # outro pluviômetro, com a mesma báscula e a mesma chuva, bascula em outros minutos
    rel = AN.rodar("pluv3", [csv("c", caiu * 1.03 + 0.1)], tmp_path / "c", registrados=registrados,
                   log=lambda *a: None)
    assert rel["aprovado"] and rel["mesmo_sensor"] == []


def test_modelo_que_cai_ou_repete_no_aparelho_novo(tmp_path):
    def cai(_):
        raise TimeoutError("lento")
    rel = AN.rodar("met_teste", [MET], tmp_path / "a", cliente=ClienteRoteirizado(cai), log=lambda *a: None)
    assert rel["aprovado"] and [t["etapa"] for t in rel["tentativas"]] == ["modelo", "ok"]
    assert "passou do tempo de espera" in rel["notas"][-1] and "a descrição não diz o fuso" in rel["notas"][-1]
    # três respostas sem JSON: valem as fichas dos detectores
    rel = AN.rodar("met_teste", [MET], tmp_path / "b", cliente=ClienteRoteirizado(["não sei"] * 3), log=lambda *a: None)
    assert rel["aprovado"] and [t["etapa"] for t in rel["tentativas"]] == ["json"] * 3 + ["ok"]
    # a mesma ficha errada: avisa e sorteia; e o nome é o que a pessoa deu, não o do modelo
    leitura, cab, _ = AN.propor_leitura([MET], "met_teste")
    fisica, _ = AN.propor_fisica("met_teste", cab)
    errada = json.loads(json.dumps(fisica))
    errada["variaveis"]["atmos_pressure"]["de"] = "kPa"
    texto = [f"```json\n{json.dumps({'leitura': leitura, 'fisica': {**f, 'aparelho': '../fora'}})}\n```"
             for f in (errada, errada, fisica)]
    cli = ClienteRoteirizado(texto)
    cli.temperatura = None
    vistas = []
    original = cli.conversar
    cli.conversar = lambda m: (vistas.append(cli.temperatura), original(m))[1]
    rel = AN.rodar("met_teste", [MET], tmp_path / "c", cliente=cli, log=lambda *a: None)
    assert rel["aprovado"] and Path(rel["aparelho"]).name == "met_teste"
    assert vistas == [None, None, 0.7] and cli.temperatura is None
    assert "iguais às da tentativa 1" in cli.chamadas[2][-1]["content"]


def test_nome_e_arquivo_conferidos_antes_de_comecar(tmp_path, capsys):
    for args, aviso in ((["--nome", "Estação 2", "--entrada", str(MET)], "letras minúsculas"),
                        (["--nome", "met2", "--entrada", str(tmp_path / "nada.dat")], "não encontrado")):
        with pytest.raises(SystemExit):
            AN.main([*args, "--saida", str(tmp_path / "x")])
        assert aviso in capsys.readouterr().err


def test_chat_sem_modelo_responde_da_tabela(tmp_path):
    from geracao_netcdf import atto
    import gzip, shutil
    dados = tmp_path / "dados"
    destino = dados / "Curadoria_Parsivel" / "2024" / "01" / "20" / "parsivel_20240120.txt"
    destino.parent.mkdir(parents=True)
    destino.write_bytes(gzip.decompress((DADOS / "parsivel_20240120_trecho.txt.gz").read_bytes()))
    (dados / "JOSS" / "trf").mkdir(parents=True)
    shutil.copy(RD80, dados / "JOSS" / "trf" / RD80.name)
    (dados / "EstacaoMet").mkdir(parents=True)
    shutil.copy(MET, dados / "EstacaoMet" / MET.name)
    saida = tmp_path / "saida"
    atto.processar(list(atto.APARELHOS), [pd.Timestamp("2024-01-20")], dados, saida, baixar=False,
                   figuras=False, log=lambda *a: None)
    ctx = CD.contexto(saida)
    r = CD.responder("Quanto choveu em 20/01/2024?", ctx)
    assert "RD-80: 3,1 mm" in r and "Parsivel²: 2,9 mm" in r          # o trecho de 19:30 a 20:09
    assert "temperatura média" in CD.responder("qual a temperatura em 2024-01-20?", ctx)
    assert "alerta" in CD.responder("algum alerta?", ctx)
    cli = ClienteRoteirizado(["Choveu 3,2 mm no RD-80."])
    assert CD.responder("e a chuva?", ctx, cli) == "Choveu 3,2 mm no RD-80."
    sistema = cli.chamadas[0][0]["content"]
    assert "chuva_mm" in sistema and "2024-01-20" in sistema          # a tabela vai junto


def test_painel_abre(tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    import sys
    saida = tmp_path / "vazia"
    saida.mkdir()
    argv = sys.argv
    sys.argv = ["painel_atto.py", "--saida", str(saida)]
    try:
        at = AppTest.from_file(str(Path(CD.__file__).with_name("painel_atto.py")), default_timeout=60).run()
    finally:
        sys.argv = argv
    assert not at.exception


def test_dados_de_treino_com_a_ficha_certa():
    from geracao_netcdf import treino
    exs = list(treino.exemplos(6, semente=1, n_minutos=120, log=lambda *a: None))
    assert len(exs) == 6
    for e in exs:
        pedido, resposta = e["messages"][0]["content"], e["messages"][-1]["content"]
        assert "FICHA DE LEITURA" in pedido and resposta.startswith("```json")
        ficha = json.loads(resposta.strip("`").removeprefix("json"))
        assert ficha["leitura"]["tempo"]["fuso"] == ("UTC" if e["formato"]["iso"] else e["formato"]["fuso"])
        assert ficha["leitura"]["tempo"]["marca"] == e["formato"]["marca"]
