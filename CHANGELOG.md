# Histórico de versões

O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/), e as versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [1.1.0] - 2026-11-28

### Adicionado

- `gerar -p DD/MM/AAAA` (ou `--por-nome`): lê só os arquivos com o dia, a véspera ou o dia seguinte no nome e gera só o dia pedido, como o `-p` do `JOSS_gen_netCDF.py`. Reconhece datas AAAAMMDD e o padrão `RD-aammdd-` do DISDRODATA.
- `geracao_netcdf.comparar`: junta os `resumo.json` de várias rodadas do benchmark numa tabela (Markdown e CSV), uma linha por modelo e modo.
- Notebook `comparacao_modelos.ipynb`: roda o benchmark com o Qwen2.5-Coder 7B e 14B nos dois modos, numa GPU T4 gratuita do Colab, e monta a tabela. Não usa o Google Drive.

### Alterado

- Modelos locais carregam em fp16 nas GPUs sem suporte nativo a bf16 (T4, V100), inclusive em 4 bits; nas demais, continuam em bf16.

## [1.0.0] - 2026-11-23

Primeira versão neste repositório. Antes, este código ficava junto com as fases anteriores da IC, no pacote `src.geracao`; aqui ele virou o pacote `geracao_netcdf`.

### Adicionado

- Núcleo de geração: grade diária em UTC no passo nominal, `qc_time`, `time_bounds` e escrita CF/ARM a partir do esquema de metadados do grupo.
- Validador com perfil do padrão ARM 1.3, pontos de controle e comparação com gabarito.
- Plug-in do RD-80 do ATTO-Campina, conferido com o RD80-Processing 3.1 e com o guia do DISDRODATA 2.0.
- Molde de esquema a partir de um NetCDF ou do DOD da ARM; esquema, constantes e física do Parsivel².
- Agente (modelo de linguagem num laço com o validador), clientes para modelos locais e por API, e benchmark com 7 formatos de arquivo do RD-80.
- Notebook do Google Colab que usa a pasta do Drive ou baixa o repositório, testes automáticos e integração contínua no GitHub Actions.
