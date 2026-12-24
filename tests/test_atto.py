"""ATTO-Campina: telegrama do Parsivel², coleta com manifesto, auditoria e o comando atto.

Os trechos em tests/dados/atto são dado público do FTP do LFA/USP: 20/01/2024,
19:40 a 20:00 (Parsivel², horário do sensor) e 19:30 a 20:09 (RD-80), com uma
chuva forte às 19:51.
"""
import json
import shutil
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import atto, autoconferencia as AC, coleta as C
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar
from geracao_netcdf.aparelhos.parsivel2.telegrama import COLUNAS_ESPECTRO, ler_telegramas, registros
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.gerar import gerar
from geracao_netcdf.validador import validar

DADOS = Path(__file__).resolve().parent / "dados" / "atto"
PARSIVEL = DADOS / "parsivel_20240120_trecho.txt.gz"
RD80 = DADOS / "RD-20240120-193000.trf"
MET = DADOS / "DADOS_ATTO_2024_01_20_0001.dat"


def const(ap):
    return carregar_constantes(caminho_do_aparelho(ap) / "variables_info.json")


def test_telegrama_ordem_do_espectro_e_horario():
    assert len(list(registros(PARSIVEL))) == 21
    tab, resumo = ler_telegramas([PARSIVEL])
    assert resumo == {"registros": 21, "sem_horario": 0, "sem_duracao": 0, "espectro_invalido": 0}
    # o horário do sensor marca o FIM do minuto: 19:53:00 no telegrama = início 19:52
    assert tab["precip_rate"].idxmax() == pd.Timestamp("2024-01-20 19:52:00")
    assert tab.loc["2024-01-20 19:51:00", "precip_rate"] == 63.552         # 19:52:00 no telegrama
    assert tab.index[0] == pd.Timestamp("2024-01-20 19:39:00")
    c = tab[COLUNAS_ESPECTRO].to_numpy(float).reshape(-1, 32, 32)
    assert (c.sum(axis=(1, 2)) == tab["number_detected_particles"]).all()      # campo 11 = soma do 93
    # [velocidade][tamanho]: a velocidade média cresce com o tamanho da gota
    k = const("parsivel2")
    total = c.sum(axis=0)
    n_d = total.sum(axis=0)
    v_media = (total * np.asarray(k["raw_fall_velocity"])[:, None]).sum(axis=0) / np.maximum(n_d, 1)
    cheias = v_media[n_d > 50]
    assert len(cheias) >= 8 and np.all(np.diff(cheias) > 0)
    assert set(tab["serial_number"]) == {390637.0}


@pytest.mark.parametrize("fim", [b"\x00" * 86,                          # como em RD-20240306-180700.txt, no FTP
                                 b"2024-01-2", b"2024-01-20\t20:1", b"2024-01-20\t20:10:00\t\t60\t0\t0\t0"])
def test_rd80_le_o_arquivo_que_a_queda_de_energia_cortou(fim, tmp_path):
    inteiro = carregar("rd80").ler([RD80], const("rd80"))
    cortado = tmp_path / "RD-20240120-193000.txt"
    cortado.write_bytes(RD80.read_bytes().rstrip() + b"\r\n" + fim)
    assert carregar("rd80").ler([cortado], const("rd80")).equals(inteiro)
    # muitas linhas curtas não são um corte: aí a leitura não esconde nada
    linhas = RD80.read_bytes().splitlines()
    cortado.write_bytes(b"\r\n".join(linhas[:20] + [x[:12] for x in linhas[20:]]))
    with pytest.raises(ValueError):
        carregar("rd80").ler([cortado], const("rd80"))


def test_telegrama_de_duracao_zero_nao_e_um_minuto(tmp_path):
    """12/10/2023: o Parsivel² religava a cada poucos minutos, e o primeiro telegrama vinha com 0 s."""
    import gzip
    bruto = gzip.decompress(PARSIVEL.read_bytes())
    p = tmp_path / "parsivel_20240120.txt"
    p.write_bytes(bruto.replace(b"09:00060", b"09:00000", 1))
    assert bruto.count(b"09:00060") == 21
    tab, resumo = ler_telegramas([p])
    assert len(tab) == 20 and resumo["sem_duracao"] == 1


