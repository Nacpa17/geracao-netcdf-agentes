"""Formatos novos do RD-80 para testar a generalização da ficha.

Foram escritos DEPOIS dos detectores e da ficha, para medir o que acontece com um
formato que ninguém viu ao escrever o código: os detectores não foram ajustados a eles.
São formatos que aparecem em campanha de campo:

- toa5_campbell: arquivo TOA5 de datalogger Campbell (4 linhas de cabeçalho, aspas,
  TIMESTAMP no FIM do minuto, contagens RD80_n(1)..RD80_n(20));
- espacos_sem_cabecalho: colunas alinhadas com espaços e sem linha de nomes;
- epoca_unix: tempo em segundos desde 1970 (UTC);
- latin1_acentos: planilha em português, Latin-1, ';' e vírgula decimal, nomes com acento;
- fim_hora_local: uma coluna de data e hora local de Manaus marcando o fim do minuto;
- brasilia_ingles: exportação em inglês, data americana, hora de Brasília (UTC-3).

Os dados são os mesmos do benchmark (simular_minutos), então o gabarito também é.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from geracao_netcdf.sintetico import CONTAGENS, Variante, _blocos, _num


def _gravar(caminho: Path, linhas: list[str], fim: str = "\n", cod: str = "utf-8") -> Path:
    if caminho.exists():
        raise FileExistsError(caminho)
    caminho.write_bytes((fim.join(linhas) + fim).encode(cod))
    return caminho


def _cont(r) -> list[str]:
    return [str(int(r[c])) for c in CONTAGENS]


def _toa5(df, pasta, n):
    arquivos = []
    for k, bloco in enumerate(_blocos(df, n)):
        nomes = ["TIMESTAMP", "RECORD", "RD80_Interval", *[f"RD80_n({i})" for i in range(1, 21)],
                 "RD80_RI", "RD80_RA", "RD80_RAT"]
        unidades = ["TS", "RN", "s", *[""] * 20, "mm/h", "mm", "mm"]
        proc = ["", "", "Smp", *["Tot"] * 20, "Smp", "Tot", "Smp"]
        q = lambda xs: ",".join(f'"{x}"' for x in xs)
        linhas = ['"TOA5","ATTO_TORRE","CR1000","12345","CR1000.Std.32","CPU:rd80.CR1",'
                  '"5678","Tabela1min"', q(nomes), q(unidades), q(proc)]
        for j, (t, r) in enumerate(bloco.iterrows()):
            fim = t + pd.Timedelta(int(r["Interval"]), unit="s")
            linhas.append(",".join([f'"{fim:%Y-%m-%d %H:%M:%S}"', str(k * n + j),
                                    str(int(r["Interval"])), *_cont(r),
                                    *(_num(r[c], 4, False) for c in ("RI", "RA", "RAT"))]))
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"CR1000_Tabela1min_{t0:%Y_%m_%d_%H%M}.dat", linhas, "\r\n"))
    return arquivos


def _espacos(df, pasta, n):
    arquivos = []
    for bloco in _blocos(df, n):
        linhas = []
        for t, r in bloco.iterrows():
            campos = [f"{t:%Y/%m/%d}", f"{t:%H:%M:%S}", f"{int(r['Interval']):>4d}",
                      *(f"{int(r[c]):>5d}" for c in CONTAGENS),
                      *(f"{r[c]:>10.4f}" for c in ("RI", "RA", "RAT"))]
            linhas.append("  ".join(campos))
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"rd80_{t0:%Y%m%d%H%M}.txt", linhas))
    return arquivos


def _epoca(df, pasta, n):
    arquivos = []
    cab = ",".join(["epoch_s", "dt", *[f"c{i:02d}" for i in range(1, 21)],
                    "rain_mm_h", "rain_mm", "rain_total_mm"])
    for bloco in _blocos(df, n):
        linhas = [cab]
        for t, r in bloco.iterrows():
            seg = int(pd.Timestamp(t).tz_localize("UTC").timestamp())
            linhas.append(",".join([str(seg), str(int(r["Interval"])), *_cont(r),
                                    *(_num(r[c], 4, False) for c in ("RI", "RA", "RAT"))]))
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"disdro_{int(pd.Timestamp(t0).tz_localize('UTC').timestamp())}.csv",
                                linhas))
    return arquivos


def _latin1(df, pasta, n):
    arquivos = []
    cab = ";".join(["Data", "Hora", "Duração (s)", "Estado", *[f"Classe {i}" for i in range(1, 21)],
                    "Intensidade (mm/h)", "Chuva (mm)", "Acumulado (mm)"])
    for bloco in _blocos(df, n):
        linhas = [cab]
        for t, r in bloco.iterrows():
            linhas.append(";".join([f"{t:%d/%m/%Y}", f"{t:%H:%M:%S}", str(int(r["Interval"])),
                                    r["Status"], *_cont(r),
                                    *(_num(r[c], 4, True) for c in ("RI", "RA", "RAT"))]))
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"Disdrometro {t0:%d-%m-%Y %Hh%M}.csv", linhas, "\r\n",
                                "latin-1"))
    return arquivos


def _fim_local(df, pasta, n):
    arquivos = []
    cab = "\t".join(["datetime_local", "interval", *CONTAGENS, "ri", "ra", "rat"])
    for bloco in _blocos(df, n):
        linhas = [cab]
        for t, r in bloco.iterrows():
            fim = t + pd.Timedelta(int(r["Interval"]), unit="s") - pd.Timedelta(4, unit="h")
            linhas.append("\t".join([f"{fim:%d/%m/%Y %H:%M}", str(int(r["Interval"])), *_cont(r),
                                     *(_num(r[c], 4, False) for c in ("RI", "RA", "RAT"))]))
        t0 = bloco.index[0] - pd.Timedelta(4, unit="h")
        arquivos.append(_gravar(pasta / f"local_{t0:%Y%m%d_%H%M}.tsv", linhas))
    return arquivos


def _brasilia(df, pasta, n):
    arquivos = []
    cab = ",".join(["Date", "Time", "Interval", *[f"N{i}" for i in range(1, 21)],
                    "RainRate", "RainAmount", "RainTotal"])
    for bloco in _blocos(df, n):
        linhas = [cab]
        for t, r in bloco.iterrows():
            loc = t - pd.Timedelta(3, unit="h")
            linhas.append(",".join([f"{loc:%m/%d/%Y}", f"{loc:%H:%M:%S}", str(int(r["Interval"])),
                                    *_cont(r), *(_num(r[c], 4, False) for c in ("RI", "RA", "RAT"))]))
        t0 = bloco.index[0] - pd.Timedelta(3, unit="h")
        arquivos.append(_gravar(pasta / f"export_{t0:%Y%m%d_%H%M%S}.csv", linhas))
    return arquivos


VARIANTES_NOVAS: dict[str, Variante] = {v.nome: v for v in [
    Variante("toa5_campbell",
             "Arquivo TOA5 de um datalogger Campbell CR1000 (tabela de 1 minuto): 4 linhas de "
             "cabeçalho (identificação do logger, nomes das colunas, unidades, tipo de "
             "processamento), campos entre aspas, separador vírgula, ponto decimal. O TIMESTAMP "
             "está em UTC e, como é a convenção da Campbell, marca o FIM do minuto. As contagens "
             "das 20 classes são RD80_n(1) a RD80_n(20).", ".dat", _toa5),
    Variante("espacos_sem_cabecalho",
             "Exportação sem linha de cabeçalho, colunas alinhadas com espaços, nesta ordem: data "
             "(aaaa/mm/dd), hora (UTC, início do minuto), intervalo de integração (s), as 20 "
             "contagens das classes (n1 a n20), RI (mm/h), RA (mm) e RAT (mm).", ".txt", _espacos),
    Variante("epoca_unix",
             "CSV (vírgula, ponto decimal) cuja coluna epoch_s traz o horário em segundos desde "
             "1970-01-01 UTC, marcando o início do minuto; dt é o intervalo de integração (s), "
             "c01 a c20 são as contagens das classes, rain_mm_h é a intensidade de chuva do "
             "aparelho (RI), rain_mm a chuva no intervalo (RA) e rain_total_mm o acumulado (RAT).",
             ".csv", _epoca),
    Variante("latin1_acentos",
             "Planilha exportada pelo software em português: codificação Latin-1 (Windows), "
             "separador ponto e vírgula, vírgula decimal, data dd/mm/aaaa e hora em UTC do início "
             "do minuto. Classe 1 a Classe 20 são as contagens; Intensidade é o RI, Chuva o RA e "
             "Acumulado o RAT.", ".csv", _latin1),
    Variante("fim_hora_local",
             "Logger da estação: separado por TAB, ponto decimal, uma coluna datetime_local "
             "(dd/mm/aaaa HH:MM) com a hora local de Manaus (America/Manaus, UTC-4, sem horário "
             "de verão), marcando o FIM do minuto de integração.", ".tsv", _fim_local),
    Variante("brasilia_ingles",
             "Exported by the field laptop (English locale): comma separated, dot decimal, US date "
             "format (mm/dd/yyyy) and 24-hour time on Brasília time (BRT, UTC-3, no daylight "
             "saving), stamping the start of each one-minute interval. N1..N20 are the class "
             "counts; RainRate is the instrument's rain intensity (mm/h), RainAmount the rain in "
             "the interval (mm) and RainTotal the accumulated rain (mm).", ".csv", _brasilia),
]}


def escrever_variante_nova(nome: str, df: pd.DataFrame, pasta: str | Path,
                           minutos_por_arquivo: int = 1440) -> list[Path]:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    return VARIANTES_NOVAS[nome].escrever(df, pasta, minutos_por_arquivo)
