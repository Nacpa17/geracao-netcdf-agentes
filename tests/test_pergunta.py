"""A pergunta curta ao modelo: o que a descrição diz do horário, com o trecho conferido."""
import json

import numpy as np
import pytest

from geracao_netcdf import bench, descricoes_treino as DT, novo, pergunta as PE, treino
from geracao_netcdf.llm import ClienteRoteirizado

DESCRICAO = "O notebook ficou na hora de Manaus. A linha sai quando o minuto acaba, com a hora desse momento."


def resposta(fuso=None, marca=None, ordem=None) -> str:
    itens = {k: None if v is None else {"valor": v[0], "trecho": v[1]} for k, v in (("fuso", fuso), ("marca", marca), ("ordem", ordem))}
    return f"```json\n{json.dumps(itens, ensure_ascii=False)}\n```"


CERTA = resposta(("America/Manaus", "hora de Manaus"), ("fim", "quando o minuto acaba"))


def test_resposta_certa_com_o_trecho():
    lido = PE.interpretar(CERTA, DESCRICAO)
    assert lido.dito == {"fuso": "America/Manaus", "marca": "fim"} and not lido.problemas and not lido.sem_trecho
    assert lido.trechos["marca"] == "quando o minuto acaba"


@pytest.mark.parametrize("fuso, certo", [("UTC", "UTC"), ("utc-4", "Etc/GMT+4"), ("GMT\u22123", "Etc/GMT+3"), ("UTC-04:00", "Etc/GMT+4"),
                                         ("UTC+1", "Etc/GMT-1"), ("America/Belem", "America/Belem"), ("Etc/GMT+4", "Etc/GMT+4"),
                                         # como os modelos escrevem: com acento, com espaço, só a cidade
                                         ("America/Belém", "America/Belem"), ("america/sao paulo", "America/Sao_Paulo"),
                                         ("Manaus", "America/Manaus"), ("America/Brasilia", "America/Sao_Paulo"), ("GMT+0", "UTC"),
                                         ("America/Amazonia", None), ("hora local", None), ("UTC-99", None), ("UTC-3:30", None)])
def test_o_fuso_tem_de_existir(fuso, certo):
    assert PE.fuso_valido(fuso) == certo


@pytest.mark.parametrize("fuso, marca, motivo", [
    # trecho que não está na descrição, que não fala do assunto e que fala de outro lugar
    (("America/Manaus", "relógio em hora de Manaus"), None, "não está na descrição"),
    (None, ("inicio", "O notebook"), "não fala disso"),
    (("America/Sao_Paulo", "hora de Manaus"), None, "fala de outro lugar"),
    (("hora local", "hora de Manaus"), None, "não é uma resposta possível"),
    (None, ("no fim", "quando o minuto acaba"), "não é uma resposta possível")])
def test_o_que_a_conferencia_recusa(fuso, marca, motivo):
    lido = PE.interpretar(resposta(fuso, marca), DESCRICAO)
    assert not lido.dito and motivo in lido.problemas[0]


def test_o_lugar_citado_de_passagem_nao_recusa_o_certo():
    for texto, fuso in (("Estação Campina, em Tabatinga, hora local.", "America/Eirunepe"), ("O relógio marca 4 horas a mais que Manaus.", "UTC")):
        assert PE.interpretar(resposta((fuso, texto)), texto).dito == {"fuso": fuso}


def test_uma_preposicao_trocada_ao_copiar_nao_importa_uma_palavra_sim():
    texto = "Dados com hora local de Belém no começo do minuto; relógio 3 h atrás do UTC."
    assert PE.interpretar(resposta(None, ("inicio", "do começo do minuto")), texto).dito == {"marca": "inicio"}
    assert PE.interpretar(resposta(("UTC-3", "relógio ... 3 h atrás do UTC")), texto).dito == {"fuso": "Etc/GMT+3"}
    for fuso, trecho in (("UTC-4", "4 h atrás do UTC"), ("America/Belem", "hora oficial de Belém"), ("UTC", "de no do")):
        assert "não está na descrição" in PE.interpretar(resposta((fuso, trecho)), texto).problemas[0]
    assert not PE.interpretar(resposta(("UTC+4", "UTC+4")), "Relógio em UTC-4.").dito                 # o sinal conta


