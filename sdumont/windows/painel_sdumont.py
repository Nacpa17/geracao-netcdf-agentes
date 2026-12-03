"""Painel local da comparação de modelos da IC no SDumont2nd.

Abra com 4-painel.cmd (ou: python -m streamlit run painel_sdumont.py --server.address 127.0.0.1).
Com a VPN do LNCC ligada, digite a sua senha na barra lateral. O painel abre uma conexão SSH,
copia status_sdumont.py para o SDumont e o roda a cada atualização. Ele só lê: não submete,
não cancela e não muda nada lá. A senha fica só na memória deste painel, e uma senha recusada
não é tentada de novo (5 erros bloqueiam a conta).

A cada leitura o painel deixa o último estado em estado_sdumont.json, ao lado deste arquivo
(sem a senha), para dar para consultar o andamento sem abrir o painel.
"""
import base64
import hashlib
import json
import os
import socket
import time
from pathlib import Path

import pandas as pd
import streamlit as st

HOST = "login.sdumont2nd.lncc.br"
# impressão digital do servidor, a mesma que o SSH do Windows mostrou na primeira conexão
DIGITAL = "SHA256:0Z9Aq+SSBuNLcKkUN3/NGi2KobpXsDyJ0DZ20IWdxp4"
SCRIPT = Path(__file__).with_name("status_sdumont.py")
REMOTO = ".painel_sdumont/status_sdumont.py"
# usa o Python do ambiente conda da IC (3.12); sem ele, o python3 do sistema
COMANDO = ('p="$HOME/conda-env/geracao-netcdf/bin/python"; [ -x "$p" ] || p=python3; '
           f'"$p" {REMOTO} 2>&1')
ARQ_ESTADO = Path(__file__).with_name("estado_sdumont.json")
DEMO = os.environ.get("PAINEL_DEMO")          # JSON de exemplo, para ver o painel sem o SDumont

CORES = {"COMPLETED": "#2e7d32", "RUNNING": "#1565c0", "PENDING": "#9e9e9e",
         "NÃO SUBMETIDA": "#d0d0d0"}
ERROS = {"FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "PREEMPTED", "BOOT_FAIL"}
NOMES = {"com_exemplo": "com exemplo", "do_zero": "do zero"}


def e_ficha(d: dict) -> bool:
    """A grade da ficha (sdumont/ficha.srm) não tem teste: as rodadas são curtas."""
    return d.get("grade") == "ficha"


class SenhaRecusada(Exception):
    pass


def digital(chave) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(chave.asbytes()).digest()).decode().rstrip("=")


def conectar(usuario: str, senha: str):
    import paramiko
    t = paramiko.Transport(socket.create_connection((HOST, 22), timeout=15))
    t.get_security_options().key_types = ["ssh-ed25519"]   # a chave que conferimos
    t.start_client(timeout=20)
    if digital(t.get_remote_server_key()) != DIGITAL:
        t.close()
        raise RuntimeError("a chave do servidor não confere com a do SDumont2nd; conexão recusada")
    try:
        try:
            t.auth_password(usuario, senha)
        except paramiko.BadAuthenticationType as e:
            if "keyboard-interactive" not in e.allowed_types:
                raise
            t.auth_interactive(usuario, lambda titulo, instrucoes, campos: [senha] * len(campos))
    except paramiko.AuthenticationException as e:
        t.close()
        raise SenhaRecusada(str(e)) from e
    t.set_keepalive(30)
    enviar_script(t)
    return t


def enviar_script(t) -> None:
    """Copia o status_sdumont.py daqui para o SDumont. Roda a cada atualização, para uma
    versão nova do script valer sem reconectar (e sem digitar a senha de novo)."""
    import paramiko
    sftp = paramiko.SFTPClient.from_transport(t)
    try:
        try:
            sftp.mkdir(".painel_sdumont")
        except OSError:
            pass
        sftp.put(str(SCRIPT), REMOTO)
    finally:
        sftp.close()


def rodar(t, comando: str) -> str:
    canal = t.open_session()
    canal.settimeout(120)
    canal.exec_command(comando)
    saida = canal.makefile("rb").read().decode("utf-8", "replace")
    canal.close()
    return saida


def guardar(**dados) -> None:
    """Deixa o estado em estado_sdumont.json (gravação atômica; nunca inclui a senha)."""
    if DEMO:
        return
    try:
        tmp = ARQ_ESTADO.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(dados, lido_em=time.strftime("%Y-%m-%d %H:%M:%S")),
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, ARQ_ESTADO)
    except OSError:
        pass


