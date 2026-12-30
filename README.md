# Geração de NetCDF com agentes

**Do arquivo bruto do instrumento ao NetCDF no padrão ARM/CF: você dá os arquivos do aparelho e uma descrição, e recebe o NetCDF conferido.**

[![testes](https://github.com/Nacpa17/geracao-netcdf-agentes/actions/workflows/testes.yml/badge.svg)](https://github.com/Nacpa17/geracao-netcdf-agentes/actions/workflows/testes.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
[![Abrir no Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Nacpa17/geracao-netcdf-agentes/blob/main/notebooks/IC_agente_colab.ipynb)

Iniciação Científica · PIBIC INPE/CNPq · dados do ATTO (Amazon Tall Tower Observatory)

> **Da consulta do dado à geração dele.** Nas fases anteriores da IC, um modelo de linguagem aprendeu a consultar os metadados ambientais da ARM ([repositório](https://github.com/Nacpa17/assistente-metadados-ambientais)). Aqui, esses metadados viram o molde para gerar o arquivo do zero: um núcleo comum grava o NetCDF diário a partir do esquema de metadados do grupo; para um formato de arquivo novo, um agente preenche a ficha de leitura (sem escrever código), e uma conferência em camadas decide se o NetCDF pode ser entregue.

> **Dois agentes, para um não influenciar o outro.** Um faz: busca o dado do ATTO-Campina e gera os arquivos. O outro audita todo dia: baixa o bruto do servidor por conta própria, refaz todas as variáveis com código dele e dá o parecer antes de ver o que o primeiro disse. Uma vez por mês, ele também compara os instrumentos entre si e diz em que meses cada um serve ([`docs/validacao.md`](docs/validacao.md)).

**English summary.** This repository turns raw instrument files into daily NetCDF files that follow the ARM Data File Standards 1.3 and the CF conventions. A shared core writes the file from a metadata schema, and each instrument type contributes validated physics. For a new file format, detectors and an LLM fill in a JSON reading card (the model writes no code); a generic reader applies it, and a layered check (physical coherence with the instrument's own rain rate, schema validator, known control values that also fix time zone and start/end-of-interval errors) decides whether the NetCDF is delivered. When a card fails, a repair step searches the file itself for the layout whose class counts reproduce the instrument's own rain rate. The RD-80 impact disdrometer matches the group's existing processing; the Parsivel² optical disdrometer and the weather station at ATTO-Campina are also covered. A daily routine downloads the raw data, writes the NetCDF files, e-mails each problem once and builds a weekly PDF report, on a plain Linux machine without a GPU. A second, independent agent audits the first one: every day it downloads the raw files again, recomputes every variable with its own code, and closes its verdict before reading the first agent's notes. Once a month it also compares the three instruments rain event by rain event, finds which one failed and why, and leaves the decision to a person.

## Sumário

- [Resultados](#resultados)
- [Como funciona](#como-funciona)
- [Início rápido](#início-rápido)
- [Uso](#uso)
- [Aparelho novo](#aparelho-novo)
- [Estrutura do repositório](#estrutura-do-repositório)
- [Dados](#dados)
- [Próximos passos](#próximos-passos)
- [Referências](#referências)
- [Créditos](#créditos)

## Resultados

Situação em 24/12/2026, com os dados do ATTO-Campina, os formatos sintéticos do benchmark e arquivos reais de outras estações.

| Verificação | Resultado |
|---|---|
| RD-80 × RD80-Processing 3.1 do grupo | 25 das 26 variáveis em comum idênticas em valor, tipo e forma; só `time_bounds` difere, de propósito (relativo a `time:units`, ARM 6.1.4 e CF 7.1) |
| Tempo para os 4 dias | ~1 s (o RD80-Processing 3.1 leva ~30 s) |
| Validador, esquema do grupo | aprovado, nota 100, nos 4 dias |
| Validador, padrão ARM 1.3 | 0 erros; 11 avisos que dependem de decisões do grupo. Com o esquema da [proposta para o grupo](docs/decisoes_do_grupo.md): 0 avisos, nota 100, sem mudar nenhum valor |
| Tamanho do arquivo diário | 104 a 152 KB (netCDF-3: 362 KB; RD80-Processing 3.1, com a trilha: 592 a 714 KB) |
| Física × fabricante | reproduz os valores impressos no guia do DISDRODATA 2.0 (apêndices 4.4 e 4.5) |
| Parsivel² × arquivos da ARM (`sgpldE13.b1`) | densidade de gotas, conteúdo de água, refletividade e momentos com erro relativo ≤ 2 × 10⁻⁷; parâmetros da exponencial a ~0,2 % |
| Agente do plug-in (abordagem anterior), respostas gravadas | 7 de 7 formatos de arquivo, 6 na 1ª tentativa |
| Agente do plug-in, modelos de verdade (Qwen2.5-Coder numa T4, 28/11) | 7B: 1/7 com exemplo e 0/7 do zero; 14B: 2 de 4 com exemplo (parcial). As rodadas mostraram dois defeitos do agente, corrigidos na versão 1.2.0 ([análise](docs/comparacao_modelos.md)) |
| Agente do plug-in, modelos de verdade (Qwen2.5-Coder 7B, 14B e 32B no SDumont2nd, 02/12) | 3/7 com exemplo nos três tamanhos; 0/7 do zero, em boa parte porque o pandas 3 removeu o idioma de leitura de data que os modelos usam (45% das falhas do zero) ([análise](docs/comparacao_modelos.md#grade-completa-no-sdumont2nd-02-e-03122026)) |
| Agente do plug-in, refeito com o pandas 2 e o contrato corrigido (SDumont2nd, 03/12) | com exemplo: 7B 1/7, 14B 3/7, 32B 2/7; do zero: 0/7 nos três. Os erros são de leitura (colunas, data, fuso), não da versão do pandas ([análise](docs/comparacao_modelos.md#grade-com-o-pandas-2-e-o-contrato-corrigido-03122026)) |
| **Ficha, só com os detectores** (versão 1.5.0) | 7 formatos do benchmark: **7/7** com pontos de controle, 6/7 sem |
| **Ficha, 6 formatos novos** (detectores congelados antes de vê-los) | só os detectores: 3/6 com pontos de controle, e os outros 3 reprovados, nenhum entregue errado; 1/6 sem. Com a ficha certa: 6/6. O que falta é o que se pede ao modelo ([análise](docs/ficha.md#resultados)) |
| **Ficha com modelos de verdade** (Qwen2.5-Coder no SDumont2nd, 03/12) | benchmark: **32B e 14B 7/7**, 7B 6/7, com ou sem pontos de controle; formatos novos: 32B 5/6, 14B 4/6, 7B 3/6. Com pontos de controle, nenhum NetCDF errado aprovado; ~2 min de modelo por rodada ([análise](docs/ficha.md#com-modelos-de-verdade-sdumont2nd-03122026)) |
| **ATTO-Campina, janeiro de 2024** (versão 1.6.0: coleta no FTP, NetCDF e auditoria) | 62 NetCDFs do RD-80 e do Parsivel², todos aprovados; coerência com o próprio aparelho nos 23 dias de chuva; relógios dos dois aparelhos batem (correlação 0,993). O Parsivel² virou aparelho registrado: telegrama lido e conferido, NetCDF com nota 100 no padrão ARM ([detalhes](docs/atto.md)) |
| **7B treinado com LoRA** (SDumont2nd, 09/12/2026) | 7/7 no benchmark e 4/6 nos formatos novos, tudo na 1ª tentativa e sem NetCDF errado, com ou sem pontos de controle: o nível do 14B com metade do tamanho; o 32B segue melhor nos novos, com 5/6. Só na CPU, o mesmo resultado, com cerca de 1 minuto por arquivo; comprimido (Q8_0) no Ollama de um PC comum, também: uns 4 min por formato só no processador e 10 s numa RTX 4070 ([detalhes](docs/ficha.md)) |
| **2ª rodada de treino** (SDumont2nd, 20/12/2026) | não superou a 1ª: 14/18 contra 15/18 (7B sem treino: 13/18), e só 2 de 5 nos formatos inéditos. Com o agente da versão 1.9.0 e pontos de controle, os três modelos e o agente sem modelo dão o mesmo resultado, 18/18: o ganho veio da correção pela física, não de mais treino ([análise](docs/ficha.md#a-2ª-rodada-de-treino-sdumont2nd-20122026)) |
| **Rotina diária do ATTO-Campina** (versão 1.9.0, dado de 23/11 a 21/12/2026) | nenhum alerta falso (a versão anterior daria 4 em 21/12); o dia que chega pela metade se completa sozinho; Parsivel² lido dos blocos brutos, igual ao arquivo diário do grupo; relatório da semana em PDF; do NetCDF de volta ao bruto, idêntico nos três aparelhos ([detalhes](docs/atto.md)) |
| **Ficha sem modelo: correção pela física e descrição lida por regras** (versão 1.9.0) | 18/18 nos formatos conhecidos, com ou sem pontos de controle (escrita com eles à vista); em 300 formatos aleatórios nunca vistos, 95% certos (só os detectores: 27%), e os 5% errados saem com o aviso de dia e mês trocados ([análise](docs/ficha.md#com-a-correção-pela-física-e-a-descrição-22122026-versão-190)) |
| **Arquivos reais de RD-80 de outras estações, sem modelo** (versão 1.10.0) | **31 de 31** conjuntos do CPTEC (CHUVA, GoAmazon, SOS-CHUVA, RELAMPAGO) e da NOAA iguais, registro por registro, a uma leitura independente; 18 deles foram escolhidos depois das correções e rodados uma vez só. A versão 1.9.0 acertava 6 e recusava 25 ([detalhes](docs/ficha.md#arquivos-reais-de-outras-estações-23122026-versão-1100)) |
| **Formatos de campo sorteados, sem modelo** (versão 1.11.0) | 796 de 800 certos, com semente nova; nos outros 4 nada decide entre dia e mês ou entre colunas sem nome, e o relatório avisa. A versão 1.9.0 acertava 29% ([detalhes](docs/ficha.md#a-pergunta-curta-e-o-cabeçalho-23122026-versão-1110)) |
| **Agente completo com um 7B sem treino** (versão 1.12.0) | **18/18** nos formatos conhecidos, com e sem pontos de controle, na 1ª tentativa, com o Qwen2.5-Coder-7B em 4 bits e sem placa de vídeo; ele só lê a descrição ([detalhes](docs/ficha.md#o-7b-sem-treino-como-segundo-leitor-23122026-versão-1120)) |
| **Descrição: regras e um 7B sem treino** (versão 1.12.0) | em 399 frases escritas de muitos jeitos, as regras leem 416 de 522 informações, sem errar nenhuma. A medida limpa são as frases nunca vistas: nas duas últimas provas (70 frases), as regras leram 65 informações, deixaram 33 e não erraram nenhuma; com o Qwen2.5-Coder-7B sem treino, em 4 bits e sem placa de vídeo, foram 79 certas, 13 não lidas e 6 erradas, as 6 lidas só por ele. Por isso o que só o modelo lê sai com um pedido de conferência ([detalhes](docs/ficha.md#o-7b-sem-treino-como-segundo-leitor-23122026-versão-1120)) |
| **Auditoria do segundo agente** (versão 1.15.0, dez/2022 a dez/2026) | 3.646 arquivos e 5,1 milhões de minutos, em todas as variáveis, iguais ao bruto. No caminho, achou um dia que tinha ficado de fora, chuva do Parsivel² que não estava em arquivo nenhum e 158 horas em que o RD-80 gravou zeros enquanto chovia 85 mm. Acha os 25 tipos de erro postos no arquivo e no gerador ([detalhes](docs/validacao.md#a-auditoria-de-todo-dia)) |
| **Validação dos três instrumentos, quatro anos** (versão 1.13.0, dez/2022 a dez/2026) | em 313 eventos de chuva em que a referência está boa, o RD-80 soma 2% a mais que o Parsivel² e 13% a menos que o pluviômetro. O agente achou 458,5 mm de chuva falsa no RD-80, num padrão que acompanha falhas de energia (366,6 mm em setembro de 2023), e o pluviômetro entupido por 18 meses ([detalhes](docs/validacao.md)) |
| **O validador com defeitos postos de propósito** (versão 1.14.0, protocolo 1.6) | aponta o instrumento certo em 94% de 2.471 eventos (eram 84%) e a causa em 91% (eram 80%), e culpa outro em 1%. Com nove defeitos que não foram usados no ajuste, 93% e 91% de 1.116 eventos. Nos dados reais, nada mudou ([detalhes](docs/validacao.md#quanto-dá-para-confiar-nele)) |
| **Tempo morto do RD-80, medido em quatro anos** (versão 1.14.0) | com a correção do fabricante, o RD-80 passa de 0,87 para 0,97 do pluviômetro, e a diferença deixa de crescer com a chuva; os eventos a menos de 15% vão de 59% para 82%, e as gotas de 0,5 a 1 mm em chuva forte, de 51% para 101% das do Parsivel². Fica pronta e desligada: a escolha é do grupo ([medida](benchmarks/results/tempo_morto_2026-12-23/README.md)) |
| **O Parsivel² novo não vê as gotas menores** (versão 1.16.0) | trocado entre julho de 2024 e abril de 2026, o segundo aparelho conta cerca de um quarto das gotas de 0,375 a 0,5 mm que o primeiro contava. O validador agora compara os espectros de 0,5 mm para cima e mostra cada aparelho à parte ([detalhes](docs/validacao.md#resultados-de-dezembro-de-2022-a-dezembro-de-2026)) |
| **O que uma pessoa aceita entra no NetCDF** (versão 1.16.0) | a recomendação aceita vira um bit de qualidade, só nos minutos aceitos, com o nome de quem decidiu e sem mudar valor nenhum. Ensaio em quatro anos: 545 arquivos marcados em um minuto e meio, todos aprovados pelo segundo agente ([detalhes](docs/validacao.md#o-que-foi-aceito-entra-no-arquivo)) |
| **O teste de 2027** (versão 1.16.0) | 17 previsões para a chuva de janeiro a maio de 2027, escritas e congeladas em dezembro de 2026. No ensaio com o passado, 46 de 50 caíram dentro das faixas de 90% ([previsões](docs/teste_de_2027.md)) |
| **Picarro, MAAP, campo elétrico e GNSS** (versão 1.14.0) | quatro aparelhos do servidor com NetCDF aprovado no padrão ARM, descritos só por fichas. Sem gabarito, a leitura é confirmada pelas contas entre as colunas: no MAAP, a massa no filtro fecha com a concentração, a vazão e o tempo em 98,5% das linhas ([detalhes](docs/outros_aparelhos.md)) |
| **O segundo agente nos outros quatro aparelhos** (versão 1.17.0) | 1.124 arquivos do Picarro, do MAAP, do campo elétrico e do GNSS iguais ao bruto em todas as variáveis. No caminho apareceram seis erros do gerador, já corrigidos: seis dias que se perdiam e 26 horas em que o MAAP, com a bomba parada, dizia que o ar estava limpo ([detalhes](docs/outros_aparelhos.md#a-auditoria-do-segundo-agente)) |
| **Ceilômetro e radar de chuva** (versão 1.18.0) | os dois que medem perfis, com 37 dias iguais ao bruto para o segundo agente. No ceilômetro, o detector está sem resfriamento desde 2021, o relógio esteve 36 h atrasado por 50 dias e, com a janela suja, ele dizia que chovia sem parar. O radar de chuva só mediu até outubro de 2020, e o arquivo marca o que é ruído ([detalhes](docs/outros_aparelhos.md#o-que-cada-um-mostrou)) |
| **De onde vem a falsa chuva do RD-80** (versão 1.18.0) | o ceilômetro e as notas semanais do grupo, que não entraram no ajuste, mostram dois casos: a de um minuto acompanha as quedas do gerador, e a longa, com 94% dos 458,5 mm, acontece com o sítio ligado, o que aponta para a alimentação dos disdrômetros e da estação ([detalhes](docs/validacao.md#duas-testemunhas-de-fora)) |
| **ATTO-Campina com a estação meteorológica** (versão 1.7.0) | estação criada só por fichas (leitura + física), NetCDF com nota 100; o agente de aparelho novo a recria sem modelo; e-mail de alerta, figuras e painel com chat ([detalhes](docs/atto.md)) |
| **Aparelhos que o agente nunca viu** (versão 1.20.0) | 68 arquivos em cinco rodadas, com a resposta escrita antes de rodar. Nos 45 sorteados no GitHub, o agente acerta 11 sozinho e em 12 entrega alguma coisa errada; consertar o que cada rodada mostrou não mudou a conta. Agora ele pergunta em vez de supor, e quem usa confere ([detalhes](benchmarks/ineditos/README.md)) |

> **Achado.** Um arquivo com o horário deslocado em 4 h passa na validação dos metadados; só os pontos de controle (valores conhecidos) pegam o erro. Validar o metadado não basta para validar o dado.

## Como funciona

```mermaid
flowchart LR
    A["Arquivos brutos"] --> B["Detectores<br/>propõem a ficha"]
    D["Descrição"] --> G["Regras e, se houver,<br/>modelo de linguagem<br/>fuso · início ou fim · dia e mês"]
    G --> L
    B --> L["Leitor genérico<br/>+ física validada do aparelho"]
    L --> F["Núcleo<br/>grade UTC · qc_time · escrita CF/ARM"]
    F --> H["Conferência<br/>prévia · coerência física · validador · pontos de controle"]
    H -->|leitura errada| R["Correção pela física<br/>a leitura cuja chuva bate com a do aparelho"]
    R --> L
    H -->|aprovado| I["NetCDFs + ficha.json + relatório"]
```

1. **Núcleo**: monta a grade diária em UTC no passo nominal, cria `base_time`, `time_offset`, `time`, `time_bounds` e `qc_time`, e grava o NetCDF com os metadados do esquema, no mesmo formato do `input/support/netCDF_info.json` do RD80-Processing.
2. **Física por aparelho**: `dimensoes` e `calcular`, escritas e conferidas uma vez contra o manual (RD-80 e Parsivel²), ou uma ficha da física, para conversões simples (estação meteorológica).
3. **Ficha de leitura**: um JSON que diz como os arquivos estão gravados (separador, decimal, cabeçalho, colunas de data e hora, fuso, início ou fim do intervalo, nomes das colunas). Detectores propõem a ficha, a física do aparelho a corrige e um leitor genérico a aplica. O que o arquivo não diz (o fuso, o início ou fim do intervalo) sai da descrição, lida por regras e, se houver, por um modelo de linguagem, que mostra o trecho em que se apoiou. O modelo não vê os dados, não mexe na ficha e não escreve código.
4. **Conferência**: prévia da tabela, coerência física com o que o próprio aparelho grava (no RD-80, a chuva calculada das contagens contra a coluna RI), validador do esquema e pontos de controle, que também corrigem sozinhos fuso e início/fim. Nada é entregue sem passar por todas as que houver.
5. **Correção pela física**: a leitura que falha é refeita a partir do próprio arquivo. Só serve a divisão em que o relógio anda de um em um minuto e a chuva das 20 contagens bate com a que o aparelho gravou.
6. **Validador**: confere o esquema, o padrão ARM 1.3, os pontos de controle e, se houver, um gabarito. Nota = 100 − 15 × erros − 3 × avisos.

Detalhes, resultados e limites da ficha em [`docs/ficha.md`](docs/ficha.md). A abordagem anterior, em que o agente escrevia o plug-in inteiro (`ler`, `dimensoes`, `calcular`) e corrigia até o validador aprovar, continua em `geracao_netcdf.agente`; as rodadas com modelos de verdade estão em [`docs/comparacao_modelos.md`](docs/comparacao_modelos.md).

### Um faz, e o outro audita

```mermaid
flowchart LR
    S["Servidor do LFA/USP<br/>arquivos brutos"] --> G["1. O que faz<br/>atto-campina"]
    G --> N["NetCDFs"]
    N --> A["2. O que audita<br/>atto-campina-validar"]
    S --> A
    A --> P["Todo dia: cada arquivo<br/>confere com o bruto?"]
    A --> M["Todo mês: cada instrumento<br/>serve? O que falhou?"]
    P --> U["Painel, chat, e-mail e<br/>relatório da semana"]
    M --> D["Uma pessoa decide"]
    D --> U
    D -->|o que ela aceitou<br/>vira marca| G
```

O segundo agente não usa o código, a cópia do bruto nem as anotações do primeiro. Ele baixa o dado de novo, refaz todas as variáveis com fórmulas e tabelas próprias e grava o parecer antes de ver o que o primeiro disse. Um teste troca as anotações do primeiro por mentiras e exige o mesmo parecer. Na validação do mês, ele segue critérios escritos antes dos resultados, no protocolo do manual do grupo. O que uma pessoa aceita volta para o arquivo como marca de qualidade: o primeiro agente marca, e o segundo confere. Detalhes em [`docs/validacao.md`](docs/validacao.md).

A documentação técnica completa está em [`docs/geracao_netcdf.md`](docs/geracao_netcdf.md).

## Início rápido

### Google Colab

Clique em **Abrir no Colab** (no topo desta página), escolha uma GPU (A100 ou L4) e use **Ambiente de execução → Executar tudo**. O notebook usa a pasta do projeto no seu Google Drive, se houver, ou baixa este repositório; roda os testes, converte os seus dados do RD-80 (se houver uma pasta `dados_rd80/`), confere o circuito do agente e roda o benchmark com um modelo de verdade (padrão: Qwen2.5-Coder-7B).

Para a comparação completa de modelos, o caminho é o supercomputador SDumont2nd, do LNCC (GPUs H100): [`sdumont/README.md`](sdumont/README.md) explica o acesso e traz os scripts de preparação, teste e submissão.

Para comparar modelos no Colab, use o [`comparacao_modelos.ipynb`](https://colab.research.google.com/github/Nacpa17/geracao-netcdf-agentes/blob/main/notebooks/comparacao_modelos.ipynb): ele roda o benchmark com o Qwen2.5-Coder 7B e 14B nos dois modos e monta a tabela comparativa. Não usa o Drive e já pede a GPU T4, que é gratuita; com uma A100 termina bem antes.

### Local

```bash
git clone https://github.com/Nacpa17/geracao-netcdf-agentes.git
cd geracao-netcdf-agentes
python -m pip install -e ".[dev]"      # para o agente com modelo local: ".[llm]" e o PyTorch
python -m pytest
```

Rode os comandos a partir da raiz do repositório.

## Uso

```bash
# o agente que faz: busca o bruto no FTP, gera os NetCDFs (RD-80, Parsivel², estação) e as figuras (docs/atto.md)
atto-campina --de 2024-01-01 --ate 2024-01-31
atto-campina --ontem --avisar                     # todo dia; um e-mail por problema novo
atto-campina --semana                             # relatório da última semana, em PDF
atto-campina --aplicar-decisoes                   # põe agora, nos arquivos, o que as pessoas aceitaram
atto-campina --rastrear arquivo.nc                # do NetCDF ao bruto e à URL, refazendo a conta
atto-campina --verificar                          # a máquina está pronta?

# o agente que audita (docs/validacao.md)
atto-campina-validar --ontem --avisar             # todo dia: cada arquivo novo contra o bruto do servidor
atto-campina-validar --saida netcdf_atto          # todo mês: compara os três aparelhos e recomenda
atto-campina-validar --folha decisoes.xlsx        # planilha para o grupo decidir; --importar-folha registra
atto-campina-validar --teste-2027                 # a chuva de 2027 contra o que foi previsto antes dela

atto-campina --ontem --aparelhos picarro maap     # os outros aparelhos do servidor (docs/outros_aparelhos.md)
atto-campina --ontem --proposta                   # com as marcas de qualidade, depois que o grupo aprovar
atto-campina-painel --saida netcdf_atto           # painel com figuras, disponibilidade, validação, dados e chat; só nesta máquina
bash implantacao/instalar.sh                      # instala e agenda tudo num Linux, sem root e sem GPU
atto-campina-rotina --pagina README.md            # ou tudo numa chamada, como roda no GitHub (implantacao/github.yml)
aparelho-novo --nome met_x --entrada DADOS_*.dat --saida novo --registrados netcdf_atto   # aparelho novo por fichas, sem código

# dar o aparelho e receber o NetCDF: ficha, conferência e entrega (docs/ficha.md)
python -m geracao_netcdf.novo --aparelho rd80 --entrada dados/ --saida netcdf/ \
    --descricao "relógio em hora de Manaus; horário no fim do minuto" --controle pontos.csv \
    --llm hf:Qwen/Qwen2.5-Coder-14B-Instruct        # sem --llm: detectores, física e regras
python -m geracao_netcdf.novo --aparelho rd80 --entrada dados_janeiro/ --saida netcdf_janeiro/ \
    --ficha netcdf/ficha.json                         # próximos arquivos, com a ficha aprovada

# converter com o plug-in registrado: um NetCDF por dia com dado
python -m geracao_netcdf.gerar --aparelho rd80 --entrada dados_rd80 --saida saida/rd80 --validar
python -m geracao_netcdf.gerar --aparelho rd80 --entrada dados_rd80 --saida saida/rd80 --dia 16/12/2024
python -m geracao_netcdf.gerar --aparelho rd80 --entrada dados_rd80 --saida saida/rd80 -p 16/12/2024   # só os arquivos com a data no nome

# validar no padrão ARM 1.3 (código de saída 1 se houver erro)
python -m geracao_netcdf.validador saida/rd80/*.nc --aparelho rd80 --padrao arm

# molde do esquema de um aparelho novo, a partir de um NetCDF da ARM
python -m geracao_netcdf.molde --de-netcdf exemplo_arm.cdf --saida aparelhos_novos/<nome> \
    --datastream att<sigla>CA.b1 --site att --facility CA --lat -2.1815896 --lon -59.0218639 --alt 59

# agente e benchmark
python -m geracao_netcdf.agente --tarefa aparelhos_novos/<nome>/tarefa.yaml --llm hf:Qwen/Qwen2.5-Coder-7B-Instruct
python -m geracao_netcdf.bench --llm roteiro:benchmarks/geracao/solucoes    # circuito: tem de dar 7/7
python -m geracao_netcdf.bench --modo ficha_sem_modelo --conjunto novos       # ficha só com os detectores, formatos novos
python -m geracao_netcdf.bench --modo ficha_sem_modelo --conjunto novos --agente-completo   # com a correção pela física
python -m geracao_netcdf.comparar benchmarks/results/*/ --saida benchmarks/results/comparacao   # tabela de várias rodadas
```

Modelos aceitos (`--llm`): `hf:<modelo>` (local, na GPU), `openai:<modelo>[@url]` (OpenAI e servidores compatíveis, como vLLM e Ollama), `anthropic:<modelo>` (com `ANTHROPIC_API_KEY`) e `roteiro:<pasta>` (respostas gravadas). Na ficha (`geracao_netcdf.novo`), o modelo só lê a descrição e responde em JSON, com o trecho que prova cada resposta. No agente do plug-in (`geracao_netcdf.agente`), o código que o modelo escreve é executado: rode-o num ambiente descartável, como o Colab.

**Equivalência com o `JOSS_gen_netCDF.py` do grupo**

| RD80-Processing 3.1 | Aqui |
|---|---|
| `-s` (todos os dados) | `--entrada <pasta>` |
| `-s -d 16/12/2024` | `--entrada <pasta> --dia 16/12/2024` |
| `-l` (lista em `files.txt`) | `--entrada arq1.txt arq2.txt ...` |
| `-p 16/12/2024` (data no nome do arquivo) | `--entrada <pasta> -p 16/12/2024` (lê os arquivos com o dia, a véspera ou o dia seguinte no nome e gera só o dia pedido) |

## Aparelho novo

**Outro arquivo ou formato de um tipo de aparelho que já tem física validada (hoje, o RD-80):** basta o `geracao_netcdf.novo`, com os arquivos, uma descrição (separador, fuso, horário de início ou de fim, o que souber) e 2 ou 3 valores conhecidos para os pontos de controle. Se a conferência aprovar, a `ficha.json` serve para todos os arquivos seguintes daquele aparelho.

**Aparelho novo que grava uma tabela no tempo (estação, pluviômetro, gás, aerossol):** o `aparelho-novo`, com os arquivos e uma ou duas frases. Ele acha a tabela, o relógio, as unidades e o que é cada coluna, pergunta o que não dá para saber, escreve o que supôs e recusa, dizendo por quê, o que não é uma série no tempo ([como funciona](docs/atto.md#aparelho-novo-pelo-agente)). Em arquivos que nunca viu, acerta sozinho cerca de um em cada quatro ([medida](benchmarks/ineditos/README.md)): leia o alto do relatório e confira umas linhas antes de usar.

```bash
aparelho-novo --nome estacao_x --entrada dados/*.csv --saida novo --descricao "Relógio em UTC; o horário marca o fim do intervalo" --sitio -2.18,-59.02,60
```

**Aparelho com física própria (outro disdrômetro, um radar):** a física vem antes, porque é ela que garante os números.

1. **Material**: 1 a 3 arquivos brutos, a descrição do formato, o manual com as fórmulas e 2 a 6 valores conhecidos para os pontos de controle.
2. **Molde**: gere o esquema a partir de um NetCDF ou do DOD da ARM do mesmo tipo de aparelho e revise a lista `_revisar`.
3. **Física**: escreva `dimensoes` e `calcular` e confira contra os exemplos do manual ou contra arquivos da ARM (como foi feito com o RD-80 e o Parsivel²).
4. **Receita da ficha**: registre em `geracao_netcdf/ficha.py` as colunas canônicas do aparelho e, se ele grava alguma grandeza calculada por ele mesmo, a coerência física em `conferencia.py`.
5. **Registro**: esquema, constantes, física, `DOCUMENTACAO.md` e um teste em `geracao_netcdf/aparelhos/<nome>/`. Daí em diante, os formatos de arquivo desse aparelho entram pelo `geracao_netcdf.novo`.

O Parsivel² do ATTO já é aparelho registrado (versão 1.6.0): o telegrama do logger foi lido e conferido com o próprio aparelho e com o RD-80 do mesmo sítio ([`docs/atto.md`](docs/atto.md)). A tarefa da abordagem anterior está em [`aparelhos_novos/parsivel2/`](aparelhos_novos/parsivel2/).

## Estrutura do repositório

```
geracao-netcdf-agentes/
├── geracao_netcdf/               pacote Python
│   ├── gerar.py                  converte arquivos brutos em NetCDF diários
│   ├── esquema.py, grade.py,     núcleo: esquema de metadados, grade de tempo e
│   │   escrita.py                escrita CF/ARM
│   ├── validador.py              esquema, pontos de controle e gabarito
│   ├── padrao_arm.py             regras do ARM Data File Standards 1.3
│   ├── molde.py                  esquema de um aparelho novo a partir da ARM
│   ├── atto.py                   ATTO-Campina, o agente que gera: coleta, NetCDF, figuras e aviso
│   ├── estado.py, produto.py     livro dos dias e ocorrências; leitura dos NetCDFs prontos
│   ├── aviso.py, figuras.py      e-mail por ocorrência; figuras do dia e do período
│   ├── relatorio_semanal.py      relatório da semana em PDF
│   ├── rastrear.py, verificar.py do NetCDF ao bruto e à URL; conferência da máquina
│   ├── painel_atto.py            painel com chat (atto-campina-painel); chat_dados.py
│   ├── validacao/                o segundo agente (atto-campina-validar): auditor.py, outros.py e
│   │                             fonte.py, a auditoria de todo dia; protocolo.json, eventos, pares, espectros,
│   │                             investigação, parecer e relatório, a validação do mês
│   ├── aparelho_novo.py          aparelho novo por fichas (aparelho-novo); fisica_ficha.py
│   ├── identidades.py            contas que têm de fechar entre as colunas de um arquivo
│   ├── treino.py                 dados de treino sintéticos para o modelo da ficha
│   ├── coleta.py,                espelho do FTP com manifesto; o que o gerador confere no próprio
│   │   autoconferencia.py        trabalho, e os alertas
│   ├── novo.py                   dar o aparelho e receber o NetCDF (ficha + conferência)
│   ├── ficha.py, deteccao.py     ficha de leitura, leitor genérico e detectores
│   ├── conferencia.py            prévia, coerência física, validador e pontos de controle
│   ├── reparo.py, tempo.py       correção pela física; descoberta da data e da hora
│   ├── agente_ficha.py           a ficha, da proposta ao NetCDF aprovado
│   ├── descricao.py, pergunta.py o que a descrição diz do horário: regras e modelo
│   ├── agente.py, llm.py         agente do plug-in e clientes de modelos de linguagem
│   ├── bench.py, sintetico.py    benchmark: 7 formatos de arquivo com gabarito
│   ├── sintetico_novos.py        6 formatos novos, fora do desenvolvimento dos detectores
│   ├── comparar.py               tabela comparativa de rodadas do benchmark
│   ├── arm_services.py           cliente dos serviços oficiais da ARM (DOD)
│   └── aparelhos/
│       ├── rd80/                 plug-in, esquema e constantes do RD-80 (e o esquema
│       │                         da proposta para o padrão ARM)
│       ├── parsivel2/            Parsivel²: leitor do telegrama do ATTO, física, esquema
│       ├── met_campina/          estação meteorológica do ATTO: só fichas, sem código
│       ├── picarro/, maap/,      isótopos do CO₂, carbono negro, campo elétrico e vapor
│       │   efm/, gnss/           d'água por GNSS: só fichas, fora da rotina por padrão
│       └── ceilometro/, mrr/     base das nuvens e perfil da chuva: leitor e física próprios
├── aparelhos_novos/parsivel2/    tarefa do agente do plug-in (teste; o plug-in já existe)
├── benchmarks/geracao/           respostas gravadas: plug-ins e fichas certas dos 18 formatos
├── benchmarks/results/           rodadas com modelos de verdade e medidas da correção
├── docs/                         atto.md (rotina do ATTO-Campina), validacao.md (agente
│                                 validador), teste_de_2027.md e caderno_de_campo_2027.csv,
│                                 folha_de_decisoes.md, outros_aparelhos.md (Picarro, MAAP,
│                                 campo elétrico, GNSS, ceilômetro e radar de chuva),
│                                 geracao_netcdf.md (documentação técnica), ficha.md
│                                 (ficha, conferência e correção),
│                                 decisoes_do_grupo.md (propostas para o grupo) e
│                                 comparacao_modelos.md (rodadas com modelos de verdade)
├── notebooks/                    IC_agente_colab.ipynb (tudo) e comparacao_modelos.ipynb
├── sdumont/                      scripts para rodar a comparação no SDumont2nd (LNCC)
│   └── windows/                  atalhos do Windows e painel local de acompanhamento
├── implantacao/                  instalar.sh: instala e agenda o agente numa máquina Linux; github.yml: o mesmo, no GitHub
├── scripts/                      esquemas do RD-80 (limpeza e proposta ARM), medida do tempo morto, conferência
│                                 do Parsivel², treino, medida da correção pela física
│                                 e recuperação de resumos do Colab
├── tests/                        testes automáticos (rodam no GitHub Actions)
├── pyproject.toml
└── CHANGELOG.md
```

## Dados

Os dados brutos e os NetCDFs gerados não entram no repositório (veja o `.gitignore`). Para converter os dados do RD-80, ponha os `.txt` do DISDRODATA em `dados_rd80/`. Os brutos do RD-80 do ATTO-Campina ficam no FTP da USP, conforme o manual de gestão de dados do grupo.

## Próximos passos

- [x] Primeira rodada com modelos de verdade (Qwen2.5-Coder 7B e 14B numa T4, 28/11): resultados e defeitos encontrados em [`docs/comparacao_modelos.md`](docs/comparacao_modelos.md).
- [x] Grade inteira no SDumont2nd (7B, 14B e 32B, nos dois modos, e a ablação sem anti-repetição), com os scripts de [`sdumont/`](sdumont/README.md): resultados e análise dos erros em [`docs/comparacao_modelos.md`](docs/comparacao_modelos.md#grade-completa-no-sdumont2nd-02-e-03122026).
- [x] Refazer a grade com o pandas 2 fixado e o contrato pedindo todos os imports (03/12): nada melhorou, o que levou à ficha.
- [x] Anti-repetição que reconhece também o erro repetido (o 7B passou a alternar entre dois erros) e sobe a temperatura na segunda repetição (versão 1.9.0).
- [x] Coerência física pela coluna `RI` do próprio aparelho, em todos os minutos com chuva (versão 1.5.0, na conferência da ficha).
- [x] Ficha de leitura no lugar do plug-in escrito pelo modelo, com conferência em camadas e o comando `geracao_netcdf.novo` (versão 1.5.0, [`docs/ficha.md`](docs/ficha.md)).
- [x] Grade da ficha no SDumont2nd: Qwen2.5-Coder 7B, 14B e 32B nos 13 formatos, com e sem pontos de controle (03/12).
- [x] Ficha: mostrar ao modelo, no retorno, as linhas numeradas e como a linha foi dividida (versão 1.8.0).
- [x] ATTO-Campina: coleta no FTP com manifesto, NetCDF do RD-80 e do Parsivel² e conferência com alertas (versão 1.6.0, [`docs/atto.md`](docs/atto.md)).
- [x] Aviso por e-mail (versão 1.7.0), um por ocorrência (versão 1.9.0).
- [x] Rotina diária com o dado em lote, dias que se completam sozinhos, relatório da semana, rastreio, instalador e conferência da máquina (versão 1.9.0, [`docs/atto.md`](docs/atto.md)).
- [x] Agente validador: protocolo do manual do grupo, quatro anos de dado, painel e relatório mensal (versão 1.13.0, [`docs/validacao.md`](docs/validacao.md)).
- [x] Validador melhor onde errava (protocolo 1.6), com uma prova em defeitos que não entraram no ajuste (versão 1.14.0).
- [x] A auditoria de todo dia passou para o segundo agente, sem influência de quem gera os arquivos (versão 1.15.0, [`docs/validacao.md`](docs/validacao.md)).
- [x] O que uma pessoa aceita vira marca no NetCDF, conferida pelo segundo agente (versão 1.16.0).
- [x] Previsões para a chuva de janeiro a maio de 2027, congeladas antes dela (versão 1.16.0, [`docs/teste_de_2027.md`](docs/teste_de_2027.md)).
- [x] O segundo agente audita também o Picarro, o MAAP, o campo elétrico e o GNSS (versão 1.17.0, [`docs/outros_aparelhos.md`](docs/outros_aparelhos.md#a-auditoria-do-segundo-agente)).
- [ ] O caderno de campo de janeiro a maio de 2027, para o teste de junho.
- [ ] Decidir sobre as recomendações da validação, com o caderno de campo, na [folha de decisões](docs/folha_de_decisoes.md).
- [x] Os dois agentes todo dia sem máquina própria, no GitHub, com os avisos numa issue (versão 1.19.0, [`docs/atto.md`](docs/atto.md#rodar-no-github-sem-máquina-própria)).
- [ ] A conta de e-mail e a máquina Linux do grupo que vai rodar o [`instalar.sh`](implantacao/instalar.sh).
- [x] Figuras, painel com chat e a estação meteorológica (versão 1.7.0).
- [x] Picarro, MAAP, campo elétrico e GNSS descritos por fichas (versão 1.14.0, [`docs/outros_aparelhos.md`](docs/outros_aparelhos.md)). O grupo decide quais entram na rotina.
- [x] O ceilômetro e o radar de chuva, que medem perfis, pelos dois agentes (versão 1.18.0, [`docs/outros_aparelhos.md`](docs/outros_aparelhos.md#ceilômetro)).
- [x] Correção da ficha pela física e descrição lida por regras, sem modelo (versão 1.9.0, [`docs/ficha.md`](docs/ficha.md)).
- [x] Teste com arquivos reais de RD-80 de outras estações (versão 1.10.0): 31 de 31, sem modelo.
- [x] Aparelho novo pelo agente para física simples: ficha da física conferida (versão 1.7.0).
- [x] O agente em 68 arquivos de aparelhos que nunca viu, com a resposta escrita antes (versão 1.20.0, [`benchmarks/ineditos/`](benchmarks/ineditos/README.md)): acerta sozinho cerca de um em cada quatro.
- [ ] Um modelo de linguagem lendo as colunas, com o programa conferindo cada resposta nos números, medido do mesmo jeito.
- [x] Treino do modelo da ficha no SDumont2nd (09/12/2026): o 7B treinado chega ao nível do 14B.
- [x] O 7B treinado sem GPU: comprimido (Q8_0) no Ollama, o mesmo resultado num PC comum (16/12/2026).
- [x] Exemplos de correção no treino, mais variedade no gerador e cinco formatos inéditos para a avaliação (versão 1.8.0, [`docs/ficha.md`](docs/ficha.md)).
- [x] 2ª rodada de treino no SDumont2nd (20/12/2026): não superou a 1ª; o modelo em uso continua o `ficha-7b`.
- [x] O modelo só lê a descrição e mostra o trecho em que se apoiou; o arquivo é lido e conferido pelo programa (versão 1.11.0).
- [x] 3ª rodada de treino: preparada e dispensada. O 7B sem treino serve de segundo leitor da descrição, com um pedido de conferência no que só ele lê (versão 1.12.0). O job continua pronto em `sdumont/treino.srm`.
- [x] Parsivel² do ATTO: telegrama do logger lido e conferido (versão 1.6.0); blocos brutos divididos por dia (versão 1.9.0).
- [ ] Decisões do grupo, com propostas e evidências em [`docs/decisoes_do_grupo.md`](docs/decisoes_do_grupo.md): os 11 avisos do padrão ARM (já há um esquema com a proposta, que passa sem avisos), a trilha `observation_*` do RD80-Processing 3.1, as marcas de qualidade (botão TEST, ruído, falha de energia e o que uma pessoa aceitou) e a correção do tempo morto. As marcas e a correção estão prontas, e desligadas até a resposta.
- [x] Seleção de arquivos pela data no nome, como o `-p` do `JOSS_gen_netCDF.py` (`-p`/`--por-nome`, versão 1.1.0).

## Referências

- Distromet. *DISDRODATA 2.0 User Guide*, 2009: fórmulas do RD-80 (ap. 4.3) e exemplos de saída (ap. 4.4 e 4.5).
- Distromet. *Disdrometer RD-80 Operating Instructions*, 2015.
- Bartholomew, M. J. *Impact Disdrometer Instrument Handbook*. DOE/SC-ARM-TR-111, 2016.
- ARM Standards Committee. *ARM Data File Standards*, versão 1.3. DOE/SC-ARM-15-004, 2020.
- Zhu, Z.; Wang, D. *Laser Disdrometer (LDIS) Instrument Handbook*. DOE/SC-ARM-TR-137, 2025.
- Wang, D.; Bartholomew, M. J.; Giangrande, S. E.; Hardin, J. C. *Analysis of Three Types of Collocated Disdrometer Measurements at the ARM Southern Great Plains Observatory*. DOE/SC-ARM-TR-275, 2021.
- Machado, L. A. T. et al. The CHUVA Project: how does convection vary across Brazil? *Bulletin of the American Meteorological Society*, v. 95, p. 1365–1380, 2014. Dados: [CPTEC/INPE](https://ftp.cptec.inpe.br/chuva/).
- NOAA Physical Sciences Laboratory. [Dados do disdrômetro RD-80](https://downloads.psl.noaa.gov/psd2/data/realtime/DisdrometerDistromet/DropSizeDistribution/), 2003–2026.
- [DISDRODB](https://github.com/ltelab/disdrodb): a lista de estações públicas de disdrômetros que levou a esses arquivos.
- Tokay, A.; Kruger, A.; Krajewski, W. F. Comparison of drop size distribution measurements by impact and optical disdrometers. *Journal of Applied Meteorology*, v. 40, p. 2083–2097, 2001.
- Serviços oficiais da ARM (DOD em pcm.arm.gov) e a biblioteca [ACT](https://github.com/ARM-DOE/ACT).

## Créditos

| | |
|---|---|
| Bolsista | Eduardo Ribeiro do Amparo Rodrigues de Souza |
| Orientador | Dr. Alan James Peixoto Calheiros (INPE) |
| Coorientador | Prof. Dr. Pedro Luiz Pizzigatti Corrêa (Escola Politécnica da USP) |
| Programa | PIBIC INPE/CNPq |

O esquema de metadados e o RD80-Processing 3.1, usados como referência, são do grupo do ATTO-Campina.