@pytest.mark.parametrize("texto, fuso, marca, motivo", [
    # o que o Qwen2.5-Coder-7B sem treino respondeu de errado, com o trecho certo da descrição
    ("O radar usa UTC, a gente usa a hora daqui, de Belém.", ("UTC", "O radar usa UTC"), None, "outro aparelho"),
    ("O horário do pluviômetro está na hora de Manaus e o deste arquivo em UTC.",
     ("America/Manaus", "O horário do pluviômetro está na hora de Manaus"), None, "outro aparelho"),
    ("O relógio foi acertado em UTC no fim do dia 3.", None, ("fim", "fim do dia"), "não fala do intervalo"),
    ("O relógio marca 4 horas a mais que Manaus.", ("America/Manaus", "O relógio marca 4 horas a mais que Manaus"), None, "diz UTC"),
    ("Cada registro começa no fim do anterior.", None, ("fim", "Cada registro começa no fim do anterior"), "não fala do intervalo"),
    ("Vieram em hora de Brasília, mas o script já somou 3 horas a todas as linhas.", ("America/Sao_Paulo", "em hora de Brasília"), None,
     "já somaram"),
    ("Relógio em hora de Manaus. O produto final será entregue em UTC, no início do minuto.", None,
     ("inicio", "o produto final será entregue em UTC, no início do minuto"), "na saída"),
    ("O gerador caiu às 03:00 UTC do dia 5.", None, ("inicio", "O gerador caiu"), "não fala disso"),
    ("O arquivo começa no fim da noite e termina no início da manhã, UTC.", None,
     ("fim", "O arquivo começa no fim da noite e termina no início da manhã"), "não fala do intervalo"),
    ("O horário marca o início da chuva em cada evento.", None, ("inicio", "o horário marca o início da chuva"), "não fala do intervalo"),
    ("A hora no cabeçalho é a de início da gravação do dia, não a de cada linha.", None,
     ("inicio", "A hora no cabeçalho é a de início da gravação do dia"), "não fala do intervalo"),
    ("No fim do minuto o aparelho zera os contadores.", None, ("fim", "No fim do minuto o aparelho zera os contadores"), "que horário fica no registro"),
    ("O RD-80 espera completar 60 s e grava com a hora daquele instante.", None, ("inicio", "espera completar 60 s e grava"), 'fala em "completar"'),
    ("O início do intervalo é o que o programa antigo gravava; o novo grava o fim, e estes são do novo.", None,
     ("inicio", "o início do intervalo é o que o programa antigo gravava"), "de como era antes"),
    ("O cabeçalho traz a hora UTC e as linhas, a hora local de Manaus.", ("UTC", "a hora UTC"), None, "do cabeçalho"),
    ("Trabalho em Brasília, mas a estação é a do ATTO e o relógio é o de lá.", ("America/Sao_Paulo", "relógio é o de lá"), None, "mais de um lugar"),
    ("O arquivo está em hora de verão de Brasília, que era UTC-2.", ("America/Sao_Paulo", "hora de verão de Brasília"), None, "horário de verão"),
    ("Ao meio-dia em UTC o arquivo marca 8:00.", ("UTC", "Ao meio-dia em UTC"), None, "um horário dado em UTC"),
    ("Chuva acumulada desde o início do evento, hora de Manaus.", None, ("inicio", "desde o início do evento"), "não fala do intervalo"),
    ("Quando a chuva começa, o aparelho grava a hora.", None, ("inicio", "quando a chuva começa"), "não fala do intervalo"),
    ("Horário final das medidas do dia: 18:00 UTC.", None, ("fim", "Horário final das medidas"), "não fala do intervalo"),
    ("Intervalo de 60 s; início 13:53 UTC, fim 14:53 UTC.", None, ("inicio", "início"), "não fala do intervalo"),
    ("Dados de 01/03 (início) a 31/03 (fim), relógio em GMT.", None, ("inicio", "início"), "não fala do intervalo"),
    ("Diferença de 4 horas para o UTC.", ("UTC-4", "Diferença de 4 horas para o UTC"), None, "para mais ou para menos"),
    ("O fim do período de medição foi em março de 2024.", None, ("fim", "O fim do período de medição"), "que horário fica no registro"),
    ("A planilha foi exportada 3 horas depois da medida.", ("UTC+3", "3 horas depois da medida"), None, "não fala disso"),
    ("Metade dos arquivos está em UTC e metade em hora de Manaus.",
     ("America/Manaus", "Metade dos arquivos está em UTC e metade em hora de Manaus"), None, "misturam mais de um fuso"),
    # e os da 9ª prova, guardada até o código fechar
    ("Horários em UTC. Cada registro corresponde aos 60 segundos seguintes.", None, ("fim", "corresponde aos 60 segundos seguintes"), "diz inicio"),
    ("Se no relógio da parede em Manaus eram 9 h, no arquivo eram 13 h.",
     ("America/Manaus", "relógio da parede em Manaus eram 9 h, no arquivo eram 13 h"), None, "diz UTC"),
    ("Foi medido em hora local de Santarém até 2013 e em UTC desde 2014. Estes são de 2016.",
     ("America/Santarem", "hora local de Santarém"), None, "mudou com o tempo"),
    ("O horário passou a ser o do início do intervalo, em UTC.", ("UTC", "O horário passou a ser o do início"), None, 'não diz "UTC"'),
    # e o que outro modelo poderia responder
    ("O pluviômetro, que fica ao lado, está em UTC.", ("UTC", "está em UTC"), None, "outro aparelho"),
    ("O logger antigo gravava em UTC.", ("UTC", "gravava em UTC"), None, "de como era antes"),
    ("O relógio não está em UTC.", ("UTC", "está em UTC"), None, "negado"),
    ("Timestamps are local, not UTC.", ("UTC", "not UTC"), None, "negado"),
    ("Quero o NetCDF em UTC e com o horário no início do minuto.", None, ("inicio", "com o horário no início do minuto"), "na saída"),
    ("Preciso do resultado em UTC.", ("UTC", "resultado em UTC"), None, "na saída"),
    ("Arquivo gerado às 14:00 UTC.", ("UTC", "14:00 UTC"), None, "um horário dado em UTC"),
    ("Hora local.", ("America/Sao_Paulo", "Hora local"), None, "não diz de que lugar")])
