"""O segundo agente: valida o que o primeiro gerou.

O agente gerador (`geracao_netcdf.atto`) lê o bruto e grava o NetCDF. Este confere os produtos
com os instrumentos vizinhos, como prevê o manual de gestão de dados do RD-80: cataloga os
eventos de chuva, compara o RD-80 com o pluviômetro e com o Parsivel², investiga cada
divergência e dá um parecer por instrumento e por mês.

Regras da casa:
- não usa a leitura nem a física do gerador (há um teste para isso): se os dois errassem do
  mesmo jeito, a validação não serviria para nada;
- os critérios ficam em `protocolo.json`, fixados antes de olhar os resultados;
- nunca altera um dado. Ele recomenda, e uma pessoa decide (`--decidir`). O que ela aceita, o primeiro
  agente marca no NetCDF, e este confere.
"""
