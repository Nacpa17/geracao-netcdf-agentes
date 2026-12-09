"""Figuras do ATTO-Campina a partir dos NetCDFs gerados (as que o pessoal usa).

- Por dia (`figuras/dia_AAAAMMDD.png`): intensidade de chuva dos aparelhos que
  medem chuva; distribuição de gotas do Parsivel² e do RD-80 no tempo;
  temperatura, umidade, pressão e vento da estação meteorológica.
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
import netCDF4  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

CORES = {"rd80": "#1f77b4", "parsivel2": "#d62728", "met_campina": "#2ca02c"}
ROTULO = {"rd80": "RD-80", "parsivel2": "Parsivel²", "met_campina": "pluviômetro da estação"}
CHUVA = {"rd80": "rain_rate", "parsivel2": "precip_rate", "met_campina": "tbrg_precip_rate"}


def arquivo_do_dia(saida: Path, aparelho: str, dia: pd.Timestamp) -> Path | None:
    achados = sorted((Path(saida) / aparelho).glob(f"*.{dia:%Y%m%d}.000000.nc"))
    return achados[0] if achados else None


def _ler(nc: Path, nomes) -> dict:
    out = {}
    with netCDF4.Dataset(nc) as ds:
        base = pd.Timestamp(int(ds["base_time"][...]), unit="s")
        out["tempo"] = base + pd.to_timedelta(np.asarray(ds["time"][:], dtype=float), unit="s")
        for n in nomes:
            if n in ds.variables:
                v = ds[n]
                v.set_auto_mask(True)
                out[n] = np.ma.filled(v[:].astype(float), np.nan)
    return out


def dia(saida: str | Path, dia_: pd.Timestamp, aparelhos) -> Path | None:
    saida = Path(saida)
    dia_ = pd.Timestamp(dia_).normalize()
    arqs = {a: arquivo_do_dia(saida, a, dia_) for a in aparelhos}
    arqs = {a: p for a, p in arqs.items() if p is not None}
    if not arqs:
        return None
    paineis = ["chuva"]
    if "parsivel2" in arqs:
        paineis.append("parsivel2")
    if "rd80" in arqs:
        paineis.append("rd80")
    if "met_campina" in arqs:
        paineis += ["temperatura", "pressao"]
    fig, eixos = plt.subplots(len(paineis), 1, figsize=(11, 2.4 * len(paineis)), sharex=True,
                              constrained_layout=True)
    eixos = np.atleast_1d(eixos)
    fig.suptitle(f"ATTO-Campina, {dia_:%d/%m/%Y} (UTC)")
    for ax, painel in zip(eixos, paineis):
        if painel == "chuva":
            for a, nc in arqs.items():
                d = _ler(nc, [CHUVA[a]])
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
        elif painel == "temperatura":
            d = _ler(arqs["met_campina"], ["temp_mean", "rh_mean"])
            ax.plot(d["tempo"], d["temp_mean"], color="#ff7f0e", lw=1)
            ax.set_ylabel("temperatura (°C)", color="#ff7f0e")
            ax2 = ax.twinx()
            ax2.plot(d["tempo"], d["rh_mean"], color="#17becf", lw=1)
            ax2.set_ylabel("umidade (%)", color="#17becf")
        elif painel == "pressao":
            d = _ler(arqs["met_campina"], ["atmos_pressure", "wspd_mean"])
            ax.plot(d["tempo"], d["atmos_pressure"] * 10, color="#7f7f7f", lw=1)
            ax.set_ylabel("pressão (hPa)")
            ax2 = ax.twinx()
            ax2.plot(d["tempo"], d["wspd_mean"], color="#9467bd", lw=0.8)
            ax2.set_ylabel("vento (m/s)", color="#9467bd")
    eixos[-1].set_xlim(dia_, dia_ + pd.Timedelta(1, unit="D"))
    eixos[-1].set_xlabel("hora (UTC)")
    destino = saida / "figuras" / f"dia_{dia_:%Y%m%d}.png"
    destino.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destino, dpi=110)
    plt.close(fig)
    return destino


def resumo_diario(saida: str | Path, dias, aparelhos) -> pd.DataFrame:
    """Uma linha por dia e aparelho: chuva total, intensidade máxima e
    cobertura; e, da estação, temperatura média, mínima e máxima."""
    linhas = []
    for d in dias:
        d = pd.Timestamp(d).normalize()
        for a in aparelhos:
            nc = arquivo_do_dia(Path(saida), a, d)
            if nc is None:
                continue
            nomes = [CHUVA.get(a, ""), "temp_mean", "rh_mean", "atmos_pressure"]
            v = _ler(nc, nomes)
            linha = {"dia": f"{d:%Y-%m-%d}", "aparelho": a}
            if CHUVA.get(a) in v:
                r = v[CHUVA[a]]
                linha.update(chuva_mm=round(float(np.nansum(r)) / 60.0, 2),
                             intensidade_max_mm_h=round(float(np.nanmax(r)), 2) if np.isfinite(r).any() else None,
                             cobertura=round(float(np.isfinite(r).mean()), 3))
            if "temp_mean" in v and np.isfinite(v["temp_mean"]).any():
                t = v["temp_mean"]
                linha.update(temp_media=round(float(np.nanmean(t)), 2), temp_min=round(float(np.nanmin(t)), 2),
                             temp_max=round(float(np.nanmax(t)), 2),
                             umidade_media=round(float(np.nanmean(v["rh_mean"])), 1),
                             pressao_media_hpa=round(float(np.nanmean(v["atmos_pressure"])) * 10, 1))
            linhas.append(linha)
    return pd.DataFrame(linhas)


def periodo(saida: str | Path, dias, aparelhos) -> Path | None:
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
        eixos[1].plot(np.arange(len(dias_)), np.cumsum(t.fillna(0).to_numpy()), color=CORES[a],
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
            with netCDF4.Dataset(nc) as ds:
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
    destino = saida / "figuras" / f"periodo_{dias_[0]:%Y%m%d}_{dias_[-1]:%Y%m%d}.png"
    destino.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destino, dpi=110)
    plt.close(fig)
    return destino