def test_o_trecho_certo_que_fala_de_outra_coisa(texto, fuso, marca, motivo):
    lido = PE.interpretar(resposta(fuso, marca), texto)
    assert not lido.dito and motivo in lido.problemas[0]


def test_um_arquivo_por_dia_nao_diz_a_ordem_da_data():
    lido = PE.interpretar(resposta(ordem=("dia", "São um por dia")), "São um por dia, com as 20 classes.")
    assert not lido.dito and "não fala disso" in lido.problemas[0]
    texto = "As datas têm o mês na frente, como nos EUA."
    assert PE.interpretar(resposta(ordem=("mes", texto)), texto).dito == {"ordem": "mes"}


def test_a_ordem_com_o_ano_na_frente():
    lido = PE.interpretar(resposta(ordem=("dia", "AAAA-MM-DD")), "Coluna 1: data (AAAA-MM-DD).")
    assert not lido.dito and "ano na frente" in lido.problemas[0]
    texto = "Começo da série: 03/02/2024 (3 de fevereiro); dados até 31/03."
    for trecho in ("03/02/2024", "dados até 31/03"):          # uma data sozinha não diz qual número é o dia
        assert "não fala disso" in PE.interpretar(resposta(ordem=("mes", trecho)), texto).problemas[0]
    texto = "02/05/2024 no arquivo é 5 de fevereiro."
    assert PE.interpretar(resposta(ordem=("mes", texto)), texto).dito == {"ordem": "mes"}
    assert "diz mes" in PE.interpretar(resposta(ordem=("dia", texto)), texto).problemas[0]


