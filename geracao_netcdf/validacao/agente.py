"""O segundo agente do ATTO-Campina: o que audita e valida o que o primeiro gera.

    atto-campina-validar --ontem --avisar             # todo dia: audita cada arquivo novo contra o bruto do servidor
    atto-campina-validar --saida netcdf_atto --de 2024-01-01 --ate 2024-01-31
    atto-campina-validar --ultimos 90 --avisar        # a rodada do mês
    atto-campina-validar --evento E0004               # como ele chegou à conclusão de um evento, com a figura
    atto-campina-validar --decidir R1A2B3C --resposta aceita --por "Nome" --nota "limpo em 02/02"
    atto-campina-validar --teste-2027                 # a chuva de 2027 contra o que foi previsto antes dela

Todo dia, com --ontem, ele baixa o bruto por conta própria, refaz todas as variáveis com código dele e dá o
parecer de cada arquivo antes de abrir as anotações do gerador (geracao_netcdf/validacao/auditor.py). Com
--auditar, faz o mesmo num período qualquer.

Sem elas, compara os instrumentos: lê os NetCDFs que a rotina gerou e segue o protocolo do manual do RD-80: inventário, conferência
do produto com o bruto, relógios, catálogo de eventos, comparação dos pares, critério do
fabricante, espectros, vento, marcações, investigação de cada divergência, parecer por mês e
recomendações. Cada passo fica anotado com o que ele perguntou e o que achou.

Saída em <saida>/validacao/: VALIDACAO.md, validacao.pdf, validacao.json, eventos.csv,
excluidos.csv, entradas.csv (os NetCDFs lidos, com a assinatura), casos.jsonl, recomendacoes.json e,
quando alguém decide, decisoes.jsonl.

Não usa GPU nem modelo de linguagem. Com --llm, um modelo escreve o resumo, e o texto só entra se
todos os números dele estiverem no resultado.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import VERSAO
from geracao_netcdf.estado import EmUso, Trava, gravar_json
from geracao_netcdf.validacao import (bruto as BR, contexto as CO, dados as DA, espectros as ES, eventos as EV,
                                      investigacao as IN, pares as PA, parecer as PC, protocolo as PR)

DIAS_NA_AMOSTRA = 20


def limpo(x):
    """Tipos do numpy e NaN em algo que o JSON aceite."""
    if isinstance(x, dict):
        return {str(k): limpo(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [limpo(v) for v in x]
    if isinstance(x, np.ndarray):
        return limpo(x.tolist())
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.integer, int)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        return float(f"{float(x):.6g}") if np.isfinite(x) else None
    if isinstance(x, (pd.Timestamp, pd.Period)):
        return str(x)
    return x


class Agente:
    def __init__(self, saida: str | Path, de, ate, prot: PR.Protocolo, dados: str | Path | None = None, log=print,
                 dias_na_amostra: int = DIAS_NA_AMOSTRA, series: dict | None = None):
        self.saida, self.pasta = Path(saida), Path(saida) / "validacao"
        self.de, self.ate = pd.Timestamp(de).normalize(), pd.Timestamp(ate).normalize()
        self.prot, self.dados, self.log = prot, dados, log
        self.dias_na_amostra, self.prontas = dias_na_amostra, series
        self.passos: list[dict] = []
        self.r: dict = {}

    def _passo(self, pergunta: str, fazer):
        """Executa um passo e anota a pergunta, a resposta em uma frase e quanto demorou."""
        t = time.time()
        valor, resposta = fazer()
        self.passos.append({"pergunta": pergunta, "resposta": resposta, "segundos": round(time.time() - t, 2)})
        self.log(f"[validador] {pergunta} {resposta}")
        return valor

    # ------------------------------------------------------------------ os passos
    def _ler(self):
        self.series = {}
        for a in DA.APARELHOS:
            s = DA.ler(self.saida, a, self.de, self.ate, self.prot, self.pasta / "cache") if self.prontas is None else self.prontas[a]
            if s.dias:
                self.series[a] = s
        return None, "; ".join(f"{self.prot.nome(a)} em {len(s.dias)} dias" for a, s in self.series.items()) or "nenhum NetCDF no período"

    def _inventario(self):
        inv = {}
        for a, s in self.series.items():
            tem = s.tem()
            seriais: list[dict] = []
            for d, m in sorted(s.dias.items()):
                if m.get("serial") and (not seriais or seriais[-1]["serial"] != m["serial"]):
                    seriais.append({"serial": m["serial"], "de": d, "ate": d})
                elif seriais:
                    seriais[-1]["ate"] = d
            inv[a] = {"nome": self.prot.nome(a), "papel": self.prot["instrumentos"][a]["papel"], "dias_com_netcdf": len(s.dias),
                      "horas_com_dado": round(float(tem.sum()) / 60, 1), "cobertura": float(tem.mean()), "mm": float(np.nansum(s.v["mm"])),
                      "primeiro_dia": min(s.dias), "ultimo_dia": max(s.dias), "seriais": seriais,
                      "versoes": sorted({m.get("versao", "") for m in s.dias.values()})}
        if "met_campina" in self.series:
            inv["met_campina"]["bascula"] = PC.resolucao_da_bascula(self.series["met_campina"])
        comum = np.all([s.tem() for s in self.series.values()], axis=0)
        r = {"instrumentos": inv, "dias_no_periodo": (self.ate - self.de).days + 1, "horas_em_comum": round(float(comum.sum()) / 60, 1)}
        troca = inv.get("met_campina", {}).get("bascula", [])
        extra = f"; a báscula mudou de {troca[0]['mm']} para {troca[-1]['mm']} mm" if len(troca) > 1 else ""
        return r, f"{r['horas_em_comum'] / 24:.0f} dias com todos funcionando ao mesmo tempo{extra}".replace(".", ",")

    def _produto(self):
        r = {"recalculo": {}, "bruto": []}
        frases = []
        for a in ("rd80", "parsivel2"):
            if a not in self.series:
                continue
            v = self.series[a].v
            ok = v["r"] >= 0.1
            q = v["r_calc"][ok] / v["r"][ok]
            r["recalculo"][a] = {"minutos": int(ok.sum()), "mediana": float(np.nanmedian(q)) if ok.any() else None,
                                 "pior": float(np.nanmax(np.abs(q - 1))) if ok.any() else None,
                                 "p01": float(np.nanpercentile(q, 1)) if ok.any() else None, "p99": float(np.nanpercentile(q, 99)) if ok.any() else None}
        if "parsivel2" in self.series:
            r["classes_do_parsivel2_certas"] = all(m.get("classes_ok", True) for m in self.series["parsivel2"].dias.values())
        if self.dados and Path(self.dados).exists():
            for k, a in enumerate(self.series):
                c = BR.conferir(self.saida, self.dados, a, self.de, self.ate, self.dias_na_amostra, self.prot["incerteza"]["semente"] + k)
                r["bruto"].append(c)
                if c["dias"]:
                    frases.append(f"{self.prot.nome(a)} {c['iguais']} de {c['minutos']} minutos iguais ao bruto")
        q = r["recalculo"].get("rd80")
        if q and q["pior"] is not None:
            frases.append("a chuva do RD-80, refeita das contagens, " + ("sai idêntica" if q["pior"] < 1e-6 else f"difere em até {q['pior']:.2%}".replace(".", ",")))
        marca = self.series["rd80"].v.get("marca_padrao") if "rd80" in self.series else None
        if marca is not None:                                    # duas regras escritas à parte têm de achar os mesmos minutos
            ditos = set(np.nonzero(np.nan_to_num(marca) > 0)[0].tolist())
            achados = {int(i) for i in IN.surto(self.series["rd80"], self.prot) if np.isfinite(marca[i])}
            r["marcas"] = {"no_arquivo": len(ditos), "so_no_arquivo": len(ditos - achados), "so_no_validador": len(achados - ditos)}
            frases.append(f"o arquivo marca {len(ditos)} minutos do padrão eletrônico, " + (
                "os mesmos que o validador acha sozinho" if ditos == achados else
                f"e o validador discorda de {len(ditos ^ achados)}"))
        return r, "; ".join(frases) or "nada para conferir"

    def _relogios(self):
        self.inv = IN.Investigador(self.series, self.e, self.prot)
        r = {"pares": self.inv.relogios.resumo(), "errados": [
            {"id": self.e["id"].iloc[i], "aparelho": f[0], "defasagem_min": f[1], "vizinhos": f[2]} for i, f in enumerate(self.inv.relogios.fora) if f]}
        return r, "; ".join(f"{' e '.join(self.prot.nome(a) for a in x['par'])}: mediana de {x['mediana_min']:g} min em {x['eventos']} eventos"
                            for x in r["pares"]) + f"; {len(r['errados'])} eventos com um relógio errado" if r["pares"] else "sem eventos para medir"

    def _catalogo(self):
        self.e = EV.catalogar(self.series, self.prot)
        e = self.e
        self.fora = EV.excluidos(e, PA.PARES, self.prot) if len(e) else pd.DataFrame(columns=["id", "inicio", "par", "motivo"])
        r = {"eventos": len(e), "ja_vistos": int(e["ja_visto"].sum()) if len(e) else 0,
             "por_classe": e["classe"].value_counts().to_dict() if len(e) else {},
             "tres_completos": int(np.all([e[f"ok_{a}"] for a in self.series], axis=0).sum()) if len(e) else 0,
             "excluidos": {p: int(n) for p, n in self.fora["par"].value_counts().items()}}
        return r, f"{len(e)} eventos de 1 mm ou mais, {r['tres_completos']} com os três instrumentos inteiros" if len(self.series) == 3 \
            else f"{len(e)} eventos de 1 mm ou mais"

    def _confirmada(self, b: str, c: str):
        """Eventos em que a referência `b` concorda com o terceiro instrumento: tira da conta os defeitos
        da referência sem olhar para o instrumento que está sendo validado."""
        e = self.e
        if c not in self.series or b not in self.series or not len(e):
            return None
        return np.array([bool(x[f"ok_{b}"] and x[f"ok_{c}"] and PA.concordam(x[f"mm_{b}"], x[f"mm_{c}"], self.prot))
                         for _, x in e.iterrows()])

    def _pares(self):
        r = {}
        for a, b in PA.PARES:
            if not {a, b} <= set(self.series):
                continue
            c = next(x for x in DA.APARELHOS if x not in (a, b))
            ok = self._confirmada(b, c)
            visto = self.e["ja_visto"].to_numpy(bool) if len(self.e) else np.zeros(0, dtype=bool)
            r[f"{a} x {b}"] = {
                "todos": PA.por_evento(self.e, a, b, self.prot),
                "referencia_confirmada": PA.por_evento(self.e, a, b, self.prot, ok) if ok is not None else None,
                "confirmada_novos": PA.por_evento(self.e, a, b, self.prot, ok & ~visto) if ok is not None else None,
                "confirmada_ja_vistos": PA.por_evento(self.e, a, b, self.prot, ok & visto) if ok is not None else None,
                "por_classe": {k: PA.por_evento(self.e, a, b, self.prot, (self.e["classe"] == k).to_numpy() & (ok if ok is not None else True))
                               for k in self.prot["classes_de_intensidade_mm_h"]["nomes"]} if len(self.e) else {},
                "janelas": {str(m): PA.por_janela(self.series, a, b, m, self.prot) for m in self.prot["janelas"]["minutos"]}}
            if b == "met_campina" and ok is not None:
                r[f"{a} x {b}"]["confirmada_por_bascula"] = PA.por_bascula(self.e, a, b, self.prot, ok, self.r["inventario"]["instrumentos"][b]["bascula"])
            if "parsivel2" in (a, b) and ok is not None:
                r[f"{a} x {b}"]["confirmada_por_serie"] = PA.por_serie(self.e, a, b, self.prot, ok, ES.das_series(self.series["parsivel2"]))
        r["disdrometros_5min"] = PA.disdrometros(self.series, self.prot)
        m = (r.get("rd80 x parsivel2") or {}).get("todos")
        q = (r.get("rd80 x met_campina") or {}).get("referencia_confirmada")
        frases = [f"RD-80 / Parsivel²: {m['razao']:.2f} em {m['n']} eventos" if m and m["n"] > 1 else "",
                  f"RD-80 / pluviômetro: {q['razao']:.2f} em {q['n']} eventos em que o Parsivel² confirma o pluviômetro" if q and q["n"] > 1 else ""]
        return r, "; ".join(f for f in frases if f).replace(".", ",") or "sem eventos em comum"

    def _longos(self):
        r = CO.longos(self.series, self.inv.falsas["surto"])
        com = [x for x in r if max(x["mm_parsivel2"], x.get("mm_rd80", 0)) >= 1]
        if not com:
            return r, f"{len(r)} registros de mais de 10 minutos, todos sem chuva" if r else "nenhum registro de mais de 10 minutos"
        return r, f"{len(r)} registros de mais de 10 minutos, {len(com)} com chuva: " + "; ".join(
            f"{x['mm_parsivel2']:.1f} mm em {x['horas']:.0f} h, contra {x.get('mm_rd80', float('nan')):.1f} do RD-80".replace(".", ",") for x in com[:4])

    def _fabricante(self):
        t = PA.criterio_do_fabricante(self.e, self.series, self.prot)
        ok = self._confirmada("met_campina", "parsivel2")
        r = {"eventos": [], "passam": 0, "total": 0}
        if len(t):
            confirma = dict(zip(self.e["id"], ok)) if ok is not None else {}
            t["pluviometro_confirmado"] = [bool(confirma.get(i, False)) for i in t["id"]]
            b = t[t["pluviometro_confirmado"]]
            r = {"eventos": t.to_dict("records"), "total": len(t), "passam": int(t["passa"].sum()), "total_confirmado": len(b),
                 "passam_confirmado": int(b["passa"].sum()), "diferenca_mediana": float(b["diferenca"].median()) if len(b) else None}
        return r, f"{r['total']} eventos servem para o teste do fabricante, e {r['passam']} ficam dentro de 15%"

    def _investigar(self):
        self.casos = self.inv.todos() if len(self.e) else []
        sit = pd.Series([c.situacao for c in self.casos], dtype=str).value_counts().to_dict()
        por: dict[str, dict[str, int]] = {}
        for c in self.casos:
            if c.suspeito:
                d = por.setdefault(c.suspeito, {})
                d[c.causa] = d.get(c.causa, 0) + 1
        r = {"situacao": sit, "suspeitos": por, "confianca": pd.Series([c.confianca for c in self.casos if c.confianca], dtype=str).value_counts().to_dict(),
             "sem_explicacao": [c.id for c in self.casos if c.causa == "sem_explicacao"]}
        return r, f"{sit.get('concordam', 0)} eventos em que todos concordam, {sit.get('divergem', 0)} com divergência" + \
            "".join(f"; {self.prot.nome(a)} suspeito em {sum(d.values())}" for a, d in por.items())

    def _parecer(self):
        self.meses = PC.por_mes(self.e, self.casos, self.series, self.prot, self.inv.mudo)
        self.recs = PC.recomendar(self.casos, self.prot, self.inv.falsas, self.series, self.inv.mudo)
        decisoes = PC.ler_decisoes(self.pasta)
        for x in self.recs:
            x["decisao"] = PC.decisao_de(x, decisoes)
            if x["decisao"] is None and (antes := PC.ja_dito(x, decisoes)):
                x["ja_dito"] = antes
        conta = {a: self.meses[self.meses["aparelho"] == a]["parecer"].value_counts().to_dict() for a in self.series}
        r = {"meses": self.meses.to_dict("records"), "contagem": conta}
        return r, "; ".join(f"{self.prot.nome(a)}: " + ", ".join(f"{n} {'mês' if n == 1 else 'meses'} {p}" for p, n in d.items()) for a, d in conta.items())

    # ------------------------------------------------------------------ a rodada
    def rodar(self) -> dict:
        self._passo("Que produtos existem?", self._ler)
        base = {"versao": VERSAO, "quando_utc": f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M}", "periodo": [f"{self.de:%Y-%m-%d}", f"{self.ate:%Y-%m-%d}"],
                "protocolo": {"versao": self.prot["versao"], "fixado_em": self.prot["fixado_em"], "sha256": self.prot.sha256,
                              "diferencas": self.prot.diferencas, "mudancas": self.prot["mudancas"], "base": self.prot["base"]}}
        if len(self.series) < 2:
            self.r = base | {"erro": "a validação precisa de pelo menos dois instrumentos no período", "passos": self.passos}
            return limpo(self.r)
        r = self.r = base
        r["inventario"] = self._passo("Quando cada instrumento funcionou?", self._inventario)
        r["produto"] = self._passo("O NetCDF diz o mesmo que o bruto?", self._produto)
        r["catalogo"] = self._passo("Que eventos de chuva houve?", self._catalogo)
        r["relogios"] = self._passo("Os relógios batem?", self._relogios)
        r["pares"] = self._passo("Os instrumentos concordam?", self._pares)
        r["longos"] = self._passo("O que o Parsivel² mediu enquanto não mandava dado?", self._longos)
        r["fabricante"] = self._passo("O RD-80 passa no teste do fabricante?", self._fabricante)
        r["espectros"] = self._passo("Os espectros de gotas concordam?", self._espectros)
        r["investigacao"] = self._passo("Quem errou, e por quê?", self._investigar)
        r["energia"] = self._passo("O RD-80 marcou chuva sozinho?", self._energia)
        r["mudo"] = self._passo("O RD-80 gravou zeros com o sensor parado?", self._mudo)
        r["testemunha"] = self._passo("Choveu mesmo quando só o RD-80 viu?", self._testemunha)
        r["vento"] = self._passo("O vento explica a diferença?", self._vento)
        r["tempo_seco"], r["marcacoes"] = self._passo("O que muda sem os minutos marcados?", self._marcacoes)
        r["tendencia"] = self._passo("Alguém está perdendo a calibração?", self._tendencia)
        r["parecer"] = self._passo("Em que meses cada um serve?", self._parecer)
        r["recomendacoes"] = [{k: v for k, v in x.items() if k != "trechos"} for x in self.recs]      # os minutos ficam em recomendacoes.json
        r["limitacoes"] = self._limitacoes()
        r["passos"] = self.passos
        self.r = limpo(r)
        return self.r

    def _espectros(self):
        r = ES.comparar(self.series, self.prot)
        if not r or not r["faixas"]:
            return r, "sem chuva em comum para comparar"
        m = r["tempo_morto"] = ES.tempo_morto(r, self.prot)
        r["por_serie"] = ES.por_serie(self.series, self.prot)
        f = m["faixas"]
        texto = "; ".join(f"{x['de']:g}{' a ' + format(x['ate'], 'g') if x['ate'] else ' ou mais'} mm/h, {x['pequenas']:.0%} das gotas de 0,5 a 1 mm "
                          f"e {x['grandes']:.0%} das de 1,5 a 4 mm" for x in (f[0], f[-1])).replace(".", ",")
        cegos = [x for x in r["por_serie"] if (x["menores"] or {}).get("nao_ve")]
        return r, f"o RD-80 conta, em relação ao Parsivel²: {texto}" + ("; a falta das pequenas cresce com a chuva (tempo morto)" if m["aparece"] else "") + "".join(
            f"; o Parsivel² de série {x['serial']} conta só {x['menores']['razao']:.0%} das gotas de 0,375 a 0,5 mm que o RD-80 indica" for x in cegos)

    def _energia(self):
        f = self.inv.falsas
        r = CO.energia(self.series, f.get("surto", np.zeros(0, dtype=np.int64)), self.prot)
        resto = sum(len(v) for k, v in f.items() if k != "surto")
        if not r:
            return r, f"nenhum minuto com o padrão eletrônico; {resto} minutos que os outros não viram"
        return r, f"{r['minutos']} minutos com o padrão eletrônico, em {r['episodios']} episódios, somam {r['mm']:.1f} mm de chuva que não houve; ".replace(".", ",") + \
            f"{r['com_falha_nos_outros']} dos episódios têm outro aparelho perdendo ou voltando a ter dado a até {r['perto_min']} min " \
            f"(ao acaso seriam {100 * r['ao_acaso']:.1f}%)".replace(".", ",") + f"; {resto} minutos de outros tipos"

    def _mudo(self):
        m = self.inv.mudo
        r = {"trechos": [{k: v for k, v in x.items() if k not in ("i0", "i1")} for x in m["trechos"]], "seca_mais_longa_h": round(m["seca_mais_longa_h"], 1)}
        if not r["trechos"]:
            return r, "não: nenhum trecho longo de zeros sem outro aparelho para confirmar"
        return r, "; ".join(f"de {x['de']} a {x['ate']}, {x['horas']:.0f} h com {x['gotas']} gotas" for x in r["trechos"]) + \
            f"; o maior trecho sem gota confirmado seco tem {r['seca_mais_longa_h']:.0f} h"

    def _testemunha(self):
        r = CO.testemunha(self.series, self.e, self.casos, self.prot)
        if not r:
            return r, "não há eventos assim o bastante para saber"
        g = r["grupos"]
        return r, f"o ar esfriou {r['queda_c']:g} °C ou mais em {g['so_o_rd80_viu']['fracao_que_esfriou']:.0%} desses eventos, em " \
                  f"{g['chuva_confirmada']['fracao_que_esfriou']:.0%} dos de chuva confirmada e em {g['horas_secas']['fracao_que_esfriou']:.0%} das horas secas: " \
                  f"{r['parcela_de_chuva']:.0%} deles foram chuva (95%: {r['ic'][0]:.0%} a {r['ic'][1]:.0%})"

    def _vento(self):
        r = CO.por_vento(self.series, self.e, self.casos, self.prot)
        v = [x for x in r if x["par"] == ["rd80", "parsivel2"] and x["metricas"]]
        return r, "RD-80 / Parsivel² por classe de vento: " + ", ".join(f"{x['vento']} m/s {x['metricas']['razao']:.2f}" for x in v).replace(".", ",") \
            if v else "sem vento medido durante a chuva"

    def _marcacoes(self):
        seco = CO.tempo_seco(self.series, self.inv.falsas, self.prot)
        rec = CO.recortes(self.series, self.inv.falsas, self.e, self.casos, self.prot)
        maior = max((x["mm_fora"] for x in rec), default=0.0)
        return (seco, rec), f"tirar os minutos marcados muda no máximo {maior:.1f} mm do RD-80".replace(".", ",")

    def _tendencia(self):
        r = PC.tendencia(self.e, self.casos, self.series, self.prot, PA.PARES)
        d = [x["diametro"]["escala"] for x in r if x.get("diametro")]
        return r, f"a escala de diâmetro entre os disdrômetros vai de {min(d):.3f} a {max(d):.3f}".replace(".", ",") if d else "período curto demais para ver tendência"

    def _limitacoes(self) -> list[str]:
        sem = self.r["investigacao"]["situacao"].get("sem_par", 0)
        return [
            "Concordância entre dois instrumentos mostra consistência, e não exatidão: os três estão no mesmo sítio e podem errar juntos.",
            "Com só dois instrumentos no evento, a divergência aparece, mas não dá para dizer de quem ela é.",
            f"{sem} eventos foram medidos por inteiro por um instrumento só e ficaram fora de qualquer comparação.",
            "A distância entre os instrumentos, a altura de cada um e o que há em volta não estão registrados, e podem explicar parte das diferenças.",
            "A causa apontada é a que os dados sustentam. Limpeza, troca de peça e teste só o caderno de campo confirma.",
            "O vento é o da estação, em média de 1 minuto, e não o do lugar exato de cada sensor."]

    # ------------------------------------------------------------------ o que fica no disco
    def gravar(self) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        gravar_json(self.pasta / "validacao.json", self.r)
        if "erro" in self.r:
            return
        gravar_json(self.pasta / "recomendacoes.json", limpo(self.recs))
        if len(self.e):
            t = self.e.drop(columns=["a", "b", "p", "u"])
            reais = t.select_dtypes("floating").columns
            t[reais] = t[reais].round(3)
            t["situacao"] = [c.situacao for c in self.casos]
            t["suspeito"] = [c.suspeito or "" for c in self.casos]
            t["causa"] = [c.causa or "" for c in self.casos]
            t.to_csv(self.pasta / "eventos.csv", index=False)
        self.fora.to_csv(self.pasta / "excluidos.csv", index=False)
        pd.DataFrame([{"aparelho": a, "dia": d, "arquivo": m.get("arquivo", ""), "sha256": m.get("sha256", ""), "serial": m.get("serial", ""),
                       "gerado_por": m.get("versao", "")} for a, s in self.series.items() for d, m in sorted(s.dias.items())]
                     ).to_csv(self.pasta / "entradas.csv", index=False)
        (self.pasta / "casos.jsonl").write_text("".join(json.dumps(limpo(c.to_dict()), ensure_ascii=False) + "\n" for c in self.casos), encoding="utf-8")


def validar(saida, de, ate, dados=None, protocolo=None, llm=None, log=print, pdf: bool = True, amostra: int = DIAS_NA_AMOSTRA,
            series: dict | None = None) -> dict:
    """A rodada inteira. Devolve o resultado, que também fica em <saida>/validacao/. `series`: já lidas
    (os testes e os instrumentos simulados)."""
    prot = PR.carregar(protocolo)
    a = Agente(saida, de, ate, prot, dados, log, amostra, series)
    a.rodar()
    a.gravar()
    if "erro" not in a.r:
        from geracao_netcdf.validacao import redacao as RE, relatorio as RT
        a.r["resumo"] = RE.resumo(a.r, prot, llm, log)
        gravar_json(a.pasta / "validacao.json", a.r)
        (a.pasta / "VALIDACAO.md").write_text(RT.markdown(a), encoding="utf-8")
        if pdf:
            RT.desenhar(a)
    return a.r


# --------------------------------------------------------------------------
# linha de comando
# --------------------------------------------------------------------------

def _mostrar_evento(saida: str, pasta: Path, id_: str) -> int:
    p = pasta / "casos.jsonl"
    if not p.exists():
        print(f"não há validação em {pasta}", file=sys.stderr)
        return 2
    for linha in p.read_text(encoding="utf-8").splitlines():
        c = json.loads(linha)
        if c["id"] == id_.upper():
            print(f"{c['id']}, {c['inicio']} a {c['fim']} UTC, chuva {c['classe']}")
            for i, x in enumerate(c["passos"], 1):
                print(f"  {i}. {x}")
            if c["suspeito"]:
                print(f"  Conclusão: {PR.carregar().nome(c['suspeito'])}, {IN.CAUSAS[c['causa']]} (confiança {c['confianca']})")
            from geracao_netcdf.validacao.relatorio import figura_do_evento
            print(f"  Figura: {figura_do_evento(saida, pasta, c, PR.carregar())}")
            return 0
    print(f"não há o evento {id_}", file=sys.stderr)
    return 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="atto-campina-validar", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saida", default="netcdf_atto", help="pasta dos NetCDFs da rotina (padrão: netcdf_atto)")
    ap.add_argument("--dados", default="dados_atto", help="espelho dos brutos, para conferir uma amostra (padrão: dados_atto)")
    ap.add_argument("--de", help="primeiro dia (AAAA-MM-DD, UTC); padrão: o primeiro com NetCDF")
    ap.add_argument("--ate", help="último dia; padrão: o último com NetCDF")
    ap.add_argument("--ontem", action="store_true", help="a auditoria de todo dia: os arquivos novos ou refeitos dos últimos 10 dias")
    ap.add_argument("--auditar", action="store_true", help="audita os arquivos de --de a --ate (padrão: todos) contra o bruto")
    ap.add_argument("--refazer", action="store_true", help="com --ontem ou --auditar, audita de novo também o que já estava certo")
    ap.add_argument("--aparelhos", nargs="+", metavar="NOME", help="com --ontem ou --auditar, só estes (rd80, parsivel2, met_campina, picarro, maap, efm, gnss); "
                    "de um aparelho pedido, cobra também os dias sem NetCDF")
    ap.add_argument("--sem-servidor", action="store_true", help="com --ontem ou --auditar, usa a cópia do bruto que o gerador baixou (--dados)")
    ap.add_argument("--ultimos", type=int, metavar="DIAS", help="só os últimos DIAS com NetCDF")
    ap.add_argument("--protocolo", help="outro arquivo de critérios (o relatório mostra o que mudou)")
    ap.add_argument("--amostra", type=int, default=DIAS_NA_AMOSTRA, help=f"dias de cada instrumento conferidos com o bruto (padrão: {DIAS_NA_AMOSTRA})")
    ap.add_argument("--sem-pdf", action="store_true")
    ap.add_argument("--llm", help="modelo que escreve o resumo (ex.: openai:qwen2.5:7b@http://localhost:11434/v1)")
    ap.add_argument("--avisar", action="store_true", help="manda o relatório por e-mail; com --ontem, só se algo não fechar")
    ap.add_argument("--config-email", help="JSON do e-mail (padrão: ~/.config/atto-campina/email.json)")
    ap.add_argument("--evento", metavar="ID", help="mostra como o agente chegou à conclusão de um evento")
    ap.add_argument("--decidir", metavar="ID", help="registra a decisão sobre uma recomendação")
    ap.add_argument("--resposta", choices=["aceita", "recusada"])
    ap.add_argument("--por", default="", help="quem decidiu")
    ap.add_argument("--nota", default="", help="por quê, ou o que diz o caderno de campo")
    ap.add_argument("--teste-2027", action="store_true", help="compara a chuva de janeiro a maio de 2027 com o que foi previsto antes dela (docs/teste_de_2027.md)")
    ap.add_argument("--caderno", metavar="CSV", help="com --teste-2027, o que as pessoas anotaram no sítio (docs/caderno_de_campo_2027.csv)")
    ap.add_argument("--folha", metavar="XLSX", help="grava uma planilha com as recomendações que esperam decisão, para o grupo preencher")
    ap.add_argument("--importar-folha", metavar="ARQUIVO", help="registra as decisões preenchidas na planilha (.xlsx ou .csv)")
    a = ap.parse_args(argv)
    pasta = Path(a.saida) / "validacao"
    if a.evento:
        return _mostrar_evento(a.saida, pasta, a.evento)
    if a.decidir:
        try:
            d = PC.decidir(pasta, a.decidir.upper(), a.resposta or "", a.por, a.nota)
        except (KeyError, ValueError, FileNotFoundError) as e:
            print(f"Decisão não registrada: {e.args[0] if e.args else e}", file=sys.stderr)
            return 2
        print(f"Registrado: {d['id']} {d['resposta']} por {d['por']}, em {d['quando_utc']} UTC.\n{PC.e_agora([d])}")
        return 0
    if a.folha or a.importar_folha:
        return _folha(pasta, a.folha, a.importar_folha)
    if a.ontem or a.auditar:
        return _auditar(a)
    if a.teste_2027:
        return _teste_2027(a)
    dias = [d for ap_ in DA.APARELHOS for d, _ in DA.arquivos_do_periodo(a.saida, ap_, pd.Timestamp("1990-01-01"), pd.Timestamp("2100-01-01"))]
    if not dias:
        print(f"não há NetCDFs em {a.saida}; rode antes o atto-campina", file=sys.stderr)
        return 2
    try:
        de, ate = pd.Timestamp(a.de or min(dias)), pd.Timestamp(a.ate or max(dias))
    except ValueError as e:
        print(f"Data inválida: {e}", file=sys.stderr)
        return 2
    if a.ultimos:
        de = max(de, ate - pd.Timedelta(a.ultimos - 1, unit="D"))
    if ate < de:
        print("--ate é antes de --de", file=sys.stderr)
        return 2
    llm = None
    if a.llm:
        from geracao_netcdf.llm import criar_cliente
        llm = criar_cliente(a.llm)
    pasta.mkdir(parents=True, exist_ok=True)
    try:
        with Trava(pasta):
            r = validar(a.saida, de, ate, a.dados, a.protocolo, llm, pdf=not a.sem_pdf, amostra=a.amostra)
    except EmUso as e:
        print(f"Não rodei: {e}.", file=sys.stderr)
        return 2
    except ValueError as e:                         # protocolo incompleto
        print(f"Não rodei: {e}", file=sys.stderr)
        return 2
    if "erro" in r:
        print(f"Não deu para validar: {r['erro']}.", file=sys.stderr)
        return 2
    print(f"\n{r['resumo']['texto']}\n\nRelatório: {pasta / ('validacao.pdf' if not a.sem_pdf else 'VALIDACAO.md')}")
    if a.avisar:
        return _avisar(a, pasta, r)
    return 0


def _esperar_o_gerador(saida: str, limite_s: float = 3600, passo_s: float = 10) -> bool:
    """Os dois rodam na mesma manhã. Se o primeiro ainda não acabou, espera."""
    fim = time.time() + limite_s
    while Trava(saida).ocupada():
        if time.time() > fim:
            return False
        time.sleep(passo_s)
    return True


def _auditar(a) -> int:
    from geracao_netcdf.validacao import auditor as AD, fonte as FO
    aparelhos = a.aparelhos or AD.AUDITADOS
    if estranhos := sorted(set(aparelhos) - set(AD.AUDITADOS)):
        print(f"não sei auditar {', '.join(estranhos)}; conheço {', '.join(AD.AUDITADOS)}", file=sys.stderr)
        return 2
    if not any((Path(a.saida) / x).is_dir() for x in aparelhos):
        print(f"não há NetCDFs em {a.saida}; rode antes o atto-campina", file=sys.stderr)
        return 2
    prot = PR.carregar(a.protocolo)
    ontem = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None).normalize() - pd.Timedelta(1, unit="D")
    try:
        if a.ontem:
            de, ate = ontem - pd.Timedelta(AD.JANELA_DIAS - 1, unit="D"), ontem
        else:
            dias = [d for x in aparelhos for d, _ in DA.arquivos_do_periodo(a.saida, x, pd.Timestamp("1990-01-01"), pd.Timestamp("2100-01-01"))]
            de, ate = pd.Timestamp(a.de or min(dias)), pd.Timestamp(a.ate or a.de or max(dias))
    except ValueError as e:
        print(f"Data inválida: {e}", file=sys.stderr)
        return 2
    pasta = Path(a.saida) / "validacao"
    pasta.mkdir(parents=True, exist_ok=True)
    try:
        if not _esperar_o_gerador(a.saida):
            print("Não rodei: o gerador está há mais de uma hora trabalhando nesta pasta.", file=sys.stderr)
            return 2
        with Trava(pasta):
            r = AD.rodar(a.saida, a.dados, de, ate, prot, None if a.sem_servidor else FO.Servidor(os.environ.get("ATTO_SERVIDOR") or FO.BASE),
                         aparelhos=a.aparelhos, tudo=a.refazer, antigos=a.ontem, chuva=any((Path(a.saida) / x).is_dir() for x in DA.APARELHOS))
    except EmUso as e:
        print(f"Não rodei: {e}.", file=sys.stderr)
        return 2
    print(f"\n{(pasta / 'AUDITORIA.md').read_text(encoding='utf-8')}")
    if a.avisar:
        from geracao_netcdf import aviso
        try:
            AD.avisar(a.saida, r, prot, aviso.carregar_config(a.config_email))
        except Exception as e:                       # sem e-mail, a auditoria continua no relatório e no painel
            print(f"E-mail: não deu para mandar ({e}). A auditoria está pronta.", file=sys.stderr)
    return 1 if any(p["parecer"] in (AD.ERRADO, AD.SEM_NETCDF) for p in r["pareceres"]) else 0


def _teste_2027(a) -> int:
    from geracao_netcdf.validacao import teste as TE
    try:
        r = TE.rodar(a.saida, a.caderno)
    except (ValueError, OSError) as e:
        print(f"Teste de 2027: {e}", file=sys.stderr)
        return 2
    if "erro" in r:
        print(f"Teste de 2027: {r['erro']}.")
        return 0
    print(f"\n{TE.markdown(r)}")
    return 0


def _folha(pasta: Path, gravar: str | None, importar: str | None) -> int:
    from geracao_netcdf.validacao import folha as FO
    try:
        if importar:
            r = FO.importar(pasta, importar)
            print(f"{len(r['registradas'])} decisão(ões) registrada(s)" + (f": {', '.join(r['registradas'])}" if r["registradas"] else "")
                  + f"; {len(r['ja_estavam'])} já estavam; {len(r['esperando'])} continuam esperando.")
            if r["registradas"]:
                registradas = PC.ler_decisoes(pasta)
                print(PC.e_agora([registradas[x] for x in r["registradas"]]))
            if aprovados := [x for x in r["itens"].get("aprovado", []) if x != "O"]:
                print(f"Arquivo NetCDF: aprovados {', '.join(aprovados)}. Para gerar o esquema só com eles:\n  python scripts/esquema_rd80_proposta_arm.py "
                      f"geracao_netcdf/aparelhos/rd80/netCDF_info.json <novo.json> --itens {' '.join(aprovados)}")
            for p in r["problemas"]:
                print(f"Não registrada: {p}.", file=sys.stderr)
            return 1 if r["problemas"] else 0
        n = FO.gravar(pasta, gravar)
        print(f"{gravar}: {n} recomendação(ões) esperando decisão." if n else f"{gravar}: nada espera decisão.")
        return 0
    except FileNotFoundError as e:
        print(f"Não encontrei {e.filename}: rode antes o atto-campina-validar.", file=sys.stderr)
    except (ValueError, OSError) as e:
        print(f"Folha: {e}", file=sys.stderr)
    return 2


def _avisar(a, pasta: Path, r: dict) -> int:
    from geracao_netcdf import aviso
    try:
        cfg = aviso.carregar_config(a.config_email)
        de, ate = (f"{pd.Timestamp(x):%d/%m/%Y}" for x in r["periodo"])
        pend = [x for x in r["recomendacoes"] if not x.get("decisao")]
        corpo = "\n".join([f"Validação do ATTO-Campina, de {de} a {ate} (UTC).", "", r["resumo"]["texto"], "",
                           *(["Recomendações esperando decisão:", *[f"- {x['id']}: {x['o_que_fazer']} ({x['de'][:10]} a {x['ate'][:10]})" for x in pend[:12]], ""] if pend else []),
                           "O relatório completo está no PDF.", "", "-- ", "Mensagem automática do geracao_netcdf (atto-campina-validar)."])
        aviso.enviar(aviso.montar(f"validação de {de} a {ate}", corpo, cfg, [pasta / "validacao.pdf"] if not a.sem_pdf else []), cfg)
    except Exception as e:
        print(f"E-mail: não deu para mandar ({e}). O relatório está pronto.", file=sys.stderr)
        return 1
    print(f"E-mail mandado para {', '.join(cfg['para'])}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
