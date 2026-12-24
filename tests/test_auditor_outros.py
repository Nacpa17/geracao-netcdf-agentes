"""O segundo agente nos aparelhos que ficam fora da rotina: Picarro, MAAP, campo elétrico e GNSS. Os brutos são inventados,
no formato dos do servidor e com os defeitos que ele achou de verdade: um arquivo só com uma linha estragada, um que
cobre vários dias, horários repetidos com valores diferentes, logger trocado."""
import re
import shutil
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import atto, fisica_ficha as FF
from geracao_netcdf.aparelhos import carregar
from geracao_netcdf.validacao import agente as AG, auditor as AD, fonte as FO, outros as OU, protocolo as PR
from tests.test_auditor import desloca, global_, unidade, vezes
from tests.test_outros_aparelhos import efm, gnss, maap, picarro

DIAS = {"picarro": "2026-12-19", "maap": "2026-12-03", "efm": "2026-05-10", "gnss": "2025-12-10"}
CONTAS = {"picarro": 4, "maap": 1, "efm": 1, "gnss": 4}
LIXO = "[2026-12-03 14:09:26.936] \xef\xbf\xbd6-\xef\xbf\xbd-0\xef\xbf\xbd:06:00\xef\xbf\xbd0.\xef\xbf\xbd0\n"


def bomba_parada(texto: str, de: int, ate: int) -> str:
    """Sem vazão, o MAAP continua gravando, com zero de carbono negro e estado 420008, como em 01/12/2026."""
    linhas = texto.split("\r\n")
    for i in range(1 + de, 1 + ate):
        linhas[i] = re.sub(r"(:\d\d) 000000 .*", r"\1 420008   0.00   0.00   0   0.00   0.00   0.00   0.00", linhas[i])
    return "\r\n".join(linhas)


def gerar(servidor: Path, saida: Path, ap: str, de: str, ate: str | None = None) -> Path:
    assert atto.main(["--de", de, "--ate", ate or de, "--aparelhos", ap, "--dados", str(servidor), "--saida", str(saida), "--sem-baixar",
                      "--sem-figuras"]) in (0, 1)
    return saida


@pytest.fixture(scope="module")
def raiz(tmp_path_factory):
    r = tmp_path_factory.mktemp("outros")
    s = r / "servidor"

    def por(caminho, texto):
        (s / caminho).parent.mkdir(parents=True, exist_ok=True)
        (s / caminho).write_bytes(texto.encode("latin-1"))
    # a entrada de ar não muda à meia-noite: quem não olha o arquivo da véspera não sabe há quanto tempo é a mesma
    por("Picarro/2026/12/18/CFGDS2402-20261218-235000Z-DataLog_User.dat", picarro("2026-12-18 23:58:00", horas=0.0330, semente=3))
    por("Picarro/2026/12/19/CFGDS2402-20261219-000003Z-DataLog_User.dat", picarro("2026-12-19 00:00:03", horas=1))
    segundo = picarro("2026-12-19 01:00:04", horas=0.5, semente=2).split("\r\n")
    segundo[600:800] = [x.replace("1.4000E+02", "1.3000E+02") for x in segundo[600:800]]        # a cavidade fora do ponto por 3 minutos
    por("Picarro/2026/12/19/CFGDS2402-20261219-010004Z-DataLog_User.dat", "\r\n".join(segundo))
    por("MAAP/MAAP_Campina/campina_maap_20261202", bomba_parada(maap(n=600), 430, 436))
    por("MAAP/MAAP_Campina/campina_maap_20261203", LIXO)
    por("FieldMill/manual/EFM_ATTO_slow_2026_05_09_1201.dat", efm("2026-05-09 12:01:00", n=2880))
    linhas = gnss().splitlines()
    outra = [" ".join([*c[:-5], f"{float(c[-5]) + .005:.4f}", c[-4], f"{float(c[-3]) + .005:.4f}", c[-2], f"{float(c[-1]) + .8:.4f}"])
             for c in (x.split() for x in linhas[200:212])]
    por("GNSS/timeSeries.ATTO.txt", "\n".join([*linhas[:220], *outra, *linhas[220:]]) + "\n")
    for ap, dia in DIAS.items():
        gerar(s, r / "nc", ap, dia)
    return r