@pytest.mark.parametrize("texto, fuso, marca", [
    # não são de outra coisa: a negação, o pedido e o outro aparelho já ficaram para trás
    ("The clock was never moved from Manaus time.", ("America/Manaus", "never moved from Manaus time"), None),
    ("O relógio não está em UTC, está na hora de Manaus.", ("America/Manaus", "não está em UTC, está na hora de Manaus"), None),
    ("O radar está em UTC, a linha das 10:00 fecha às 10:01.", None, ("inicio", "a linha das 10:00 fecha às 10:01")),
    ("Deliver the NetCDF in UTC, stamps are start-of-interval times.", None, ("inicio", "start-of-interval times")),
    ("Quero em UTC, mas o relógio está na hora de Manaus.", ("America/Manaus", "relógio está na hora de Manaus"), None),
    ("É preciso somar 4 horas para ter UTC.", ("UTC-4", "É preciso somar 4 horas para ter UTC."), None),
    ("Fuso: o mesmo de Cuiabá.", ("America/Cuiaba", "o mesmo de Cuiabá"), None),
    ("Ao meio-dia de Manaus o arquivo marca 16:00.", ("UTC", "Ao meio-dia de Manaus o arquivo marca 16:00"), None),
    ("Local time (Boulder, CO), start of each minute.", ("America/Denver", "Local time (Boulder, CO)"), None),
    ("Quem carimba é o notebook, ao receber o minuto pronto.", None, ("fim", "ao receber o minuto pronto")),
    ("Vieram em hora de Brasília, mas o script já somou 3 horas a tudo.", ("UTC", "em hora de Brasília, mas o script já somou 3 horas"), None),
    ("O horário impresso é o do último segundo do minuto.", None, ("fim", "o horário impresso é o do último segundo do minuto")),
    ("Quero a saída em UTC. O relógio está em UTC.", ("UTC", "em UTC"), None),
    ("Dados em UTC? Não: hora de Brasília.", ("America/Sao_Paulo", "hora de Brasília"), None),
    ("Cada linha corresponde aos 60 s que terminam no horário da coluna Time.", None, ("fim", "termina no horário da coluna Time")),
    ("A data do cabeçalho está em UTC e as linhas também.", ("UTC", "A data do cabeçalho está em UTC"), None),
    ("O disdrômetro ficou em Manacapuru. A hora é local mesmo.", ("America/Manaus", "disdrômetro ficou em Manacapuru"), None),
    ("Please check the clock. They mark the end of the sample.", None, ("fim", "They mark the end of the sample")),
    ("Relógio em hora de Manaus, e lá não tem horário de verão.", ("America/Manaus", "hora de Manaus, e lá não tem horário de verão"), None),
    ("Ele anota a hora, espera um minuto e fecha a linha.", None, ("inicio", "Ele anota a hora, espera um minuto e fecha a linha")),
    ("Quero o NetCDF em UTC, o mês vem antes do dia, na linha das 10:00 está o que caiu desde as 09:59.", None,
     ("fim", "na linha das 10:00 está o que caiu desde as 09:59"))])
def test_o_trecho_certo_nao_e_recusado_a_toa(texto, fuso, marca):
    lido = PE.interpretar(resposta(fuso, marca), texto)
    assert len(lido.dito) == 1 and not lido.problemas


def test_o_que_so_o_modelo_leu_e_a_descricao_tambem_nega_vira_aviso():
    texto = "A planilha volta para Brasília toda sexta. O relógio acompanha o de Porto Velho."
    lido = PE.interpretar(resposta(("America/Porto_Velho", "O relógio acompanha o de Porto Velho")), texto)
    dito, avisos = PE.juntar({}, lido)
    assert dito == {"fuso": "America/Porto_Velho"} and "a descrição também cita America/Sao_Paulo; confira" in avisos[0]
    texto = "Cada linha leva o horário do fecho, contado desde o começo do minuto."
    lido = PE.interpretar(resposta(None, ("fim", "o horário do fecho")), texto)
    assert lido.dito == {"marca": "fim"} and "fala dos dois lados" in PE.juntar({}, lido)[1][0]
    # a conta que as regras não conferiram
    texto = "Somando quatro ao relógio do arquivo, chega-se ao do meridiano zero."
    lido = PE.interpretar(resposta(("UTC-4", "Somando quatro ao relógio do arquivo")), texto)
    dito, avisos = PE.juntar({}, lido)
    assert dito == {"fuso": "Etc/GMT+4"} and "a conta é dele" in avisos[0]
    # o que as regras também leem não precisa de aviso
    assert not PE.juntar({"fuso": "Etc/GMT+4"}, lido)[1]


def test_o_que_passou_na_primeira_resposta_fica():
    primeira = resposta(("America/Manaus", "hora de Manaus"), ("fim", "a linha sai no final"))
    lido = PE.perguntar(ClienteRoteirizado([primeira, resposta()]), DESCRICAO)       # ao corrigir a marca, desistiu do fuso
    assert lido.dito == {"fuso": "America/Manaus"} and lido.trechos == {"fuso": "hora de Manaus"} and not lido.problemas
    # mudou o que tinha passado: não sabe
    texto = "O radar da torre e o notebook: um em UTC, o outro na hora de Manaus."
    lido = PE.perguntar(ClienteRoteirizado([resposta(("America/Manaus", "na hora de Manaus"), ("fim", "no final")),
                                            resposta(("UTC-3", "na hora de Manaus"))]), texto)
    assert lido.dito == {"fuso": "America/Manaus"}             # a segunda não passou: vale a primeira
    PE._manter(PE.Leitura(dito={"fuso": "UTC"}), lido)
    assert not lido.dito and "respondeu UTC e depois America/Manaus" in lido.problemas[-1]


