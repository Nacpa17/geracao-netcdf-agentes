"""O que uma pessoa aceitou vira marca no NetCDF: nos minutos exatos, com o nome dela, e sem mexer em valor nenhum.
Quem põe a marca é o gerador; quem confere é o segundo agente, com código dele."""
import gzip
import json
import random
import shutil
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import atto, decisoes as DE
from geracao_netcdf.atto import arquivo_do_esquema
from geracao_netcdf.estado import Estado
from geracao_netcdf.utils import abrir_nc
from geracao_netcdf.validacao import auditor as AD, dados as DA, defeitos as DF, fonte as FO, parecer as PC, protocolo as PR
from geracao_netcdf.validador import validar

DADOS = Path(__file__).resolve().parent / "dados" / "atto"
DIA = pd.Timestamp("2024-01-20")
QC = {"rd80": "qc_number_detected_particles", "met_campina": "qc_tbrg_precip_rate", "parsivel2": "qc_precip_rate"}


@pytest.fixture(scope="module")
def dados(tmp_path_factory) -> Path:
    """O trecho real de 20/01/2024 (19:30 a 20:09 UTC), arrumado como no servidor do grupo."""
    s = tmp_path_factory.mktemp("servidor")
    for pasta in ("JOSS/trf", "EstacaoMet", "Curadoria_Parsivel/2024/01/20", "Parsivel"):
        (s / pasta).mkdir(parents=True)
    shutil.copy(DADOS / "RD-20240120-193000.trf", s / "JOSS" / "trf")
    shutil.copy(DADOS / "DADOS_ATTO_2024_01_20_0001.dat", s / "EstacaoMet")
    trecho = gzip.decompress((DADOS / "parsivel_20240120_trecho.txt.gz").read_bytes())
    (s / "Curadoria_Parsivel/2024/01/20/parsivel_20240120.txt").write_bytes(trecho)
    (s / "Parsivel" / "Parsivel2_ATTO_Campina_20240110.gz").write_bytes(gzip.compress(trecho))
    return s


def gerar(saida: Path, dados: Path, *mais) -> Path:
    assert atto.main(["--de", "2024-01-20", "--dados", str(dados), "--saida", str(saida), "--sem-baixar", "--sem-figuras", *mais]) in (0, 1)
    return saida


@pytest.fixture(scope="module")
def sem_decisao(dados, tmp_path_factory) -> dict[str, Path]:
    r = tmp_path_factory.mktemp("gerados")
    return {"grupo": gerar(r / "grupo", dados), "proposta": gerar(r / "proposta", dados, "--proposta")}


@pytest.fixture
def pasta(sem_decisao, tmp_path) -> Path:
    """Uma cópia da saída com o esquema da proposta, que tem as marcas nos três aparelhos."""
    shutil.copytree(sem_decisao["proposta"], tmp_path / "nc")
    return tmp_path / "nc"


def responder(saida: Path, id_: str, aparelho: str, causa: str, trechos: list, resposta: str = "aceita", por: str = "Fulana de Tal", quando: str | None = None) -> None:
    """Como `decidir` grava."""
    trechos = [[f"2024-01-20 {a}" if len(a) == 5 else a, f"2024-01-20 {b}" if len(b) == 5 else b] for a, b in trechos]
    quando = quando or f"{pd.Timestamp.now('UTC'):%Y-%m-%d %H:%M}"
    (saida / "validacao").mkdir(exist_ok=True)
    with open(saida / "validacao" / "decisoes.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": id_, "resposta": resposta, "por": por, "nota": "", "quando_utc": quando, "recomendacao": {
            "aparelho": aparelho, "de": trechos[0][0], "ate": trechos[-1][1], "causa": causa, "o_que_fazer": "marcar", "trechos": trechos}}, ensure_ascii=False) + "\n")


def ler(saida: Path, ap: str) -> dict[str, np.ndarray]:
    with abrir_nc(next((saida / ap).glob("*.nc"))) as ds:
        ds.set_auto_maskandscale(False)
        return {n: np.asarray(ds[n][...]) for n in ds.variables} | {"@decisoes": getattr(ds, "quality_decisions", None)}


