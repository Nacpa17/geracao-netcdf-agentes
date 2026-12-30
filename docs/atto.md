# ATTO-Campina: dois agentes, um que gera e outro que audita

Versão 1.20.0, 30/12/2026.

## O que o orientador pediu (reunião de 03/12/2026)

Hoje um computador no sítio coleta os dados e os manda para uma máquina central, que os envia ao FTP do LFA/USP; dali saem os relatórios semanais com as figuras (`Relatorio/` no FTP). A proposta é um **agente autônomo** que:

- busque o dado bruto, processe e gere o NetCDF completo;
- mantenha os dados **rastreáveis**;
- **audite** o resultado e **avise o professor por e-mail** quando houver problema;
- cuide também de **aparelhos novos**, criando o código, e não só o NetCDF;
- tenha um **painel com chat**;
- rode num **Linux**, instalado com `pip`, **sem GPU**; a GPU fica só para treinar o modelo.

| Pedido | Onde está | Situação |
|---|---|---|
| Buscar o bruto, gerar o NetCDF | `atto-campina` ([`atto.py`](../geracao_netcdf/atto.py), [`coleta.py`](../geracao_netcdf/coleta.py)) | pronto: RD-80, Parsivel² e estação meteorológica; com `--aparelhos`, também o Picarro, o MAAP, o campo elétrico, o GNSS, o ceilômetro e o radar de chuva ([`outros_aparelhos.md`](outros_aparelhos.md)) |
| Rastrear | `atto-campina --rastrear arquivo.nc` ([`rastrear.py`](../geracao_netcdf/rastrear.py)) | pronto: do NetCDF ao bruto e à URL, refazendo a conta |
| Auditar | `atto-campina-validar --ontem` ([`validacao/auditor.py`](../geracao_netcdf/validacao/auditor.py)): um segundo agente, que não usa o código, o bruto nem as anotações do primeiro | pronto ([`validacao.md`](validacao.md)) |
| Validar os instrumentos | `atto-campina-validar` ([`validacao/`](../geracao_netcdf/validacao)): o mesmo agente, uma vez por mês | pronto ([`validacao.md`](validacao.md)) |
| Avisar por e-mail | [`aviso.py`](../geracao_netcdf/aviso.py), `atto-campina --avisar` | pronto; falta a conta de e-mail e a máquina que vai rodar |
| Figuras e relatório da semana | [`figuras.py`](../geracao_netcdf/figuras.py), [`relatorio_semanal.py`](../geracao_netcdf/relatorio_semanal.py), `atto-campina --semana` | pronto: PDF de duas páginas com os três aparelhos |
| Rodar num Linux, com `pip` e sem GPU | [`implantacao/instalar.sh`](../implantacao/instalar.sh), `atto-campina --verificar` | pronto; falta a máquina do grupo. Enquanto isso, [roda no GitHub](#rodar-no-github-sem-máquina-própria) |
| Painel com chat | `atto-campina-painel` ([`painel_atto.py`](../geracao_netcdf/painel_atto.py), [`chat_dados.py`](../geracao_netcdf/chat_dados.py)) | pronto; chat sem modelo ou com modelo em CPU ou por API |
| Aparelho novo, criando o código | `aparelho-novo` ([`aparelho_novo.py`](../geracao_netcdf/aparelho_novo.py), [`fisica_ficha.py`](../geracao_netcdf/fisica_ficha.py)) | pronto para aparelhos de física simples (estação, pluviômetro...); a estação meteorológica do ATTO foi criada assim |
| Modelo treinado | [`treino.py`](../geracao_netcdf/treino.py), [`scripts/treinar_lora.py`](../scripts/treinar_lora.py), [`sdumont/treino.srm`](../sdumont/treino.srm) | treinado no SDumont2nd em 09/12/2026: o 7B chegou ao nível do 14B; comprimido (Q8_0) e servido pelo Ollama, dá o mesmo resultado num PC sem placa de vídeo (16/12/2026). Desde a versão 1.12.0 não é preciso: o agente completo usa o 7B sem treino, só para ler a descrição |

## Instalar numa máquina Linux

```bash
curl -fsSLO https://raw.githubusercontent.com/Nacpa17/geracao-netcdf-agentes/main/implantacao/instalar.sh
bash instalar.sh                       # ou --pasta /dados/atto, --cron, --sem-painel, --remover
```

Sem root e sem GPU. O script cria um ambiente Python próprio, instala o pacote do GitHub, deixa um modelo da configuração do e-mail em `~/.config/atto-campina/` e agenda cinco coisas, pelo systemd do usuário (ou pelo cron, com `--cron`):

| Quando | O quê |
|---|---|
| todo dia, 11:00 UTC (08:00 em Brasília) | `atto-campina --ontem --avisar` |
| todo dia, 11:15 UTC | `atto-campina-validar --ontem --avisar`, a [auditoria](validacao.md) do segundo agente |
| segunda-feira, 11:30 UTC | `atto-campina --semana --avisar`, o relatório da semana |
| dia 2 do mês, 12:30 UTC | `atto-campina-validar --avisar`, a [validação](validacao.md) dos instrumentos |
| sempre | o painel em `http://localhost:8501`, só para a própria máquina |

Com `--proposta`, a rotina usa o esquema da [proposta para o grupo](decisoes_do_grupo.md), com as marcas de qualidade e a correção do tempo morto. Só ligue depois que o grupo aprovar. A rotina refaz com o esquema novo os últimos 10 dias; para os mais antigos, rode uma vez `atto-campina --de 2022-12-01 --ate 2026-12-22 --proposta`, com as datas que quiser.

Rodar de novo atualiza o pacote e o agendamento, sem mexer nos dados. No fim, ele roda o `atto-campina --verificar`, que confere a máquina: versão do Python e dos pacotes, espaço em disco, relógio contra o do servidor, FTP, e-mail, agendamento, a última rodada e a última auditoria.

Sem o instalador, `pip install "geracao-netcdf[painel] @ git+https://github.com/Nacpa17/geracao-netcdf-agentes"` traz os mesmos comandos:

```bash
atto-campina --ontem --avisar                         # a rotina diária
atto-campina --de 2024-01-01 --ate 2024-01-31         # um período
atto-campina --semana 2026-W50                        # relatório de uma semana, em PDF
atto-campina --aplicar-decisoes                       # põe agora, nos arquivos, o que as pessoas aceitaram
atto-campina --rastrear netcdf_atto/rd80/arquivo.nc   # de onde veio este NetCDF
atto-campina --verificar                              # a máquina está pronta?
atto-campina-validar --ontem --avisar                 # o segundo agente audita os arquivos novos
atto-campina-validar --saida netcdf_atto              # e compara os três aparelhos entre si
atto-campina-painel --saida netcdf_atto               # painel no navegador
```

## Rodar no GitHub, sem máquina própria

O arquivo [`implantacao/github.yml`](../implantacao/github.yml) faz o GitHub rodar os dois agentes todo dia, às 8h07 de Brasília, e guardar o resultado. Para usar:

1. Crie um repositório **privado**. Os dados são do grupo, e quem tem acesso ao repositório vê tudo.
2. Ponha o arquivo em `.github/workflows/rotina.yml`.
3. Em **Actions, rotina, Run workflow**, rode uma vez. As datas são opcionais: servem para começar de um dia antigo ou refazer um período.

Não precisa de senha nem de configuração. Cada rodada chama um comando só, que também serve em qualquer máquina:

```bash
atto-campina-rotina --avisar github --pagina README.md
atto-campina-rotina --de 2026-12-01 --ate 2026-12-23      # gera e audita também estes dias
```

| O que | Como fica |
|---|---|
| Os dois agentes | um processo depois do outro, como no instalador. O segundo baixa o bruto de novo e roda mesmo que o primeiro falhe |
| Relatório da semana e validação do mês | quando a semana ou o mês fecha. Se o GitHub pula um dia, saem no seguinte |
| Os arquivos | `netcdf_atto/`, com NetCDFs, figuras e relatórios, e `dados_atto/`, com os brutos de que eles saíram: 23 dias dos três aparelhos deram 26 MB, uns 14 MB no git |
| A página do repositório | a situação do dia, os últimos 14 dias de cada aparelho, o parecer do segundo agente e os links |
| Os avisos | comentários na issue "Avisos da rotina", com as mesmas regras do e-mail. O GitHub manda cada um por e-mail ao dono do repositório |
| Falha do programa | a rodada fica vermelha em Actions, e o GitHub avisa. Alerta no dado não deixa a rodada vermelha: vai para a issue |
| O programa | a versão que estiver neste repositório no dia. Quando ela muda, os últimos 10 dias são refeitos |

Quem clona o repositório tem tudo no computador: `atto-campina-painel`, rodado dentro da pasta, abre o painel, e `atto-campina --rastrear` refaz qualquer arquivo a partir do bruto.

A primeira rodada, com 23 dias dos três aparelhos, levou 6 minutos, e as de todo dia levam cerca de 1. A conta grátis do GitHub inclui [12 dólares por mês](https://docs.github.com/en/billing/reference/product-usage-included) de uso em repositórios privados, uns 2.000 minutos, e a rotina gasta menos de 1 dólar.

## Como o dado chega ao FTP

O horário da rotina e o que é ou não é problema dependem disto, medido no FTP em dezembro de 2026:

| Aparelho | Quando chega (UTC) | O que chega |
|---|---|---|
| RD-80 | uma vez por dia, por volta das 09:33 | todos os arquivos (um a cada 24 minutos) com o dado até as 08:00 daquele dia |
| Estação | uma vez por dia, por volta das 10:18 | o arquivo do dia anterior, inteiro |
| Parsivel² | a cada poucas semanas | um bloco `Parsivel/Parsivel2_ATTO_Campina_AAAAMMDD.gz` com vários dias. A pasta com um arquivo por dia (`Curadoria_Parsivel/`) parou em 26/08/2026 |

Então, às 11:00 UTC, o dia anterior do RD-80 e da estação está completo, e o do Parsivel² ainda vai demorar. Até a versão 1.8.0, o horário sugerido era 01:30 UTC, e um dia que só não tinha chegado contava como problema: em 21/12/2026, a rotina daria 4 alertas, nenhum de verdade, e deixaria o RD-80 daquele dia em 33% para sempre.

## A rotina diária

O `atto-campina --ontem --avisar` faz, para cada aparelho:

1. **Coleta:** baixa do FTP só o que ainda não tem, num espelho das pastas do servidor (`dados_atto/`), com até 4 conexões e 4 tentativas por arquivo. Anota no `manifesto.jsonl` a URL, a data no servidor, o tamanho e o SHA-256 de cada bruto. Se o servidor não responde, usa o que já está no espelho e avisa.
2. **Escolhe os dias:** ontem e os anteriores que ainda não estão completos (10 dias por padrão, `--recuperar`). Se a máquina ficou desligada, ele volta até o último dia com dado, no máximo 120. O `estado.json` guarda o livro dos dias; um dia só é refeito se os brutos mudaram, ou se mudou o que as pessoas decidiram sobre ele. Neste caso vale para qualquer época, e o dia antigo volta sem virar alerta.
3. **Gera o NetCDF diário** no padrão ARM, com o SHA-256 dos brutos no atributo `input_sha256`. Um NetCDF que o validador reprova não substitui o bom: vai para `<aparelho>/reprovados/`.
4. **Confere o próprio trabalho** (tabela abaixo), sem modelo de linguagem. Não é a auditoria: essa é do segundo agente.
5. **Faz as figuras** do dia, do período e dos últimos dias.
6. **Avisa por e-mail**, com `--avisar`: uma vez por ocorrência.

A saída fica em `netcdf_atto/`: os NetCDFs por aparelho, `figuras/`, `relatorios/`, `conferencia.json`, `CONFERENCIA.md` (alertas primeiro, depois o que ainda está por chegar), `estado.json` e `logs/`. Códigos de saída: 0 sem alertas, 1 com alertas, 2 erro na chamada. Uma trava impede duas rodadas ao mesmo tempo na mesma pasta.

Quinze minutos depois, `atto-campina-validar --ontem --avisar` audita o que ficou pronto: baixa o bruto de novo, refaz todas as variáveis com código próprio e dá o parecer de cada arquivo ([`validacao.md`](validacao.md)). São dois processos separados, e o segundo roda mesmo que o primeiro falhe.

O que o gerador confere no próprio trabalho:

| Conferência | Como | Nível quando falha |
|---|---|---|
| Cobertura do dia | minutos com dado | "ainda por chegar" enquanto o resto pode vir no próximo lote; depois, alerta sem nenhum dado e aviso abaixo de 90% |
| Dado chegando | data do último registro no FTP | alerta com mais de 30 h (RD-80), 40 h (estação) ou 40 dias (Parsivel²) |
| Coerência do Parsivel² | intensidade e refletividade calculadas do espectro bruto contra as do próprio aparelho; soma do espectro contra o número de partículas | alerta se não bate na maioria dos minutos (leitura errada); aviso para minutos isolados (partícula que o aparelho descartou, telegrama corrompido) |
| Coerência do RD-80 | chuva das contagens contra a coluna RI do aparelho | alerta |
| Ruído persistente do RD-80 | 10 ou mais gotas por minuto só na menor classe, por 2 horas ou mais, sem chuva | aviso (algo encostado no cone, ou vibração perto dele) |
| Contas entre as colunas (aparelhos por ficha) | somas, produtos e relógios que têm de fechar, como a massa do MAAP | alerta, dizendo em quantas linhas fechou |
| Relógio do aparelho (aparelhos por ficha) | o horário do aparelho contra o do computador que grava | aviso, com a diferença |
| Padrão eletrônico do RD-80 | minutos com as contagens que ele grava quando a energia do sítio oscila, sem chover (achado pela [validação](validacao.md)) | aviso; alerta com 3 minutos ou mais no dia |
| Faixas válidas (estação) | valores fora de [valid_min, valid_max]; o mesmo valor o dia inteiro | alerta acima de 5% (unidade ou coluna trocada); aviso para picos e sensor travado |
| Relógios | a chuva de cada aparelho contra a do RD-80, minuto a minuto, dia a dia | alerta, dizendo a defasagem |
| Chuva do dia | um aparelho com menos de 30% da chuva que os outros viram | aviso (entupido, parado?) |
| Chuva perdida | um aparelho que não viu a chuva em 3 ou mais dias chuvosos, inclusive o último | alerta (entupido ou desconectado) |
| Registro longo do Parsivel² | um registro de mais de 10 minutos: ele ficou sem mandar dado e continuou medindo | aviso, com a chuva do intervalo, que não entra no total do dia |
| Estado do Parsivel² | status do sensor, tensão, número de série | alerta (aparelho trocado, laser danificado) ou aviso |
| NetCDF | validador do esquema e do padrão ARM 1.3 | alerta se reprovado |

A regra dos relógios foi calibrada com janeiro de 2024: uma defasagem de 1 minuto, posta de propósito, é vista em 20 dos 23 dias de chuva, e nenhum dia certo dá alerta falso.

**Queda de energia.** O arquivo que o logger estava escrevendo fica pela metade: a última linha cortada ou o fim cheio de bytes nulos. Em 07/03/2024, os três aparelhos pararam por umas 5 horas, e o `RD-20240306-180700.txt` do FTP ficou com 86 bytes nulos no fim, o que derrubava a leitura do dia. Desde a 1.9.0, só a linha estragada fica de fora.

## Aviso por e-mail

A configuração fica fora do repositório, em `~/.config/atto-campina/email.json` (o instalador deixa um modelo):

```json
{
  "servidor": "smtp.gmail.com", "porta": 587, "seguranca": "starttls",
  "usuario": "conta.do.robo@gmail.com",
  "de": "ATTO-Campina <conta.do.robo@gmail.com>",
  "para": ["professor@exemplo.br"],
  "senha_env": "ATTO_SMTP_SENHA"
}
```

A senha vem da variável de ambiente `ATTO_SMTP_SENHA` (no Gmail, uma "senha de app"), num arquivo que só o dono lê (`~/.config/atto-campina/senha.env`); o programa recusa uma configuração com a senha dentro. `atto-campina --testar-email` manda um e-mail de teste.

O e-mail é **por ocorrência**, não por dia: um problema novo é avisado uma vez, com o relatório; se continua, um lembrete por semana; quando acaba, um "voltou ao normal". Um aparelho parado por um mês dá 6 e-mails, e não 30. O relatório da semana vai em anexo, na segunda-feira.

## Relatório da semana

`atto-campina --semana` faz um PDF de duas páginas da última semana completa (segunda a domingo; `--semana 2026-W50` para outra): a chuva dos três aparelhos no mesmo gráfico, a tabela de chuva e cobertura por dia, o acumulado, a distribuição das gotas, a estação e os alertas da semana. O relatório semanal do grupo (`Relatorio/` no FTP) tem só a chuva do RD-80 e o vapor d'água do GNSS, e dá o Parsivel² como quebrado nos relatórios de 2026; os blocos brutos têm dado dele desde 14/04/2026.

Na semana 50 de 2026 (7 a 13/12), os picos do RD-80 são os mesmos do gráfico do grupo (97,3 mm/h em 07/12, às 13:15 UTC). A chuva da semana foi de 66,7 mm no RD-80 e 75,1 mm na estação; no Parsivel², 4,5 mm minuto a minuto, porque ele ficou sem comunicação das 04:08 às 18:54 UTC de 07/12, bem na chuva mais forte. Ele continuou medindo: o primeiro telegrama depois traz a chuva do intervalo, 59,0 mm, contra 61,6 mm do RD-80 nas mesmas horas.

## Validação

Todo dia 2, o `atto-campina-validar` compara os três aparelhos entre si, evento por evento, aponta qual errou quando eles discordam e diz em que meses cada um serve. O relatório vai por e-mail, com as recomendações que esperam a decisão de uma pessoa. Para o grupo decidir, `--folha decisoes.xlsx` grava uma planilha, e `--importar-folha` registra as respostas ([como usar](folha_de_decisoes.md)). O que ele aponta aparece também ao lado do número no chat, no painel e no relatório da semana. O que uma pessoa aceita vira uma marca de qualidade no NetCDF, só nos minutos aceitos ([detalhes](validacao.md#o-que-foi-aceito-entra-no-arquivo)). Tudo em [`validacao.md`](validacao.md).

O teste do próprio validador, com chuva que ninguém viu, vai de janeiro a maio de 2027. As previsões já estão escritas: [`teste_de_2027.md`](teste_de_2027.md).

## Do NetCDF ao bruto

`atto-campina --rastrear arquivo.nc` lê o SHA-256 gravado no NetCDF, acha cada bruto no espelho, confere o conteúdo, mostra a URL e a data no servidor e **gera o NetCDF de novo** dos mesmos brutos, comparando variável por variável. Nos três aparelhos, com dado real, sai idêntico.

## Aparelhos

### RD-80 (JOSS)

O mesmo plug-in da comparação com o RD80-Processing do grupo. No FTP há um arquivo para cada 24 minutos (em 2024, um por dia). O que o logger estava escrevendo quando a energia caiu fica como `.txt`, e não `.trf`, e também é lido.

**Chuva que não caiu.** Quando a energia do sítio oscila, o RD-80 grava minutos com sempre as mesmas contagens, que somam cerca de 0,5 mm cada um. O NetCDF guarda o que o aparelho gravou, e o chat, o painel e o relatório da semana dizem quanto da chuva do período é desse tipo: de dezembro de 2022 a dezembro de 2026 são 458,5 mm em 46 dias. Com `--proposta`, o próprio arquivo marca esses minutos no `qc`, e também o ruído e o botão de teste.

### Parsivel²: lido do telegrama

O logger grava o telegrama do Parsivel² com um campo por linha (`01:0000.597`, `07:25.939`...; o espectro bruto vem no campo 93, com 1024 valores). O leitor está em [`aparelhos/parsivel2/telegrama.py`](../geracao_netcdf/aparelhos/parsivel2/telegrama.py), e a física é a do ingest da ARM, conferida antes com arquivos `sgpldE13.b1`. O que foi conferido no dado real:

- **Ordem do espectro:** os valores vêm como [velocidade][tamanho]. Nessa ordem, a velocidade média de cada classe de tamanho segue a curva de queda; e a soma do espectro é o número de partículas que o aparelho contou.
- **Relógio:** a chuva de 20/01/2024 aparece no Parsivel² exatamente 1 minuto depois do RD-80 (correlação 0,999). O relógio está em UTC, e o horário do telegrama marca o **fim** do minuto.
- **Coerência:** a intensidade calculada do espectro dá 0,976 vez a do aparelho; a refletividade fica 0,56 dB abaixo.
- **NetCDF:** 46 variáveis no modelo do `ld.b1` da ARM, nota 100 no esquema e no padrão ARM 1.3.
- **Blocos brutos:** desde agosto de 2026, o dado só chega em blocos de vários dias (`Parsivel/*.gz`, mais de 200 MB descompactados). O bloco é lido aos pedaços e dividido por dia, com um inventário. No dia 25/08/2026, que existe dos dois jeitos, o dia tirado do bloco é igual ao arquivo diário do grupo nos 1440 minutos.
- **Aparelho trocado:** o número de série é 390637 até julho de 2024 e 452948 desde abril de 2026. O NetCDF grava o do dia, e a conferência avisa quando muda. **O segundo quase não vê gotas menores que 0,5 mm:** conta cerca de um quarto das que o primeiro contava, desde o primeiro mês. O total de chuva quase não muda; o número de partículas e o começo de N(D), sim ([`validacao.md`](validacao.md)).

### Estação meteorológica: criada por fichas

Arquivos TOA5 diários do logger Campbell CR800 (`EstacaoMet/` no FTP): temperatura, umidade, pressão, vento e chuva do pluviômetro de báscula, a cada minuto. O aparelho [`aparelhos/met_campina/`](../geracao_netcdf/aparelhos/met_campina/) não tem código próprio, só duas fichas:

- `ficha_leitura.json`: como o arquivo está escrito (TOA5; `TIMESTAMP` marca o fim do minuto, em UTC);
- `ficha_fisica.json`: de que coluna sai cada variável no padrão ARM, com a unidade de origem e a de destino (por exemplo, pressão em mbar → kPa), a operação ("valor" ou "taxa": mm por minuto → mm/h) e a faixa válida.

O esquema do NetCDF é gerado da ficha da física (`fisica_ficha.esquema`), com tempo, posição e `qc_*` no padrão ARM 1.3: nota 100. O relógio foi conferido pela chuva: o pluviômetro registra 1 minuto depois do RD-80, o tempo de encher a báscula, e não 4 horas, como seria em hora local.

### Picarro, MAAP, campo elétrico, GNSS, ceilômetro e radar de chuva

Fora da rotina por padrão: `atto-campina --aparelhos picarro`. Os quatro primeiros são descritos só por fichas; os dois últimos medem perfis e têm código próprio. O que cada um mostrou, e o que falta para entrarem na rotina, está em [`outros_aparelhos.md`](outros_aparelhos.md).

## Aparelho novo pelo agente

```bash
aparelho-novo --nome met_x --entrada DADOS_*.dat --saida novo_met \
    --descricao "estação Campbell; relógio em UTC" --registrados netcdf_atto \
    [--sitio -2.18,-59.02,60] [--nomes "data, hora, BC (ng/m3), vazao (L/min)"] \
    [--llm openai:qwen2.5-coder:7b@http://localhost:11434/v1]
```

Você dá o arquivo e uma ou duas frases. O programa acha sozinho o que o arquivo e os números dizem, pergunta o que não dá para saber, escreve o que supôs e, se o arquivo não é uma série no tempo, recusa e diz por quê. O modelo, se houver um, só lê a sua descrição: ele não vê os dados nem escreve ficha.

1. **Onde está a tabela:** o separador, a linha dos nomes (às vezes duas ou três), a das unidades, o que é cabeçalho e o que é lixo no meio. Lê vírgula decimal, unidade dentro da célula ("23.4 °C") e o TOA5 da Campbell, mesmo regravado pelo Excel.
2. **O horário:** entre todas as leituras possíveis, fica a que faz o relógio andar em todos os arquivos. Assim se decide entre 03/05 e 05/03, e entre a hora 13 e o 00:13. O fuso sai de onde houver prova: uma coluna em UTC, uma sigla, os segundos desde 1970, o cabeçalho ou o sol, se o aparelho mede radiação. Quem diz "hora de Nova York" e tem um registrador que não segue o horário de verão recebe a hora certa, porque o arquivo mostra.
3. **O que é cada coluna:** o nome (em seis línguas) e a unidade dizem a medida, com o nome da ARM. O que só parece uma medida fica de fora do nome dela: temperatura do solo ou de dentro da caixa não é a do ar, e potência não é radiação. Colunas com unidade e sem nome conhecido entram com o nome e a unidade do arquivo.
4. **O que só os números dizem:** se a chuva é acumulada ou a do intervalo, se a pressão está em hPa ou em polegadas, se a temperatura está em °F (o ponto de orvalho tem de fechar com ela e com a umidade), quais 9999 são falta de medição e se o horário marca o começo ou o fim da linha.
5. **Conferência:** faixas físicas, o sol contra o relógio, a pressão contra a altitude, o validador ARM e, com `--registrados` (a pasta da rotina diária), o relógio contra o RD-80.
6. **Aprovado:** o relatório começa pelas perguntas (uma palavra que ele não conhece, uma unidade que ninguém disse) e pelo que ficou suposto, e o NetCDF leva o mesmo no atributo `assumptions`. Responda na descrição e rode de novo. O aparelho fica em `<saida>/aparelho/<nome>/`, com fichas, esquema, constantes e `__init__.py`. Copiado para `geracao_netcdf/aparelhos/`, ele vira um aparelho registrado.

**O que ele recusa.** Perfis e sondagens, espectros, aparelhos que se movem, arquivos binários, linhas de vários sensores misturados, um valor por dia e tabelas sem a data e a hora. Também recusa o que falta dizer: a hora é local, mas de onde; quantos milímetros vale cada basculada; quais são as colunas de um arquivo sem nomes (`--nomes`, ou a lista na descrição).

**Quanto ele acerta em aparelhos que nunca viu** foi medido cinco vezes, sempre com a resposta escrita antes ([`benchmarks/ineditos/`](../benchmarks/ineditos/README.md)). Em arquivos sorteados, ele acerta sozinho cerca de um em cada quatro (11 de 45), e em outro tanto entrega alguma coisa errada. Antes de usar um NetCDF de aparelho novo, confira:

- as perguntas e as suposições no alto do `RELATORIO.md`;
- três ou quatro linhas do NetCDF contra o arquivo: o horário, o valor e a unidade de cada medida;
- os nomes: se a temperatura do ar é mesmo a do ar, e a chuva é a do intervalo.

**O aparelho novo é mesmo novo?** Com `--registrados`, cada medida é comparada, minuto a minuto, com as dos aparelhos que já existem. Dois sensores no mesmo lugar nunca dão os mesmos valores todo minuto; se dão, é um sensor só. Foi assim com o pluviômetro da `Curadoria_Pluviometro/` do FTP: o agente leu os arquivos na 1ª tentativa, sem modelo, e avisou que a coluna `chuva_mm` é a chuva da estação em 100% dos minutos com chuva de 5 a 9/11/2026. Ele não virou outro aparelho, porque não serviria para conferir a estação. O pluviômetro isolado de verdade (`Pluviometro/pluv_*.csv`) parou em 02/12/2022.

O limite: a ficha da física cobre conversões, contas entre colunas, médias de 1 minuto com o tempo de assentar depois de uma troca de entrada, e a ligação entre uma variável e as entradas de que ela depende. Um aparelho com física própria, como um disdrômetro novo, ainda precisa da física escrita e conferida contra valores de referência (exemplos do manual, arquivos da ARM), como foi feito com o RD-80 e o Parsivel².

## Figuras

- **Por dia** (`figuras/dia_AAAAMMDD.png`): a intensidade de chuva dos três aparelhos, a distribuição das gotas no tempo do Parsivel² e do RD-80, temperatura, umidade, pressão e vento.
- **Do período** (`figuras/periodo_*.png` e `ultimos_dias.png`): chuva por dia em cada aparelho, chuva acumulada e o diagrama de velocidade × tamanho das gotas do Parsivel², com a curva de Atlas et al. (1973).

As cores (RD-80 azul, Parsivel² laranja, estação verde) foram conferidas para daltonismo, e cada grandeza tem o próprio painel, sem dois eixos no mesmo gráfico.

## Painel com chat

`atto-campina-painel --saida netcdf_atto` abre no navegador, só para a própria máquina. Com `--rede`, ele atende o laboratório inteiro; como não tem senha, qualquer pessoa da rede pode então ver os dados e registrar decisões. `--porta` troca a 8501.

- **Situação:** o último dia de cada aparelho, os alertas e o que ainda está por chegar.
- **Abas:** as figuras; a disponibilidade, um calendário com quanto de cada dia tem dado; os relatórios da semana; a validação, onde se aceita ou recusa cada recomendação, uma a uma ou pela planilha; a tabela diária com os NetCDFs para baixar; a auditoria do segundo agente, com o que o gerador conferiu logo abaixo; e o chat.

O chat responde a partir da tabela diária, da auditoria e da validação, e diz quando a resposta não está nos dados:

- **Sem modelo:** chuva, temperatura ou cobertura num dia, numa semana, num mês ou entre duas datas; o dia mais chuvoso; os alertas; o dia mais recente; se um aparelho serve num mês ("posso usar o pluviômetro em janeiro de 2024?").
- **Com modelo:** qualquer pergunta. As somas e as médias do período são feitas em Python e entregues prontas ao modelo, que só as conta: um modelo pequeno erra conta. Sem GPU, use um modelo pequeno pelo Ollama (`--llm openai:qwen2.5:3b@http://localhost:11434/v1`) ou um modelo por API. Se o modelo não responde, vale a resposta calculada.

## Treino do modelo (SDumont2nd)

1. **Dados:** `python -m geracao_netcdf.treino --n 3000 --correcoes 0.35` gera formatos **aleatórios** de arquivo do RD-80 (separador, inclusive espaços, decimal, aspas, linhas antes e depois dos nomes, arquivo sem nomes, data e hora, fuso, início ou fim do minuto, codificação), cada um com a ficha certa, sabida por construção. Cada exemplo é o mesmo pedido que o agente faz ao modelo; 35% deles trazem antes uma ficha errada e o retorno da conferência, como na 2ª tentativa. A ficha certa só entra se, aplicada pelo leitor, devolver exatamente a tabela que gerou o arquivo. Os formatos da avaliação ficam fora: os 7 do benchmark, os 6 novos e os 5 inéditos.
2. **Ajuste:** [`scripts/treinar_lora.py`](../scripts/treinar_lora.py) ajusta um Qwen2.5-Coder com LoRA, com a perda só na última resposta (a ficha certa), e grava o modelo fundido. Foi testado de ponta a ponta num modelo minúsculo e aleatório, em CPU. O de verdade precisa de GPU.
3. **No SDumont2nd:** `bash sdumont/preparar.sh ambiente` (agora com o `peft`) e depois `bash sdumont/preparar.sh treino`. O job gera os dados, ajusta o 7B (ou o modelo de `MODELO=...`) e roda o benchmark da ficha com o modelo ajustado nos 18 formatos, com e sem pontos de controle, ao lado do modelo base e do da rodada anterior.
4. **Sem GPU depois:** converta o modelo fundido para GGUF com o llama.cpp (`convert_hf_to_gguf.py --outtype q8_0`, passos em [`sdumont/windows/COMPRIMIR.txt`](../sdumont/windows/COMPRIMIR.txt)) e sirva pelo Ollama com o `Modelfile` de [`sdumont/windows`](../sdumont/windows/). O agente o usa como `openai:<nome>@http://localhost:11434/v1`.

Resultado de 09/12/2026: o 7B treinado acertou 7/7 no benchmark e 4/6 nos formatos novos, tudo na 1ª tentativa e sem entregar NetCDF errado, com ou sem pontos de controle. É o nível do 14B, com metade do tamanho; o 32B segue melhor nos formatos novos (5/6). O job inteiro levou 45 minutos numa H100. Só na CPU, sem GPU, o resultado foi o mesmo, com cerca de 1 minuto por arquivo (16 threads de um processador de servidor). Comprimido em Q8_0 (8,1 GB) e servido pelo Ollama num PC com Windows, também (16/12/2026): uns 4 minutos por formato só no processador (i5-12400F) e 10 s numa RTX 4070. A ficha é feita uma vez por formato novo, e a conversão dos arquivos não passa pelo modelo. Detalhes e próximos passos em [`docs/ficha.md`](ficha.md).

## Resultados

- **Janeiro de 2024**, RD-80 e Parsivel²: 62 NetCDFs aprovados; coerência com o próprio aparelho nos 23 dias de chuva; os relógios batem (correlação 0,993). Com a estação: em 13 dos 16 dias em que os dois disdrômetros mediram mais de 1 mm, o pluviômetro dela registrou nada ou quase nada. A [validação](validacao.md) mostrou depois que ele ficou entupido até junho de 2025.
- **23/11 a 21/12/2026**, os três aparelhos: em 21/12, a rotina antiga daria 4 alertas falsos; a nova não dá nenhum. No dia seguinte, quando o lote chegou, o RD-80 de 21/12 passou de 480 para 1440 minutos sozinho. A primeira rodada processa 24 dias em cerca de 1 minuto; as seguintes levam de 6 a 17 s, e só refazem o que mudou.
- **06 a 08/03/2024**, com a queda de energia do dia 7: os 9 NetCDFs aprovados, com 75 a 79% do dia 7 nos três aparelhos.

## O que ainda depende do grupo

- **E-mail:** a conta que vai mandar os e-mails e o endereço do professor.
- **Máquina:** o computador Linux do grupo que vai rodar o `instalar.sh`. Até lá, a rotina roda [no GitHub](#rodar-no-github-sem-máquina-própria).
- **Pluviômetro da estação:** as datas de limpeza e de troca. Pelo dado, ele ficou entupido de 22/12/2023 a 17/06/2025 e está bom desde então ([`validacao.md`](validacao.md)).
- **Energia do sítio:** as quedas de setembro de 2023, em que o RD-80 marcou 367 mm que não caíram.
- **Modelo na máquina (opcional):** `ollama pull qwen2.5-coder:7b` (4,7 GB, sem treino e sem placa de vídeo) para o segundo leitor da descrição de um formato novo. Sem ele, o agente segue só com as regras; a rotina diária não usa modelo.
- **Outros aparelhos do FTP:** o Picarro, o MAAP, o campo elétrico, o GNSS, o ceilômetro e o radar de chuva já têm NetCDF, e o grupo decide quais entram na rotina ([`outros_aparelhos.md`](outros_aparelhos.md)). O radar de chuva parou em 2020. O pluviômetro da `Curadoria_Pluviometro/` já é o da estação.
- **As decisões:** as 18 recomendações da validação e os pontos do arquivo NetCDF, na [folha de decisões](folha_de_decisoes.md).
- **O Parsivel² novo:** conferir por que ele quase não registra gotas menores que 0,5 mm.
- **O caderno de campo de 2027:** anotar limpezas, testes, defeitos e quedas de energia de janeiro a maio, e só mostrar em junho ([`teste_de_2027.md`](teste_de_2027.md)).