@pytest.fixture
def pasta(raiz, tmp_path):
    shutil.copytree(raiz / "nc", tmp_path / "nc")
    return tmp_path / "nc"


def so(saida: Path, ap: str) -> Path:
    return next((saida / ap).glob("*.nc"))


def auditar(saida, raiz, ap, dia=None, ate=None, **k):
    k = {"servidor": FO.Servidor((raiz / "servidor").as_uri(), tentativas=1), "aparelhos": [ap], "chuva": False, "log": lambda *_: None} | k
    return AD.rodar(saida, None, dia or DIAS[ap], ate or dia or DIAS[ap], PR.carregar(), **k)["pareceres"]


# ---------------------------------------------------------------- o arquivo certo passa inteiro

@pytest.mark.parametrize("ap", DIAS)
def test_refaz_todas_as_variaveis_e_elas_conferem(raiz, pasta, ap):
    p, = auditar(pasta, raiz, ap)
    assert p["parecer"] == "confere", p
    with netCDF4.Dataset(so(pasta, ap)) as ds:
        assert p["variaveis"] == len(ds.variables) and p["contas"] == CONTAS[ap]
        assert len(ds.dimensions["time"]) == 86400 // OU.PASSO[ap]
    assert p["minutos"] == {"picarro": 91, "maap": 288, "efm": 1440, "gnss": 144}[ap]
    assert p["avisos"] == ([] if ap != "gnss" else ["12 horários vêm mais de uma vez no bruto, com valores diferentes (às 09:20), e o arquivo guarda um deles"])
    assert ("passos de 5 min" in AD.frase(p)) == (ap == "maap")


def test_ha_quanto_tempo_a_entrada_de_ar_e_a_mesma(raiz, pasta, tmp_path):
    """Com o arquivo da véspera, a entrada é a mesma desde 23:58, e às 00:00 já assentou. Sem ele, não se sabe, e os primeiros
    minutos ganham a marca. O auditor conta desde a primeira linha que o NetCDF diz que leu, e não acusa o segundo caso."""
    def marcas(nc):
        with netCDF4.Dataset(so(nc, "picarro")) as ds:
            return list(ds["qc_co2_dry"][:4].filled(0) & 16)
    s = tmp_path / "servidor"
    shutil.copytree(raiz / "servidor/Picarro/2026/12/19", s / "Picarro/2026/12/19")
    sem = gerar(s, tmp_path / "nc2", "picarro", DIAS["picarro"])
    assert marcas(pasta) == [0, 0, 0, 0] and marcas(sem) == [16, 16, 16, 0]
    assert [auditar(x, raiz, "picarro")[0]["parecer"] for x in (pasta, sem)] == ["confere", "confere"]


def test_sem_vazao_nao_ha_medida(pasta):
    """Em 30/11 e 01/12/2026 a bomba do MAAP estava parada, e o arquivo dizia 26 h de ar sem carbono negro, sem marca nenhuma."""
    with netCDF4.Dataset(so(pasta, "maap")) as ds:
        ds.set_auto_mask(False)                              # senão a biblioteca esconde a vazão, que está abaixo do mínimo
        parada, q = ds["sample_flow"][:] == 0, ds["qc_bc_mass_concentration"][:]
        assert parada.sum() == 6 and set(ds["bc_mass_concentration"][:][parada]) == {0.0}
        assert set(q[parada]) == {8} and not q[~parada].any() and "sample_flow" in ds["qc_bc_mass_concentration"].bit_4_description


def test_cavidade_fora_do_ponto(pasta):
    with netCDF4.Dataset(so(pasta, "picarro")) as ds:
        fora = ds["qc_cavity_pressure"][:].filled(0) & 6 > 0
        assert 3 <= fora.sum() <= 4 and np.array_equal(ds["qc_co2_dry"][:].filled(0) & 32 > 0, fora) and not (ds["qc_cavity_temperature"][:].filled(0) & 32).any()