def minutos(*trechos) -> np.ndarray:
    m = np.zeros(1440, dtype=bool)
    for a, b in trechos:
        i, j = (int(x[:2]) * 60 + int(x[3:]) for x in (a, b))
        m[i:j] = True
    return m


def auditar(saida: Path, dados: Path, de=DIA, ate=DIA, **k) -> dict[str, dict]:
    r = AD.rodar(saida, None, de, ate, PR.carregar(), servidor=FO.Servidor(dados.as_uri(), tentativas=1), chuva=False, log=lambda *_: None, **k)
    return {p["aparelho"]: p for p in r["pareceres"]}


# ---------------------------------------------------------------- o gerador

def test_marca_os_minutos_aceitos_e_nenhum_valor_muda(pasta, sem_decisao, dados):
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["2024-01-19 08:00", "19:45"]])
    responder(pasta, "RAAAAA2", "met_campina", "relogio", [["19:40", "19:50"]])
    responder(pasta, "RAAAAA3", "rd80", "surto", [["19:33", "19:35"], ["19:51", "19:52"]])
    responder(pasta, "RAAAAA4", "parsivel2", "laser_fraco", [["19:50", "2024-01-22 00:00"]], por="Conceição Corrêa")
    responder(pasta, "RAAAAA5", "rd80", "surto", [["2023-05-01 10:00", "2023-05-01 10:05"]])                       # de outro dia
    r = atto.aplicar_decisoes(["rd80", "parsivel2", "met_campina"], dados, pasta, baixar=False, proposta=True, log=lambda *_: None)
    assert {a: (x["refeitos"], x["dias_marcados"], x["sem_bruto"]) for a, x in r.items()} == dict.fromkeys(("rd80", "parsivel2", "met_campina"), (1, 1, 0))
    esperado = {
        "rd80": {"qc_number_detected_particles": [(128, [("19:33", "19:35"), ("19:51", "19:52")])]},
        "parsivel2": {f"qc_{n}": [(16, [("19:50", "24:00")])] for n in
                      ("precip_rate", "weather_code", "equivalent_radar_reflectivity_ott", "number_detected_particles", "mor_visibility", "snow_depth_intensity")},
        "met_campina": {**{f"qc_{n}": [(16, [("19:40", "19:50")])] for n in ("temp_mean", "rh_mean", "atmos_pressure", "wspd_mean", "wdir_mean")},
                        **{f"qc_{n}": [(8, [("00:00", "19:45")]), (16, [("19:40", "19:50")])] for n in ("tbrg_precip_total", "tbrg_precip_rate")}}}
    for ap, marcadas in esperado.items():
        antes, depois = ler(sem_decisao["proposta"], ap), ler(pasta, ap)
        assert antes.pop("@decisoes") == "none" and set(antes) == set(depois) - {"@decisoes"}
        for n, x in antes.items():
            for bit, trechos in marcadas.get(n, []):
                x = x | np.where(minutos(*trechos), bit, 0)
            assert np.array_equal(x, depois[n], equal_nan=x.dtype.kind == "f"), f"{ap}: {n}"
        nc = next((pasta / ap).glob("*.nc"))
        res = validar(nc, arquivo_do_esquema(ap, True), padrao="arm")
        assert not res.erros and not res.avisos, res.texto()
    textos = {ap: ler(pasta, ap)["@decisoes"].splitlines() for ap in esperado}
    hoje = f"{pd.Timestamp.now('UTC'):%Y-%m-%d}"
    assert textos["rd80"] == [f"RAAAAA3: counts recorded at power failures, not rain; 2 parts between 19:33 and 19:52 UTC; bad; accepted by Fulana de Tal on {hoje}"]
    assert textos["met_campina"][0] == f"RAAAAA1: clogged rain gauge; 00:00 to 19:45 UTC; bad; accepted by Fulana de Tal on {hoje}"
    assert len(textos["met_campina"]) == 2 and textos["parsivel2"] == [f"RAAAAA4: weak laser signal; 19:50 to 24:00 UTC; suspect; accepted by Conceição Corrêa on {hoje}"]
    assert {p["parecer"] for p in auditar(pasta, dados).values()} == {"confere"}
    # de novo, nada a fazer: não refaz à toa
    r = atto.aplicar_decisoes(["rd80", "parsivel2", "met_campina"], dados, pasta, baixar=False, proposta=True, log=lambda *_: None)
    assert {x["refeitos"] for x in r.values()} == {0}


