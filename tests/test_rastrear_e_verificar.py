"""Do NetCDF ao bruto (--rastrear) e a checagem da máquina (--verificar)."""
import netCDF4
import pandas as pd
import pytest

from geracao_netcdf import atto, coleta as C, rastrear as R, verificar as VE
from tests.test_coleta import Servidor, servidor  # noqa: F401 - fixture
from tests.test_rotina_diaria import ftp, minutos, rd80, rotina  # noqa: F401 - fixtures


@pytest.fixture
def gerado(ftp, minutos, tmp_path):  # noqa: F811
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-20 12:00")
    rd80(ftp, minutos, tmp_path, "2026-12-20 12:00", "2026-12-21 00:00")
    rotina(tmp_path, "2026-12-21 11:00", recuperar=1)
    return tmp_path / "saida" / "rd80" / "attrd80CA.b1.20261220.000000.nc", tmp_path / "dados"


def test_do_netcdf_ao_bruto(gerado, ftp, capsys):  # noqa: F811
    nc, dados = gerado
    assert atto.main(["--rastrear", str(nc), "--dados", str(dados)]) == 0
    texto = capsys.readouterr().out
    assert "CONFERE: do NetCDF ao FTP" in texto and "idêntico nas" in texto
    assert ftp.base + "JOSS/trf/RD-20261220-120000.trf" in texto        # a URL de origem

    # um valor mudado no NetCDF aparece: os brutos não o geram
    with netCDF4.Dataset(nc, "a") as ds:
        ds["rain_rate"][600] = 123.0
    r = R.rastrear(nc, dados)
    assert r.completo and r.igual is False and "rain_rate" in r.refeito and not r.ok


def test_rastreio_do_arquivo_da_proposta(ftp, minutos, tmp_path):  # noqa: F811
    """O NetCDF feito com o esquema da proposta é refeito com ele, e não com o do grupo."""
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-21 00:00")
    rotina(tmp_path, "2026-12-21 11:00", recuperar=1, proposta=True)
    r = R.rastrear(tmp_path / "saida" / "rd80" / "attrd80CA.b1.20261220.000000.nc", tmp_path / "dados")
    assert r.ok, r.refeito


def test_bruto_que_mudou_ou_sumiu(gerado):
    nc, dados = gerado
    um, outro = sorted((dados / "JOSS" / "trf").glob("*.trf"))
    um.write_bytes(um.read_bytes() + b"\n")
    outro.unlink()
    r = R.rastrear(nc, dados)
    assert [b.situacao for b in r.brutos] == ["mudou", "sem cópia"] and r.igual is None and not r.ok
    assert "NÃO CONFERE" in R.texto(r)
    (dados / "manifesto.jsonl").unlink()
    assert {b.situacao for b in R.rastrear(nc, dados).brutos} == {"sem registro"}


def test_verificar_a_maquina(servidor, tmp_path, monkeypatch):  # noqa: F811
    linha = ('<a href="{n}">{n}</a></td><td align="right">{d}  </td><td align="right">2.2K</td>\n')
    Servidor.arquivos = {
        "/": b"ok",
        "/JOSS/trf/": linha.format(n="RD-20261221-072700.trf", d="2026-12-21 07:51").encode(),
        "/EstacaoMet/": linha.format(n="DADOS_ATTO_2026_12_20_0001.dat", d="2026-12-21 00:00").encode(),
        "/Parsivel/": b"<html>outra pagina</html>"}
    monkeypatch.setattr(C, "BASE", servidor)
    monkeypatch.delenv("ATTO_EMAIL_CONFIG", raising=False)
    agora = pd.Timestamp.now("UTC").tz_localize(None)
    itens = {i.nome: i for i in VE.verificar(tmp_path / "d", tmp_path / "s", str(tmp_path / "nao_ha.json"),
                                             agora=agora)}
    assert itens["Relógio"].nivel == VE.OK and "21/12/2026 07:51" in itens["RD-80"].texto
    assert itens["Parsivel²"].nivel == VE.ERRO and "mudou de formato" in itens["Parsivel²"].texto
    assert itens["Pasta de saída"].nivel in (VE.OK, VE.AVISO) and itens["E-mail"].nivel == VE.AVISO
    assert "1 erro(s)" in VE.texto(list(itens.values()))
    # um relógio 3 h adiantado erraria o "ontem"
    torto = {i.nome: i for i in VE._ftp(agora + pd.Timedelta(hours=3))}
    assert torto["Relógio"].nivel == VE.ERRO and "180 min adiantado" in torto["Relógio"].texto
    Servidor.falhas = [503]
    assert [i.nivel for i in VE._ftp(agora)] == [VE.ERRO]


def test_sem_configuracao_de_email_processa_mesmo_assim(ftp, minutos, tmp_path, capsys):  # noqa: F811
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-21 00:00")
    cod = atto.main(["--de", "2026-12-20", "--aparelhos", "rd80", "--dados", str(tmp_path / "dados"),
                     "--saida", str(tmp_path / "saida"), "--sem-figuras", "--avisar",
                     "--config-email", str(tmp_path / "nao_ha.json")])
    assert cod == 1 and "não encontrada" in capsys.readouterr().err
    assert len(list((tmp_path / "saida" / "rd80").glob("*.nc"))) == 1