# ---------------------------------------------------------------- erros postos no arquivo

def troca(a, b):
    def f(ds):
        x, y = ds[a][:], ds[b][:]
        ds[a][:], ds[b][:] = y, x
    return f


def tira_o_bit(nome, bit):
    def f(ds):
        ds[nome][:] = ds[nome][:] & ~(1 << (bit - 1))
    return f


def mais_um(nome):
    def f(ds):
        ds[nome][:] = ds[nome][:] + 1
    return f


def o_outro_repetido(ds):
    ds["zenith_total_delay"][120:124] = ds["zenith_total_delay"][120:124] + 0.005


ERROS = {
    "CO2 0,01% maior": ("picarro", vezes("co2_dry", 1.0001), "co2_dry"),
    "desvio dividido por n": ("picarro", vezes("co2_dry_std", 0.991), "co2_dry_std"),
    "os dois isótopos trocados": ("picarro", troca("co2_12c_dry", "co2_13c_dry"), "co2_12c_dry"),
    "minuto da troca sem marca": ("picarro", tira_o_bit("qc_delta_13c", 5), "qc_delta_13c"),
    "entrada de ar errada": ("picarro", desloca(5, "inlet_position"), "inlet_position"),
    "número de amostras": ("picarro", mais_um("number_samples"), "number_samples"),
    "pressão em Torr": ("picarro", vezes("cavity_pressure", 7.50062), "cavity_pressure"),
    "de quanto é a média": ("picarro", global_("averaging_interval", "None"), "averaging_interval"),
    "outro analisador": ("picarro", global_("serial_number", "CFGDS9999"), "número de série"),
    "fim do intervalo no lugar do começo": ("maap", desloca(1), "bc_mass_concentration"),
    "vazão em L/h": ("maap", vezes("sample_flow", 60), "sample_flow"),
    "zero sem vazão que não ganhou marca": ("maap", tira_o_bit("qc_bc_mass_concentration", 4), "qc_bc_mass_concentration"),
    "cavidade fora do ponto sem marca": ("picarro", tira_o_bit("qc_ch4", 6), "qc_ch4"),
    "palavra de estado": ("maap", mais_um("instrument_status"), "instrument_status"),
    "de quanto em quanto tempo mede": ("maap", global_("sampling_interval", "1 minute"), "sampling_interval"),
    "acerto do relógio": ("maap", global_("clock_offset", "0.0 minutes: x"), "clock_offset"),
    "acerto do relógio esquecido": ("maap", global_("clock_offset", "unknown"), "clock_offset"),
    "campo com o sinal trocado": ("efm", vezes("electric_field", 1), "electric_field"),
    "hora local": ("efm", desloca(-240), "electric_field"),
    "umidade no lugar da temperatura": ("efm", troca("internal_rh", "internal_temperature"), "internal_rh"),
    "logger de antes": ("efm", global_("serial_number", "39525 (Campbell CR1000 logger)"), "número de série"),
    "atrasos trocados": ("gnss", troca("zenith_wet_delay", "zenith_hydrostatic_delay"), "o atraso hidrostático é o da pressão"),
    "pressão em hPa no rótulo": ("gnss", unidade("atmos_pressure", "hPa"), "unidade de atmos_pressure"),
    "fonte da meteorologia": ("gnss", mais_um("met_source"), "met_source"),
    "o outro valor do horário repetido": ("gnss", o_outro_repetido, "zenith_total_delay"),
}


@pytest.mark.parametrize("nome", ERROS)
def test_acha_o_erro_posto_no_arquivo(raiz, pasta, nome):
    ap, estraga, onde = ERROS[nome]
    with netCDF4.Dataset(so(pasta, ap), "a") as ds:
        if nome == "campo com o sinal trocado":
            ds["electric_field"][:] = -ds["electric_field"][:]
        estraga(ds)
    p, = auditar(pasta, raiz, ap)
    assert p["parecer"] == "não confere" and any(onde in x for x in p["problemas"]), p