def test_registro_de_horas_vira_aviso_com_a_chuva():
    """07/12/2026: 14,8 h sem comunicação, e o telegrama seguinte trouxe a média do tempo todo."""
    tab, _ = ler_telegramas([PARSIVEL])
    assert AC.registros_longos(tab) == []
    tab = tab.iloc[:1].assign(sample_interval=53160.0, precip_rate=3.993)
    a, = AC.registros_longos(tab, "2026-12-07")
    assert a.nivel == "aviso" and a.detalhes["mm"] == pytest.approx(58.96, abs=0.01) and "14.8 h" in a.mensagem


def test_netcdf_do_parsivel_passa_no_validador(tmp_path):
    pasta = caminho_do_aparelho("parsivel2")
    esq = carregar_esquema(pasta / "netCDF_info.json")
    rel = gerar(carregar("parsivel2"), [PARSIVEL], esq, const("parsivel2"), tmp_path, dias=["2024-01-20"])
    nc = Path(rel[0]["arquivo"])
    assert nc.name == "attldCA.b1.20240120.000000.nc" and rel[0]["passos_com_dado"] == 21
    r = validar(nc, esquema=esq, padrao="arm")
    assert r.nota == 100, r.texto()
    with netCDF4.Dataset(nc) as ds:
        i = 19 * 60 + 51
        assert ds["precip_rate"][i] == pytest.approx(63.552, abs=1e-3)
        assert list(ds["time_bounds"][i]) == [i * 60.0, i * 60.0 + 60.0]
        assert ds.getncattr("serial_number") == "390637"
        assert "parsivel_20240120_trecho.txt.gz" in ds.getncattr("input_sha256")
        assert ds["raw_spectrum"].dimensions == ("time", "raw_fall_velocity", "particle_size")
        # refletividade da física da ARM perto da do próprio aparelho na chuva forte
        assert abs(float(ds["equivalent_radar_reflectivity"][i]) -
                   float(ds["equivalent_radar_reflectivity_ott"][i])) < 1.0


def test_chuva_acima_de_100_mm_h_nao_reprova_o_dia(tmp_path):
    """O limite de 99,999 mm/h veio do arquivo da ARM usado como modelo. O aparelho mede até 1200 mm/h, e em
    2022-2026 os 22 dias de chuva mais forte ficaram sem NetCDF por causa dele."""
    import gzip
    bruto = gzip.decompress(PARSIVEL.read_bytes())
    assert bruto.count(b"01:0063.552") == 1
    forte = tmp_path / "parsivel_20240120.txt"
    forte.write_bytes(bruto.replace(b"01:0063.552", b"01:0155.936"))
    pasta = caminho_do_aparelho("parsivel2")
    esq = carregar_esquema(pasta / "netCDF_info.json")
    nc = Path(gerar(carregar("parsivel2"), [forte], esq, const("parsivel2"), tmp_path, dias=["2024-01-20"])[0]["arquivo"])
    assert validar(nc, esquema=esq, padrao="arm").nota == 100
    with netCDF4.Dataset(nc) as ds:
        assert ds["precip_rate"][19 * 60 + 51] == pytest.approx(155.936, abs=1e-3) and ds["qc_precip_rate"][19 * 60 + 51] == 0


def test_coerencia_pega_espectro_lido_na_ordem_errada():
    tab, _ = ler_telegramas([PARSIVEL])
    k = const("parsivel2")
    certo = AC.coerencia_parsivel2(tab, k, "2024-01-20")
    assert [a.nivel for a in certo] == ["ok"] and certo[0].codigo == "COERENCIA"
    trocado = tab.copy()
    c = trocado[COLUNAS_ESPECTRO].to_numpy(float).reshape(-1, 32, 32).transpose(0, 2, 1)
    trocado[COLUNAS_ESPECTRO] = c.reshape(-1, 1024)
    errado = AC.coerencia_parsivel2(trocado, k, "2024-01-20")
    assert errado[0].nivel == "alerta" and errado[0].codigo == "COERENCIA"


