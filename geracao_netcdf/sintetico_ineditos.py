"""Formatos inéditos do RD-80: a avaliação da 2ª rodada de treino do modelo da ficha.

Na 2ª rodada, o gerador de treino passou a fazer arquivos com linhas de identificação
antes dos nomes, colunas alinhadas com espaços e arquivos sem linha de nomes, o que
torna o TOA5 e o arquivo por espaços (`sintetico_novos`) parecidos com o treino. Para a
avaliação continuar honesta, estes cinco formatos têm, cada um, algo que o gerador de
treino NUNCA faz (e que a ficha consegue ler):

- dia_do_ano: data como ano e dia do ano juntos (aaaaddd) e hora como hhmm;
- matlab_mes_abreviado: comentários com '%' e data como o datestr do MATLAB
  (15-Dec-2024 13:54:00), no fim do minuto;
- diametros_nas_colunas: as 20 colunas de contagem com o diâmetro médio no nome
  (D_0.359 ... D_5.373), que não formam um intervalo como n1..n20;
- hora_antes_da_data: a coluna da hora antes da coluna da data, separador ' | ',
  hora de Brasília;
- ano_2_digitos_am_pm: data americana com ano de 2 dígitos e hora de 12 horas com
  AM/PM (12/15/24 01:53:00 PM).

Os dados são os mesmos do benchmark (simular_minutos), então o gabarito também é. As
fichas certas estão em benchmarks/geracao/fichas_ineditos.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from geracao_netcdf.sintetico import Variante, _blocos, _num, constantes_rd80
from geracao_netcdf.sintetico_novos import _cont, _gravar

DIAMETROS = [f"D_{d:.3f}" for d in constantes_rd80()["drop_mean_diam"]]


def _outros(r, virgula: bool = False) -> list[str]:
    return [_num(r[c], 4, virgula) for c in ("RI", "RA", "RAT")]


def _dia_do_ano(df, pasta, n):
    arquivos = []
    cab = ",".join(["AnoDia", "HoraMin", "Intervalo", *[f"N{i:02d}" for i in range(1, 21)],
                    "Intens", "Chuva", "Acum"])
    for bloco in _blocos(df, n):
        linhas = [cab] + [",".join([f"{t:%Y%j}", f"{t:%H%M}", str(int(r["Interval"])), *_cont(r),
                                    *_outros(r)]) for t, r in bloco.iterrows()]
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"rd80_{t0:%Y%j}_{t0:%H%M}.csv", linhas))
    return arquivos


def _matlab(df, pasta, n):
    arquivos = []
    cab = "\t".join(["tempo", "intervalo", *[f"bin_{i:02d}" for i in range(1, 21)], "R", "P", "Ptot"])
    for bloco in _blocos(df, n):
        linhas = ["% Disdrometro RD-80 exportado pelo MATLAB (writetable)",
                  "% tempo: datestr, UTC, fim do minuto", cab]
        for t, r in bloco.iterrows():
            fim = t + pd.Timedelta(int(r["Interval"]), unit="s")
            linhas.append("\t".join([f"{fim:%d-%b-%Y %H:%M:%S}", str(int(r["Interval"])), *_cont(r),
                                     *_outros(r)]))
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"rd80_matlab_{t0:%Y%m%d_%H%M}.txt", linhas))
    return arquivos


def _diametros(df, pasta, n):
    arquivos = []
    cab = ",".join(["datetime_utc", "integration_s", *DIAMETROS, "rain_rate", "rain_amount",
                    "rain_accum"])
    for bloco in _blocos(df, n):
        linhas = [cab] + [",".join([f"{t:%Y-%m-%d %H:%M:%S}", str(int(r["Interval"])), *_cont(r),
                                    *_outros(r)]) for t, r in bloco.iterrows()]
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"disdro_diam_{t0:%Y%m%d%H%M}.csv", linhas))
    return arquivos


def _hora_antes(df, pasta, n):
    arquivos = []
    cab = " | ".join(["Hora", "Data", "Integracao", *[f"C{i}" for i in range(1, 21)], "Taxa",
                      "Precip", "Total"])
    for bloco in _blocos(df, n):
        linhas = [cab]
        for t, r in bloco.iterrows():
            loc = t - pd.Timedelta(3, unit="h")
            linhas.append(" | ".join([f"{loc:%H:%M:%S}", f"{loc:%d.%m.%Y}", str(int(r["Interval"])),
                                      *_cont(r), *_outros(r)]))
        t0 = bloco.index[0] - pd.Timedelta(3, unit="h")
        arquivos.append(_gravar(pasta / f"planilha_{t0:%Y%m%d_%H%M}.txt", linhas, "\r\n"))
    return arquivos


def _am_pm(df, pasta, n):
    arquivos = []
    cab = ",".join(["DateTime", "IntervalSec", *[f"Bin_{i}" for i in range(1, 21)], "RainRate_mmh",
                    "RainInterval_mm", "RainTotal_mm"])
    for bloco in _blocos(df, n):
        linhas = [cab] + [",".join([f"{t:%m/%d/%y %I:%M:%S %p}", str(int(r["Interval"])), *_cont(r),
                                    *_outros(r)]) for t, r in bloco.iterrows()]
        t0 = bloco.index[0]
        arquivos.append(_gravar(pasta / f"export_us_{t0:%Y%m%d_%H%M}.csv", linhas, "\r\n"))
    return arquivos


VARIANTES_INEDITAS: dict[str, Variante] = {v.nome: v for v in [
    Variante("dia_do_ano",
             "CSV (vírgula, ponto decimal) de um datalogger antigo. A data vem como ano e dia do "
             "ano juntos, na coluna AnoDia (aaaaddd: 2024350 é 15/12/2024), e a hora como hhmm "
             "sem separador, na coluna HoraMin (1353 é 13:53), em UTC, marcando o início do "
             "minuto. Intervalo é o intervalo de integração (s), N01 a N20 são as contagens das "
             "classes, Intens é a intensidade de chuva do aparelho (RI, mm/h), Chuva a chuva no "
             "intervalo (RA, mm) e Acum o acumulado (RAT, mm).", ".csv", _dia_do_ano),
    Variante("matlab_mes_abreviado",
             "Arquivo texto gravado pelo MATLAB: começa com linhas de comentário iniciadas por %, "
             "depois a linha dos nomes; separado por TAB, ponto decimal. A coluna tempo traz data "
             "e hora como o datestr do MATLAB (ex.: 15-Dec-2024 13:54:00), em UTC, marcando o "
             "FIM do minuto. intervalo é o intervalo de integração (s), bin_01 a bin_20 são as "
             "contagens das classes, R é a intensidade de chuva do aparelho (RI, mm/h), P a chuva "
             "no intervalo (RA, mm) e Ptot o acumulado (RAT, mm).", ".txt", _matlab),
    Variante("diametros_nas_colunas",
             "CSV (vírgula, ponto decimal). datetime_utc é o horário em UTC do início do minuto e "
             "integration_s o intervalo de integração (s). As 20 colunas de contagem têm no nome "
             "o diâmetro médio da classe em mm, da menor para a maior: D_0.359 é a classe 1 e "
             "D_5.373 a classe 20. rain_rate é a intensidade de chuva do aparelho (RI, mm/h), "
             "rain_amount a chuva no intervalo (RA, mm) e rain_accum o acumulado (RAT, mm).",
             ".csv", _diametros),
    Variante("hora_antes_da_data",
             "Planilha exportada com separador | (barra vertical, com um espaço de cada lado) e "
             "ponto decimal. A HORA vem antes da DATA: primeiro a coluna Hora (hh:mm:ss), depois "
             "a coluna Data (dd.mm.aaaa), na hora de Brasília (UTC-3), marcando o início do "
             "minuto. Integracao é o intervalo de integração (s), C1 a C20 são as contagens das "
             "classes, Taxa é a intensidade de chuva do aparelho (RI, mm/h), Precip a chuva no "
             "intervalo (RA, mm) e Total o acumulado (RAT, mm).", ".txt", _hora_antes),
    Variante("ano_2_digitos_am_pm",
             "Exported from a laptop with US regional settings: comma separated, dot decimal. "
             "DateTime holds the date as mm/dd/yy (two-digit year) and the time on a 12-hour "
             "clock with AM/PM, e.g. 12/15/24 01:53:00 PM, in UTC, stamping the start of each "
             "one-minute interval. IntervalSec is the integration interval (s), Bin_1 to Bin_20 "
             "are the class counts, RainRate_mmh the instrument's rain intensity (RI), "
             "RainInterval_mm the rain in the interval (RA) and RainTotal_mm the accumulated "
             "rain (RAT).", ".csv", _am_pm),
]}


def escrever_variante_inedita(nome: str, df, pasta: str | Path,
                              minutos_por_arquivo: int = 1440) -> list[Path]:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    return VARIANTES_INEDITAS[nome].escrever(df, pasta, minutos_por_arquivo)
