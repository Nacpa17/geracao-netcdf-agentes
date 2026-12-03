"""Painel do ATTO-Campina: situação de cada aparelho, alertas, figuras, dados e chat.

    pip install "geracao-netcdf[painel]"
    atto-campina-painel --saida netcdf_atto
    atto-campina-painel --saida netcdf_atto --llm openai:qwen2.5:3b@http://localhost:11434/v1

Lê só o que o `atto-campina` já gravou na pasta de saída (NetCDFs, figuras e
auditoria): pode ficar aberto enquanto o agendador roda o processamento.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _args(argv):
    ap = argparse.ArgumentParser(prog="atto-campina-painel")
    ap.add_argument("--saida", default="netcdf_atto", help="pasta de saída do atto-campina")
    ap.add_argument("--llm", default="nenhum",
                    help="modelo do chat: openai:<modelo>[@url] (Ollama em CPU), anthropic:<modelo>, "
                         "hf:<modelo> ou nenhum (perguntas mais comuns, sem modelo)")
    return ap.parse_args(argv)


def _app(args) -> None:
    import pandas as pd
    import streamlit as st

    from geracao_netcdf import chat_dados as CD

    st.set_page_config(page_title="ATTO-Campina", layout="wide")
    saida = Path(args.saida)
    st.title("ATTO-Campina")
    if not saida.exists():
        st.error(f"A pasta {saida} não existe: rode antes o atto-campina.")
        return
    ctx = CD.contexto(saida)
    aud = ctx["auditoria"]
    if aud:
        st.caption(f"{aud.get('titulo', '')} · processado em {aud.get('quando_utc', '?')} UTC · {aud.get('versao', '')}")
    if st.button("Atualizar"):
        st.rerun()

    # situação de cada aparelho no dia mais recente
    resumo = ctx["resumo"]
    if len(resumo):
        ultimo = resumo["dia"].max()
        cols = st.columns(max(1, resumo["aparelho"].nunique()))
        for col, (ap, linhas) in zip(cols, resumo.groupby("aparelho")):
            r = linhas.sort_values("dia").iloc[-1]
            valor = f"{r['chuva_mm']:.1f} mm" if pd.notna(r.get("chuva_mm")) else "—"
            col.metric(CD.ROTULO.get(ap, ap), valor, help=f"chuva em {r['dia']} (UTC)")
            col.caption(f"último dia: {r['dia']}" + ("" if r["dia"] == ultimo else " (atrasado)"))

    achados = aud.get("achados", []) if aud else []
    alertas = [a for a in achados if a["nivel"] == "alerta"]
    avisos = [a for a in achados if a["nivel"] == "aviso"]
    if alertas:
        st.error("\n".join(f"- **{CD.ROTULO.get(a['aparelho'], a['aparelho'])}** {a.get('dia', '')}: {a['mensagem']}"
                           for a in alertas))
    elif aud:
        st.success("Nenhum alerta na última auditoria.")
    if avisos:
        with st.expander(f"{len(avisos)} aviso(s)"):
            st.markdown("\n".join(f"- {CD.ROTULO.get(a['aparelho'], a['aparelho'])} {a.get('dia', '')}: "
                                  f"{a['mensagem']}" for a in avisos))

    aba_fig, aba_dados, aba_aud, aba_chat = st.tabs(["Figuras", "Dados", "Auditoria", "Chat"])
    with aba_fig:
        figs = sorted((saida / "figuras").glob("*.png")) if (saida / "figuras").exists() else []
        dias = [f for f in figs if f.name.startswith("dia_")]
        periodos = [f for f in figs if f.name.startswith("periodo_")]
        if periodos:
            st.image(str(periodos[-1]), caption=periodos[-1].stem)
        if dias:
            escolha = st.selectbox("Dia", [f.stem.replace("dia_", "") for f in dias][::-1])
            st.image(str(saida / "figuras" / f"dia_{escolha}.png"))
        if not figs:
            st.info("Ainda não há figuras (rode o atto-campina sem --sem-figuras).")
    with aba_dados:
        if len(resumo):
            st.dataframe(resumo, hide_index=True)
            st.download_button("Baixar a tabela (CSV)", resumo.to_csv(index=False).encode("utf-8"),
                               "resumo_diario_atto.csv", "text/csv")
        for ap in CD.aparelhos_disponiveis(saida):
            arquivos = sorted((saida / ap).glob("*.nc"))
            with st.expander(f"{CD.ROTULO.get(ap, ap)}: {len(arquivos)} NetCDF(s)"):
                for nc in arquivos[-10:][::-1]:
                    st.download_button(nc.name, nc.read_bytes(), nc.name, "application/x-netcdf", key=str(nc))
    with aba_aud:
        md = saida / "AUDITORIA.md"
        st.markdown(md.read_text(encoding="utf-8") if md.exists() else "Ainda não há auditoria.")
        if aud:
            st.download_button("auditoria.json", json.dumps(aud, ensure_ascii=False, indent=2).encode("utf-8"),
                               "auditoria.json", "application/json")
    with aba_chat:
        cliente = None
        if args.llm != "nenhum":
            if "cliente_llm" not in st.session_state:
                from geracao_netcdf.llm import criar_cliente
                st.session_state.cliente_llm = criar_cliente(args.llm)
            cliente = st.session_state.cliente_llm
        st.caption("Pergunte sobre os dados processados. " + (
            f"Modelo: {args.llm}." if cliente else "Sem modelo: chuva ou temperatura num dia, alertas e o "
            "dia mais recente."))
        historico = st.session_state.setdefault("historico", [])
        for quem, texto in historico:
            st.chat_message(quem).markdown(texto)
        pergunta = st.chat_input("Ex.: quanto choveu em 20/01/2024?")
        if pergunta:
            st.chat_message("user").markdown(pergunta)
            try:
                resposta = CD.responder(pergunta, ctx, cliente)
            except Exception as e:          # modelo fora do ar: o painel continua
                resposta = f"Não consegui falar com o modelo ({type(e).__name__}: {e})."
            st.chat_message("assistant").markdown(resposta)
            historico += [("user", pergunta), ("assistant", resposta)]


def main() -> None:
    """Abre o painel no navegador (atalho para `streamlit run`)."""
    from streamlit.web import cli as stcli
    sys.argv = ["streamlit", "run", str(Path(__file__).resolve()), "--", *sys.argv[1:]]
    raise SystemExit(stcli.main())


if __name__ == "__main__":
    from streamlit import runtime
    if runtime.exists():
        _app(_args(sys.argv[1:]))
    else:
        main()