def test_auditoria_acha_o_padrao_eletronico_do_rd80():
    """O padrão que o validador achou: 30 gotas na classe 20 e 13 na classe 6, sem chuva."""
    c = const("rd80")
    padrao = [1, 0, 0, 1, 2, 13, 1] + [0] * 12 + [30]
    t = pd.DataFrame(0, index=pd.date_range("2023-09-09 09:00", periods=60, freq="min"), columns=c["drop_col"])
    assert AC.padrao_eletronico(t, c) == []
    t.iloc[5] = padrao
    a, = AC.padrao_eletronico(t, c, "2023-09-09")
    assert (a.nivel, a.codigo) == ("aviso", "PADRAO_ELETRONICO") and a.detalhes["minutos"] == ["09:05"]
    assert a.detalhes["mm"] == pytest.approx(0.49, abs=0.01)
    t.iloc[[7, 9]] = padrao
    a, = AC.padrao_eletronico(t, c)
    assert a.nivel == "alerta" and "3 minutos" in a.mensagem and "09:05, 09:07, 09:09" in a.mensagem
    chuva = carregar("rd80").ler([RD80], c)
    assert AC.padrao_eletronico(chuva, c) == []


def test_relogios_do_parsivel_e_do_rd80():
    tab, _ = ler_telegramas([PARSIVEL])
    rd = carregar("rd80").ler([RD80], const("rd80"))
    ok = AC.relogios(tab["precip_rate"], rd["RI"], "20/01/2024")
    assert ok.nivel == "ok" and ok.detalhes["defasagem_min"] == 0
    # o mesmo dado lido como se o horário marcasse o início do minuto: 1 min mais tarde
    tab_ini, _ = ler_telegramas([PARSIVEL], marca="inicio")
    errado = AC.relogios(tab_ini["precip_rate"], rd["RI"], "20/01/2024")
    assert errado.nivel == "alerta" and errado.detalhes["defasagem_min"] == 1


def test_estado_do_parsivel_avisa_troca_de_aparelho():
    tab, _ = ler_telegramas([PARSIVEL])
    assert AC.estado_parsivel2(tab, "390637") == []
    troca = AC.estado_parsivel2(tab, "452948", "2024-01-20")
    assert troca[0].codigo == "APARELHO_TROCADO" and troca[0].nivel == "alerta"


def test_indice_do_ftp_e_espelho_com_manifesto(tmp_path):
    html = ('<tr><td valign="top"><img src="/icons/back.gif" alt="[PARENTDIR]"></td><td>'
            '<a href="/ftp/public/ATTO/Campina/">Parent Directory</a></td><td>&nbsp;</td>'
            '<td align="right">  - </td><td>&nbsp;</td></tr>\n'
            '<tr><td valign="top"><img src="/icons/unknown.gif" alt="[   ]"></td><td>'
            '<a href="RD-20240120-164200.trf">RD-20240120-164200.trf</a></td>'
            '<td align="right">2024-01-21 04:42  </td><td align="right">126K</td><td>&nbsp;</td></tr>\n'
            '<tr><td valign="top"><img src="/icons/text.gif" alt="[TXT]"></td><td>'
            '<a href="RD-20240120-164200.txt">RD-20240120-164200.txt</a></td>'
            '<td align="right">2024-01-21 04:42  </td><td align="right">1.1K</td><td>&nbsp;</td></tr>\n')
    ent = C.ler_indice(html, "https://exemplo/JOSS/trf/")
    assert [(e.nome, e.modificado, e.tamanho) for e in ent] == [
        ("RD-20240120-164200.trf", "2024-01-21 04:42", "126K"),
        ("RD-20240120-164200.txt", "2024-01-21 04:42", "1.1K")]
    # entre .trf e .txt com o mesmo nome, fica o .trf; entra o dia anterior (passa da meia-noite)
    assert C.urls_rd80([pd.Timestamp("2024-01-21")], ent) == [
        ("https://exemplo/JOSS/trf/RD-20240120-164200.trf", "2024-01-21 04:42")]
    assert [u for u, _ in C.urls_parsivel2([pd.Timestamp("2024-01-20")], "https://x/")] == [
        "https://x/Curadoria_Parsivel/2024/01/20/parsivel_20240120.txt",
        "https://x/Curadoria_Parsivel/2024/01/21/parsivel_20240121.txt"]

    servidor = tmp_path / "servidor"
    (servidor / "JOSS" / "trf").mkdir(parents=True)
    shutil.copy(RD80, servidor / "JOSS" / "trf" / RD80.name)
    base = servidor.as_uri() + "/"
    esp = C.Espelho(tmp_path / "espelho", base=base)
    url = base + "JOSS/trf/" + RD80.name
    local, novo = esp.baixar(url, "2024-01-21 04:42")
    assert novo and local == tmp_path / "espelho" / "JOSS" / "trf" / RD80.name
    assert esp.baixar(url, "2024-01-21 04:42") == (local, False)        # não baixa de novo
    reg = json.loads((tmp_path / "espelho" / "manifesto.jsonl").read_text(encoding="utf-8"))
    assert reg["sha256"] == C.sha256(RD80) and reg["url"] == url
    assert C.Espelho(tmp_path / "espelho", base=base).registro(url)["bytes"] == RD80.stat().st_size


