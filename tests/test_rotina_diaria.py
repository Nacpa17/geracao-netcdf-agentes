"""A rotina diária (atto-campina --ontem) com um FTP de mentira que recebe o dado em lote,
como o do LFA: ontem chega pela metade e se completa no dia seguinte."""
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import atto, autoconferencia as AC, aviso, coleta as C
from geracao_netcdf.estado import EmUso, Estado, Trava
from geracao_netcdf.sintetico import escrever_variante, simular_minutos
from tests.test_aviso import SMTPFalso, config

T = pd.Timestamp
CALADO = {"log": lambda *a: None}


class FTPFalso:
    """Pasta local no lugar do servidor, com a data de cada arquivo no índice."""

    def __init__(self, raiz: Path):
        self.raiz, self.datas, self.fora = raiz, {}, False
        self.base = raiz.as_uri() + "/"

    def por(self, caminho: str, corpo: bytes, data: str) -> None:
        p = self.raiz / caminho
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(corpo)
        self.datas[caminho] = data

    def listar(self, url: str):
        if self.fora:
            raise OSError("tempo esgotado")
        pasta = url[len(self.base):]
        achados = [C.Entrada(c.rsplit("/", 1)[1], self.base + c, d, "") for c, d in sorted(self.datas.items())
                   if c.rsplit("/", 1)[0] + "/" == pasta]
        if not achados:
            raise C.ArquivoNaoExiste(url)
        return achados


@pytest.fixture(scope="module")
def minutos():
    return simular_minutos("2026-12-20 00:00:00", n_minutos=4 * 1440, semente=3)


@pytest.fixture
def ftp(tmp_path, monkeypatch):
    f = FTPFalso(tmp_path / "servidor")
    original = C.Espelho
    monkeypatch.setattr(C, "listar", f.listar)
    monkeypatch.setattr(C, "Espelho", lambda raiz: original(raiz, base=f.base))
    return f


def rd80(ftp, minutos, tmp_path, de: str, ate: str) -> None:
    """Um arquivo do RD-80 com [de, ate), como o logger manda."""
    bloco = minutos[(minutos.index >= de) & (minutos.index < ate)]
    pasta = tmp_path / f"bruto_{T(de):%d%H}"
    arq, = escrever_variante("original", bloco, pasta, len(bloco))
    ftp.por(f"JOSS/trf/RD-{T(de):%Y%m%d-%H%M%S}.trf", arq.read_bytes(), f"{T(ate):%Y-%m-%d %H:%M}")


def rotina(tmp_path, agora: str, **kw):
    ontem = T(agora).normalize() - pd.Timedelta(days=1)
    kw = {"figuras": False, "recuperar": 2, **CALADO, **kw}
    achados = atto.processar(["rd80"], [ontem], tmp_path / "dados", tmp_path / "saida", ao_vivo=True,
                             agora=T(agora), **kw)
    return achados, json.loads((tmp_path / "saida" / "conferencia.json").read_text(encoding="utf-8"))


def codigos(achados, nivel=None):
    return [(a.codigo, a.dia) for a in achados if nivel is None or a.nivel == nivel]


def test_dia_pela_metade_nao_e_alerta_e_se_completa_sozinho(ftp, minutos, tmp_path):
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-21 00:00")
    rd80(ftp, minutos, tmp_path, "2026-12-21 00:00", "2026-12-21 08:00")
    achados, aud = rotina(tmp_path, "2026-12-22 11:00")
    assert not codigos(achados, AC.ALERTA) and codigos(achados, AC.ESPERA) == [("AGUARDANDO", "2026-12-21")]
    assert aud["refeitos"] == {"rd80": ["2026-12-20", "2026-12-21"]}
    assert "33% do dia por enquanto" in (tmp_path / "saida" / "CONFERENCIA.md").read_text(encoding="utf-8")

    # no dia seguinte chega o resto: o dia 21 é refeito, e o 20, que não mudou, não
    rd80(ftp, minutos, tmp_path, "2026-12-21 08:00", "2026-12-22 08:00")
    achados, aud = rotina(tmp_path, "2026-12-23 11:00", recuperar=3)
    assert aud["refeitos"] == {"rd80": ["2026-12-21", "2026-12-22"]}
    assert ("COBERTURA", "2026-12-21") in codigos(achados, AC.OK)
    dias = Estado(tmp_path / "saida").dias["rd80"]
    # (o dado sintético tem uns minutos de falha no dia 21, como o RD-80 de verdade)
    assert [dias[d]["passos_com_dado"] for d in ("2026-12-20", "2026-12-21", "2026-12-22")] == [1440, 1431, 480]

    # de novo, sem nada novo: não refaz nada
    _, aud = rotina(tmp_path, "2026-12-23 12:00", recuperar=3)
    assert aud["refeitos"] == {}


