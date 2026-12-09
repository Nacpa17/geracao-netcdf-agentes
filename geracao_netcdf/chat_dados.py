"""Chat sobre os dados do ATTO-Campina, para o painel.

Responde a partir do que a ferramenta já produziu: o resumo diário tirado dos
NetCDFs (chuva de cada aparelho, intensidade máxima, temperatura, umidade,
pressão) e a última auditoria (alertas e avisos). Nada é inventado: a pergunta
cuja resposta não está nesses dados recebe "não está nos dados".

- Com modelo de linguagem (--llm): qualquer pergunta em linguagem natural. Sem GPU,
  use um modelo pequeno no próprio computador, pelo Ollama
  (openai:qwen2.5:3b@http://localhost:11434/v1), ou um modelo por API.
- Sem modelo: as perguntas mais comuns (chuva ou temperatura num dia, alertas,
  último dado), respondidas direto da tabela.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

from geracao_netcdf.figuras import resumo_diario

ROTULO = {"rd80": "RD-80", "parsivel2": "Parsivel²", "met_campina": "estação meteorológica"}
INSTRUCOES = (
    "Você responde perguntas sobre os dados do sítio ATTO-Campina (Amazônia): disdrômetros RD-80 e "
    "Parsivel² e estação meteorológica. Use SÓ a tabela diária e a auditoria abaixo. Se a resposta não "
    "estiver nelas, diga que não está nos dados processados. Responda em português, em poucas frases, "
    "com números, unidades e datas (UTC). Chuva em mm; temperatura em °C; pressão em hPa.")


def dias_disponiveis(saida: str | Path) -> list[pd.Timestamp]:
    dias = set()
    for nc in Path(saida).glob("*/*.nc"):
        m = re.search(r"\.(\d{8})\.000000\.nc$", nc.name)
        if m:
            dias.add(pd.Timestamp(m.group(1)))
    return sorted(dias)


def aparelhos_disponiveis(saida: str | Path) -> list[str]:
    return sorted(p.name for p in Path(saida).iterdir() if p.is_dir() and any(p.glob("*.nc")))


def contexto(saida: str | Path, max_dias: int = 90) -> dict:
    saida = Path(saida)
    dias = dias_disponiveis(saida)[-max_dias:]
    resumo = resumo_diario(saida, dias, aparelhos_disponiveis(saida)) if dias else pd.DataFrame()
    aud = {}
    if (saida / "auditoria.json").exists():
        aud = json.loads((saida / "auditoria.json").read_text(encoding="utf-8"))
    return {"resumo": resumo, "auditoria": aud, "dias": dias}


def mensagens(pergunta: str, ctx: dict) -> list[dict]:
    tabela = ctx["resumo"].to_csv(index=False) if len(ctx["resumo"]) else "(sem dados processados)"
    aud = ctx.get("auditoria") or {}
    achados = [a for a in aud.get("achados", []) if a["nivel"] in ("alerta", "aviso")]
    linhas = [f"- [{a['nivel']}] {ROTULO.get(a['aparelho'], a['aparelho'])} {a.get('dia', '')}: {a['mensagem']}"
              for a in achados] or ["- nenhum alerta nem aviso"]
    sistema = (f"{INSTRUCOES}\n\nTabela diária (chuva_mm = chuva no dia; cobertura = fração dos "
               f"minutos com dado):\n{tabela}\n\nÚltima auditoria ({aud.get('titulo', 'nenhuma')}):\n"
               + "\n".join(linhas))
    return [{"role": "system", "content": sistema}, {"role": "user", "content": pergunta}]


def _data(pergunta: str, dias: list[pd.Timestamp]) -> pd.Timestamp | None:
    p = pergunta.lower()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", p)
    if m:
        return pd.Timestamp(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", p)
    if m:
        ano = int(m.group(3)) if m.group(3) else (dias[-1].year if dias else pd.Timestamp.now().year)
        ano = ano + 2000 if ano < 100 else ano
        return pd.Timestamp(ano, int(m.group(2)), int(m.group(1)))
    if dias and "anteontem" in p:
        return dias[-1] - pd.Timedelta(1, unit="D")
    if dias and ("ontem" in p or "último dia" in p or "ultimo dia" in p):
        return dias[-1]
    return None


def regras(pergunta: str, ctx: dict) -> str:
    """Respostas sem modelo: chuva ou temperatura num dia, alertas, último dado."""
    p = pergunta.lower()
    resumo, dias = ctx["resumo"], ctx["dias"]
    if any(k in p for k in ("alerta", "problema", "status", "situação", "situacao", "aviso")):
        aud = ctx.get("auditoria") or {}
        al = [a for a in aud.get("achados", []) if a["nivel"] == "alerta"]
        if not aud:
            return "Ainda não há auditoria nesta pasta."
        if not al:
            return f"{aud.get('titulo', 'Última auditoria')}: nenhum alerta."
        return (f"{aud.get('titulo', 'Última auditoria')}: {len(al)} alerta(s). "
                + " ".join(f"{ROTULO.get(a['aparelho'], a['aparelho'])} {a.get('dia', '')}: {a['mensagem']}."
                           for a in al[:5]))
    if any(k in p for k in ("último dado", "ultimo dado", "até quando", "ate quando", "mais recente")):
        if not dias:
            return "Não há NetCDFs processados nesta pasta."
        return f"O dia mais recente processado é {dias[-1]:%d/%m/%Y}."
    dia = _data(pergunta, dias)
    if dia is not None and len(resumo):
        do_dia = resumo[resumo["dia"] == f"{dia:%Y-%m-%d}"]
        if do_dia.empty:
            return f"Não há dados processados de {dia:%d/%m/%Y}."
        if any(k in p for k in ("chuv", "chov", "precip")):
            partes = [f"{ROTULO.get(r.aparelho, r.aparelho)}: {r.chuva_mm:.1f} mm (máx. {r.intensidade_max_mm_h:.1f} mm/h)"
                      for r in do_dia.itertuples() if pd.notna(getattr(r, "chuva_mm", None))]
            return f"Chuva em {dia:%d/%m/%Y} (UTC): " + "; ".join(partes) + "."
        if any(k in p for k in ("temperatura", "calor", "frio", "umidade", "pressão", "pressao")):
            met = do_dia[do_dia["aparelho"] == "met_campina"]
            if met.empty or "temp_media" not in met or pd.isna(met["temp_media"].iloc[0]):
                return f"A estação meteorológica não tem dado de {dia:%d/%m/%Y}."
            r = met.iloc[0]
            return (f"Em {dia:%d/%m/%Y} (UTC): temperatura média {r.temp_media:.1f} °C (mín. {r.temp_min:.1f}, "
                    f"máx. {r.temp_max:.1f}), umidade média {r.umidade_media:.0f}% e pressão média "
                    f"{r.pressao_media_hpa:.1f} hPa.")
    return ("Sem modelo de linguagem configurado, eu respondo: quanto choveu ou a temperatura num dia "
            "(ex.: \"quanto choveu em 20/01/2024?\"), os alertas e o dia mais recente. Para perguntas "
            "livres, abra o painel com --llm (ex.: openai:qwen2.5:3b@http://localhost:11434/v1).")


def responder(pergunta: str, ctx: dict, cliente=None) -> str:
    if cliente is None:
        return regras(pergunta, ctx)
    return cliente.conversar(mensagens(pergunta, ctx)).strip()