def test_vale_a_ultima_resposta(tmp_path):
    def aceitas():
        return [(x.id, x.causa, [(f"{a:%H:%M}", f"{b:%H:%M}") for a, b in x.trechos]) for x in DE.aceitas(tmp_path, "rd80")]
    assert aceitas() == []
    responder(tmp_path, "RAAAAA1", "rd80", "surto", [["10:00", "10:30"], ["11:00", "11:10"]])
    responder(tmp_path, "RAAAAA2", "rd80", "falsa_chuva", [["10:20", "10:25"]])
    responder(tmp_path, "RAAAAA3", "rd80", "surto", [["10:10", "10:20"]], "recusada")          # tira o miolo da primeira, e não toca na outra causa
    assert aceitas() == [("RAAAAA1", "surto", [("10:00", "10:10"), ("10:20", "10:30"), ("11:00", "11:10")]), ("RAAAAA2", "falsa_chuva", [("10:20", "10:25")])]
    responder(tmp_path, "RAAAAA1", "rd80", "surto", [["10:00", "10:30"]])                       # aceitou de novo, depois da recusa
    assert aceitas() == [("RAAAAA2", "falsa_chuva", [("10:20", "10:25")]), ("RAAAAA1", "surto", [("10:00", "10:30")])]
    responder(tmp_path, "RAAAAA1", "rd80", "surto", [["10:00", "10:30"]], "recusada")
    assert [x[0] for x in aceitas()] == ["RAAAAA2"]
    assert DE.aceitas(tmp_path, "met_campina") == []


def test_o_rd80_do_grupo_continua_igual(sem_decisao, dados, tmp_path, capsys):
    """O esquema do grupo não tem o bit: sem --proposta, a decisão não muda o arquivo, e o comando diz por quê."""
    saida = tmp_path / "nc"
    shutil.copytree(sem_decisao["grupo"], saida)
    antes = next((saida / "rd80").glob("*.nc")).read_bytes()
    responder(saida, "RAAAAA3", "rd80", "surto", [["19:33", "19:35"]])
    assert atto.main(["--aplicar-decisoes", "--dados", str(dados), "--saida", str(saida), "--sem-baixar"]) == 0
    assert "1 decisão(ões) aceita(s), e o esquema do grupo não tem onde marcar. Com --proposta" in capsys.readouterr().out
    assert next((saida / "rd80").glob("*.nc")).read_bytes() == antes
    p = auditar(saida, dados)["rd80"]
    assert p["parecer"] == "confere" and p["sem_onde_marcar"] == ["RAAAAA3"]
    assert "a marca não está em 1 arquivo, de 20/01/2024, porque o arquivo não tem o bit" in (saida / "validacao" / "AUDITORIA.md").read_text(encoding="utf-8")


def rotina(saida: Path, dados: Path, ontem: str) -> list:
    return atto.processar(["met_campina"], [pd.Timestamp(ontem)], dados, saida, baixar=False, ao_vivo=True, figuras=False, log=lambda *_: None, proposta=True,
                          agora=pd.Timestamp(ontem) + pd.Timedelta(36, unit="h"))


def test_a_rotina_do_dia_acerta_os_dias_antigos(pasta, dados):
    """A decisão é sobre um dia de quase dois anos antes, muito fora da janela de 10 dias. O dia volta sem virar alerta."""
    qc, dia = QC["met_campina"], Estado(pasta).dia("met_campina", DIA)
    assert dia["decisoes"] == "" and not ler(pasta, "met_campina")[qc][1180] & 8
    rotina(pasta, dados, "2025-11-20")
    assert Estado(pasta).dia("met_campina", DIA)["processado_em"] == dia["processado_em"]                          # sem decisão, ninguém mexe nele
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]])
    achados = rotina(pasta, dados, "2025-11-21")
    assert (ler(pasta, "met_campina")[qc] & 8 > 0).sum() == 45 and Estado(pasta).dia("met_campina", DIA)["decisoes"]
    assert not any(a.dia == "2024-01-20" for a in achados)
    assert "## Refeitos pelas decisões" in (pasta / "CONFERENCIA.md").read_text(encoding="utf-8")
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]], "recusada")                       # e desfaz do mesmo jeito
    rotina(pasta, dados, "2025-11-22")
    x = ler(pasta, "met_campina")
    assert not (x[qc] & 8).any() and x["@decisoes"] == "none" and Estado(pasta).dia("met_campina", DIA)["decisoes"] == ""
    assert "Refeitos pelas decisões" not in (rotina(pasta, dados, "2025-11-23") and (pasta / "CONFERENCIA.md").read_text(encoding="utf-8"))