def estado() -> dict:
    if DEMO:
        return json.loads(Path(DEMO).read_text(encoding="utf-8"))
    t = st.session_state.get("transporte")
    if t is None or not t.is_active():
        t = conectar(st.session_state.usuario, st.session_state.senha)
        st.session_state.transporte = t
    else:
        enviar_script(t)
    saida = rodar(t, COMANDO)
    linhas = [l for l in saida.splitlines() if l.startswith("{")]
    if not linhas:
        raise RuntimeError("o SDumont não devolveu o estado: " + (saida.strip()[-300:] or "saída vazia"))
    return json.loads(linhas[-1])


def cor(estado_job: str) -> str:
    return "#c62828" if estado_job in ERROS else CORES.get(estado_job, "#9e9e9e")


def rotulo(r: dict) -> str:
    tamanho = r["modelo"].split("-")[-2] if "-" in r["modelo"] else r["modelo"]
    texto = f"{tamanho} · {NOMES.get(r['modo'], r['modo'])}"
    return texto + ("" if r["anti_repeticao"] else "\\n(sem anti-repetição)")


def fluxo(d: dict) -> str:
    """O fluxo em DOT: preparação → teste → rodadas → comparação."""
    rods = d["rodadas"]
    prep = "#2e7d32" if d["preparacao"]["terminou"] else "#1565c0"
    t = d["teste"]
    teste = ("#2e7d32" if t.get("ok") else "#c62828" if t.get("estado") in ERROS | {"COMPLETED"}
             else cor(t.get("estado", "PENDING")))
    feitas = sum("resumo" in r for r in rods)
    comp = "#2e7d32" if rods and feitas == len(rods) else "#1565c0" if feitas else "#9e9e9e"
    linhas = ['digraph G {', 'rankdir=LR; bgcolor="transparent";',
              'node [shape=box, style="rounded,filled", fontname="Helvetica", fontcolor="white", fontsize=11];',
              'edge [color="#888888"];',
              f'prep [label="Preparação", fillcolor="{prep}"];',
              f'comp [label="Comparação\\n{feitas}/{len(rods)} rodadas", fillcolor="{comp}"];']
    origem = "prep"
    if not e_ficha(d):
        linhas += [f'teste [label="Teste\\njob {t.get("job", "?")}", fillcolor="{teste}"];',
                   'prep -> teste;']
        origem = "teste"
    for r in rods:
        detalhe = r["estado"].lower()
        if r.get("feitos"):
            detalhe += f" · {r['feitos']}/{r.get('total', 7)}"
        linhas.append(f'r{r["indice"]} [label="{rotulo(r)}\\n{detalhe}", fillcolor="{cor(r["estado"])}"];')
        linhas.append(f"{origem} -> r{r['indice']}; r{r['indice']} -> comp;")
    return "\n".join(linhas + ["}"])


def tabela(rods: list[dict]) -> pd.DataFrame:
    linhas = []
    for r in rods:
        res = r.get("resumo")
        linhas.append({
            "#": r["indice"], "modelo": r["modelo"].replace("Qwen2.5-Coder-", "").replace("-Instruct", ""),
            "modo": NOMES.get(r["modo"], r["modo"]), "anti-repetição": "sim" if r["anti_repeticao"] else "não",
            "estado": r["estado"], "formatos": f"{r.get('feitos', 0)}/{r.get('total', 7)}",
            "acertos": f"{res['corretas']}/{res['variantes']}" if res else str(r.get("corretos", 0)),
            "respostas repetidas": str(res["repeticoes"]) if res else "",
            "tempo": r["tempo"], "nó ou motivo": r["no"] if r["estado"] == "RUNNING" else r["motivo"] or r["no"],
            "última linha": (r.get("ultima") or "")[:90],
        })
    return pd.DataFrame(linhas)


def por_formato(rods: list[dict]) -> pd.DataFrame | None:
    cols = {}
    for r in rods:
        if "resumo" in r:
            nome = rotulo(r).replace("\\n", " ")
            cols[nome] = {v: ("✅" if ok else "❌") + f" {it}" for v, (ok, it) in r["resumo"]["formatos"].items()}
    return pd.DataFrame(cols) if cols else None


def desenhar_treino(tr: dict) -> None:
    """O treino do modelo da ficha: job, perda e a avaliação nos 13 formatos."""
    st.subheader("Treino do modelo da ficha (LoRA)")
    c = st.columns(3)
    c[0].metric("Job", tr.get("job") or "—")
    c[1].metric("Estado", (tr.get("estado") or "—").lower())
    c[2].metric("Tempo", tr.get("tempo") or "—")
    if tr.get("estado") == "PENDING" and tr.get("motivo"):
        st.caption(f"Na fila: {tr['motivo']}")
    if tr.get("avaliacao"):
        st.dataframe(pd.DataFrame(tr["avaliacao"]), hide_index=True, width="stretch")
    if tr.get("perda"):
        st.code("\n".join(tr["perda"]))
    with st.expander("Log do treino", expanded=tr.get("estado") == "RUNNING"):
        st.code("\n".join(tr.get("log") or tr.get("preparacao") or []) or "(ainda sem log)")
    st.divider()