def test_a_mesma_coluna_trocada_nos_dois_agentes(raiz, pasta, monkeypatch):
    """O arquivo do GNSS não diz o que é cada coluna. Se os dois entendessem errado, refazer daria igual: quem acusa é a conta."""
    certo = OU.ler_gnss

    def errado(textos, dia, citados=None):
        r = certo(textos, dia, citados)
        r.v["zenith_wet_delay"], r.v["zenith_hydrostatic_delay"] = r.v["zenith_hydrostatic_delay"], r.v["zenith_wet_delay"]
        return r
    with netCDF4.Dataset(so(pasta, "gnss"), "a") as ds:
        troca("zenith_wet_delay", "zenith_hydrostatic_delay")(ds)
        for nome in ("zenith_wet_delay", "zenith_hydrostatic_delay"):      # e as marcas de acordo, como o gerador faria
            x, (menor, maior) = np.asarray(ds[nome][:]), OU.LIMITES["gnss"][nome]
            ds[f"qc_{nome}"][:] = np.where(x < menor, 2, np.where(x > maior, 4, 0)).astype("i4")
    monkeypatch.setitem(AD.LEITORES, "gnss", errado)
    p, = auditar(pasta, raiz, "gnss")
    assert p["parecer"] == "não confere" and not any("difere" in x for x in p["problemas"]), p["problemas"]
    assert any("o atraso hidrostático é o da pressão não fecha em 144 de 144" in x for x in p["problemas"])


def test_conta_que_so_falha_em_alguns_passos_e_do_aparelho(raiz, pasta, monkeypatch, tmp_path):
    """No MAAP de 11/10/2026 a vazão oscilava, e a massa no filtro não acompanhava. O arquivo está certo: é aviso."""
    s = tmp_path / "servidor"
    shutil.copytree(raiz / "servidor", s)
    linhas = maap(n=600).splitlines()
    for i in range(1 + 300, 1 + 360):                        # a vazão cai pela metade e a massa continua subindo igual
        linhas[i] = linhas[i].replace("   500   ", "   100   ")
    (s / "MAAP/MAAP_Campina/campina_maap_20261202").write_bytes("\r\n".join(linhas).encode("latin-1"))
    nc = gerar(s, tmp_path / "nc2", "maap", DIAS["maap"])
    p, = auditar(nc, raiz, "maap", servidor=FO.Servidor(s.as_uri(), tentativas=1))
    assert p["parecer"] == "confere" and "a massa no filtro cresce" in p["avisos"][0] and "não fecha em" in p["avisos"][0]


# ---------------------------------------------------------------- erros postos no gerador

def _torr(m):
    m.setitem(FF.CONVERSOES, ("Torr", "kPa"), lambda x: x * 0.1333)


def _mediana(m):
    antes = FF.agregar

    def agregar(ficha, tabela, passo):
        t = antes(ficha, tabela, passo)
        for k in [c for c in t if c.endswith("__media")]:
            t[k] = t[k].rolling(2, min_periods=1).mean()     # a média de 2 minutos, como a que o aparelho grava
        return t
    m.setattr(FF, "agregar", agregar)


def _marca(ap, marca):
    return lambda m: m.setitem(carregar(ap).ficha_leitura["leitura"]["tempo"], "marca", marca)


@pytest.mark.parametrize("ap,erro,onde", [("picarro", _torr, "cavity_pressure"), ("picarro", _mediana, "co2_dry"), 
                                          ("maap", _marca("maap", "inicio"), "bc_mass_concentration"), ("gnss", _marca("gnss", "fim"), "zenith_total_delay")])
