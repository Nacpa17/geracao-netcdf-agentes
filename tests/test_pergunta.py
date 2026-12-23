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
                                         ("hora de Manaus", None), ("America/Brasilia", None), ("UTC-99", None), ("UTC-3:30", None)])
def test_o_fuso_tem_de_existir(fuso, certo):
    assert PE.fuso_valido(fuso) == certo


@pytest.mark.parametrize("fuso, marca, motivo", [
    # trecho que não está na descrição, que não fala do assunto e que fala de outro lugar
    (("America/Manaus", "relógio em hora de Manaus"), None, "não está na descrição"),
    (None, ("inicio", "O notebook"), "não fala disso"),
    (("America/Sao_Paulo", "hora de Manaus"), None, "fala de outro lugar"),
    (("Manaus", "hora de Manaus"), None, "não é uma resposta possível"),
    (None, ("no fim", "quando o minuto acaba"), "não é uma resposta possível")])
def test_o_que_a_conferencia_recusa(fuso, marca, motivo):
    lido = PE.interpretar(resposta(fuso, marca), DESCRICAO)
    assert not lido.dito and motivo in lido.problemas[0]


def test_o_lugar_citado_de_passagem_nao_recusa_o_certo():
    for texto, fuso in (("Estação Campina, em Tabatinga, hora local.", "America/Eirunepe"), ("O relógio marca 4 horas a mais que Manaus.", "UTC")):
        assert PE.interpretar(resposta((fuso, texto)), texto).dito == {"fuso": fuso}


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
                      "valeram as regras; confira"]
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