def desenhar(d: dict) -> None:
    if d.get("treino"):
        desenhar_treino(d["treino"])
    rods = d["rodadas"]
    n = {k: sum(f(r) for r in rods) for k, f in {
        "concluídas": lambda r: r["estado"] == "COMPLETED", "rodando": lambda r: r["estado"] == "RUNNING",
        "na fila": lambda r: r["estado"] == "PENDING", "com erro": lambda r: r["estado"] in ERROS}.items()}
    c = st.columns(5)
    t = d["teste"]
    c[0].metric("Teste", "não tem" if e_ficha(d) else
                "passou" if t.get("ok") else t.get("estado", "—").lower())
    for col, (k, v) in zip(c[1:], n.items()):
        col.metric(k.capitalize(), f"{v} de {len(rods)}")
    st.graphviz_chart(fluxo(d), width="stretch")
    st.subheader("Rodadas")
    st.dataframe(tabela(rods), hide_index=True, width="stretch")
    fmt = por_formato(rods)
    if fmt is not None:
        st.subheader("Por formato (acertou? e em quantas tentativas)")
        st.dataframe(fmt, width="stretch")
    if d.get("comparacao"):
        with st.expander("Tabela comparativa (comparacao.md)", expanded=bool(fmt is not None)):
            st.markdown(d["comparacao"])
    if not e_ficha(d):
        with st.expander(f"Log do teste (job {t.get('job', '?')})"):
            st.code("\n".join(t.get("ultimas", [])) or "(ainda sem log)")
    with st.expander("Log da preparação"):
        st.code("\n".join(d["preparacao"]["ultimas"]) or "(sem log)")
    for r in rods:
        if r.get("log"):
            with st.expander(f"Log da rodada {r['indice']}: {rotulo(r).replace(chr(92) + 'n', ' ')} ({r['estado'].lower()})"):
                st.code("\n".join(r["log"]))
    diag = d.get("diagnostico") or {}
    if diag:
        with st.expander("Por que as rodadas esperam na fila? (pedido do job, nós e limites)"):
            for titulo, chave in (("Um job que espera (scontrol show job)", "job"),
                                  ("Nós: nome | fila | memória (MB) | livre (MB) | GPUs | estado", "nos"),
                                  ("Partição lncc-h100_shared", "particao"),
                                  ("QOS: nome | máx. por nó | máx. por job | máx. por usuário | do grupo | tempo", "qos")):
                st.caption(titulo)
                st.code(diag.get(chave) or "(sem resposta)")
    st.caption(f"Dados do SDumont às {d['agora']} · pasta {d.get('pasta') or '—'}")


st.set_page_config(page_title="Painel SDumont2nd · IC", page_icon="🛰️", layout="wide")
st.title("Comparação de modelos no SDumont2nd")

with st.sidebar:
    st.header("Conexão")
    if DEMO:
        st.info("Modo demonstração: dados de exemplo, sem conectar.")
    else:
        usuario = st.text_input("Login", value="eduardo.souza")
        senha = st.text_input("Senha do SDumont", type="password")
        if st.button("Conectar", type="primary", disabled=not senha):
            st.session_state.update(usuario=usuario, senha=senha, erro=None)
            st.session_state.pop("transporte", None)
        st.caption("A VPN do LNCC precisa estar ligada. O painel só lê; a senha fica só na "
                   "memória dele, e uma senha recusada não é tentada de novo.")
    intervalo = st.select_slider("Atualizar a cada", options=[30, 60, 120, 300], value=60,
                                 format_func=lambda s: f"{s} s")


@st.fragment(run_every=intervalo)
def painel() -> None:
    if not DEMO and not st.session_state.get("senha"):
        st.info("Digite a sua senha do SDumont na barra lateral e clique em Conectar.")
        guardar(ok=False, aviso="painel aberto, esperando a senha", ultimo=st.session_state.get("ultimo"))
        return
    try:
        d = estado()
    except SenhaRecusada:
        st.session_state.senha = None           # não tenta de novo: 5 erros bloqueiam a conta
        st.session_state.pop("transporte", None)
        st.error("O SDumont recusou a senha. Confira e digite de novo (5 erros bloqueiam a conta).")
        guardar(ok=False, aviso="o SDumont recusou a senha", ultimo=st.session_state.get("ultimo"))
        return
    except Exception as e:                       # VPN desligada, rede, SSH, saída inesperada
        st.session_state.pop("transporte", None)
        st.warning(f"Sem dados agora ({type(e).__name__}: {e}). Confira se a VPN está ligada; "
                   f"tento de novo na próxima atualização.")
        guardar(ok=False, aviso=f"{type(e).__name__}: {e}", ultimo=st.session_state.get("ultimo"))
        return
    st.session_state.ultimo = d
    guardar(ok=True, **d)
    desenhar(d)


painel()