def test_acha_o_erro_posto_no_programa_que_gera(raiz, tmp_path, monkeypatch, ap, erro, onde):
    s = tmp_path / "servidor"                                # outra pasta: a leitura do gerador guarda a última
    shutil.copytree(raiz / "servidor", s)
    with monkeypatch.context() as m:
        erro(m)
        gerar(s, tmp_path / "nc", ap, DIAS[ap])
    p, = auditar(tmp_path / "nc", raiz, ap)
    assert p["parecer"] == "não confere" and any(onde in x for x in p["problemas"]), p


# ---------------------------------------------------------------- o que ele achou de verdade no gerador, na versão 1.16.0

def test_arquivo_so_com_lixo_nao_derruba_o_dia(raiz, pasta):
    """01/12/2026: a serial ligada no meio de uma linha deixou um arquivo com uma linha estragada, e o gerador perdia 21 h."""
    with netCDF4.Dataset(so(pasta, "maap")) as ds:
        assert ds["bc_mass_concentration"][:].count() == 288 and "campina_maap_20261203" in ds.input_source
        assert ds.sampling_interval == "5 minutes" and ds.clock_offset.startswith("3.0 minutes")


def test_arquivo_que_cobre_varios_dias(raiz, tmp_path):
    """O arquivo do campo elétrico de 13/09/2023 vai até o dia 18, e o gerador só olhava 24 h dele."""
    nc = gerar(raiz / "servidor", tmp_path / "nc", "efm", "2026-05-09", "2026-05-11")
    assert [f.name.split(".")[2] for f in sorted((nc / "efm").glob("*.nc"))] == ["20260509", "20260510", "20260511"]
    assert {p["parecer"] for p in auditar(nc, raiz, "efm", "2026-05-09", "2026-05-11")} == {"confere"}


def test_logger_trocado(tmp_path):
    """O número de série era fixo na ficha; os arquivos de 2023 e 2024 são de outro logger."""
    s = tmp_path / "servidor" / "FieldMill" / "manual"
    s.mkdir(parents=True)
    (s / "EFM_ATTO_slow_2026_05_10_0001.dat").write_bytes(efm("2026-05-10 00:01:00", n=600).replace('"75467"', '"39525"').encode())
    (s / "EFM_ATTO_slow_2026_05_10_1001.dat").write_bytes(efm("2026-05-10 10:01:00", n=600).encode())
    nc = gerar(tmp_path / "servidor", tmp_path / "nc", "efm", "2026-05-10")
    with netCDF4.Dataset(so(nc, "efm")) as ds:
        assert ds.serial_number == "39525 (Campbell CR1000 logger), 75467 (Campbell CR1000 logger)"
    p, = auditar(nc, tmp_path, "efm")
    assert p["parecer"] == "confere", p


# ---------------------------------------------------------------- quais dias ele olha

@pytest.fixture
def quatro_dias(tmp_path):
    (tmp_path / "servidor/MAAP/MAAP_Campina").mkdir(parents=True)
    (tmp_path / "servidor/MAAP/MAAP_Campina/campina_maap_20261202").write_bytes(maap(n=1100).encode("latin-1"))
    nc = gerar(tmp_path / "servidor", tmp_path / "nc", "maap", "2026-12-02", "2026-12-05")
    assert len(list((nc / "maap").glob("*.nc"))) == 4
    return tmp_path


def test_dia_esquecido_so_e_cobrado_se_estiver_no_meio(quatro_dias):
    nc = quatro_dias / "nc" / "maap"

    def dias(**k):
        (quatro_dias / "nc" / "validacao" / "auditoria.json").unlink(missing_ok=True)
        return {p["dia"][8:]: p["parecer"] for p in auditar(quatro_dias / "nc", quatro_dias, "maap", "2026-11-30", "2026-12-08", **k)}
    next(nc.glob("*20261205*")).unlink()
    assert dias(aparelhos=None) == {"02": "confere", "03": "confere", "04": "confere"}              # ninguém é obrigado a gerar o dia 5
    next(nc.glob("*20261203*")).unlink()
    assert dias(aparelhos=None) == {"02": "confere", "03": "sem NetCDF", "04": "confere"}
    assert dias() == {"30": "sem dado", "01": "sem dado", "02": "confere", "03": "sem NetCDF", "04": "confere", "05": "sem NetCDF", "06": "sem dado",
                      "07": "sem dado", "08": "sem dado"}                                           # pedido pelo nome: cobra todos


