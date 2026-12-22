"""O fuso, o início/fim do intervalo e a ordem da data que a descrição diz, lidos sem modelo."""
from pathlib import Path

import pytest

from geracao_netcdf import bench, descricao as DE, novo
from geracao_netcdf.llm import ClienteRoteirizado

FRASES = [
    # (descrição, fuso, marca, ordem do dia e do mês); None: a frase não diz, ou não dá para ter certeza
    ("Relógio em hora de Manaus; horário no fim do minuto", "America/Manaus", "fim", None),
    ("Estação de Manaus; relógio em UTC; horário no fim de cada minuto", "UTC", "fim", None),
    ("O PC do sítio está no horário de Manaus e o minuto é marcado no final do intervalo", "America/Manaus", "fim", None),
    ("Dados do ATTO, hora local (UTC\u221204:00), timestamp no início do intervalo", "Etc/GMT+4", "inicio", None),
    ("Horário de Brasília (GMT-3). Converter para UTC antes de gerar o NetCDF.", "America/Sao_Paulo", None, None),
    ("Coletado em Manaus pelo técnico; o horário do computador é o de Brasília", "America/Sao_Paulo", None, None),
    ("Clock set to local time in Manaus (UTC-4); timestamps mark the end of the averaging interval",
     "America/Manaus", "fim", None),
    ("Dates are month/day/year; 24 h clock, Manaus local time", "America/Manaus", None, "mes"),
    ("timezone America/Sao_Paulo, start of the one-minute sample", "America/Sao_Paulo", "inicio", None),
    ("Data dd/mm/aaaa, hora hh:mm (hora de Manaus)", "America/Manaus", None, "dia"),
    ("O horário marca o início do minuto, não o fim", None, "inicio", None),
    ("sem linha de nomes; relógio em UTC, uma coluna a mais no fim", "UTC", None, None),
    # o que não dá para afirmar
    ("O relógio não está em UTC, e sim em hora de Manaus", None, None, None),
    ("Horário em hora local", None, None, None),
    ("Logger configurado em UTC até julho e em hora de Manaus depois", None, None, None),
    ("RD-80 da torre; o computador estava 4 horas atrás do UTC", None, None, None),
    ("tempo em UTC (4 horas a mais que a hora de Manaus)", None, None, None),
    ("relógio no horário de verão de Brasília", None, None, None),
    ("não sei o fuso, acho que UTC", None, None, None),
    ("UTC?", None, None, None),
    ("horário de Brasília ou de Manaus, conferir", None, None, None),
    ("Registrado de hora em hora em Manaus", None, None, None),
    ("O horário não é o do fim do minuto", None, None, None),
    ("O arquivo começa no início do minuto 13:53 e termina no fim do minuto 14:10", None, None, None),
    ("Os dados vão até o fim do período chuvoso", None, None, None),
    ("a data está em dd/mm e não em mm/dd", None, None, None),
    ("", None, None, None),
]


@pytest.mark.parametrize("frase, fuso, marca, ordem", FRASES)
def test_frases(frase, fuso, marca, ordem):
    assert DE.ler(frase) == {k: v for k, v in (("fuso", fuso), ("marca", marca), ("ordem", ordem)) if v}


def test_sem_modelo_e_sem_pontos_de_controle_a_descricao_basta(tmp_path):
    # os detectores deixavam 6 dos 11 com o fuso ou o fim do minuto errados, com aviso
    for conjunto, quantos in (("novos", 6), ("ineditos", 5)):
        r = bench.rodar("nenhum", "ficha_sem_modelo", pasta=tmp_path / conjunto, conjunto=conjunto, n_minutos=1440,
                        controle=False, agente_completo=True, log=lambda *a: None)
        assert r["corretas"] == quantos, [(x["variante"], x["etapa_final"], x["correto"]) for x in r["linhas"]]


def test_a_ordem_dita_decide_o_dia_e_o_mes():
    ficha = {"leitura": {"tempo": {"colunas": ["t"], "formato": "%d/%m/%Y %H:%M", "fuso": "UTC", "marca": "inicio"}}}
    nova, notas = DE.aplicar(ficha, DE.ler("data mm/dd/aaaa, fim do minuto"))
    assert nova["leitura"]["tempo"]["formato"] == "%m/%d/%Y %H:%M" and nova["leitura"]["tempo"]["marca"] == "fim"
    assert "o mês vem primeiro" in notas[-1] and ficha["leitura"]["tempo"]["formato"] == "%d/%m/%Y %H:%M"
    assert DE.ordem_do_formato("%d-%b-%Y") is None and DE.ordem_do_formato("ISO8601") is None
    # um formato que já está na ordem dita, ou sem dia e mês em números, fica como está
    assert DE.aplicar(nova, {"ordem": "mes"})[0] == nova


def test_a_ficha_do_modelo_que_contraria_a_descricao_sai_com_aviso(tmp_path):
    prep = bench.preparar(tmp_path / "p", n_minutos=720, minutos_por_arquivo=720)
    resposta = '```json\n{"leitura": {"tempo": {"fuso": "UTC", "marca": "inicio"}}}\n```'
    rel = novo.processar("rd80", prep["dados"]["hora_local"], tmp_path / "nc", cliente=ClienteRoteirizado([resposta]),
                         descricao="relógio em hora de Manaus, horário no fim do minuto", log=lambda *a: None)
    assert rel["aprovado"]
    avisos = " | ".join(rel["avisos"])
    assert "parece dizer que o relógio está em America/Manaus, e a ficha ficou com UTC" in avisos
    assert "marca o fim do intervalo, e a ficha ficou com inicio" in avisos
    # a mesma descrição, sem modelo: as regras leem os dois
    rel = novo.processar("rd80", prep["dados"]["hora_local"], tmp_path / "nc2", log=lambda *a: None,
                         descricao="relógio em hora de Manaus, horário no fim do minuto")
    assert rel["ficha"]["leitura"]["tempo"]["fuso"] == "America/Manaus" and rel["ficha"]["leitura"]["tempo"]["marca"] == "fim"
    assert any("foram lidos o fuso (America/Manaus) e o início/fim do intervalo (fim)" in a for a in rel["avisos"])
    assert Path(rel["netcdfs"][0]).is_file()