def test_maquina_desligada_recupera_os_dias_perdidos(ftp, minutos, tmp_path):
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-21 00:00")
    rotina(tmp_path, "2026-12-21 11:00", recuperar=1)
    for d in (21, 22, 23):
        rd80(ftp, minutos, tmp_path, f"2026-12-{d} 00:00", f"2026-12-{d + 1} 00:00")
    _, aud = rotina(tmp_path, "2026-12-24 11:00", recuperar=2)       # olharia só 22 e 23
    assert aud["refeitos"] == {"rd80": ["2026-12-21", "2026-12-22", "2026-12-23"]}


def test_ftp_fora_do_ar_e_um_alerta_so(ftp, minutos, tmp_path):
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-21 00:00")
    rotina(tmp_path, "2026-12-21 11:00")
    ftp.fora = True
    achados, _ = rotina(tmp_path, "2026-12-22 11:00")
    assert codigos(achados, AC.ALERTA) == [("FTP_FORA", "")]
    assert ("AGUARDANDO", "2026-12-21") in codigos(achados)


def test_um_email_por_ocorrencia(ftp, minutos, tmp_path, monkeypatch):
    monkeypatch.setenv("ATTO_SMTP_SENHA", "senha-de-teste")
    SMTPFalso.caixa.clear()
    cfg = aviso.carregar_config(config(tmp_path))
    correio = {"aviso_cfg": cfg, "smtp": SMTPFalso, "recuperar": 1}
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-20 08:00")

    def assuntos():
        return [m["Subject"] for *_, m in SMTPFalso.caixa]

    rotina(tmp_path, "2026-12-21 11:00", **correio)              # 27 h: o ritmo normal do lote
    assert assuntos() == []
    rotina(tmp_path, "2026-12-22 11:00", **correio)              # 51 h: parou de chegar
    assert assuntos() == ["[ATTO-Campina] 1 alerta(s): RD-80"]
    for dia in range(23, 29):
        rotina(tmp_path, f"2026-12-{dia} 11:00", **correio)      # continua: não repete todo dia
    assert len(assuntos()) == 1
    rotina(tmp_path, "2026-12-29 10:59", **correio)              # 7 dias (menos 1 min): lembrete
    assert assuntos()[1:] == ["[ATTO-Campina] continua: RD-80"]
    corpo = SMTPFalso.caixa[-1][-1].get_body().get_content()
    assert "desde 22/12/2026" in corpo and "conferencia.json" in [
        a.get_filename() for a in SMTPFalso.caixa[-1][-1].iter_attachments()]

    voltou = minutos.set_axis(minutos.index + pd.Timedelta(days=9))
    rd80(ftp, voltou, tmp_path, "2026-12-29 00:00", "2026-12-30 08:00")
    rotina(tmp_path, "2026-12-30 11:00", **correio)
    assert assuntos()[2:] == ["[ATTO-Campina] voltou ao normal: RD-80"]
    assert Estado(tmp_path / "saida").ocorrencias == {}
    rotina(tmp_path, "2026-12-30 12:00", **correio)
    assert len(assuntos()) == 3


def test_email_que_nao_saiu_e_mandado_na_proxima(ftp, minutos, tmp_path, monkeypatch):
    monkeypatch.setenv("ATTO_SMTP_SENHA", "senha-de-teste")
    SMTPFalso.caixa.clear()
    cfg = aviso.carregar_config(config(tmp_path))
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-20 08:00")

    class Fora(SMTPFalso):
        def send_message(self, msg):
            raise OSError("sem rede")
    achados, _ = rotina(tmp_path, "2026-12-22 11:00", aviso_cfg=cfg, smtp=Fora)
    assert "EMAIL" in [c for c, _ in codigos(achados, AC.ALERTA)] and not SMTPFalso.caixa
    rotina(tmp_path, "2026-12-23 11:00", aviso_cfg=cfg, smtp=SMTPFalso)
    assert len(SMTPFalso.caixa) == 1


def test_dia_seco_nao_fecha_o_alerta_do_relogio():
    agora = pd.Timestamp("2026-12-22 11:00", tz="UTC").to_pydatetime()
    ruim = AC.Achado("parsivel2+rd80", AC.ALERTA, "RELOGIO", "1 h mais tarde")
    seco = AC.Achado("parsivel2+rd80", AC.OK, "RELOGIO_SEM_CONFERENCIA", "pouca chuva")
    certo = AC.Achado("parsivel2+rd80", AC.OK, "RELOGIO", "batem")
    oc, aps = {}, ["rd80", "parsivel2"]
    aviso.atualizar_ocorrencias(oc, [ruim], aps, agora)
    oc["parsivel2+rd80|RELOGIO"]["avisado_em"] = agora.isoformat()
    assert aviso.atualizar_ocorrencias(oc, [seco], aps, agora) == [] and oc
    assert aviso.atualizar_ocorrencias(oc, [certo], ["met_campina"], agora) == [] and oc   # não foi olhado
    fechada, = aviso.atualizar_ocorrencias(oc, [certo], aps, agora)
    assert fechada["codigo"] == "RELOGIO" and not oc


