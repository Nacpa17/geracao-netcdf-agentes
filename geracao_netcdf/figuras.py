"""Figuras do ATTO-Campina a partir dos NetCDFs gerados (as que o pessoal usa).

- Por dia (`figuras/dia_AAAAMMDD.png`): intensidade de chuva dos aparelhos que
  medem chuva; distribuição de gotas do Parsivel² e do RD-80 no tempo;
  temperatura, umidade, pressão e vento da estação meteorológica; as medidas
  principais do Picarro, do MAAP, do campo elétrico e do GNSS; e os perfis do
  ceilômetro e do radar de chuva, se houver arquivo.
- Do período (`figuras/periodo_AAAAMMDD_AAAAMMDD.png`): chuva por dia em cada
  aparelho, chuva acumulada e o diagrama de velocidade x tamanho das gotas do
  Parsivel² com a curva de queda teórica (Atlas et al., 1973).

Só matplotlib, sem tela (backend Agg): roda em servidor sem GPU.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from geracao_netcdf.produto import (CHUVA, CORES, ROTULO, arquivo_do_dia, ler as _ler,  # noqa: E402
                                    resumo_diario)
from geracao_netcdf.utils import abrir_nc  # noqa: E402

# painéis da estação: cada grandeza no seu eixo (duas escalas num painel só sugerem uma
# relação que não está no dado)
ESTACAO = [("temp_mean", "temperatura\n(°C)", 1.0), ("rh_mean", "umidade\n(%)", 1.0),
           ("atmos_pressure", "pressão\n(hPa)", 10.0), ("wspd_mean", "vento\n(m/s)", 1.0)]
# os que ficam fora da rotina: o que desenhar de cada um
OUTROS = {"picarro": [("co2_dry", "CO₂ seco\n(ppm)"), ("delta_13c", "δ¹³C\n(‰)")],
          "maap": [("bc_mass_concentration", "carbono negro\n(µg/m³)"), ("sample_flow", "vazão do MAAP\n(L/min)")],
          "efm": [("electric_field", "campo elétrico\n(V/m)")],
          "gnss": [("precipitable_water_vapor", "água precip.\n(mm)")]}
# os que medem perfis: um painel de altura por hora para cada um
PERFIS = {"ceilometro": "ceilômetro\naltura (km)", "mrr": "radar de chuva\naltura (km)"}


def _com_marcas(ax, nc: Path, nome: str) -> None:
    """Em cor, o que o qc não marca. Em cinza, o que ele marca, sem mandar na escala."""
    d = _ler(nc, [nome, f"qc_{nome}"])
    x, q = d.get(nome), d.get(f"qc_{nome}")
    if x is None:
        return
    bom = np.isfinite(x) & (np.nan_to_num(q) == 0 if q is not None else True)
    marcado = np.isfinite(x) & ~bom
    ax.plot(d["tempo"][bom], x[bom], ".", ms=3, color="#257de0")
    if bom.any():
        folga = 0.05 * float(np.ptp(x[bom])) or 0.05 * abs(float(x[bom][0])) or 1.0
        ax.set_ylim(float(x[bom].min()) - folga, float(x[bom].max()) + folga)
    if marcado.any():
        ax.plot(d["tempo"][marcado], x[marcado], ".", ms=3, color="#b5bac2", zorder=1, label="marcado no qc: não usar")
        ax.legend(loc="upper left", fontsize=7, markerscale=2)


def _perfil(fig, ax, aparelho: str, nc: Path) -> None:
    """Ceilômetro: o sinal em média de 1 minuto e a base da nuvem mais baixa. Radar de chuva: a refletividade que o qc não marca."""
    if aparelho == "ceilometro":
        d = _ler(nc, ["range_corrected_signal", "height", "cloud_base_height", "qc_cloud_base_height"])
        z, x = d["height"] / 1000, d["range_corrected_signal"]
        n = len(x) // 1440
        x = x[:1440 * n].reshape(1440, n, -1)
        quantos = np.isfinite(x).sum(axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):      # sem registro fica em branco; ruído negativo, na cor mais escura
            x = np.where(quantos > 0, np.log10(np.maximum(np.nansum(x, axis=1) / quantos, 1.0)), np.nan)
        im = ax.pcolormesh(d["tempo"][:1440 * n:n], z[::2], x[:, ::2].T, shading="nearest", cmap="viridis", vmin=4.5, vmax=7, rasterized=True)
        base, certa = d["cloud_base_height"][:, 0] / 1000, np.nan_to_num(d["qc_cloud_base_height"][:, 0]) == 0
        ax.plot(d["tempo"][certa], base[certa], ".", ms=1.5, color="#ffffff", label="base da nuvem")
        ax.plot(d["tempo"][~certa], base[~certa], ".", ms=1.5, color="#f47230", label="base marcada no qc")
        ax.legend(loc="upper left", fontsize=7, markerscale=5, facecolor="#5b6470", labelcolor="#ffffff", framealpha=0.8)
        ax.set_ylim(0, 12)
        fig.colorbar(im, ax=ax, label="log10 do sinal", pad=0.01)
        return
    d = _ler(nc, ["radar_reflectivity", "range", "qc_radar_reflectivity"])
    x = np.where(np.nan_to_num(d["qc_radar_reflectivity"]).astype(int) & 48 == 0, d["radar_reflectivity"], np.nan)
    im = ax.pcolormesh(d["tempo"], d["range"] / 1000, x.T, shading="nearest", cmap="viridis", vmin=0, vmax=45, rasterized=True)
    fig.colorbar(im, ax=ax, label="refletividade (dBZ)", pad=0.01)
    if not np.isfinite(x).any():
        ax.text(0.5, 0.5, "sem eco acima do ruído, ou radar sem medir (ver o qc)", transform=ax.transAxes, ha="center", va="center", fontsize=9, color="#5b6470")


def dia(saida: str | Path, dia_: pd.Timestamp, aparelhos) -> Path | None:
    """A figura é do dia, e não da rodada: entram também os aparelhos que já tinham arquivo e não foram pedidos agora."""
    saida = Path(saida)
    dia_ = pd.Timestamp(dia_).normalize()
    arqs = {a: arquivo_do_dia(saida, a, dia_) for a in dict.fromkeys([*aparelhos, *CHUVA, *OUTROS, *PERFIS]) if a in CHUVA or a in OUTROS or a in PERFIS}
    arqs = {a: p for a, p in arqs.items() if p is not None}
    if not arqs:
        return None
    paineis = ["chuva"] if set(arqs) & set(CHUVA) else []
    if "parsivel2" in arqs:
        paineis.append("parsivel2")
    if "rd80" in arqs:
        paineis.append("rd80")
    if "met_campina" in arqs:
        paineis += [v for v, _, _ in ESTACAO]
    dos_outros = [(a, v, rotulo) for a in OUTROS if a in arqs for v, rotulo in OUTROS[a]]
    paineis += dos_outros + [a for a in PERFIS if a in arqs]
    alturas = [1.3 if x in [v for v, _, _ in ESTACAO] or isinstance(x, tuple) else 2.3 for x in paineis]
    fig, eixos = plt.subplots(len(paineis), 1, figsize=(11, 0.6 + sum(alturas)), sharex=True,
                              height_ratios=alturas, constrained_layout=True)
    eixos = np.atleast_1d(eixos)
    fig.suptitle(f"ATTO-Campina, {dia_:%d/%m/%Y} (UTC)")
    for ax, painel in zip(eixos, paineis):
        if isinstance(painel, tuple):
            _com_marcas(ax, arqs[painel[0]], painel[1])
            ax.set_ylabel(painel[2])
        elif painel in PERFIS:
            _perfil(fig, ax, painel, arqs[painel])
            ax.set_ylabel(PERFIS[painel])
        elif painel == "chuva":
            for a in (a for a in CHUVA if a in arqs):
                d = _ler(arqs[a], [CHUVA[a]])
                if CHUVA[a] in d:
                    total = np.nansum(d[CHUVA[a]]) / 60.0
                    ax.plot(d["tempo"], d[CHUVA[a]], color=CORES[a], lw=1,
                            label=f"{ROTULO[a]} ({total:.1f} mm)")
            ax.set_ylabel("chuva (mm/h)")
            ax.legend(loc="upper left", fontsize=8)
        elif painel in ("parsivel2", "rd80"):
            nome_n, nome_d = (("number_density_drops", "particle_size") if painel == "parsivel2"
                              else ("num_drop_density", "drop_avg_class"))
            d = _ler(arqs[painel], [nome_n, nome_d])
            N = d.get(nome_n)
            if N is not None:
                with np.errstate(divide="ignore", invalid="ignore"):
                    logN = np.where(N > 0, np.log10(N), np.nan)
                im = ax.pcolormesh(d["tempo"], d[nome_d], logN.T, shading="nearest", cmap="viridis",
                                   vmin=-1, vmax=4)
                ax.set_ylim(0, 6)
                fig.colorbar(im, ax=ax, label="log10 N(D)\n(m⁻³ mm⁻¹)", pad=0.01)
            ax.set_ylabel(f"{ROTULO[painel]}\nD (mm)")
        else:
            _, rotulo, fator = next(x for x in ESTACAO if x[0] == painel)
            d = _ler(arqs["met_campina"], [painel])
            if painel in d:
                ax.plot(d["tempo"], d[painel] * fator, color=CORES["met_campina"], lw=1)
            ax.set_ylabel(rotulo)
    eixos[-1].set_xlim(dia_, dia_ + pd.Timedelta(1, unit="D"))
    eixos[-1].set_xlabel("hora (UTC)")
    destino = saida / "figuras" / f"dia_{dia_:%Y%m%d}.png"
    destino.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destino, dpi=110)
    plt.close(fig)
    return destino


def periodo(saida: str | Path, dias, aparelhos, nome: str | None = None) -> Path | None:
    """`nome`: o do arquivo (sem extensão); padrão: periodo_<início>_<fim>."""
    saida = Path(saida)
    tab = resumo_diario(saida, dias, aparelhos)
    if tab.empty or "chuva_mm" not in tab:
        return None
    dias_ = [pd.Timestamp(d) for d in dias]
    com_chuva = [a for a in aparelhos if a in CHUVA and (tab["aparelho"] == a).any()]
    tem_parsivel = "parsivel2" in aparelhos and any(arquivo_do_dia(saida, "parsivel2", d) for d in dias_)
    fig, eixos = plt.subplots(1, 3 if tem_parsivel else 2, figsize=(15 if tem_parsivel else 11, 4),
                              constrained_layout=True)
    fig.suptitle(f"ATTO-Campina, {dias_[0]:%d/%m/%Y} a {dias_[-1]:%d/%m/%Y}")
    largura = 0.8 / max(len(com_chuva), 1)
    for i, a in enumerate(com_chuva):
        t = tab[tab["aparelho"] == a].set_index("dia")["chuva_mm"].reindex([f"{d:%Y-%m-%d}" for d in dias_])
        x = np.arange(len(dias_)) + (i - (len(com_chuva) - 1) / 2) * largura
        eixos[0].bar(x, t.fillna(0).to_numpy(), width=largura, color=CORES[a], label=ROTULO[a])
        # um dia que ainda não chegou não é um dia seco: a linha para, em vez de seguir reta
        eixos[1].plot(np.arange(len(dias_)), np.where(t.isna(), np.nan, t.fillna(0).cumsum()), color=CORES[a],
                      marker="o", ms=3, label=f"{ROTULO[a]} ({t.sum():.1f} mm)")
    eixos[0].set_xticks(np.arange(len(dias_)))
    eixos[0].set_xticklabels([f"{d:%d/%m}" for d in dias_], rotation=90 if len(dias_) > 10 else 0, fontsize=7)
    eixos[0].set_ylabel("chuva no dia (mm)")
    eixos[0].legend(fontsize=8)
    eixos[1].set_ylabel("chuva acumulada até o fim do dia (mm)")
    eixos[1].set_xticks(np.arange(len(dias_)))
    eixos[1].set_xticklabels([f"{d:%d/%m}" for d in dias_], rotation=90 if len(dias_) > 10 else 0, fontsize=7)
    eixos[1].legend(fontsize=8)
    if tem_parsivel:
        total = None
        D = V = None
        for d in dias_:
            nc = arquivo_do_dia(saida, "parsivel2", d)
            if nc is None:
                continue
            with abrir_nc(nc) as ds:
                c = np.ma.filled(ds["raw_spectrum"][:].astype(float), 0.0)
                c[c < 0] = 0
                total = c.sum(axis=0) if total is None else total + c.sum(axis=0)
                D, V = np.asarray(ds["particle_size"][:]), np.asarray(ds["raw_fall_velocity"][:])
        if total is not None and total.sum() > 0:
            with np.errstate(divide="ignore"):
                im = eixos[2].pcolormesh(D, V, np.where(total > 0, np.log10(total), np.nan),
                                         shading="nearest", cmap="magma_r")
            dd = np.linspace(0.3, 8, 100)
            eixos[2].plot(dd, 9.65 - 10.3 * np.exp(-0.6 * dd), "c-", lw=1.5, label="Atlas et al. (1973)")
            eixos[2].set_xlim(0, 8)
            eixos[2].set_ylim(0, 12)
            eixos[2].set_xlabel("diâmetro (mm)")
            eixos[2].set_ylabel("velocidade de queda (m/s)")
            eixos[2].set_title("Parsivel²: gotas por classe (log10)", fontsize=9)
            eixos[2].legend(fontsize=8, loc="lower right")
            fig.colorbar(im, ax=eixos[2], pad=0.01)
    nome = nome or f"periodo_{dias_[0]:%Y%m%d}_{dias_[-1]:%Y%m%d}"
    destino = saida / "figuras" / f"{nome}.png"
    destino.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destino, dpi=110)
    plt.close(fig)
    return destino