def test_sem_o_bruto_o_arquivo_fica_como_estava(pasta, tmp_path):
    antes = next((pasta / "met_campina").glob("*.nc")).read_bytes()
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]])
    (tmp_path / "vazio").mkdir()
    r = atto.aplicar_decisoes(["met_campina"], tmp_path / "vazio", pasta, baixar=False, log=lambda *_: None)
    assert r["met_campina"]["sem_bruto"] == 1 and r["met_campina"]["refeitos"] == 0 and next((pasta / "met_campina").glob("*.nc")).read_bytes() == antes
    achados = rotina(pasta, tmp_path / "vazio", "2025-11-21")
    assert [a.nivel for a in achados if a.codigo == "DECISAO_SEM_BRUTO"] == ["aviso"]


def test_marca_tambem_o_arquivo_que_nao_esta_no_livro(pasta, dados):
    """NetCDFs trazidos de outra pasta, sem o estado.json."""
    (pasta / "estado.json").unlink()
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]])
    r = atto.aplicar_decisoes(["rd80", "met_campina"], dados, pasta, baixar=False, log=lambda *_: None)
    assert r == {"met_campina": {"decisoes": 1, "refeitos": 1, "sem_bruto": 0, "tem_marca": True, "dias_marcados": 1}}
    assert (ler(pasta, "met_campina")[QC["met_campina"]] & 8 > 0).sum() == 45


def test_linha_cortada_nao_para_a_rotina_nem_apaga_as_outras(pasta, dados):
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]])
    p = pasta / "validacao" / "decisoes.jsonl"
    with open(p, "a", encoding="utf-8") as f:
        f.write('{"id": "RAAAAA2", "resposta": "acei')                          # a energia caiu aqui
    achados = rotina(pasta, dados, "2025-11-21")
    assert [a.nivel for a in achados if a.codigo == "DECISAO_ILEGIVEL"] == ["aviso"]
    assert (ler(pasta, "met_campina")[QC["met_campina"]] & 8 > 0).sum() == 45 and auditar(pasta, dados)["met_campina"]["marcas"] == ["RAAAAA1"]
    rec = {"id": "RAAAAA3", "aparelho": "met_campina", "de": "2024-01-20 19:50", "ate": "2024-01-20 19:55", "causa": "entupido", "o_que_fazer": "não usar"}
    (pasta / "validacao" / "recomendacoes.json").write_text(json.dumps([rec]), encoding="utf-8")
    PC.decidir(pasta / "validacao", "RAAAAA3", "aceita", "Fulana   de Tal ")                                  # a próxima não se emenda na cortada
    assert [(d["id"], d["por"]) for d in PC.ler_decisoes(pasta / "validacao").values()] == [("RAAAAA1", "Fulana de Tal"), ("RAAAAA3", "Fulana de Tal")]


def test_nada_aceito_nada_a_fazer(pasta, dados, capsys):
    assert atto.main(["--aplicar-decisoes", "--dados", str(dados), "--saida", str(pasta), "--sem-baixar", "--proposta"]) == 0
    assert "Nenhuma decisão aceita" in capsys.readouterr().out