def test_comando_atto_sem_rede(tmp_path, capsys):
    dados = tmp_path / "dados_atto"
    destino = dados / "Curadoria_Parsivel" / "2024" / "01" / "20" / "parsivel_20240120.txt"
    destino.parent.mkdir(parents=True)
    import gzip
    destino.write_bytes(gzip.decompress(PARSIVEL.read_bytes()))
    (dados / "JOSS" / "trf").mkdir(parents=True)
    shutil.copy(RD80, dados / "JOSS" / "trf" / RD80.name)
    (dados / "EstacaoMet").mkdir(parents=True)
    shutil.copy(MET, dados / "EstacaoMet" / MET.name)
    saida = tmp_path / "netcdf_atto"
    cod = atto.main(["--de", "2024-01-20", "--dados", str(dados), "--saida", str(saida), "--sem-baixar"])
    assert cod == 0, capsys.readouterr().out
    assert (saida / "parsivel2" / "attldCA.b1.20240120.000000.nc").exists()
    assert (saida / "rd80" / "attrd80CA.b1.20240120.000000.nc").exists()
    assert (saida / "met_campina" / "attmetCA.b1.20240120.000000.nc").exists()
    assert (saida / "figuras" / "dia_20240120.png").stat().st_size > 10_000
    rel = json.loads((saida / "conferencia.json").read_text(encoding="utf-8"))
    por_codigo = {(a["aparelho"], a["codigo"]): a for a in rel["achados"]}
    assert por_codigo[("parsivel2+rd80", "RELOGIO")]["nivel"] == "ok"
    # o pluviômetro de báscula registra 1 min depois: dentro da tolerância de 2 min
    relogio_met = por_codigo[("met_campina+rd80", "RELOGIO")]
    assert relogio_met["nivel"] == "ok" and relogio_met["detalhes"]["defasagem_min"] == 1
    assert por_codigo[("met_campina", "FAIXAS")]["nivel"] == "ok"
    assert por_codigo[("parsivel2", "COERENCIA")]["nivel"] == "ok"
    assert por_codigo[("rd80", "COERENCIA")]["nivel"] == "ok"
    assert por_codigo[("parsivel2", "LACUNA")]["nivel"] == "aviso"     # só 21 minutos no trecho
    dias = json.loads((saida / "estado.json").read_text(encoding="utf-8"))["dias"]
    assert dias["parsivel2"]["2024-01-20"]["serial"] == "390637"
    assert dias["rd80"]["2024-01-20"]["resumo"]["chuva_mm"] > 0
    assert "Nenhum alerta" in (saida / "CONFERENCIA.md").read_text(encoding="utf-8")
