"""O fuso, o início/fim do intervalo e a ordem da data que a descrição diz, lidos sem modelo."""
from pathlib import Path

import pytest

from geracao_netcdf import bench, descricao as DE, novo
from geracao_netcdf.llm import ClienteRoteirizado

FRASES = [
    # (descrição, fuso, marca, ordem do dia e do mês); None: a frase não diz, ou não dá para ter certeza
    ("Dado de hora em hora, em UTC; o horário é o fim da hora", "UTC", "fim", None),
    ("O horário marca o começo de cada hora", None, "inicio", None),
    ("Fim da hora de verão em março", None, None, None),
    ("Hora local da Califórnia", "America/Los_Angeles", None, None),
    ("Reloj en hora local de la Ciudad de México", "America/Mexico_City", None, None),
    ("Clock in local time in the Netherlands", "Europe/Amsterdam", None, None),
    ("Relógio na hora da África do Sul, fim do intervalo", "Africa/Johannesburg", "fim", None),
    ("Relógio em hora de Caracas", "America/Caracas", None, None),
    ("A reunião foi às 10:00, hora de Caracas", None, None, None),
    ("O relógio não está na hora de Berlim, está em UTC", "UTC", None, None),
    ("Estação na Califórnia, hora local", None, None, None),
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
    # contas com o UTC, e a saída que se quer em UTC, que não é o relógio do arquivo
    ("RD-80 da torre; o computador estava 4 horas atrás do UTC", "Etc/GMT+4", None, None),
    ("É preciso somar três horas para ter UTC", "Etc/GMT+3", None, None),
    ("Para passar para UTC, some 3 horas", "Etc/GMT+3", None, None),
    ("O UTC está 4 horas à frente", "Etc/GMT+4", None, None),
    ("Relógio em hora de Manaus. Quero o NetCDF em UTC.", "America/Manaus", None, None),
    ("RD-80 em Manacapuru, hora local; cada linha é o minuto anterior", "America/Manaus", "fim", None),
    ("fuso -03:00; o horário indica o final da média", "Etc/GMT+3", "fim", None),
    ("Horário de Cuiabá, final de cada período de 60 s", "America/Cuiaba", "fim", None),
    ("O horário é o do término; fuso de Manaus", "America/Manaus", "fim", None),
    # negação com o fuso certo ao lado, conversão já feita e conversão pedida
    ("O relógio não está em UTC, e sim em hora de Manaus", "America/Manaus", None, None),
    ("Timestamps follow Manaus time, not UTC", "America/Manaus", None, None),
    ("Os horários já foram convertidos para UTC", "UTC", None, None),
    ("Relógio na hora de Manaus; os dados devem ser convertidos para UTC", "America/Manaus", None, None),
    ("Tire 4 horas do UTC e você tem a hora do arquivo", "Etc/GMT+4", None, None),
    ("Subtract 9 hours to get UTC", "Etc/GMT-9", None, None),
    ("Faltam cinco horas para o relógio alcançar o UTC", None, None, None),
    ("Relógio em UTC, 4 horas de dados por arquivo", "UTC", None, None),
    ("A reunião foi às 10:00, hora de Manaus", None, None, None),
    ("Medimos entre 10:00 e 12:00, hora de Brasília", "America/Sao_Paulo", None, None),
    # exemplos com horas, "quando", cortesia
    ("10:01 é a chuva entre 10:00 e 10:01", None, "fim", None),
    ("O registro das 10:00 cobre o que vem depois das 10:00", None, "inicio", None),
    ("The time stamp is when the integration ends", None, "fim", None),
    ("Horário inicial de cada registro, UTC. Qualquer dúvida, me escreva.", "UTC", "inicio", None),
    # o mesmo instante nos dois relógios, e um instante solto
    ("12:00 no arquivo são 15:00 em UTC", "Etc/GMT+3", None, None),
    ("When it is 12:00 UTC the file says 08:00", "Etc/GMT+4", None, None),
    ("22:00 no arquivo são 02:00 UTC", "Etc/GMT+4", None, None),
    ("A bateria foi trocada às 14:00 UTC", None, None, None),
    ("O arquivo das 10:00 é de 13:00 UTC", None, None, None),
    # o relógio de outro aparelho não é o deste arquivo
    ("O radar está em UTC; o disdrômetro, na hora de Manaus", "America/Manaus", None, None),
    ("RD-80, o radar ao lado está em UTC; horário no fim do minuto", None, "fim", None),
    ("O pluviômetro está em hora de Lima e não faz parte deste envio", None, None, None),
    ("O radar e o disdrômetro estão em UTC", "UTC", None, None),
    ("Dear all, the nearby radar runs on UTC", None, None, None),
    # a dúvida vale para o assunto dela
    ("Relógio em UTC. Não sei se o horário é o do início ou o do fim do minuto", "UTC", None, None),
    ("Não sei o fuso, mas o carimbo é do fim do minuto", None, "fim", None),
    ("Horário em UTC. Preciso confirmar.", None, None, None),
    ("Talvez seja hora de Manaus; vou confirmar com o Alan. O carimbo é do início do minuto.", None, "inicio", None),
    ("Olá! Tudo bem? Relógio em UTC.", "UTC", None, None),
    # linhas: um cabeçalho, e uma frase que o e-mail quebrou
    ("Station: Campina\nTime zone: UTC-3\nTimestamp: end of interval", "Etc/GMT+3", "fim", None),
    ("Seguem os arquivos do disdrômetro da torre, com o relógio do computador em hora\nde Manaus.", "America/Manaus", None, None),
    # o que não dá para afirmar
    ("Não está em UTC ou GMT", None, None, None),
    ("Não está em UTC nem em hora de Manaus", None, None, None),
    ("Os horários precisam ser convertidos para UTC", None, None, None),
    ("Está em UTC, mas tenho dúvidas", None, None, None),
    ("Estação Campina, em Tabatinga, hora local", None, None, None),
    ("Medimos das 10:00 às 10:05 e o registro das 10:00 sumiu", None, None, None),
    ("Quando a chuva começa, o aparelho grava a hora", None, None, None),
    ("Coluna 1: data (AAAA-MM-DD); colunas 2 a 4: ano, mês, dia", None, None, None),
    ("Arquivo gerado às 14 h UTC de 3 de maio", None, None, None),
    ("tempo em UTC (4 horas a mais que a hora de Manaus)", "UTC", None, None),
    # a conta com uma cidade conhecida
    ("O relógio está uma hora adiantado em relação a Manaus", "Etc/GMT+3", None, None),
    ("The clock is one hour behind Brasília", "Etc/GMT+4", None, None),
    ("Ao meio-dia de Manaus o arquivo marca 16:00", "UTC", None, None),
    ("Para a hora de Brasília, subtraia 3 h do horário da tabela", "UTC", None, None),
    ("O UTC está 4 horas adiantado em relação a Manaus", "Etc/GMT+4", None, None),
    ("São Paulo fica uma hora à frente de Manaus; o relógio está em UTC", None, None, None),
    # já convertido, e a saída que se pede
    ("Já adicionei 4 horas para ter UTC", "UTC", None, None),
    ("Vieram em hora de Brasília, mas o script já somou 3 horas a todas as linhas", None, None, None),
    ("Tirei 3 horas de dados ruins; relógio em hora de Manaus", "America/Manaus", None, None),
    ("Relógio em UTC. Quero a saída em hora de Manaus, com o horário no fim do minuto.", "UTC", None, None),
    ("Los datos se piden en UTC, pero el archivo está en hora de Leticia", "America/Bogota", None, None),
    ("Los datos se piden en UTC, pero el archivo está en hora de Mocoa", None, None, None),
    ("O técnico acha que o relógio estava em UTC, mas não garante", None, None, None),
    # metadados e datas de exemplo
    ("tz=UTC; stamp=end; date=DMY", "UTC", "fim", "dia"),
    ("timezone: America/Manaus, label: left", "America/Manaus", "inicio", None),
    ("UTC menos quatro; carimbo: início", "Etc/GMT+4", "inicio", None),
    ("02/05/2024 no arquivo é 5 de fevereiro", None, None, "mes"),
    ("A data aparece como 05/02/2024 para 5 de fevereiro", None, None, "dia"),
    ("Dados de 05/05/2024 (5 de maio)", None, None, None),
    ("Dates follow the US convention", None, None, "mes"),
    ("Nos arquivos, 03/11 quer dizer três de novembro", None, None, "dia"),
    # o intervalo dito pelo horário da linha
    ("Cada linha vale até o horário dela", None, "fim", None),
    ("Cada linha vale do horário dela até o da linha de baixo", None, "inicio", None),
    ("A linha vale do horário anterior até o horário dela", None, "fim", None),
    ("Each row covers from its time on", None, "inicio", None),
    ("O registro vai até a hora da queda de energia", None, None, None),
    ("The record is written from time to time", None, None, None),
    ("O produto final será entregue em UTC, no início do minuto", None, None, None),
    ("Zero hora do arquivo é 4 da manhã em UTC", "Etc/GMT+4", None, None),
    ("Se no relógio da parede em Manaus eram 9 h, no arquivo eram 13 h", "UTC", None, None),
    ("Impact disdrometer at Campina: the 10:00 record runs from 10:00 to 10:01", None, "inicio", None),
    ("The site is in Manacapuru (UTC-4) but the logger runs on UTC", "UTC", None, None),
    ("Dados do ATTO, hora local de Manaus (UTC-4); preciso em UTC", "America/Manaus", None, None),
    ("Cada registro corresponde aos 60 segundos seguintes", None, "inicio", None),
    ("Dados em UTC? Não: hora de Brasília.", "America/Sao_Paulo", None, None),
    ("Está em UTC? Sim, e o horário é o do fim do minuto.", "UTC", "fim", None),
    ("Relógio em hora de Manaus; lá não tem horário de verão", "America/Manaus", None, None),
    ("As gotas entre 10:00 e 10:01 ficam na linha das 10:01", None, "fim", None),
    ("Horário em hora local", None, None, None),
    ("Logger configurado em UTC até julho e em hora de Manaus depois", None, None, None),
    ("O outro logger marca o fim do minuto; este, o início", None, None, None),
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


@pytest.mark.parametrize("aparelho, frase, fuso, marca", [
    ("pluviometro_campina", "O pluviômetro grava em UTC, no fim do minuto", "UTC", "fim"),
    ("mrr", "MRR em hora de Manaus, início do minuto; o disdrômetro ao lado está em UTC", "America/Manaus", "inicio"),
    ("est2", "Estação meteorológica da Campina, em UTC, com o horário no fim do minuto", "UTC", "fim"),
    ("rd80", "O pluviômetro grava em UTC, no fim do minuto", None, None),
    ("", "O pluviômetro grava em UTC, no fim do minuto", None, None)])
def test_o_aparelho_do_arquivo_nao_e_outro_aparelho(aparelho, frase, fuso, marca):
    assert DE.ler(frase, aparelho) == {k: v for k, v in (("fuso", fuso), ("marca", marca)) if v}


def test_a_prova_das_descricoes_nao_tem_leitura_errada():
    """As 399 frases de benchmarks/geracao/descricoes.json: não ler é aceitável; ler errado, não."""
    import importlib.util
    raiz = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("avaliar_descricoes", raiz / "scripts" / "avaliar_descricoes.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    import json
    r = modulo.avaliar_regras(json.loads(modulo.FRASES.read_text(encoding="utf-8")))
    assert r["errados"] == 0 and r["certos"] >= 410, r["falhas"]


def test_as_descricoes_do_treino_nunca_sao_lidas_errado():
    """O gerador de descrições do treino, com as armadilhas dele, usado contra as regras: achou leituras
    erradas e caladas ("12:00 no arquivo são 15:00 em UTC" era UTC) que as frases escritas à mão não tinham."""
    import json

    import numpy as np

    from geracao_netcdf import descricoes_treino as DT
    raiz = Path(__file__).resolve().parents[1]
    prova = {f["texto"].lower() for f in json.loads((raiz / "benchmarks" / "geracao" / "descricoes.json").read_text("utf-8"))}
    rng, lidos, ditos = np.random.default_rng(20261223), 0, 0
    for _ in range(1500):
        d = DT.sortear(rng)
        assert d.texto.lower() not in prova                   # a prova fica fora do treino
        assert all(t in d.texto for t in d.trechos.values()) and set(d.trechos) == {
            k for k in ("fuso", "marca", "ordem") if getattr(d, k)}
        dito = DE.ler(d.texto)
        assert dito.get("marca") in (None, d.marca) and dito.get("ordem") in (None, d.ordem), d
        assert "fuso" not in dito or d.fuso and DE._deslocamento(dito["fuso"]) == DE._deslocamento(d.fuso), d
        lidos, ditos = lidos + len(dito), ditos + len(d.trechos)
    assert lidos > 0.7 * ditos                                # o resto é o trabalho do modelo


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
    # as regras só leem o que o texto diz de um jeito só: valem mais que o modelo, e o aviso diz
    assert rel["aprovado"]
    assert (rel["ficha"]["leitura"]["tempo"]["fuso"], rel["ficha"]["leitura"]["tempo"]["marca"]) == ("America/Manaus", "fim")
    avisos = " | ".join(rel["avisos"])
    assert "o fuso: as regras leram America/Manaus na descrição, e o modelo leu UTC: valeram as regras; confira" in avisos
    assert "as regras leram fim na descrição, e o modelo leu inicio: valeram as regras; confira" in avisos
    # a mesma descrição, sem modelo: as regras leem os dois
    rel = novo.processar("rd80", prep["dados"]["hora_local"], tmp_path / "nc2", log=lambda *a: None,
                         descricao="relógio em hora de Manaus, horário no fim do minuto")
    assert rel["ficha"]["leitura"]["tempo"]["fuso"] == "America/Manaus" and rel["ficha"]["leitura"]["tempo"]["marca"] == "fim"
    assert any("foram lidos o fuso (America/Manaus) e o início/fim do intervalo (fim)" in a for a in rel["avisos"])
    assert Path(rel["netcdfs"][0]).is_file()


def test_os_lugares_tem_um_fuso_que_existe():
    import zoneinfo
    assert not {f for f in [*DE.LUGARES.values(), *DE.REGIOES.values()]} - zoneinfo.available_timezones()