def test_rastrear_refaz_com_as_mesmas_decisoes(sem_decisao, dados, tmp_path):
    from geracao_netcdf import coleta as C, rastrear as RT
    saida, meus = tmp_path / "nc", tmp_path / "dados"
    shutil.copytree(sem_decisao["proposta"], saida)
    shutil.copytree(dados, meus)
    e = C.Espelho(meus)
    for p in sorted(meus.rglob("*.dat")):                                       # o manifesto que a coleta teria escrito
        with open(meus / "manifesto.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"arquivo": p.relative_to(meus).as_posix(), "url": "ftp", "sha256": e.sha(p), "baixado_em": "2026-01-01"}) + "\n")
    responder(saida, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]])
    nc = next((saida / "met_campina").glob("*.nc"))
    r = RT.rastrear(nc, meus)
    if not r.completo:
        pytest.skip("o manifesto daqui não é o da coleta")
    assert not r.igual and "as decisões que o arquivo cita não são as que estão em" in r.refeito
    atto.aplicar_decisoes(["met_campina"], meus, saida, baixar=False, log=lambda *_: None)
    assert RT.rastrear(nc, meus).igual


# ---------------------------------------------------------------- o segundo agente confere

def aplicar(saida, dados):
    atto.aplicar_decisoes(["rd80", "parsivel2", "met_campina"], dados, saida, baixar=False, proposta=True, log=lambda *_: None)


@pytest.fixture
def marcada(pasta, dados) -> Path:
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["2024-01-19 08:00", "19:45"]])
    responder(pasta, "RAAAAA3", "rd80", "surto", [["19:33", "19:35"], ["19:51", "19:52"]])
    responder(pasta, "RAAAAA4", "parsivel2", "laser_fraco", [["19:50", "2024-01-22 00:00"]])
    aplicar(pasta, dados)
    return pasta


def test_o_auditor_confere_as_marcas(marcada, dados):
    r = auditar(marcada, dados)
    assert {a: p["parecer"] for a, p in r.items()} == dict.fromkeys(QC, "confere"), r
    assert {a: p["marcas"] for a, p in r.items()} == {"rd80": ["RAAAAA3"], "parsivel2": ["RAAAAA4"], "met_campina": ["RAAAAA1"]}
    assert "a marca está em 1 arquivo, de 20/01/2024, nos minutos certos" in (marcada / "validacao" / "AUDITORIA.md").read_text(encoding="utf-8")
    assert auditar(marcada, dados) == {}                                        # já auditados, com as mesmas decisões


ESTRAGOS = {
    "um minuto a menos": ("met_campina", lambda ds: ds["qc_tbrg_precip_rate"].__setitem__(1184, 0), "qc_tbrg_precip_rate difere em 1 minutos"),
    "um minuto a mais": ("met_campina", lambda ds: ds["qc_tbrg_precip_rate"].__setitem__(1185, 8), "qc_tbrg_precip_rate difere em 1 minutos"),
    "o bit errado": ("rd80", lambda ds: ds["qc_number_detected_particles"].__setitem__(slice(None), np.where(
        ds["qc_number_detected_particles"][:] & 128, ds["qc_number_detected_particles"][:] ^ 384, ds["qc_number_detected_particles"][:])), "difere em 3 minutos"),
    "só numa das variáveis": ("met_campina", lambda ds: ds["qc_tbrg_precip_total"].__setitem__(slice(None), ds["qc_tbrg_precip_total"][:] & 7), "qc_tbrg_precip_total difere em"),
    "numa variável que não devia": ("parsivel2", lambda ds: ds["qc_sensor_voltage"].__setitem__(slice(1190, 1195), ds["qc_sensor_voltage"][1190:1195] | 16), "qc_sensor_voltage difere em 5"),
    "o nome de outra pessoa": ("rd80", lambda ds: ds.setncattr("quality_decisions", ds.quality_decisions.replace("Fulana de Tal", "Sicrano")), "o texto de quality_decisions"),
    "o texto sumiu": ("rd80", lambda ds: ds.setncattr("quality_decisions", "none"), "não cita RAAAAA3, que foi aceita"),
    "o atributo sumiu": ("rd80", lambda ds: ds.delncattr("quality_decisions"), "falta o atributo quality_decisions"),
    "a chuva apagada": ("met_campina", lambda ds: ds["tbrg_precip_rate"].__setitem__(slice(1170, 1185), np.ma.masked), "tbrg_precip_rate difere"),
}


