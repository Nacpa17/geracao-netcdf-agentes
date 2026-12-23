"""O fuso e o início/fim do intervalo que o próprio arquivo diz: comentários, linhas soltas, nome da coluna
de tempo e data ISO. Antes, qualquer "UTC" num comentário valia como relógio em UTC, sem aviso."""
import re

import pytest

from geracao_netcdf import deteccao as D, ficha as F, novo
from geracao_netcdf.sintetico import constantes_rd80, escrever_variante, simular_minutos

REC = F.receita("rd80", constantes_rd80())


@pytest.fixture(scope="module")
def linhas(tmp_path_factory):
    pasta = tmp_path_factory.mktemp("base")
    return escrever_variante("original", simular_minutos(n_minutos=240), pasta, 240)[0].read_text(encoding="utf-8").splitlines()


def propor(tmp_path, linhas) -> tuple[dict, set[str], dict]:
    """(tempo da ficha, o que ficou em dúvida, o que o cabeçalho disse)"""
    p = tmp_path / "a.txt"
    p.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    ficha, notas = D.propor_ficha([p], REC)
    duvidas = {k for k, inicio in (("fuso", "fuso:"), ("marca", "início ou fim")) if any(n.startswith(inicio) for n in notas)}
    return ficha["leitura"]["tempo"], duvidas, D.dito_no_cabecalho(notas)


@pytest.mark.parametrize("comentario, fuso, marca", [
    ("# time zone: UTC-4", "Etc/GMT+4", None), ("# Hora local (UTC-4)", "Etc/GMT+4", None), ("# add 4 h to get UTC", "Etc/GMT+4", None),
    ("# Clock in UTC", "UTC", None), ("% Hora de Manaus, fim do minuto", "America/Manaus", "fim"), ("# TZ=America/Belem", "America/Belem", None),
    ("# time stamps mark the end of the interval", None, "fim"),
    # palavras soltas não dizem nada
    ("# start: 2024-12-15 10:00", None, None), ("# Inicio da campanha: 15/12/2024", None, None), ("# baixado em 14:00 UTC", None, None),
    ("# fim", None, None)])
def test_comentarios(tmp_path, linhas, comentario, fuso, marca):
    tempo, duvidas, dito = propor(tmp_path, [comentario, *linhas])
    assert (tempo["fuso"], tempo["marca"]) == (fuso or "UTC", marca or "inicio")
    assert duvidas == {k for k, v in (("fuso", fuso), ("marca", marca)) if v is None}
    assert dito == {k: v for k, v in (("fuso", fuso), ("marca", marca)) if v}


def test_linhas_soltas_antes_dos_nomes(tmp_path, linhas):
    tempo, duvidas, _ = propor(tmp_path, ["Station: Campina", "Time zone: UTC-3", "Timestamp: end of interval", *linhas])
    assert (tempo["fuso"], tempo["marca"]) == ("Etc/GMT+3", "fim") and not duvidas


@pytest.mark.parametrize("nome, fuso, marca", [
    ("DateTime", None, None), ("time_utc", "UTC", None), ("Hora (UTC-4)", "Etc/GMT+4", None), ("Time (GMT)", "UTC", None),
    ("TIMESTAMP_END", None, "fim"), ("endtime", None, "fim"), ("hora_inicio", None, "inicio"), ("calendario", None, None)])
def test_nome_da_coluna_de_tempo(tmp_path, linhas, nome, fuso, marca):
    juntas = [nome + "\t" + linhas[0].split("\t", 2)[2], *(x.replace("\t", " ", 1) for x in linhas[1:])]
    tempo, duvidas, _ = propor(tmp_path, juntas)
    assert (tempo["fuso"], tempo["marca"]) == (fuso or "UTC", marca or "inicio")
    # data ISO sem fuso ("2024-12-15 13:53:00") não é prova de UTC
    assert tempo["formato"] == "ISO8601" and ("fuso" in duvidas) == (fuso is None) and ("marca" in duvidas) == (marca is None)


@pytest.mark.parametrize("fim", ["Z", "-04:00"])
def test_data_iso_com_fuso_nao_deixa_duvida(tmp_path, linhas, fim):
    juntas = ["quando\t" + linhas[0].split("\t", 2)[2], *(re.sub(r"^(\S+)\t(\S+)", rf"\1T\2{fim}", x) for x in linhas[1:])]
    tempo, duvidas, _ = propor(tmp_path, juntas)
    assert tempo["fuso"] == "UTC" and duvidas == {"marca"}


def test_o_relatorio_diz_quando_o_cabecalho_e_a_descricao_discordam(tmp_path, linhas):
    p = tmp_path / "a.txt"
    p.write_text("\n".join(["# time zone: UTC-4", *linhas]) + "\n", encoding="utf-8")
    rel = novo.processar("rd80", [str(p)], tmp_path / "nc", descricao="relógio em UTC", log=lambda *a: None)
    assert rel["aprovado"] and rel["ficha"]["leitura"]["tempo"]["fuso"] == "UTC"
    assert "o fuso: o cabeçalho do arquivo diz Etc/GMT+4, e a descrição, UTC: valeu a descrição; confira" in rel["avisos"]
    # sem a descrição, vale o cabeçalho, e o relatório mostra de onde veio
    rel = novo.processar("rd80", [str(p)], tmp_path / "nc2", log=lambda *a: None)
    assert rel["ficha"]["leitura"]["tempo"]["fuso"] == "Etc/GMT+4"
    assert "o fuso: Etc/GMT+4 (no cabeçalho do arquivo; a descrição não diz)" in rel["lido_na_descricao"]
