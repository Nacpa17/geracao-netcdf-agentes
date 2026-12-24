"""O que o gerador confere no próprio trabalho, todo dia, sem modelo de linguagem.

Não é a auditoria: quem audita é o segundo agente (geracao_netcdf/validacao/auditor.py), que não usa
nada daqui. Isto é o que um operador olharia antes de entregar: o aparelho parou? o relógio está certo?

Cada conferência devolve achados com um nível:
- "alerta": avisar o professor (aparelho parado, leitura que não bate com o
  próprio aparelho, relógio deslocado, NetCDF reprovado, aparelho trocado);
- "aviso": anotar (dia com falhas, status do sensor, pluviômetro que não viu a chuva);
- "espera": o dado ainda não chegou, e não era para ter chegado (o FTP recebe em lote);
- "ok": conferido e certo (fica no relatório, para mostrar o que foi conferido).

As conferências usam o que o próprio aparelho grava (a intensidade e a
refletividade calculadas pelo Parsivel², o RI do RD-80), o outro aparelho do
sítio (a chuva do Parsivel² contra a do RD-80 diz se os relógios batem) e o
validador do esquema e do padrão ARM.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

ALERTA, AVISO, ESPERA, OK = "alerta", "aviso", "espera", "ok"


@dataclass
class Achado:
    aparelho: str
    nivel: str
    codigo: str
    mensagem: str
    dia: str = ""
    detalhes: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------
# por dia, por aparelho
# --------------------------------------------------------------------------

def cobertura(aparelho: str, presentes: int, total: int, dia: str, falta_chegar: bool = False) -> Achado:
    """`falta_chegar`: nada mais novo que este dia chegou ao FTP ainda. O dia pela metade
    não é falha do aparelho: é refeito quando o resto chegar."""
    frac = presentes / total if total else 0.0
    det = {"passos_com_dado": int(presentes), "passos": int(total)}
    if falta_chegar and frac < 0.90:
        return Achado(aparelho, ESPERA, "AGUARDANDO",
                      f"dado em {frac:.0%} do dia por enquanto; o resto ainda não chegou ao FTP"
                      if presentes else "o dado ainda não chegou ao FTP", dia, det)
    if presentes == 0:
        return Achado(aparelho, ALERTA, "SEM_DADO", "nenhum dado no dia", dia, det)
    if frac < 0.90:
        return Achado(aparelho, AVISO, "LACUNA",
                      f"dado em {frac:.0%} do dia ({presentes} de {total} {'minutos' if total == 1440 else 'registros'})", dia, det)
    return Achado(aparelho, OK, "COBERTURA", f"dado em {frac:.0%} do dia", dia, det)


REGISTRO_LONGO_S = 600
RUIDO_MIN = 120               # minutos de ruído no dia, no RD-80, para avisar


def registros_longos(tabela: pd.DataFrame, dia: str = "") -> list[Achado]:
    """Sem comunicação, o Parsivel² continua medindo, e o primeiro telegrama depois traz a média do
    intervalo todo. Em 07/12/2026 foram 14,8 h: 59,0 mm, contra 61,6 do RD-80 nas mesmas horas."""
    if not len(tabela):
        return []
    dt = tabela["sample_interval"].to_numpy(float)
    achados = []
    for t, s, r in zip(tabela.index, dt, tabela["precip_rate"].to_numpy(float)):
        if s > REGISTRO_LONGO_S and np.isfinite(r):
            mm = r * s / 3600
            achados.append(Achado("parsivel2", AVISO, "REGISTRO_LONGO",
                                  f"um registro cobre {s / 3600:.1f} h, a partir de {t:%H:%M} UTC: o aparelho ficou sem mandar dado e continuou "
                                  f"medindo. A chuva desse intervalo é de {mm:.1f} mm, e não entra no total do dia", dia,
                                  {"inicio": f"{t:%Y-%m-%d %H:%M}", "horas": round(s / 3600, 2), "mm": round(mm, 2)}))
    return achados


def coerencia_parsivel2(tabela: pd.DataFrame, const: dict, dia: str = "") -> list[Achado]:
    """O que a ferramenta calcula do espectro bruto contra o que o próprio
    Parsivel² calculou: número de partículas (campo 11 = soma do campo 93),
    intensidade de chuva (campo 01) e refletividade (campo 07). Em 20/01/2024:
    razão mediana 0,976 na intensidade e -0,56 dB na refletividade, em todos os
    minutos de chuva. Leitura trocada (ordem do espectro, área, classes) erra
    quase todos os minutos; um minuto isolado fora é partícula que o algoritmo interno do
    aparelho descartou, por estar fora da curva de queda (inseto, folha, respingo: 19 mm em
    19/01/2024 às 23:23), e vira aviso. O NetCDF guarda o espectro como veio, como a ARM."""
    from geracao_netcdf.aparelhos.parsivel2 import fisica
    from geracao_netcdf.aparelhos.parsivel2.telegrama import COLUNAS_ESPECTRO, N_CLASSES
    achados = []
    if len(tabela) == 0:
        return achados
    D = np.asarray(const["particle_size"], float)
    dD = np.asarray(const["class_size_width"], float)
    vc = np.asarray(const["fall_velocity_calculated"], float)
    A = float(const.get("sensor_area", fisica.AREA_NOMINAL))
    c = tabela[COLUNAS_ESPECTRO].to_numpy(float).reshape(-1, N_CLASSES, N_CLASSES)
    n11 = tabela["number_detected_particles"].to_numpy(float)
    soma = c.sum(axis=(1, 2))
    # o registro que cobre horas enche o contador do aparelho, que para em 99999
    ok = np.isfinite(n11) & np.isfinite(soma) & (tabela["sample_interval"].to_numpy(float) <= REGISTRO_LONGO_S)
    ruins = int((ok & (n11 != soma)).sum())
    if ruins:
        # um minuto isolado é um telegrama estragado; muitos são a leitura ou o logger
        grave = ruins > max(5, 0.01 * len(tabela))
        achados.append(Achado("parsivel2", ALERTA if grave else AVISO, "ESPECTRO_CORROMPIDO",
                              f"em {ruins} minuto(s) a soma do espectro bruto não é o número de "
                              "partículas que o aparelho contou", dia, {"minutos": ruins}))
    dt = tabela["sample_interval"].to_numpy(float)
    R = (np.pi / 6) * 3.6e-3 / (A * dt) * (c.sum(axis=1) * D**3).sum(axis=1)
    R01 = tabela["precip_rate"].to_numpy(float)
    N = fisica.densidade_numerica(c, dD, vc, dt=dt[:, None], area=A)
    Z = fisica.refletividade_dbz(N, D, dD)
    Zo = tabela["radar_ott"].to_numpy(float)
    chuva = np.isfinite(R) & np.isfinite(R01) & (R01 > 0.1)
    n = int(chuva.sum())
    if n < 5:
        achados.append(Achado("parsivel2", OK, "POUCA_CHUVA",
                              "pouca chuva no dia para conferir o espectro com o aparelho", dia))
        return achados
    razao = R[chuva] / R01[chuva]
    bate = np.abs(razao - 1) <= 0.20
    okz = chuva & np.isfinite(Z) & np.isfinite(Zo)
    dz = (Z - Zo)[okz]
    det = {"razao_mediana_intensidade": round(float(np.median(razao)), 4),
           "minutos_que_batem": int(bate.sum()), "minutos_com_chuva": n,
           "diferenca_mediana_refletividade_db": round(float(np.median(dz)), 2) if dz.size else None}
    if abs(np.median(razao) - 1) > 0.10 or bate.mean() < 0.80 or (dz.size and abs(np.median(dz)) > 2.0):
        achados.append(Achado("parsivel2", ALERTA, "COERENCIA",
                              f"o que a ferramenta calcula do espectro não bate com o próprio aparelho: "
                              f"intensidade {np.median(razao):.3f}× a do aparelho (só {bate.sum()} de {n} "
                              f"minutos de chuva a menos de 20%), refletividade {np.median(dz):+.2f} dB. "
                              "A leitura do espectro (ordem, classes, área) está errada?", dia, det))
        return achados
    achados.append(Achado("parsivel2", OK, "COERENCIA",
                          f"espectro coerente com o aparelho: intensidade {np.median(razao):.3f}× e "
                          f"refletividade {np.median(dz):+.2f} dB, em {n} minutos de chuva", dia, det))
    if (~bate).any():
        tempos = tabela.index[chuva][~bate]
        dmax = [D[np.nonzero(x.sum(axis=0))[0].max()] for x in c[chuva][~bate]]
        exemplos = ", ".join(f"{t:%H:%M} ({r:.1f}×, maior partícula {d:g} mm"
                             f"{': grande demais para ser gota' if d > 8 else ''})"
                             for t, r, d in list(zip(tempos, razao[~bate], dmax))[:3])
        achados.append(Achado("parsivel2", AVISO, "PARTICULA_DESCARTADA",
                              f"{int((~bate).sum())} minuto(s) com partícula que o aparelho deixou fora da "
                              f"intensidade: {exemplos}. O NetCDF guarda o espectro como veio", dia,
                              {"minutos": [f"{t:%H:%M}" for t in tempos]}))
    return achados


SITUACAO_PARSIVEL = {1: "laser sujo, ainda medindo", 2: "laser sujo, sem medição",
                     3: "laser danificado"}


def estado_parsivel2(tabela: pd.DataFrame, serial_anterior: str | None = None,
                     dia: str = "") -> list[Achado]:
    """Status do sensor (campo 18), tensão (campo 17) e número de série (campo
    13): um serial diferente do dia anterior quer dizer aparelho trocado, o que
    muda calibração e área e precisa ir para o registro do grupo."""
    achados = []
    if len(tabela) == 0:
        return achados
    st = tabela["sensor_status"].to_numpy(float)
    for codigo, texto in SITUACAO_PARSIVEL.items():
        n = int((st == codigo).sum())
        if n:
            nivel = AVISO if codigo == 1 else ALERTA
            achados.append(Achado("parsivel2", nivel, "STATUS_SENSOR",
                                  f"status do sensor {codigo} ({texto}) em {n} minuto(s)", dia,
                                  {"status": codigo, "minutos": n}))
    v = tabela["sensor_voltage"].to_numpy(float)
    baixa = int((np.isfinite(v) & ((v < 10) | (v > 28))).sum())
    if baixa:
        achados.append(Achado("parsivel2", AVISO, "ALIMENTACAO",
                              f"tensão fora da faixa de alimentação do fabricante (10 a 28 V) em "
                              f"{baixa} minuto(s)", dia, {"minutos": baixa}))
    seriais = sorted({str(int(s)) for s in tabela["serial_number"].dropna().unique()})
    if len(seriais) > 1 or (serial_anterior and seriais and seriais != [str(serial_anterior)]):
        antes = f" (antes: {serial_anterior})" if serial_anterior else ""
        achados.append(Achado("parsivel2", ALERTA, "APARELHO_TROCADO",
                              f"número de série {', '.join(seriais)} no telegrama{antes}: o aparelho "
                              "foi trocado? Registre a troca (calibração e data)", dia,
                              {"seriais": seriais, "anterior": serial_anterior}))
    return achados


def _contagens(tabela: pd.DataFrame, const: dict) -> np.ndarray | None:
    colunas = [c for c in const["drop_col"] if c in tabela]
    if len(colunas) != 20 or not len(tabela):
        return None
    return tabela[colunas].apply(pd.to_numeric, errors="coerce").fillna(0).to_numpy(dtype=float)


def ruido_persistente(tabela: pd.DataFrame, const: dict, dia: str = "") -> list[Achado]:
    """Horas seguidas de gotas na menor classe sem chover: alguma coisa está encostando no cone ou
    vibrando perto dele. O vento só dá uma ou outra gota. Na chuva do dia não pesa, e nas gotas
    pequenas, sim. De dezembro de 2022 a dezembro de 2026 foram 13 dias, 11 deles em novembro de 2024 e em
    maio de 2026."""
    from geracao_netcdf.aparelhos.rd80 import qualidade as Q
    n = _contagens(tabela, const)
    if n is None:
        return []
    chuva = np.pi / 6 * 3.6e-3 / (const["sensor_area"] * 60) * (n * np.array(const["drop_mean_diam"]) ** 3).sum(axis=1)
    quais = Q.ruido(n, chuva, Q.RUIDO) & (n[:, 0] >= 10)
    if quais.sum() < RUIDO_MIN:
        return []
    return [Achado("rd80", AVISO, "RUIDO", f"{int(quais.sum())} minutos sem chuva com 10 ou mais gotas na menor classe (mediana de "
                   f"{np.median(n[quais, 0]):.0f} por minuto): algo encosta no cone ou vibra perto dele; vale olhar o sensor",
                   dia, {"minutos": int(quais.sum())})]


def padrao_eletronico(tabela: pd.DataFrame, const: dict, dia: str = "") -> list[Achado]:
    """Os minutos em que o RD-80 grava chuva sem chover, porque a energia do sítio oscilou. O validador
    achou o padrão nos dados de 2022 a 2026; aqui ele é procurado todo dia. Um minuto é aviso; três ou
    mais no mesmo dia são alerta, porque a energia está caindo e a chuva do dia sai errada."""
    from geracao_netcdf.aparelhos.rd80 import qualidade as Q
    n = _contagens(tabela, const)
    if n is None:
        return []
    quais = Q.padrao_eletronico(n)
    if not quais.any():
        return []
    mm = float(np.pi / 6 * 1e-6 / const["sensor_area"] * (n[quais] * np.array(const["drop_mean_diam"]) ** 3).sum())
    horas = [f"{t:%H:%M}" for t in tabela.index[quais]]
    k = len(horas)
    return [Achado("rd80", ALERTA if k >= 3 else AVISO, "PADRAO_ELETRONICO",
                   f"{k} minuto{'s' if k > 1 else ''} com o padrão eletrônico que o RD-80 grava quando a energia oscila "
                   f"({', '.join(horas[:5])}{' e outros' if k > 5 else ''} UTC): {mm:.1f} mm de chuva que não houve. O NetCDF guarda as contagens como vieram",
                   dia, {"minutos": horas, "mm": round(mm, 2)})]


def coerencia_rd80(tabela: pd.DataFrame, const: dict, dia: str = "") -> list[Achado]:
    from geracao_netcdf.conferencia import coerencia_rd80 as conf
    if len(tabela) == 0:
        return []
    extra = padrao_eletronico(tabela, const, dia) + ruido_persistente(tabela, const, dia)
    problemas, avisos = conf(tabela, const)
    if problemas:
        return [Achado("rd80", ALERTA, "COERENCIA", problemas[0], dia), *extra]
    if avisos:
        return [Achado("rd80", OK, "POUCA_CHUVA", "pouca chuva no dia para conferir as contagens "
                       "com o RI do aparelho", dia), *extra]
    return [Achado("rd80", OK, "COERENCIA", "contagens coerentes com o RI do aparelho", dia), *extra]


def netcdf(aparelho: str, arquivo, esquema, dia: str = "") -> Achado:
    from geracao_netcdf.validador import validar
    r = validar(arquivo, esquema=esquema, padrao="arm")
    det = {"nota": r.nota, "erros": len(r.erros), "avisos": len(r.avisos)}
    if r.erros:
        return Achado(aparelho, ALERTA, "NETCDF_REPROVADO",
                      f"NetCDF reprovado no validador: {r.erros[0].mensagem}", dia, det)
    if r.avisos:
        return Achado(aparelho, OK, "NETCDF", f"NetCDF aprovado, nota {r.nota} "
                      f"({len(r.avisos)} aviso(s) do padrão ARM)", dia, det)
    return Achado(aparelho, OK, "NETCDF", "NetCDF aprovado, nota 100", dia, det)


# --------------------------------------------------------------------------
# entre aparelhos e no tempo
# --------------------------------------------------------------------------

def defasagem(a: pd.Series, b: pd.Series, max_min: int = 360) -> tuple[int, float, int]:
    """Defasagem (min) que melhor alinha a chuva de `a` com a de `b`: positiva
    quando `a` está atrasado (o mesmo evento aparece mais tarde em `a`).
    Devolve (defasagem, correlação, minutos com chuva em comum)."""
    ini = max(a.index.min(), b.index.min())
    fim = min(a.index.max(), b.index.max())
    if pd.isna(ini) or pd.isna(fim) or fim <= ini:
        return 0, float("nan"), 0
    grade = pd.date_range(ini.floor("min"), fim.floor("min"), freq="min")
    x = a.groupby(a.index.floor("min")).mean().reindex(grade).fillna(0).to_numpy(float)
    y = b.groupby(b.index.floor("min")).mean().reindex(grade).fillna(0).to_numpy(float)
    n_chuva = int(((x > 0.1) & (y > 0.1)).sum())
    if (x > 0).sum() < 5 or (y > 0).sum() < 5:
        return 0, float("nan"), n_chuva
    melhor, corr_melhor = 0, -2.0
    for lag in range(-max_min, max_min + 1):
        if lag >= 0:
            xs, ys = x[lag:], y[:len(y) - lag]
        else:
            xs, ys = x[:lag], y[-lag:]
        if len(xs) < 10 or xs.std() == 0 or ys.std() == 0:
            continue
        c = float(np.corrcoef(xs, ys)[0, 1])
        if c > corr_melhor:
            melhor, corr_melhor = lag, c
    return melhor, corr_melhor, n_chuva


def relogios(chuva_a: pd.Series, chuva_b: pd.Series, periodo: str = "", a: str = "parsivel2",
             b: str = "rd80", tolerancia_min: int = 0) -> Achado:
    """Confere o relógio de um aparelho contra o de outro do mesmo sítio: a chuva
    tem de aparecer no mesmo minuto nos dois (horários de início, UTC).
    `tolerancia_min`: atraso físico aceitável (o pluviômetro de báscula só
    registra quando a báscula enche: 1 a 2 min).

    É dia a dia: um relógio que se perdeu ontem não aparece na correlação de um mês
    inteiro. Calibrado com janeiro de 2024 (RD-80 e Parsivel²): os 23 dias com chuva dão
    defasagem 0, sem alarme falso, e um relógio com 1 min de erro aparece em 20 deles."""
    par = f"{a}+{b}"
    da, db = DE.get(a, f"do {a}"), DE.get(b, f"do {b}")
    na, nb = EM.get(a, f"no {a}"), EM.get(b, f"no {b}")
    dias: dict[str, dict] = {}
    fora: list[str] = []
    n_total = 0
    for dia in sorted(set(chuva_a.index.normalize()) & set(chuva_b.index.normalize())):
        do_dia = [s[(s.index >= dia) & (s.index < dia + pd.Timedelta(1, unit="D"))] for s in (chuva_a, chuva_b)]
        lag, corr, n = defasagem(*do_dia)
        n_total += n
        if np.isnan(corr) or corr < 0.6:
            continue
        d = f"{dia:%Y-%m-%d}"
        dias[d] = {"defasagem_min": lag, "correlacao": round(corr, 4), "minutos": n}
        # fora da tolerância só quando a diferença decide: com a defasagem certa, sobra sem
        # explicação no máximo 1/4 da variância que sobra dentro da tolerância
        if abs(lag) > tolerancia_min and corr >= 0.8:
            dentro = _correlacao_ate(*do_dia, tolerancia_min)
            if corr - dentro >= 0.02 and 1 - dentro**2 >= 4 * (1 - corr**2):
                fora.append(d)
    det = {"defasagem_min": None, "correlacao": None, "minutos_com_chuva_nos_dois": n_total,
           "tolerancia_min": tolerancia_min, "dias": dias}
    if not dias:
        return Achado(par, OK, "RELOGIO_SEM_CONFERENCIA",
                      f"pouca chuva em comum para conferir os relógios {da} e {db}", periodo, det)
    lags = [dias[d]["defasagem_min"] for d in (fora or dias)]
    corrs = [dias[d]["correlacao"] for d in (fora or dias)]
    lag = int(max(set(lags), key=lambda x: (lags.count(x), -abs(x))))
    det.update(defasagem_min=lag, correlacao=round(float(np.median(corrs)), 4))
    if not fora:
        folga = f", dentro do atraso aceitável de {tolerancia_min} min" if lag else ""
        quantos = f" em {len(dias)} dias com chuva" if len(dias) > 1 else ""
        return Achado(par, OK, "RELOGIO",
                      f"relógios {da} e {db} batem{quantos} (defasagem {lag} min{folga}; correlação "
                      f"{det['correlacao']:.3f} da chuva minuto a minuto)", periodo, det)
    sentido = "mais tarde" if lag > 0 else "mais cedo"
    texto = f"{abs(lag)} min" if abs(lag) < 60 else f"{abs(lag) / 60:.1f} h"
    quando = f" em {', '.join(f'{pd.Timestamp(d):%d/%m}' for d in fora[:5])}" if len(dias) > 1 else ""
    return Achado(par, ALERTA, "RELOGIO",
                  f"a chuva aparece {texto} {sentido} {na} do que {nb}{quando} (correlação "
                  f"{det['correlacao']:.3f}): um dos relógios, ou a leitura do horário (fuso, início "
                  "ou fim do minuto), está errado", periodo, det)


def _correlacao_ate(a: pd.Series, b: pd.Series, max_min: int) -> float:
    """A melhor correlação com a defasagem limitada à tolerância (0 se não houver)."""
    _, corr, _ = defasagem(a, b, max_min=max_min)
    return 0.0 if np.isnan(corr) else corr


def contas(aparelho: str, conferencias: list[dict], dia: str = "") -> list[Achado]:
    """As contas entre colunas que a ficha declara (geracao_netcdf.identidades). Conta que não fecha é
    coluna trocada, unidade errada ou aparelho que mudou de formato."""
    achados = []
    for c in conferencias:
        if not c["linhas"]:
            continue
        quanto = f"em {c['fracao']:.1%} de {c['linhas']} linhas".replace(".0%", "%").replace(".", ",")
        achados.append(Achado(aparelho, OK if c["ok"] else ALERTA, "CONTA",
                              f"{c['nome']}: fecha {quanto}" if c["ok"] else
                              f"{c['nome']}: só fecha {quanto}; coluna trocada, unidade errada ou formato novo?", dia, c))
    return achados


def faixas(aparelho: str, tabela_calculada: dict, ficha: dict, dia: str = "") -> list[Achado]:
    """Aparelho descrito por ficha da física: valores fora da faixa válida
    (muitos = unidade ou coluna trocada; poucos = picos) e sensor travado (o
    mesmo valor o dia inteiro)."""
    achados = []
    for nome, v in ficha["variaveis"].items():
        x = np.asarray(tabela_calculada.get(nome), dtype=float)
        ok = np.isfinite(x)
        if ok.sum() == 0:
            continue
        vmin, vmax = v.get("valid_min"), v.get("valid_max")
        fora = np.zeros_like(ok)
        with np.errstate(invalid="ignore"):
            if vmin is not None:
                fora |= ok & (x < vmin)
            if vmax is not None:
                fora |= ok & (x > vmax)
        frac = fora.sum() / ok.sum()
        meio = float(np.median(x[ok]))
        if (v.get("alerta_abaixo") is not None and meio < v["alerta_abaixo"]) or (v.get("alerta_acima") is not None and meio > v["alerta_acima"]):
            achados.append(Achado(aparelho, AVISO, "MANUTENCAO", f"{nome} em {meio:.3g} {v['para']} (mediana do dia): "
                                  f"{v.get('alerta_porque') or 'fora do normal'}", dia, {"variavel": nome, "mediana": round(meio, 4)}))
        if frac > 0.05 and v.get("fora_da_faixa_porque"):
            achados.append(Achado(aparelho, AVISO, "SENSOR_RUIM", f"{nome}: {frac:.0%} dos valores fora de [{vmin}, {vmax}] {v['para']}: "
                                  f"{v['fora_da_faixa_porque']}", dia, {"variavel": nome, "fracao": round(float(frac), 4)}))
        elif frac > 0.05:
            achados.append(Achado(aparelho, ALERTA, "FORA_DA_FAIXA",
                                  f"{nome}: {frac:.0%} dos valores fora de [{vmin}, {vmax}] {v['para']} "
                                  f"(mediana {np.nanmedian(x[ok]):.4g}): unidade ou coluna trocada?",
                                  dia, {"variavel": nome, "fracao": round(float(frac), 4)}))
        elif fora.any():
            achados.append(Achado(aparelho, AVISO, "PICO",
                                  f"{nome}: {int(fora.sum())} valor(es) fora de [{vmin}, {vmax}] {v['para']}",
                                  dia, {"variavel": nome, "minutos": int(fora.sum())}))
        if "precip" not in nome and v.get("operacao", "valor") in ("valor", "taxa") and ok.sum() >= 60 and np.nanstd(x[ok]) == 0:
            achados.append(Achado(aparelho, AVISO, "SENSOR_TRAVADO",
                                  f"{nome}: o mesmo valor ({x[ok][0]:.4g} {v['para']}) o dia inteiro; "
                                  "sensor travado?", dia, {"variavel": nome}))
    if not achados:
        achados.append(Achado(aparelho, OK, "FAIXAS", "todas as variáveis dentro da faixa válida", dia))
    return achados


def totais(dia: str, chuva_mm: dict[str, float]) -> list[Achado]:
    """Chuva do dia em cada aparelho: um que fica muito abaixo dos outros (menos
    de 30% da mediana, com a mediana acima de 1 mm) não viu a chuva que os outros
    viram (entupido, parado, desconectado). Com só dois aparelhos, a diferença tem de ser
    maior: menos de 10% do outro, com mais de 3 mm."""
    valores = {a: v for a, v in chuva_mm.items() if v is not None and np.isfinite(v)}
    if len(valores) < 2:
        return []
    minimo, fracao = (1.0, 0.3) if len(valores) >= 3 else (3.0, 0.1)
    achados = []
    for a, v in valores.items():
        outros = [x for b, x in valores.items() if b != a]
        med = float(np.median(outros))
        if med > minimo and v < fracao * med:
            resto = ", ".join(f"{NOME.get(b, b)} {x:.1f} mm" for b, x in valores.items() if b != a)
            achados.append(Achado(a, AVISO, "CHUVA_DO_DIA",
                                  f"registrou {v:.1f} mm; {resto}: não viu a chuva que "
                                  "os outros viram (entupido, parado?)", dia,
                                  {"chuva_mm": {b: round(x, 2) for b, x in valores.items()}}))
    return achados


def chuva_perdida(por_dia: dict[str, dict[str, float]], minimo: int = 3) -> list[Achado]:
    """A falha que se repete: o aparelho não viu a chuva em pelo menos `minimo` dias, sendo
    um deles o último dia chuvoso. Um dia isolado pode ser pancada localizada; vários são
    entupimento (o pluviômetro da estação perdeu 13 dos 16 dias chuvosos de janeiro de 2024)."""
    perdidos: dict[str, list[str]] = {}
    chuvosos: dict[str, list[str]] = {}
    for dia, chuva in sorted(por_dia.items()):
        ruins = {a.aparelho for a in totais(dia, chuva)}
        for a, v in chuva.items():
            outros = [x for b, x in chuva.items() if b != a]
            if outros and np.median(outros) > (1.0 if len(chuva) >= 3 else 3.0):
                chuvosos.setdefault(a, []).append(dia)
                if a in ruins:
                    perdidos.setdefault(a, []).append(dia)
    achados = []
    for a, dias in perdidos.items():
        if len(dias) >= minimo and dias[-1] == chuvosos[a][-1]:
            achados.append(Achado(a, ALERTA, "CHUVA_PERDIDA",
                                  f"não viu a chuva em {len(dias)} dos {len(chuvosos[a])} dias chuvosos "
                                  f"(o último em {pd.Timestamp(dias[-1]):%d/%m}): entupido ou desconectado?",
                                  "", {"dias": dias, "chuvosos": chuvosos[a]}))
    return achados


def _ha(horas: float) -> str:
    return f"{horas:.0f} h" if horas < 72 else f"{horas / 24:.0f} dias"


def atraso(aparelho: str, ultimo: pd.Timestamp | None, agora: pd.Timestamp,
           limite_h: float = 6.0) -> Achado:
    """Dado que parou de chegar (para rodar todo dia, com dados recentes)."""
    if ultimo is None or pd.isna(ultimo):
        return Achado(aparelho, ALERTA, "SEM_DADO_NOVO", "nenhum dado encontrado")
    horas = (agora - ultimo).total_seconds() / 3600
    det = {"ultimo_dado_utc": f"{ultimo:%Y-%m-%d %H:%M}", "horas": round(horas, 1)}
    if horas > limite_h:
        return Achado(aparelho, ALERTA, "SEM_DADO_NOVO",
                      f"último dado no FTP em {ultimo:%d/%m/%Y às %H:%M} UTC, há {_ha(horas)}; o normal é "
                      f"chegar mais a cada {_ha(limite_h)}, no máximo", "", det)
    return Achado(aparelho, OK, "DADO_EM_DIA",
                  f"último dado no FTP em {ultimo:%d/%m às %H:%M} UTC, dentro do normal", "", det)


# --------------------------------------------------------------------------
# relatório
# --------------------------------------------------------------------------

DE = {"parsivel2": "do Parsivel²", "rd80": "do RD-80", "met_campina": "da estação meteorológica"}
EM = {"parsivel2": "no Parsivel²", "rd80": "no RD-80", "met_campina": "na estação meteorológica"}
NOME = {"parsivel2": "Parsivel²", "rd80": "RD-80", "met_campina": "estação meteorológica",
        "picarro": "Picarro", "maap": "MAAP", "efm": "medidor de campo elétrico", "gnss": "GNSS", "ceilometro": "ceilômetro", "mrr": "radar de chuva",
        "parsivel2+rd80": "Parsivel² × RD-80", "met_campina+rd80": "estação meteorológica × RD-80",
        "met_campina+parsivel2": "estação meteorológica × Parsivel²", "ftp": "FTP do LFA/USP"}


# o que cada conferência aprovada quer dizer, para o resumo do relatório
CONFERIDO = {"COBERTURA": "cobertura do dia completa", "COERENCIA": "coerente com o que o próprio aparelho calcula",
             "POUCA_CHUVA": "pouca chuva para conferir a coerência", "FAIXAS": "valores dentro da faixa válida",
             "NETCDF": "NetCDF aprovado no validador"}


def _faixa_de_dias(dias: list[str]) -> str:
    """['2026-12-16', ..., '2026-12-21'] -> '16/12 a 21/12/2026 (6 dias)'."""
    d = sorted(pd.Timestamp(x) for x in dias)
    if len(d) == 1:
        return f"{d[0]:%d/%m/%Y}"
    seguidos = (d[-1] - d[0]).days == len(d) - 1
    comeco = f"{d[0]:%d/%m}" if d[0].year == d[-1].year else f"{d[0]:%d/%m/%Y}"
    if seguidos:
        return f"{comeco} a {d[-1]:%d/%m/%Y} ({len(d)} dias)"
    return ", ".join(f"{x:%d/%m}" for x in d) if len(d) <= 6 else \
        f"{len(d)} dias entre {comeco} e {d[-1]:%d/%m/%Y}"


def _e_dia(texto: str) -> bool:
    return len(texto) == 10 and texto[4] == texto[7] == "-"


def linhas_por_dia(achados: list[Achado], resumir: bool = False) -> list[str]:
    """Uma linha por achado; os iguais em vários dias viram uma só. `resumir`: junta
    também os que só mudam nos números (para o que está certo)."""
    grupos: dict[tuple, list[Achado]] = {}
    for a in achados:
        texto = CONFERIDO.get(a.codigo) if resumir else None
        chave = (a.aparelho, a.codigo, texto or a.mensagem) if _e_dia(a.dia) else (a.aparelho, a.codigo, id(a))
        grupos.setdefault(chave, []).append(a)
    linhas = []
    for g in grupos.values():
        a = g[0]
        quando = _faixa_de_dias([x.dia for x in g]) if _e_dia(a.dia) else a.dia
        texto = CONFERIDO.get(a.codigo, a.mensagem) if resumir and len(g) > 1 else a.mensagem
        linhas.append(f"{NOME.get(a.aparelho, a.aparelho)}{', ' + quando if quando else ''}: {texto}")
    return linhas


def relatorio_md(achados: list[Achado], titulo: str, ocorrencias: dict[str, dict] | None = None) -> str:
    por_nivel = {n: [a for a in achados if a.nivel == n] for n in (ALERTA, AVISO, ESPERA, OK)}
    linhas = [f"# {titulo}", ""]
    if por_nivel[ALERTA]:
        linhas += [f"**{len(por_nivel[ALERTA])} ALERTA(S)**", ""]
        for a in por_nivel[ALERTA]:
            oc = (ocorrencias or {}).get(f"{a.aparelho}|{a.codigo}")
            desde = f" (desde {pd.Timestamp(oc['desde']):%d/%m/%Y})" if oc and oc.get("desde") else ""
            quando = f" {_faixa_de_dias([a.dia])}" if _e_dia(a.dia) else f" {a.dia}" if a.dia else ""
            linhas.append(f"- **{NOME.get(a.aparelho, a.aparelho)}**{quando}: {a.mensagem}{desde}")
    else:
        linhas += ["**Nenhum alerta.**"]
    for nivel, secao in ((AVISO, "Avisos"), (ESPERA, "Ainda por chegar"), (OK, "Conferido e certo")):
        if por_nivel[nivel]:
            linhas += ["", f"## {secao}", *[f"- {x}" for x in linhas_por_dia(por_nivel[nivel], nivel == OK)]]
    return "\n".join(linhas) + "\n"