@pytest.mark.parametrize("qual", ESTRAGOS)
def test_o_auditor_acha_a_marca_errada(marcada, dados, qual):
    ap, estragar, diz = ESTRAGOS[qual]
    with netCDF4.Dataset(next((marcada / ap).glob("*.nc")), "a") as ds:
        estragar(ds)
    p = auditar(marcada, dados)[ap]
    assert p["parecer"] == "não confere" and any(diz in x for x in p["problemas"]), p["problemas"]


def test_o_auditor_acha_o_erro_do_gerador(pasta, dados, monkeypatch):
    """Um erro de uma unidade no código que marca: o auditor não o repete, porque o dele é outro."""
    certo = DE.marcar
    monkeypatch.setattr(DE, "marcar", lambda v, bits, tempos, hoje: certo(v, bits, tempos - pd.Timedelta(1, unit="min"), hoje))
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]])
    aplicar(pasta, dados)
    p = auditar(pasta, dados)["met_campina"]
    assert p["parecer"] == "não confere" and "difere em 2 minutos (às 19:00" in " ".join(p["problemas"])


def test_marca_que_ninguem_aceitou(marcada, dados):
    (marcada / "validacao" / "decisoes.jsonl").unlink()
    r = auditar(marcada, dados)
    assert {p["parecer"] for p in r.values()} == {"não confere"} and "cita RAAAAA3, que ninguém aceitou para este dia" in r["rd80"]["problemas"][0]


def test_decisao_nova_ainda_a_caminho(pasta, dados):
    """Entre a resposta da pessoa e a rotina do dia seguinte, o arquivo está certo, só atrasado. Dois dias depois, é problema."""
    auditar(pasta, dados)
    responder(pasta, "RAAAAA1", "met_campina", "entupido", [["19:00", "19:45"]])
    r = auditar(pasta, dados)
    assert set(r) == {"met_campina"} and r["met_campina"]["parecer"] == "confere" and r["met_campina"]["a_caminho"] == ["RAAAAA1"]       # só o dia de que se falou
    assert "a marca ainda não chegou a 1 arquivo" in (pasta / "validacao" / "AUDITORIA.md").read_text(encoding="utf-8")
    assert set(auditar(pasta, dados)) == {"met_campina"}                                # enquanto não chega, ele volta a olhar
    aplicar(pasta, dados)
    assert auditar(pasta, dados)["met_campina"]["marcas"] == ["RAAAAA1"] and auditar(pasta, dados) == {}
    # aceita uma segunda, que não chega; a primeira continua conferida
    responder(pasta, "RAAAAA2", "met_campina", "relogio", [["19:40", "19:50"]])
    p = auditar(pasta, dados)["met_campina"]
    assert (p["parecer"], p["marcas"], p["a_caminho"]) == ("confere", ["RAAAAA1"], ["RAAAAA2"])
    velha = (pasta / "validacao" / "decisoes.jsonl").read_text(encoding="utf-8").splitlines()
    d = json.loads(velha[1]) | {"quando_utc": f"{pd.Timestamp.now('UTC') - pd.Timedelta(50, unit='h'):%Y-%m-%d %H:%M}"}
    (pasta / "validacao" / "decisoes.jsonl").write_text(velha[0] + "\n" + json.dumps(d) + "\n", encoding="utf-8")
    p = auditar(pasta, dados)["met_campina"]
    assert p["parecer"] == "não confere" and "ainda está como antes da decisão RAAAAA2 (aceita por Fulana de Tal" in p["problemas"][0]


def test_dias_antigos_voltam_a_ser_auditados_so_pela_decisao(marcada, dados):
    def de_todo_dia(**k) -> dict[str, dict]:
        """O --ontem de quase três anos depois: a janela é de dez dias, e só a decisão traz o dia antigo de volta."""
        r = AD.rodar(marcada, None, pd.Timestamp("2026-12-11"), pd.Timestamp("2026-12-20"), PR.carregar(), servidor=FO.Servidor(dados.as_uri(), tentativas=1),
                     chuva=False, log=lambda *_: None, **k)
        return {p["aparelho"]: p for p in r["pareceres"] if p["dia"] == "2024-01-20"}
    assert de_todo_dia() == {}
    assert {a: p["parecer"] for a, p in de_todo_dia(antigos=True).items()} == dict.fromkeys(QC, "confere")
    assert de_todo_dia(antigos=True) == {}
    responder(marcada, "RAAAAA1", "met_campina", "entupido", [["2024-01-19 08:00", "19:45"]], "recusada")
    aplicar(marcada, dados)
    (ap, p), = de_todo_dia(antigos=True).items()
    assert ap == "met_campina" and p["parecer"] == "confere" and "marcas" not in p