def test_o_sinal_trocado_e_a_duvida_voltam():
    lido = PE.interpretar(resposta(("UTC+3", "3 horas atrás do UTC")), "Relógio 3 horas atrás do UTC.")
    assert not lido.dito and "diz Etc/GMT+3" in lido.problemas[0]
    lido = PE.interpretar(resposta(("UTC", "relógio está em UTC")), "Acho que o relógio está em UTC, mas preciso confirmar.")
    assert not lido.dito and "em dúvida" in lido.problemas[0]


def test_pergunta_de_novo_uma_vez_com_o_motivo():
    errada = resposta(("America/Manaus", "o relógio é o de Manaus"))
    c = ClienteRoteirizado([errada, CERTA])
    lido = PE.perguntar(c, DESCRICAO)
    assert lido.dito["fuso"] == "America/Manaus" and len(lido.respostas) == 2
    assert "não está na descrição" in c.chamadas[1][-1]["content"] and DESCRICAO in c.chamadas[0][0]["content"]
    # insistiu: fica sem resposta, e o motivo vai para o relatório
    lido = PE.perguntar(ClienteRoteirizado([errada, errada]), DESCRICAO)
    assert not lido.dito and lido.problemas
    assert PE.perguntar(ClienteRoteirizado([]), "  ").respostas == []          # sem descrição, nem pergunta


def test_modelo_treinado_para_a_ficha_inteira_tambem_responde():
    ficha = '```json\n{"leitura": {"separador": ";", "tempo": {"colunas": ["t"], "fuso": "America/Manaus", "marca": "fim"}}}\n```'
    lido = PE.interpretar(ficha, DESCRICAO)
    assert lido.dito == {"fuso": "America/Manaus", "marca": "fim"} and lido.sem_trecho == ["fuso", "marca"]
    dito, avisos = PE.juntar({"fuso": "Etc/GMT+4"}, lido)
    assert dito == {"fuso": "Etc/GMT+4", "marca": "fim"}                       # mesmo relógio: as regras ficam, sem aviso
    assert len(avisos) == 1 and "sem mostrar onde" in avisos[0]


def test_as_regras_valem_e_a_discordancia_avisa():
    lido = PE.interpretar(CERTA, DESCRICAO)
    dito, avisos = PE.juntar({"fuso": "UTC"}, lido)
    assert dito == {"fuso": "UTC", "marca": "fim"}
    assert avisos == ['o fuso: as regras leram UTC na descrição, e o modelo leu America/Manaus ("hora de Manaus"): '
                      "valeram as regras; confira",
                      'só o modelo leu o início/fim do intervalo: fim ("quando o minuto acaba"); confira']
    assert PE.resumo({"fuso": "UTC"}, lido) == ['o fuso: UTC (regras; o modelo leu America/Manaus), em "hora de Manaus"',
                                                'o início/fim do intervalo: fim (só o modelo), em "quando o minuto acaba"']


def test_o_agente_completo_so_faz_a_pergunta_curta(tmp_path):
    prep = bench.preparar(tmp_path / "p", n_minutos=720, minutos_por_arquivo=720)
    # as regras não leem "quando o minuto acaba": é o modelo que diz a marca, e o relatório mostra onde
    cliente = ClienteRoteirizado([CERTA])
    rel = novo.processar("rd80", prep["dados"]["hora_local"], tmp_path / "nc", cliente=cliente, descricao=DESCRICAO, log=lambda *a: None)
    assert rel["aprovado"] and len(cliente.chamadas) == 1 and len(rel["tentativas"]) == 1
    assert (rel["ficha"]["leitura"]["tempo"]["fuso"], rel["ficha"]["leitura"]["tempo"]["marca"]) == ("America/Manaus", "fim")
    texto = (tmp_path / "nc" / "RELATORIO.md").read_text(encoding="utf-8")
    assert "## Lido na descrição e no cabeçalho" in texto and '(só o modelo), em "quando o minuto acaba"' in texto
    assert (tmp_path / "nc" / "conferencia" / "pergunta.md").exists()