def test_netcdf_reprovado_fica_fora_da_entrega(ftp, minutos, tmp_path, monkeypatch):
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-21 00:00")
    aprovar = AC.netcdf
    monkeypatch.setattr(AC, "netcdf", lambda ap, arq, esq, dia="": AC.Achado(
        ap, AC.ALERTA, "NETCDF_REPROVADO", "NetCDF reprovado no validador: teste", dia))
    achados, _ = rotina(tmp_path, "2026-12-21 11:00")
    pasta = tmp_path / "saida" / "rd80"
    assert "reprovados" in next(a.mensagem for a in achados if a.codigo == "NETCDF_REPROVADO")
    assert not list(pasta.glob("*.nc")) and len(list((pasta / "reprovados").glob("*.nc"))) == 1
    monkeypatch.setattr(AC, "netcdf", aprovar)
    rotina(tmp_path, "2026-12-21 12:00", refazer=True)
    assert len(list(pasta.glob("*.nc"))) == 1 and not list((pasta / "reprovados").glob("*.nc"))


def test_uma_execucao_por_vez(ftp, minutos, tmp_path):
    rd80(ftp, minutos, tmp_path, "2026-12-20 00:00", "2026-12-21 00:00")
    saida = tmp_path / "saida"
    with Trava(saida):
        with pytest.raises(EmUso, match="outra execução"):
            rotina(tmp_path, "2026-12-21 11:00")
    # a trava de uma execução que morreu vence sozinha
    (saida / ".em_uso").write_text("999999", encoding="utf-8")
    os.utime(saida / ".em_uso", (0, 0))
    rotina(tmp_path, "2026-12-21 11:00")
    assert not (saida / ".em_uso").exists()


def test_reprocessar_o_passado_nao_parece_troca_de_aparelho(tmp_path):
    e = Estado(tmp_path)
    for d, s in (("2024-01-20", "390637"), ("2026-12-10", "452948")):
        e.anotar("parsivel2", T(d), {"serial": s, "passos_com_dado": 1440, "passos": 1440})
    assert e.serial_antes("parsivel2", T("2026-12-11")) == "452948"
    assert e.serial_antes("parsivel2", T("2024-01-21")) == "390637"        # e não 452948
    assert e.serial_antes("parsivel2", T("2024-01-20")) is None


def test_relogio_que_se_perde_em_alguns_dias():
    # três dias com uma pancada de 40 min cada; no último, o relógio anda 2 min adiantado
    rng = np.random.default_rng(1)
    tempos = pd.date_range("2026-12-20", periods=3 * 1440, freq="min")
    chuva = pd.Series(0.0, index=tempos)
    for d in range(3):
        chuva.iloc[d * 1440 + 600: d * 1440 + 640] = rng.gamma(1.0, 15.0, 40)
    outro = chuva * rng.normal(1.0, 0.05, len(chuva))
    ok = AC.relogios(outro, chuva)
    assert ok.nivel == AC.OK and len(ok.detalhes["dias"]) == 3
    t = pd.Series(tempos)
    torto = pd.Series(outro.to_numpy(), index=pd.DatetimeIndex(
        t.where(t < "2026-12-22", t + pd.Timedelta(minutes=2))))
    a = AC.relogios(torto, chuva)
    assert a.nivel == AC.ALERTA and a.detalhes["defasagem_min"] == 2 and "em 22/12 " in a.mensagem
    assert AC.relogios(torto, chuva, tolerancia_min=2).nivel == AC.OK      # o pluviômetro pode atrasar


def test_pluviometro_que_nunca_ve_a_chuva():
    dias = {f"2024-01-{d:02d}": {"rd80": c, "parsivel2": c * 0.95, "met_campina": 0.0 if d != 9 else c / 2}
            for d, c in ((5, 17.9), (9, 23.6), (11, 30.0), (12, 3.9), (13, 0.0))}
    a, = AC.chuva_perdida(dias)
    assert a.aparelho == "met_campina" and "3 dos 4 dias chuvosos" in a.mensagem
    assert AC.chuva_perdida({k: v for k, v in dias.items() if k <= "2024-01-09"}) == []
    # só dois aparelhos: precisa de uma diferença maior
    assert AC.totais("2024-01-12", {"rd80": 3.9, "met_campina": 0.0})[0].aparelho == "met_campina"
    assert AC.totais("2024-01-12", {"rd80": 3.9, "met_campina": 1.0}) == []