@pytest.mark.parametrize("itens", [["Q4"], ["Q5"], ["Q1", "Q5"], ["Q3"], ["Q2", "Q3", "Q5"]])
def test_o_auditor_entende_so_uma_parte_aprovada(dados, tmp_path, itens, monkeypatch):
    """O grupo pode aprovar só alguns itens do arquivo do RD-80, e o auditor tem de seguir o que o arquivo diz de si."""
    import subprocess
    import sys

    from geracao_netcdf.aparelhos import caminho_do_aparelho
    raiz = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-I", str(raiz / "scripts/esquema_rd80_proposta_arm.py"), str(caminho_do_aparelho("rd80") / "netCDF_info.json"),
                    str(tmp_path / "parte.json"), "--itens", "A5", *itens], check=True, capture_output=True)
    certo = arquivo_do_esquema
    monkeypatch.setattr(atto, "arquivo_do_esquema", lambda ap, proposta=False: tmp_path / "parte.json" if ap == "rd80" and proposta else certo(ap, proposta))
    saida = tmp_path / "nc"
    responder_antes = [["19:33", "19:35"], ["19:51", "19:52"]]
    saida.mkdir()
    responder(saida, "RAAAAA3", "rd80", "surto", responder_antes)
    gerar(saida, dados, "--proposta", "--aparelhos", "rd80")
    p = auditar(saida, dados)["rd80"]
    assert p["parecer"] == "confere", p["problemas"]
    assert p.get("marcas") == (["RAAAAA3"] if "Q5" in itens else None) and p.get("sem_onde_marcar") == (None if "Q5" in itens else ["RAAAAA3"])
    assert ("num_drop_dead_time_corrected" in ler(saida, "rd80")) == ("Q3" in itens)


def test_os_dois_codigos_concordam_em_respostas_sorteadas(tmp_path):
    """Trezentas histórias de aceites e recusas, com trechos que se cruzam: o gerador subtrai intervalos, e o auditor pinta minutos."""
    sorteio = random.Random(5)
    bits = {"bad": 4, "suspect": 5, "variables": {"default": ["qc_a"]}}
    tempos = DIA + pd.to_timedelta(np.arange(1440), unit="min")
    for caso in range(300):
        saida = tmp_path / f"c{caso}"
        saida.mkdir()
        for _ in range(sorteio.randint(1, 7)):
            cortes = sorted(sorteio.sample(range(-600, 2100), 2 * sorteio.randint(1, 4)))
            trechos = [[f"{DIA + pd.Timedelta(k, unit='min'):%Y-%m-%d %H:%M}" for k in cortes[i:i + 2]] for i in range(0, len(cortes), 2)]
            responder(saida, f"RAAAAA{sorteio.randint(1, 4)}", "met_campina", sorteio.choice(["entupido", "relogio", "escala"]), trechos,
                      sorteio.choice(["aceita", "aceita", "recusada"]))
        hoje = DE.do_dia(DE.aceitas(saida, "met_campina"), DIA)
        v = {"qc_a": np.zeros(1440, dtype=int)}
        DE.marcar(v, bits, tempos, hoje)
        valem = AD._valem(AD.dias_decididos(PC.ler_historico(saida / "validacao"), "met_campina").get("2024-01-20", []), DIA)
        dele = np.zeros(1440, dtype=int)
        for d, m in valem.values():
            dele |= np.where(m, 8 if d["recomendacao"]["causa"] == "entupido" else 16, 0)
        assert np.array_equal(v["qc_a"], dele) and {x.id for x in hoje} == set(valem), (saida / "validacao" / "decisoes.jsonl").read_text(encoding="utf-8")
        assert ({"2024-01-20"} <= DE.dias(DE.aceitas(saida, "met_campina"))) == bool(valem)