def test_a_ficha_inteira_e_o_ultimo_recurso(tmp_path):
    # um arquivo que nem a correção pela física lê: sem as contagens não há o que conferir
    a = tmp_path / "estranho.txt"
    a.write_text("\n".join(f"x{i};y{i}" for i in range(300)), encoding="utf-8")
    cliente = ClienteRoteirizado([resposta(("UTC", "relógio em UTC"))] + ["{}"] * 3)
    rel = novo.processar("rd80", [str(a)], tmp_path / "nc", cliente=cliente, descricao="relógio em UTC", log=lambda *a: None)
    assert not rel["aprovado"] and len(cliente.chamadas) == 4
    pedido = cliente.chamadas[1][0]["content"]
    assert "FICHA DE LEITURA" in pedido and "a ficha proposta falhou na" in pedido


def test_sem_descricao_nao_ha_o_que_perguntar(tmp_path):
    prep = bench.preparar(tmp_path / "p", n_minutos=720, minutos_por_arquivo=720)
    cliente = ClienteRoteirizado([])
    rel = novo.processar("rd80", prep["dados"]["original"], tmp_path / "nc", cliente=cliente, log=lambda *a: None)
    assert rel["aprovado"] and cliente.chamadas == []
    assert sum("nem o arquivo nem a descrição dizem" in a for a in rel["avisos"]) == 2


def test_modelo_fora_do_ar_nao_para(tmp_path):
    prep = bench.preparar(tmp_path / "p", n_minutos=720, minutos_por_arquivo=720)

    def cai(_):
        raise ConnectionError("recusada")
    rel = novo.processar("rd80", prep["dados"]["hora_local"], tmp_path / "nc", cliente=ClienteRoteirizado(cai),
                         descricao="relógio em hora de Manaus, horário no fim do minuto", log=lambda *a: None)
    assert rel["aprovado"] and "(o modelo não respondeu)" in rel["origem_da_ficha"]
    assert any("o modelo não respondeu" in a for a in rel["avisos"])
    assert rel["ficha"]["leitura"]["tempo"]["marca"] == "fim"


def test_o_que_ninguem_leu_vira_aviso(tmp_path):
    prep = bench.preparar(tmp_path / "p", n_minutos=720, minutos_por_arquivo=720)
    rel = novo.processar("rd80", prep["dados"]["original"], tmp_path / "nc", cliente=ClienteRoteirizado([resposta()]),
                         descricao="Dados do RD-80 da torre.", log=lambda *a: None)
    avisos = " | ".join(rel["avisos"])
    assert rel["aprovado"] and "nem o arquivo nem a descrição dizem o início/fim do intervalo" in avisos


# --- os dados da 3ª rodada de treino ---------------------------------------------------------------

def test_as_perguntas_do_treino_passam_na_conferencia_e_ficam_fora_da_prova():
    prova = treino.frases_da_prova()
    assert len(prova) > 200
    lista = list(treino.perguntas(150, 7, correcoes=0.3, proibidas=prova))
    assert sum(x["correcao"] for x in lista) > 10
    for x in lista:
        pedido, certa = x["messages"][0]["content"], x["messages"][-1]["content"]
        texto = pedido.split('Descrição a ler:\n"""\n')[1].split('\n"""')[0]
        assert PE._plano(texto) not in prova and not PE.interpretar(certa, texto).problemas
        if x["correcao"]:
            assert PE.interpretar(x["messages"][1]["content"], texto).problemas


def test_treino_e_validacao_nao_repetem_frases():
    rng = np.random.default_rng(3)
    usadas = {parte: {PE._plano(t) for _ in range(1500) for t in DT.sortear(rng, "UTC", "fim", parte=parte).trechos.values()}
              for parte in ("treino", "validacao")}
    longas = {p for p in usadas["treino"] & usadas["validacao"]}
    # só coincidem as frases das listas curtas (espanhol, contraste, ordem da data)
    assert len(usadas["validacao"] - longas) >= 6 and "timestamps at the end of each interval" not in usadas["validacao"]


def test_ficha_de_campo_com_gabarito_conferido(tmp_path):
    exemplos = treino.fichas_de_campo(3, 5)
    assert len(exemplos) == 3 and all(x["formato"]["tempo"] not in treino.RESERVADOS for x in exemplos)
    for x in exemplos:
        pedido, certa = x["messages"][0]["content"], x["messages"][1]["content"]
        assert "numeradas como na linha_dos_nomes" in pedido and '"gotas"' not in pedido
        assert json.loads(certa.strip("`").removeprefix("json"))["leitura"]["colunas"]["contagens"]