def test_arquivo_novo_de_um_dia_antigo(raiz, pasta):
    """O bruto desses aparelhos chega com semanas de atraso: a auditoria de todo dia vê o arquivo novo, de quando for o dado."""
    vistos = {(p["aparelho"], p["dia"]) for p in AD.rodar(pasta, None, "2026-12-14", "2026-12-23", PR.carregar(), log=lambda *_: None, chuva=False, antigos=True,
                                                          servidor=FO.Servidor((raiz / "servidor").as_uri(), tentativas=1))["pareceres"]}
    assert vistos == set(DIAS.items())
    assert not auditar(pasta, raiz, "maap", "2026-12-14", "2026-12-23", aparelhos=None, antigos=True)               # já conferidos, e nada mudou


def test_linha_de_comando(raiz, pasta, monkeypatch, capsys):
    monkeypatch.setenv("ATTO_SERVIDOR", (raiz / "servidor").as_uri())
    assert AG.main(["--auditar", "--saida", str(pasta), "--aparelhos", "radar"]) == 2
    assert "não sei auditar radar" in capsys.readouterr().err
    assert AG.main(["--auditar", "--saida", str(pasta), "--aparelhos", "gnss", "--de", DIAS["gnss"]]) == 0
    assert "144 passos de 10 min e 24 variáveis iguais" in capsys.readouterr().out


def test_que_arquivos_tem_cada_dia(raiz):
    dia = pd.Timestamp("2026-12-19")
    pi = FO.Indice("picarro", [f"CFGDS2402-2026121{d}-{h:02d}3304Z-DataLog_User.dat" for d in (8, 9) for h in (0, 12, 22)] + ["outro.dat"])
    assert [n[10:25] for n in pi.do_dia(dia)] == ["20261218-223304", "20261219-003304", "20261219-123304", "20261219-223304"]
    ma = FO.Indice("maap", ["campina_maap_20261119", "campina_maap_20261215.txt", "campina_maap_20261219.txt", "202612.log", "campina_maap_20261220"])
    assert ma.do_dia(dia) == ["campina_maap_20261215.txt", "campina_maap_20261219.txt"]
    ca = FO.Indice("efm", ["EFM_ATTO_slow_2023_09_13_0001.dat", "EFM_ATTO_slow_2023_09_13_1201.dat", "EFM_ATTO_slow_2024_01_01_0001.dat"])
    assert ca.do_dia(pd.Timestamp("2023-09-17")) == ["EFM_ATTO_slow_2023_09_13_1201.dat"]
    s = FO.Servidor((raiz / "servidor").as_uri(), tentativas=1)
    assert len(s.listar("picarro", dia)) == 3 and len(s.listar("picarro", pd.Timestamp("2026-12-25"))) == 0          # sem pasta, sem medida
    assert len(FO.Copia(raiz / "servidor").listar("picarro", dia)) == 3
    assert FO.caminho("picarro", "CFGDS2402-20261219-000003Z-DataLog_User.dat") == "Picarro/2026/12/19/CFGDS2402-20261219-000003Z-DataLog_User.dat"
    assert np.isnan(OU.FONTE_DO_TEMPO.get("OUTRA", np.nan))


@pytest.mark.parametrize("ap", DIAS)
def test_a_figura_do_dia(raiz, tmp_path, ap):
    """Dava KeyError, e a rodada terminava com um aviso de figura. Agora cada aparelho tem o seu quadro."""
    achados = atto.processar([ap], [pd.Timestamp(DIAS[ap])], raiz / "servidor", tmp_path / "nc", baixar=False, log=lambda *_: None)
    assert not [a for a in achados if a.codigo == "FIGURAS"]
    assert (tmp_path / "nc" / "figuras" / f"dia_{DIAS[ap].replace('-', '')}.png").stat().st_size > 5_000