def test_as_causas_sao_as_mesmas_nos_dois():
    from geracao_netcdf.validacao.investigacao import CAUSAS
    assert {c for c, (ruim, _) in DE.CAUSAS.items() if ruim} == AD.NAO_SERVE and DE.DO_PERIODO == PC.DO_PERIODO
    assert set(DE.CAUSAS) <= set(CAUSAS) and {c for _, c in PC.O_QUE_FAZER} == set(DE.CAUSAS)


# ---------------------------------------------------------------- a marca não esconde o minuto do próprio validador

def test_a_marca_nao_muda_o_que_o_validador_le(sem_decisao, pasta, dados):
    """Se a marca tirasse o minuto das contas, a recomendação sumiria e ninguém saberia mais por que ela existe."""
    responder(pasta, "RAAAAA2", "met_campina", "relogio", [["00:00", "2024-01-21 00:00"]])
    responder(pasta, "RAAAAA3", "rd80", "surto", [["19:33", "19:35"]])
    aplicar(pasta, dados)
    prot = PR.carregar()
    for ap in ("met_campina", "rd80"):
        (a, na, _), (b, nb, _) = (DA.LEITORES[ap](netCDF4.Dataset(next((s / ap).glob("*.nc"))), prot) for s in (sem_decisao["proposta"], pasta))
        assert all(np.array_equal(a[k], b[k], equal_nan=True) for k in a) and (na is None or np.array_equal(na, nb))
    assert np.isfinite(b["r"]).any()


# ---------------------------------------------------------------- os minutos exatos na recomendação

@pytest.fixture(scope="module")
def simulado():
    prot = PR.carregar()
    return prot, DF.simular(prot)


def test_a_recomendacao_diz_os_minutos(simulado):
    prot, series = simulado
    s = DF.copiar(series)
    seco = DF._um_seco(s, np.random.default_rng(1))
    padrao = np.array([1, 0, 0, 1, 2, 13, 1] + [0] * 12 + [30], dtype=float)
    onde = np.array([seco, seco + 1, seco + 2, seco + 40])
    DF.trocar_contagens(s["rd80"], prot, onde, np.tile(padrao, (4, 1)))
    _, inv, casos = DF._rodar(s, prot)
    r, = [x for x in PC.recomendar(casos, prot, inv.falsas, s) if x["causa"] == "surto"]
    t0 = s["rd80"].inicio
    assert r["trechos"] == [[f"{t0 + pd.Timedelta(int(k), unit='min'):%Y-%m-%d %H:%M}" for k in x] for x in ((seco, seco + 3), (seco + 40, seco + 41))]
    assert r["minutos"] == 4 and PC.coberto(r, r) == 1
    # um minuto novo no mesmo ano: a parte nova não foi decidida por ninguém
    mais = r | {"trechos": [*r["trechos"], [f"{t0 + pd.Timedelta(int(seco) + 60, unit='min'):%Y-%m-%d %H:%M}", f"{t0 + pd.Timedelta(int(seco) + 61, unit='min'):%Y-%m-%d %H:%M}"]]}
    d = {"R1": {"id": "R1", "resposta": "aceita", "por": "Fulana", "recomendacao": r}}
    assert PC.decisao_de(r, d) and PC.decisao_de(mais, d) is None and PC.coberto(mais, r) == pytest.approx(0.8)


def test_basculada_marca_so_o_minuto_que_basculou(simulado):
    prot, series = simulado
    s = DF.copiar(series)
    seco = DF._um_seco(s, np.random.default_rng(2))
    s["met_campina"].v["mm"][[seco, seco + 7]] = 5.0
    _, inv, casos = DF._rodar(s, prot)
    r, = [x for x in PC.recomendar(casos, prot, inv.falsas, s) if x["causa"] == "basculadas_sem_chuva"]
    assert sum((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds() / 60 for a, b in r["trechos"]) == 2
    assert pd.Timestamp(r["trechos"][0][0]) == s["met_campina"].inicio + pd.Timedelta(int(seco), unit="min")
