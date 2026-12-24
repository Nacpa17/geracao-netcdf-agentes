"""Painel do ATTO-Campina: situação de cada aparelho, alertas, figuras, disponibilidade,
relatórios da semana, validação, dados e chat.

    pip install "geracao-netcdf[painel]"
    atto-campina-painel --saida netcdf_atto
    atto-campina-painel --saida netcdf_atto --llm openai:qwen2.5:3b@http://localhost:11434/v1
    atto-campina-painel --saida netcdf_atto --rede        # aberto para a rede do laboratório

Abre só para esta máquina. O painel não tem senha, e quem o abre pode registrar decisões: `--rede` é para
uma rede em que se confia.

Lê só o que os dois agentes já gravaram na pasta de saída (o livro dos dias, as figuras, a
auditoria e os relatórios): pode ficar aberto enquanto o agendador roda o processamento.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:              # o streamlit só põe no caminho a pasta deste arquivo
    sys.path.insert(0, str(RAIZ))


def _args(argv):
    ap = argparse.ArgumentParser(prog="atto-campina-painel")
    ap.add_argument("--saida", default="netcdf_atto", help="pasta de saída do atto-campina")
    ap.add_argument("--llm", default="nenhum",
                    help="modelo do chat: openai:<modelo>[@url] (Ollama em CPU), anthropic:<modelo>, "
                         "hf:<modelo> ou nenhum (perguntas mais comuns, sem modelo)")
    ap.add_argument("--rede", action="store_true",
                    help="aceita conexões de outras máquinas; sem isto, só desta (o painel não tem senha)")
    ap.add_argument("--porta", type=int, help="porta do painel (padrão: 8501)")
    return ap.parse_args(argv)


def opcoes_do_servidor(a, ambiente) -> list[str]:
    """As opções do streamlit. Ele escuta em todas as interfaces por padrão; aqui, só com --rede ou com o
    endereço escolhido em STREAMLIT_SERVER_ADDRESS."""
    fora = []
    if a.rede:
        fora += ["--server.address", "0.0.0.0"]
    elif not ambiente.get("STREAMLIT_SERVER_ADDRESS"):
        fora += ["--server.address", "127.0.0.1"]
    if a.porta:
        fora += ["--server.port", str(a.porta)]
    return fora


def _situacao(st, CD, ctx) -> None:
    """Um cartão por aparelho: a chuva do último dia com dado e até quando ele tem dado."""
    import pandas as pd
    resumo = ctx["resumo"]
    com = resumo[resumo["cobertura"].fillna(0) > 0] if "cobertura" in resumo else resumo
    if not len(com):
        return
    chegada = (ctx["conferencia"] or {}).get("ultimo_dado_utc", {})
    colunas = st.columns(max(1, com["aparelho"].nunique()))
    for col, ap in zip(colunas, CD._aparelhos(com)):
        r = com[com["aparelho"] == ap].sort_values("dia").iloc[-1]
        valor = f"{CD._n(r['chuva_mm'])} mm" if pd.notna(r.get("chuva_mm")) else "—"
        col.metric(CD.ROTULO.get(ap, ap), valor, help="chuva no último dia com dado (UTC)")
        parcial = "" if r["cobertura"] >= 0.9 else f", {r['cobertura']:.0%} do dia"
        falsa = r.get("chuva_falsa_mm")
        col.caption(f"{pd.Timestamp(r['dia']):%d/%m/%Y}{parcial}" + (
            f" · no FTP até {pd.Timestamp(chegada[ap]):%d/%m %H:%M}" if ap in chegada else "")
            + (f" · {CD._n(falsa)} mm são falsos, do padrão eletrônico" if pd.notna(falsa) and falsa else ""))


def _alertas(st, CD, aud) -> None:
    import pandas as pd
    achados = aud.get("achados", []) if aud else []
    desde = {f"{o['aparelho']}|{o['codigo']}": o["desde"] for o in (aud or {}).get("ocorrencias", [])}

    def linha(a, forte=False):
        nome = CD.ROTULO.get(a["aparelho"], a["aparelho"])
        d = desde.get(f"{a['aparelho']}|{a['codigo']}")
        return (f"- {f'**{nome}**' if forte else nome}{' ' + a['dia'] if a.get('dia') else ''}: {a['mensagem']}"
                + (f" (desde {pd.Timestamp(d):%d/%m/%Y})" if d and a["nivel"] == "alerta" else ""))
    alertas = [a for a in achados if a["nivel"] == "alerta"]
    if alertas:
        st.error("\n".join(linha(a, forte=True) for a in alertas))
    elif aud:
        st.success("Nenhum alerta na última rodada.")
    for nivel, titulo in (("aviso", "aviso(s)"), ("espera", "dia(s) com dado ainda por chegar")):
        itens = [a for a in achados if a["nivel"] == nivel]
        if itens:
            with st.expander(f"{len(itens)} {titulo}"):
                st.markdown("\n".join(linha(a) for a in itens))


def _selo(st, CD, ctx) -> None:
    """A auditoria do segundo agente numa linha, logo abaixo dos números que ela confere."""
    aud = ctx["auditoria"]
    if not aud:
        st.warning("O segundo agente ainda não auditou estes arquivos: atto-campina-validar --ontem.")
        return
    ruins = CD._nao_fecharam(ctx, None)
    if ruins:
        st.error("**A auditoria do segundo agente não fechou:**\n" + "\n".join(f"- {x}" for x in ruins[:10]))
    else:
        st.success(CD._auditoria(None, ctx))


def _auditoria(st, CD, ctx, saida: Path) -> None:
    """Primeiro o que o segundo agente achou; embaixo, o que o gerador conferiu no próprio trabalho."""
    import pandas as pd
    aud = ctx["auditoria"]
    st.markdown("**O segundo agente** baixa o bruto do servidor por conta própria, refaz todas as variáveis com código dele e dá "
                "o parecer antes de abrir as anotações de quem gerou o arquivo.")
    if aud:
        st.caption(f"Última auditoria em {aud['quando_utc']} UTC · servidor: {aud.get('servidor', '')}")
        t = pd.DataFrame([{"dia": p["dia"], "aparelho": CD.ROTULO.get(p["aparelho"], p["aparelho"]), "parecer": p["parecer"], "registros": str(p.get("minutos", "")),
                           "variáveis": str(p.get("variaveis", "")), "o que não fechou": "; ".join(p["problemas"])} for p in aud["dias"].values()])
        st.dataframe(t.sort_values(["dia", "aparelho"], ascending=[False, True]), hide_index=True, height=min(36 * len(t) + 40, 420))
        feito = saida / "validacao" / "desacordos.json"
        desacordos = json.loads(feito.read_text(encoding="utf-8")) if feito.exists() else []
        st.markdown("**Onde os dois agentes discordam**\n\n" + ("\n".join(f"- {x}" for x in desacordos) or "Em nada."))
        st.download_button("auditoria.json", json.dumps(aud, ensure_ascii=False, indent=2).encode("utf-8"), "auditoria.json", "application/json")
    else:
        st.info("Ainda não há auditoria: atto-campina-validar --ontem.")
    with st.expander("O que o gerador conferiu no próprio trabalho"):
        md = next((p for p in (saida / "CONFERENCIA.md", saida / "AUDITORIA.md") if p.exists()), None)
        st.markdown(md.read_text(encoding="utf-8") if md else "Ainda não há nenhuma rodada.")
        if ctx["conferencia"]:
            st.download_button("conferencia.json", json.dumps(ctx["conferencia"], ensure_ascii=False, indent=2).encode("utf-8"),
                               "conferencia.json", "application/json")


def _grade_de_dias(ctx, CD, n: int):
    """Todos os dias dos últimos `n` para todos os aparelhos, com 0 onde não há dado."""
    import pandas as pd
    r = ctx["resumo"]
    dias = pd.date_range(max(pd.Timestamp(r["dia"].min()), ctx["dias"][-1] - pd.Timedelta(n - 1, unit="D")),
                         ctx["dias"][-1], freq="D")
    grade = pd.MultiIndex.from_product([[f"{d:%Y-%m-%d}" for d in dias], CD._aparelhos(r)], names=["dia", "aparelho"])
    t = r.set_index(["dia", "aparelho"]).reindex(grade).reset_index()
    t["cobertura"] = t["cobertura"].fillna(0.0)
    t["nome"] = t["aparelho"].map(lambda a: CD.ROTULO.get(a, a))
    t["data"] = pd.to_datetime(t["dia"])
    return t


def _disponibilidade(st, CD, ctx) -> None:
    """Calendário de dado por dia e a chuva por dia, na mesma linha do tempo."""
    import altair as alt

    from geracao_netcdf.produto import CORES
    if not ctx["dias"]:
        st.info("Ainda não há dias processados.")
        return
    n = st.segmented_control("Período", [30, 60, 120, 365], default=60, format_func=lambda x: f"{x} dias") \
        if hasattr(st, "segmented_control") else st.selectbox("Período", [30, 60, 120, 365], index=1)
    t = _grade_de_dias(ctx, CD, n or 60)
    ordem = [CD.ROTULO.get(a, a) for a in CD._aparelhos(t)]
    tempo = alt.X("yearmonthdate(data):T", title=None, axis=alt.Axis(format="%d/%m", grid=False))
    dicas = [alt.Tooltip("data:T", title="dia", format="%d/%m/%Y"), alt.Tooltip("nome:N", title="aparelho"),
             alt.Tooltip("cobertura:Q", title="minutos com dado", format=".0%"),
             alt.Tooltip("chuva_mm:Q", title="chuva (mm)", format=".1f")]
    nomes = alt.Axis(labelLimit=220, labelOverlap=False, ticks=False, domain=False)
    st.markdown("**Dado em cada dia**")
    st.altair_chart(alt.Chart(t).mark_rect(stroke="white", strokeWidth=1).encode(
        x=tempo, y=alt.Y("nome:N", sort=ordem, title=None, axis=nomes), tooltip=dicas,
        color=alt.condition("datum.cobertura > 0", alt.Color(
            "cobertura:Q", legend=None, scale=alt.Scale(domain=[0, 1], range=["#b6d5f8", "#1757ac"])),
            alt.value("#e7e7e7"))).properties(height=36 * len(ordem) + 30))
    st.caption("Azul-escuro: o dia inteiro; mais claro: parte do dia; cinza: sem dado. O Parsivel² chega ao FTP em "
               "blocos, a cada poucas semanas.")
    st.markdown("**Chuva por dia (mm)**")
    cores = alt.Scale(domain=ordem, range=[CORES.get(a, "#6a4ce2") for a in CD._aparelhos(t)])
    chuva = alt.Chart(t[t["chuva_mm"].notna()]).mark_line(point=alt.OverlayMarkDef(size=36), strokeWidth=2).encode(
        x=tempo, y=alt.Y("chuva_mm:Q", title=None), tooltip=dicas,
        color=alt.Color("nome:N", title=None, sort=ordem, scale=cores,
                        legend=alt.Legend(orient="top", labelLimit=220)))
    st.altair_chart(chuva.properties(height=260))


def _figuras(st, saida: Path) -> None:
    pasta = saida / "figuras"
    figs = sorted(pasta.glob("*.png")) if pasta.exists() else []
    dias = [f for f in figs if f.name.startswith("dia_")]
    geral = [f for f in figs if f.name == "ultimos_dias.png"] or [f for f in figs if f.name.startswith("periodo_")][-1:]
    if geral:
        st.image(str(geral[0]))
    if dias:
        nomes = [f.stem.removeprefix("dia_") for f in dias][::-1]
        escolha = st.selectbox("Dia", nomes, format_func=lambda d: f"{d[6:]}/{d[4:6]}/{d[:4]}")
        st.image(str(pasta / f"dia_{escolha}.png"))
    if not figs:
        st.info("Ainda não há figuras (rode o atto-campina sem --sem-figuras).")


def _semanas(st, saida: Path) -> None:
    pdfs = sorted((saida / "relatorios").glob("semana_*.pdf"), reverse=True)
    if not pdfs:
        st.info("Ainda não há relatório semanal: atto-campina --semana faz o da última semana completa.")
        return
    pdf = st.selectbox("Semana", pdfs, format_func=lambda p: p.stem.removeprefix("semana_"))
    st.download_button("Baixar o PDF", pdf.read_bytes(), pdf.name, "application/pdf")
    if pdf.with_suffix(".png").exists():
        st.image(str(pdf.with_suffix(".png")), width=760)


def _dados(st, CD, ctx, saida: Path) -> None:
    from geracao_netcdf.produto import arquivo_do_dia
    resumo = ctx["resumo"]
    if not len(resumo):
        st.info("Ainda não há dias processados.")
        return
    fora = [c for c in ("passos", "passos_com_dado") if c in resumo]
    st.dataframe(resumo.drop(columns=fora).iloc[::-1], hide_index=True)
    st.download_button("Baixar a tabela (CSV)", resumo.to_csv(index=False).encode("utf-8"),
                       "resumo_diario_atto.csv", "text/csv")
    if ctx["dias"]:                      # lê só os NetCDFs do dia escolhido
        dia = st.selectbox("NetCDFs do dia", ctx["dias"][::-1], format_func=lambda d: f"{d:%d/%m/%Y}")
        for ap in CD._aparelhos(resumo):
            nc = arquivo_do_dia(saida, ap, dia)
            if nc is not None:
                st.download_button(f"{CD.ROTULO.get(ap, ap)}: {nc.name}", nc.read_bytes(), nc.name,
                                   "application/x-netcdf", key=str(nc))


def _folha(st, pasta: Path) -> None:
    """A planilha para o grupo preencher, e a volta dela."""
    import tempfile

    from geracao_netcdf.validacao import folha as FO
    c1, c2 = st.columns(2)
    with tempfile.TemporaryDirectory() as tmp:
        n = FO.gravar(pasta, Path(tmp) / "folha.xlsx")
        c1.download_button(f"Folha de decisões ({n} esperando)", (Path(tmp) / "folha.xlsx").read_bytes(), "folha_de_decisoes.xlsx", disabled=not n)
        cheia = c2.file_uploader("Folha preenchida", type=["xlsx", "csv"])
        if cheia is not None and c2.button("Registrar a folha"):
            alvo = Path(tmp) / f"preenchida{Path(cheia.name).suffix.lower()}"
            alvo.write_bytes(cheia.getvalue())
            try:
                r = FO.importar(pasta, alvo)
            except ValueError as e:
                st.error(str(e))
                return
            st.success(f"{len(r['registradas'])} decisão(ões) registrada(s); {len(r['esperando'])} continuam esperando.")
            for p in r["problemas"]:
                st.warning(f"Não registrada: {p}.")


def _validacao(st, saida: Path) -> None:
    """O parecer do agente validador e as recomendações, que uma pessoa aceita ou recusa aqui."""
    import pandas as pd

    from geracao_netcdf.validacao import parecer as PC
    pasta = saida / "validacao"
    if not (pasta / "validacao.json").exists():
        st.info("Ainda não há validação: atto-campina-validar compara os instrumentos e diz em que meses cada um serve.")
        return
    r = json.loads((pasta / "validacao.json").read_text(encoding="utf-8"))
    if "erro" in r:
        st.warning(r["erro"])
        return
    de, ate = (f"{pd.Timestamp(x):%d/%m/%Y}" for x in r["periodo"])
    st.caption(f"{de} a {ate} · feita em {r['quando_utc']} UTC · protocolo {r['protocolo']['versao']}")
    st.markdown(r["resumo"]["texto"])
    if (pasta / "validacao.pdf").exists():
        st.download_button("Baixar o relatório (PDF)", (pasta / "validacao.pdf").read_bytes(), "validacao.pdf", "application/pdf")
    nomes = {a: x["nome"] for a, x in r["inventario"]["instrumentos"].items()}
    m = pd.DataFrame(r["parecer"]["meses"])
    t = m.assign(aparelho=m["aparelho"].map(nomes)).pivot(index="mes", columns="aparelho", values="parecer").iloc[::-1]
    st.markdown("**Parecer por mês**")
    st.dataframe(t, height=min(36 * len(t) + 40, 480))
    st.markdown("**Recomendações**")
    st.caption("O que for aceito vira uma marca de qualidade no NetCDF na rotina do dia seguinte, só nesses minutos e sem mudar valor nenhum. No RD-80, "
               "só com o esquema da proposta.")
    _folha(st, pasta)
    decisoes = PC.ler_decisoes(pasta)
    recs = json.loads((pasta / "recomendacoes.json").read_text(encoding="utf-8"))
    if not recs:
        st.success("Nenhuma recomendação.")
    for x in sorted(recs, key=lambda x: (PC.decisao_de(x, decisoes) is not None, x["de"]), reverse=False):
        d = PC.decisao_de(x, decisoes)
        quando = f"{pd.Timestamp(x['de']):%d/%m/%Y %H:%M}" if not x["eventos"] and x["causa"] != "mudo" else \
            f"{pd.Timestamp(x['de']):%d/%m/%Y} a {pd.Timestamp(x['ate']):%d/%m/%Y}"
        titulo = f"{x['id']} · {nomes.get(x['aparelho'], x['aparelho'])}, {quando}"
        with st.expander(titulo + (f" · {d['resposta']} por {d['por']}" if d else " · esperando decisão")):
            st.markdown(f"{x['o_que_fazer'][0].upper()}{x['o_que_fazer'][1:]}. O instrumento {x['motivo']}."
                        if x["eventos"] else f"{x['o_que_fazer'][0].upper()}{x['o_que_fazer'][1:]}: {x['motivo']}.")
            if d:
                st.caption(f"{d['quando_utc']} UTC. {d['nota']}")
            elif antes := PC.ja_dito(x, decisoes):
                st.caption(f"{antes[0].upper()}{antes[1:]}. O problema continuou, e falta decidir sobre a parte nova.")
            with st.form(f"decidir_{x['id']}"):
                resposta = st.radio("Decisão", ["aceita", "recusada"], horizontal=True)
                por = st.text_input("Quem decidiu")
                nota = st.text_input("Por quê (o que diz o caderno de campo)")
                if st.form_submit_button("Registrar"):
                    try:
                        PC.decidir(pasta, x["id"], resposta, por, nota)
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))


def _chat(st, CD, ctx, llm: str) -> None:
    cliente = None
    if llm != "nenhum":
        if "cliente_llm" not in st.session_state:
            from geracao_netcdf.llm import criar_cliente
            st.session_state.cliente_llm = criar_cliente(llm)
        cliente = st.session_state.cliente_llm
    st.caption("Pergunte sobre os dados processados: chuva, temperatura e dias com dado de um dia, de um mês ou de "
               "um período; alertas. " + (f"Modelo: {llm}." if cliente else "Sem modelo: as contas são exatas."))
    historico = st.session_state.setdefault("historico", [])
    for quem, texto in historico:
        st.chat_message(quem).markdown(texto)
    pergunta = st.chat_input("Ex.: quanto choveu em dezembro?")
    if pergunta:
        st.chat_message("user").markdown(pergunta)
        resposta = CD.responder(pergunta, ctx, cliente, historico)
        st.chat_message("assistant").markdown(resposta)
        historico += [("user", pergunta), ("assistant", resposta)]


def _app(args) -> None:
    import streamlit as st

    from geracao_netcdf import chat_dados as CD

    st.set_page_config(page_title="ATTO-Campina", layout="wide")
    saida = Path(args.saida)
    st.title("ATTO-Campina")
    if not saida.exists():
        st.error(f"A pasta {saida} não existe: rode antes o atto-campina.")
        return
    ctx = CD.contexto(saida)
    aud = ctx["conferencia"]
    if aud:
        st.caption(f"{aud.get('titulo', '')} · processado em {aud.get('quando_utc', '?')} UTC · {aud.get('versao', '')}")
    if st.button("Atualizar"):
        st.rerun()
    _situacao(st, CD, ctx)
    _alertas(st, CD, aud)
    if aud:
        _selo(st, CD, ctx)

    abas = st.tabs(["Figuras", "Disponibilidade", "Semanas", "Validação", "Dados", "Auditoria", "Chat"])
    with abas[0]:
        _figuras(st, saida)
    with abas[1]:
        _disponibilidade(st, CD, ctx)
    with abas[2]:
        _semanas(st, saida)
    with abas[3]:
        _validacao(st, saida)
    with abas[4]:
        _dados(st, CD, ctx, saida)
    with abas[5]:
        _auditoria(st, CD, ctx, saida)
    with abas[6]:
        _chat(st, CD, ctx, args.llm)


def main() -> None:
    """Abre o painel no navegador (atalho para `streamlit run`)."""
    from streamlit.web import cli as stcli
    a = _args(sys.argv[1:])
    if a.rede:
        print("Painel aberto para a rede: quem alcançar esta máquina vê os dados e pode registrar decisões.")
    sys.argv = ["streamlit", "run", *opcoes_do_servidor(a, os.environ), str(Path(__file__).resolve()), "--", *sys.argv[1:]]
    raise SystemExit(stcli.main())


if __name__ == "__main__":
    from streamlit import runtime
    if runtime.exists():
        _app(_args(sys.argv[1:]))
    else:
        main()
