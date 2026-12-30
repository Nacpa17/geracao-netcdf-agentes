# Histórico de versões

O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/), e as versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [1.20.0] - 2026-12-30

**Aparelhos que o agente nunca viu.** O `aparelho-novo` foi testado em 68 arquivos que ninguém tinha dado a ele, em cinco rodadas, sempre com a resposta escrita e gravada no repositório antes de rodar. Num arquivo qualquer, sorteado, ele acerta sozinho cerca de um em cada quatro (11 de 45), e consertar o que cada rodada mostrou não mudou isso ([`benchmarks/ineditos`](benchmarks/ineditos/README.md)). Por isso agora ele pergunta em vez de supor, e quem usa tem de conferir o alto do relatório.

### Adicionado

- O agente acha sozinho a tabela, a linha dos nomes e a das unidades, o relógio e o que é cada coluna, em português, inglês, espanhol, francês, alemão e italiano (`reconhecer.py`). Antes dependia do TOA5 da Campbell ou de um modelo escrevendo a ficha.
- **Perguntas no lugar de suposições.** Uma palavra que ele não conhece no nome da coluna, uma unidade que nem o arquivo nem os números dizem ou um vento que é zero o dia todo viram uma pergunta no alto do relatório, e a medida fica com o nome do arquivo ou de fora. Quem responde na descrição e roda de novo recebe o resto.
- O que ainda se supõe (o fuso, o começo ou o fim do intervalo, °C numa temperatura plausível, o lugar) vem logo abaixo e vai no NetCDF, no atributo `assumptions`.
- O que só os números dizem: chuva acumulada ou do intervalo, °F pelo ponto de orvalho, hPa ou polegadas de mercúrio, 9999 como falta de medição, o começo ou o fim do intervalo, e o fuso pelo sol, por uma coluna em UTC ou por um registrador que não segue o horário de verão.
- A data lida é conferida algarismo por algarismo contra a linha, e uma coluna de hora que não entrou na leitura nunca é esquecida.
- Recusa com o motivo: perfil, espectro, aparelho que se move, sonda que desce na água, linhas de lugares diferentes, arquivo binário, um valor por dia, só a hora sem a data, hora local sem dizer de onde, e o sol desmentindo o lugar suposto.
- `--sitio lat,lon,alt`, para as contas com o sol e com a pressão, e `--nomes`, para o arquivo que não traz os nomes das colunas. Um registrador de basculadas, uma linha por evento, vira chuva por minuto.
- O modelo, se houver, só lê a descrição, em duas perguntas curtas que o programa confere: os nomes das colunas e o horário. Ele não vê os dados nem escreve ficha.
- `scripts/avaliar_ineditos.py` e `scripts/sortear_ineditos.py`: o teste às cegas e o sorteio dos arquivos no GitHub. No PC, [`13-aparelhos-ineditos-no-pc.cmd`](sdumont/windows/13-aparelhos-ineditos-no-pc.cmd) mostra o que o modelo muda.

### Corrigido

- Vale para todos os leitores: uma linha só com separadores é uma linha vazia; "1,035.5" é um número com separador de milhar; um separador a mais no fim de umas linhas não as tira do arquivo; e uma linha de resumo no fim da tabela ("Average,24.1,80") não é uma medida.
- A grade do dia pode começar fora da hora cheia: um aparelho que grava sempre aos 50 minutos ficava na hora seguinte.
- As descrições entendem a hora de um país, de um estado ou de uma cidade fora do Brasil ("hora local da Alemanha").
- "Hora final: 23:59" no cabeçalho diz quando o arquivo acaba. Era lido como se cada horário marcasse o fim do intervalo.

## [1.19.0] - 2026-12-24

**A rotina sem máquina própria.** O GitHub roda os dois agentes todo dia e guarda os arquivos num repositório privado.

### Adicionado

- `atto-campina-rotina`: numa chamada, o primeiro agente, o segundo e, na vez deles, o relatório da semana e a validação do mês. Cada um é um processo à parte, e o segundo roda mesmo que o primeiro falhe. Uma semana ou um mês que ficou sem relatório é feito na rodada seguinte.
- `--pagina README.md`: uma página com a situação de hoje, a chuva e a cobertura dos últimos 14 dias em cada aparelho, o parecer do segundo agente e os links para tudo.
- `implantacao/github.yml`: o arquivo que põe isso para rodar todo dia, às 8h07 de Brasília, sem senha nem configuração ([`docs/atto.md`](docs/atto.md#rodar-no-github-sem-máquina-própria)).
- Avisos sem conta de e-mail: com `--avisar github`, cada um vira um comentário numa issue, e o GitHub manda o e-mail. As regras são as mesmas, um aviso por ocorrência.

### Corrigido

- Na figura do período, a chuva acumulada de um aparelho seguia reta nos dias que ainda não tinham chegado, como se fossem secos. Agora a linha para no último dia com dado.

## [1.18.1] - 2026-12-24

### Corrigido

- **Alarme falso no radar de chuva.** A conta que confere o diâmetro das gotas não somava a altitude configurada no aparelho, e acusava coluna trocada em 8 dos 19 dias, de 2018 a janeiro de 2020. Com a soma, ela fecha em 100% das linhas em todos. Os valores do NetCDF já estavam certos.
- Quando a tabela de diâmetros muda no meio do dia (13 e 14/09/2018), o NetCDF guarda a que durou mais. Antes guardava a primeira, que no dia 13 valeu por um minuto.

### Adicionado

- `configured_altitude` no NetCDF do radar de chuva, que o segundo agente também confere: a altitude do aparelho foi de 0 a 730 m, e a do sítio é 59 m.
- De onde vêm as coordenadas do ceilômetro: são as das torres do ATTO, a 4 km do sítio ([`docs/outros_aparelhos.md`](docs/outros_aparelhos.md#ceilômetro)).

## [1.18.0] - 2026-12-24

**O ceilômetro e o radar de chuva, pelos dois agentes.** São os primeiros aparelhos que medem perfis, um valor por altura.

### Adicionado

- `atto-campina --aparelhos ceilometro`: o NetCDF do Lufft CHM 15k no padrão do projeto, a cada 15 s, com a base das nuvens, as camadas de aerossol, o perfil do sinal e o estado do aparelho. Junta as duas cópias do dia, separa "sem nuvem" de "sem avaliação" e traz a altura do perfil corrigida da inclinação de 25 graus.
- `atto-campina --aparelhos mrr`: o radar de chuva METEK MRR-2, minuto a minuto em 31 alturas, com o espectro de gotas. O `qc` marca o ruído do receptor, a interferência e os dias em que o radar não estava medindo.
- O segundo agente audita os dois com leitores próprios (`validacao/perfis.py`). O NetCDF do ceilômetro é lido byte a byte, sem a biblioteca do gerador, e comparado com o telegrama em texto do mesmo aparelho. No radar, a chuva, a água e a refletividade são refeitas do número de gotas.
- Os dois na figura do dia, com altura por hora.
- `clock_offset` no ceilômetro: o relógio dele esteve 36 h atrasado de 11/09 a 31/10/2021.
- Aviso de manutenção: detector sem resfriamento, janela suja, laser com desgaste, radar parado, interferência.
- Seção `ftp` das constantes: `nome` pode valer para o caminho inteiro, quando o ano está só na pasta.
- `scripts/energia_do_sitio.py`: a falsa chuva do RD-80 contra duas testemunhas que não entraram no ajuste do validador, as notas semanais do grupo e o ceilômetro. A de um minuto acompanha as quedas do gerador. A longa, 94% do total, acontece com o sítio ligado, o que aponta para a alimentação dos disdrômetros e da estação ([`docs/validacao.md`](docs/validacao.md#duas-testemunhas-de-fora)).

### Corrigido

- O validador reprovava um arquivo em que mais de 5% dos registros começam depois da metade do próprio passo, mesmo dentro dele. Acontece quando o relógio do aparelho salta.
- Um dia antigo pela metade, de um aparelho fora da rotina, aparecia como "o resto ainda não chegou ao FTP".

## [1.17.1] - 2026-12-24

### Corrigido

- A figura do dia falhava quando se pedia só o Picarro, o MAAP, o campo elétrico ou o GNSS, e a rodada terminava com um aviso de `KeyError`. Agora eles têm quadro na figura, com os valores marcados no `qc` em cinza. A figura junta todos os aparelhos que têm arquivo no dia, mesmo os que não foram pedidos na rodada.

## [1.17.0] - 2026-12-24

**O segundo agente audita os sete aparelhos.** O Picarro, o MAAP, o medidor de campo elétrico e o GNSS tinham NetCDF desde a 1.14, mas só o próprio gerador os conferia.

### Adicionado

- O auditor lê os quatro com leitores próprios e refaz todas as variáveis: 33 do Picarro (médias, desvios e marcas de cada minuto a partir das 86 mil linhas do dia), 14 do MAAP, 19 do campo elétrico e 24 do GNSS. Também refaz, com os valores do NetCDF, as contas que têm de fechar entre as colunas.
- `atto-campina-validar --aparelhos`: audita só os pedidos, e deles cobra também os dias sem NetCDF. Sem a opção, os quatro só são auditados onde há arquivo, de qualquer data.
- O auditor confere o número de série do logger da estação e do campo elétrico.
- Ficha de leitura: `"serie": "toa5"` tira o modelo e o número de série do logger do cabeçalho da Campbell.
- MAAP: atributo global `clock_offset`, com a diferença do dia entre o relógio do aparelho e o do computador.

### Corrigido

- **O MAAP com a bomba parada gravava zero de carbono negro, e o arquivo o trazia como bom**: 310 registros, quase todos de 30/11 e 01/12/2026. Agora a concentração e a massa dependem da vazão (`depende_de`) e ganham uma marca. Do mesmo jeito, os gases do Picarro dependem da pressão e da temperatura da cavidade, e o campo elétrico, da corrente de fuga.
- **Um arquivo só com lixo reprovava o dia inteiro.** No MAAP, eram 253 registros de 01 e 02/12/2026.
- **Um arquivo do campo elétrico pode cobrir vários dias**, e a rotina só olhava as primeiras 24 horas dele: 15 a 18/09/2023 nunca seriam gerados.
- O número de série do logger do campo elétrico era fixo, e os arquivos de 2023 e 2024 são de outro logger. O da estação também passou a sair do arquivo bruto; em quatro anos, é o mesmo.
- `sampling_interval` dizia "1 minute" no MAAP (5 minutos) e no GNSS (10 minutos), e o Picarro não dizia que traz médias.
- `docs/outros_aparelhos.md` dizia que os 3.819 horários repetidos do GNSS tinham o mesmo valor. Não têm: são duas soluções diferentes, de 18/09 a 17/10/2023, e o grupo precisa dizer qual vale.

## [1.16.0] - 2026-12-24

**O que uma pessoa decide entra no arquivo, e o que se espera de 2027 fica escrito antes.** Até a 1.15, uma recomendação aceita ficava só anotada ao lado do número. E o validador só tinha sido testado com dados já vistos ou defeitos inventados.

### Adicionado

- A recomendação aceita vira um bit de qualidade no NetCDF, só nos minutos aceitos e sem mudar valor nenhum. O atributo global `quality_decisions` diz qual foi a decisão, de quem e quando. Vale na estação e no Parsivel² (bits 4 e 5); no RD-80, só com o esquema da proposta (item Q5 novo, bits 8 e 9).
- A rotina diária refaz sozinha os dias em que a decisão mudou, de qualquer época, sem alerta de problema antigo. `atto-campina --aplicar-decisoes` faz isso na hora. Uma recusa posterior tira a marca.
- O segundo agente confere as marcas com código próprio: minuto a mais ou a menos, bit errado, variável esquecida, nome trocado, marca que ninguém aceitou. Os dias antigos voltam a ser auditados quando a decisão muda.
- O teste de 2027: 17 previsões com faixas, o protocolo 1.8 congelado, um modelo de caderno de campo e o comando `atto-campina-validar --teste-2027`. Tudo em `docs/teste_de_2027.md`; as faixas saem de `scripts/previsoes_2027.py`.
- Protocolo 1.8: os espectros são comparados de 0,5 mm para cima, e não de 0,375, e cada Parsivel² aparece à parte.

### Mudado

- Cada recomendação diz os minutos exatos de que fala (`trechos`), e a decisão os guarda. Se o problema continua, a parte nova não herda a resposta: a recomendação volta a esperar, dizendo o que já foi respondido e até quando. Antes, uma decisão valia para qualquer trecho que se sobrepusesse.
- As recomendações gravadas por versões anteriores não dizem os minutos. Para decidir sobre o padrão eletrônico ou as basculadas, é preciso rodar o `atto-campina-validar` de novo.

### Corrigido

- **As gotas pequenas do RD-80 estavam comparadas com dois Parsivel² diferentes como se fossem um.** O segundo, em uso desde abril de 2026, conta cerca de um quarto das gotas de 0,375 a 0,5 mm que o primeiro contava. De 0,5 mm para cima os dois concordam, e as parcelas passam de 93%, 90%, 50% e 8% para 82%, 78%, 51% e 11% (chuva de 0,5, 2,5, 10 e 50 mm/h para cima). A conclusão sobre o tempo morto é a mesma, e os eventos, os suspeitos e as recomendações também.
- `docs/decisoes_do_grupo.md` dizia que a correção do tempo morto passava muito do ponto na chuva moderada (2,6 vezes na menor classe). Parte disso era o mesmo engano: no conjunto de 0,5 a 1 mm, ela leva o RD-80 a 92%, 106% e 101% do Parsivel² até 50 mm/h. Na classe de 0,5 a 0,625 mm ela ainda passa, com 1,5 vez.
- O auditor só entendia o esquema do RD-80 com todos os itens da proposta ou com nenhum. Agora segue o que o arquivo diz de si, item por item.

## [1.15.1] - 2026-12-24

### Corrigido

- A auditoria de dias antigos do RD-80 acusava "minutos com dado no arquivo e não no bruto". No servidor, 1.612 arquivos `.trf` têm ao lado uma cópia parcial `.txt`, do tempo em que ainda estavam sendo gravados, e o auditor pegava a cópia. Agora vale o `.trf`. A auditoria dos quatro anos não muda: a lista de arquivos de cada dia, no servidor e na cópia usada, é a mesma nos 1.483 dias dos três aparelhos, e 88 arquivos sorteados, auditados direto do servidor, conferem.
- No Windows, nenhum dos dois agentes achava os NetCDFs numa pasta com acento, como `C:\Users\João`.
- `docs/validacao.md` diz que o registro que fecha uma falha longa do Parsivel² com zero não prova tempo seco, e quanto do RD-80 de setembro de 2023 é chuva falsa.

## [1.15.0] - 2026-12-24

**Um agente faz, e o outro audita.** Até a 1.14.0, a conferência de todo dia era do próprio agente que gera os arquivos, e o segundo só entrava uma vez por mês, numa amostra. Agora a auditoria diária é do segundo, sem influência do primeiro.

### Adicionado

- `atto-campina-validar --ontem` e `--auditar`: o segundo agente baixa o bruto do servidor, refaz todas as variáveis de cada arquivo com código próprio (26 do RD-80, 46 do Parsivel², 21 da estação) e grava o parecer antes de abrir as anotações do gerador. Mostra onde os dois discordam e compara a chuva dos três nos últimos 30 dias. E-mail só quando algo não fecha.
- O instalador agenda a auditoria às 11:15 UTC, noutro processo, que espera o primeiro acabar e roda mesmo que ele falhe.
- A auditoria aparece no painel (aba Auditoria e aviso no topo), no relatório da semana, no chat e no `atto-campina --verificar`.
- Protocolo 1.7: zeros do RD-80 por 30 horas ou mais, com o resto do sítio sem dado, são falta de dado, e não seca.
- Testes que tentam influenciar o auditor (anotações do gerador trocadas por mentiras, cópia do bruto estragada) e 25 tipos de erro postos no arquivo e no gerador, todos achados.

### Mudado

- O que o gerador confere no próprio trabalho passou a se chamar conferência: `CONFERENCIA.md` e `conferencia.json` no lugar de `AUDITORIA.md` e `auditoria.json`, que agora são do segundo agente e ficam em `validacao/`. O módulo `auditoria.py` virou `autoconferencia.py`.

### Corrigido

- A validação de quatro anos deixava de fora 621 minutos do Parsivel², de 16/07/2024. Com eles, são 469 eventos medidos pelos três instrumentos, e não 467. As razões e os pareceres não mudam.
- O texto de `time_bounds` da estação, do Picarro, do MAAP, do campo elétrico e do GNSS falava do telegrama do Parsivel².
- A documentação dizia que ligar a `--proposta` refaz todos os dias. A rotina refaz os últimos 10; os mais antigos precisam de uma rodada com `--de` e `--ate`.

## [1.14.0] - 2026-12-24

As melhorias que a validação pediu: marcas de qualidade e correção do tempo morto no RD-80, um validador que acerta mais, quatro aparelhos novos e uma planilha para o grupo decidir. O que muda o arquivo do grupo fica pronto e **desligado**: sem `--proposta`, os NetCDFs são os mesmos da 1.13.0.

### Adicionado

- RD-80, só com o esquema da proposta (`--proposta`, `ATTO_PROPOSTA=sim` ou `instalar.sh --proposta`): bits de `qc` para o botão de teste, o ruído na menor classe e o padrão de falha de energia, e as contagens e a chuva corrigidas do tempo morto em duas variáveis à parte. `scripts/esquema_rd80_proposta_arm.py --itens` monta o esquema só com os itens aprovados.
- Medida da correção do tempo morto em quatro anos (`scripts/avaliar_tempo_morto.py`, `benchmarks/results/tempo_morto_2026-12-23/`): o RD-80 passa de 0,87 para 0,97 do pluviômetro.
- O chat, o painel e o relatório da semana dizem quanto da chuva do RD-80 é o padrão de falha de energia. A auditoria avisa quando o ruído dura 2 horas ou mais.
- Picarro, MAAP, medidor de campo elétrico e GNSS, descritos só por fichas e fora da rotina por padrão (`--aparelhos`). Detalhes em `docs/outros_aparelhos.md`.
- Ficha da física: contas que têm de fechar entre as colunas (`conferencias`), médias por estado com tempo de assentar (`agregar`), variável que depende de outras entradas (`depende_de`), alertas próprios e o lugar do aparelho no servidor (`ftp`).
- Ficha de leitura: conserto de linhas (`limpar`) e diferença entre o relógio do aparelho e o do computador.
- O agente de aparelho novo acha o relógio num arquivo sem nomes e procura relações entre as colunas.
- `atto-campina-validar --folha` e `--importar-folha`, e os mesmos dois botões no painel: uma planilha com as recomendações e os pontos do arquivo NetCDF. Só entra no registro a linha com resposta e nome. Detalhes em `docs/folha_de_decisoes.md`.

### Mudado

- Protocolo 1.6 do validador: o que acusa um instrumento é sair da razão de costume com os outros; a prova no próprio dado vale também quando a maioria não decide; a água que escorre entre pancadas; quem foi condenado no mês não serve de referência. Com defeitos postos de propósito, o instrumento certo foi de 84% para 94% dos eventos, e a causa, de 80% para 91%. Nada mudou nos dados reais.
- **O painel atende só a própria máquina.** `atto-campina-painel --rede` abre para o laboratório, como era antes, e `--porta` troca a porta.
- `openpyxl` entrou nas dependências.

### Corrigido

- `docs/validacao.md` dizia que as gotas pequenas perdidas quase não mudam o total. Mudam: são 11% da chuva do RD-80.
- O agente de aparelho novo reconhecia medidas por pedaços de palavra: "leakage_cur" e "CavityPressure" viravam umidade. Agora compara palavras inteiras, e deixa de fora as leituras internas do aparelho.
- Uma primeira linha estragada dava a largura da tabela inteira na detecção.

## [1.13.0] - 2026-12-23

O segundo agente: o validador. Compara o RD-80, o Parsivel² e o pluviômetro da estação evento por evento, segundo o protocolo do manual do grupo, descobre qual errou e por quê, e recomenda; quem decide é uma pessoa. Detalhes em `docs/validacao.md`.

### Adicionado

- `atto-campina-validar` e o pacote `geracao_netcdf/validacao/`: protocolo com os critérios e o porquê (`protocolo.json`), conferência com o bruto por leitores próprios, relógios, eventos de chuva, pares, teste do fabricante, espectros, vento, marcações, investigação de cada divergência, parecer por mês e relatório em PDF. Um teste impede que ele importe o código que gera o dado.
- Decisões registradas com nome, data e motivo, pela linha de comando ou pela aba "Validação" do painel. O chat e o relatório da semana mostram a ressalva ao lado do número.
- `python -m geracao_netcdf.validacao.defeitos`: põe defeitos conhecidos em dado real e mede quantos o validador acha.
- Auditoria diária: o padrão que o RD-80 grava quando a energia do sítio oscila, e o registro do Parsivel² que cobre horas sem comunicação, com a chuva do intervalo. Os dois foram achados pela validação.
- O instalador agenda a validação todo dia 2.
- Resultados de dezembro de 2022 a dezembro de 2026 em `benchmarks/results/` (hoje `validacao_2026-12-24/`), e o item Q4 em `docs/decisoes_do_grupo.md`.

### Mudado

- Períodos com mais de 45 dias leem o Parsivel² primeiro dos blocos compactados, e só depois da curadoria.

### Corrigido

- Parsivel²: os dias com chuva acima de 99,999 mm/h eram reprovados e ficavam sem NetCDF (22 dias entre 2022 e 2026). O limite agora é o do aparelho, 1200 mm/h. **Para refazer esses dias:** `atto-campina --de ... --ate ... --refazer`.
- Um valor fora da faixa que o próprio `qc` já marca não reprova mais o NetCDF: valores impossíveis do anemômetro tiravam o dia inteiro da estação (69 dias), e os de neve, 2 dias do Parsivel².
- Um intervalo curto do Parsivel², gravado quando ele acerta o relógio, tomava o lugar do minuto seguinte (14 dias). Um telegrama de 0 s, do aparelho que acabou de ligar, virava um minuto seco.
- Parsivel²: o centro da última classe de tamanho é 24,5 mm, e não 24,0.

## [1.12.0] - 2026-12-23

O Qwen2.5-Coder-7B sem treino vira o segundo leitor da descrição: 18/18 nos formatos conhecidos, com e sem pontos de controle, sem placa de vídeo. Tudo o que só ele lê sai com um pedido de conferência. Detalhes em `docs/ficha.md`, "O 7B sem treino como segundo leitor".

### Adicionado

- Conferência do que o modelo cita: o trecho, além de estar na descrição, não pode falar do relógio de outro aparelho, de como era antes, do cabeçalho, do que se quer na saída, do fim do dia ou do início da chuva, nem vir depois de uma negação. Cada conferência nasceu de um erro do 7B.
- Aviso em tudo o que só o modelo leu, com o trecho.
- Regras da descrição: conta com uma cidade ("uma hora à frente de Manaus", "ao meio-dia de Manaus o arquivo marca 16:00"), conversão já feita ("já somei 4 horas"), metadados ("tz=UTC; stamp=end; date=DMY"), data de exemplo ("02/05/2024 é 5 de fevereiro"), "4 da manhã", pergunta respondida ("Em UTC? Não: hora de Brasília") e mais estados e cidades.
- Quatro provas novas de descrições, com 167 frases, 13 delas da documentação de outras redes: `benchmarks/geracao/descricoes.json` tem agora 399. Resultados em `benchmarks/results/descricoes_7b_2026-12-23/`.
- `12-ler-descricoes-no-pc.cmd` mede o Qwen2.5-Coder 7B sem treino do Ollama ao lado do `ficha-7b`.

### Mudado

- Na resposta do modelo, o trecho vem antes do valor.
- O que passou na primeira resposta do modelo vale, mesmo que a segunda, ao corrigir outro item, desista dele.
- O job da 3ª rodada pula o treino se as regras e o 7B sem treino já bastam (`TREINAR=sim` treina assim mesmo). O treino grava em disco o melhor ponto de cada validação.

### Corrigido

- Regras da descrição: "o técnico acha que está em UTC, mas não garante" e "se piden en UTC, pero el archivo está en hora de Leticia" eram lidos como UTC; "o produto final sai em UTC, no início do minuto", como início do minuto no arquivo; "vieram em hora de Brasília, mas já somaram 3 horas", como Brasília.
- Num aparelho novo, "o pluviômetro grava em UTC" não era lido: as regras tomavam o pluviômetro por outro aparelho.
- "America/Belém", com acento, era recusado, e o modelo desistia da resposta certa.

## [1.11.0] - 2026-12-23

O modelo de linguagem deixa de receber a ficha: só lê a descrição e mostra onde ela diz cada coisa. Detalhes em `docs/ficha.md`, "Quem lê a descrição".

### Adicionado

- `pergunta.py`: a pergunta curta. O modelo responde o fuso, o início ou fim do intervalo e a ordem da data, com o trecho da descrição que os diz; o programa confere o trecho e compara com o que as regras leram. O relatório ganha "Lido na descrição e no cabeçalho".
- 3ª rodada de treino pronta para o SDumont2nd (`sdumont/treino.srm`): perguntas curtas, formatos de campo com gabarito conferido e validação em frases e formatos que o treino não vê, para parar no melhor ponto. O job mede antes se o 7B sem treino já basta.
- `scripts/avaliar_descricoes.py --llm`: o que um modelo lê nas 232 descrições da prova, sozinho e junto com as regras. No Windows, o atalho `12-ler-descricoes-no-pc.cmd` faz isso com o Ollama.
- O pedido da ficha inteira, agora o último recurso, mostra as linhas numeradas como a ficha as conta.
- `scripts/avaliar_campo.py --secos`: só dias sem chuva. Resultados em `benchmarks/results/campo_2026-12-23_v1.11.0/`.

### Mudado

- A ficha inteira só vai para o modelo quando nem os detectores nem a correção pela física acham uma leitura que passe na conferência.
- O cabeçalho do arquivo é lido com as mesmas regras da descrição. Se os dois discordam, vale a descrição, com aviso.

### Corrigido

- Qualquer "UTC" num comentário do arquivo valia como relógio em UTC, sem aviso, mesmo em `# time zone: UTC-4`; qualquer "start" ou "início" valia como início do intervalo.
- Data ISO sem fuso (`2024-12-15 13:53:00`) contava como UTC certo; agora fica anotado que o arquivo não diz.
- Dias sem chuva: o número da linha, o do registro, a duração e o acumulado podiam passar por taxa e contagens; a coluna da data ou da hora sem nome deslocava os outros nomes; e colunas achadas sem a física agora viram aviso, não só nota.
- Em janeiro, a data em partes com o mês antes do dia ("1, 9, 2019") podia sair como 1º de setembro, mesmo com a descrição dizendo a ordem.
- Regras da descrição: "tire 4 horas do UTC" (o contrário de "tire 4 horas para ter UTC"), "faltam 5 horas para alcançar o UTC", "a reunião foi às 10:00, hora de Manaus" e "Tudo bem?", que parecia dúvida.

## [1.10.0] - 2026-12-23

O agente lê os arquivos reais de RD-80 de outras estações: 31 de 31 dos servidores públicos do CPTEC e da NOAA, registro por registro, sem modelo (a versão 1.9.0 acertava 6). Detalhes em `docs/ficha.md`.

### Adicionado

- `tempo.py`: data e hora em até 7 colunas, número de série de planilha ou do MATLAB, "início-fim" do intervalo, data no nome do arquivo ou no cabeçalho, mês escrito em português, inglês ou espanhol, 24:00. A leitura certa é a que faz o relógio andar em todos os arquivos.
- Duração do intervalo descoberta no arquivo (`integracao_s`): 30 s, 2 min, 5 min.
- Dado cru do RD-80, um código por gota (`aparelhos/rd80/gotas.py`), com a tabela de canais do fabricante; igual ao que o CPTEC publica em 317 de 317 minutos de Alcântara.
- Arquivos `.gz` lidos direto, inclusive os cortados no meio.
- Nomes das colunas dentro de um comentário, com espaço dentro, repetidos, vazios ou um a menos que as colunas. Sem chuva, as contagens saem pelos nomes, com aviso.
- Regras da descrição que fazem contas ("4 horas atrás do UTC", "some 3 horas para ter UTC"), conhecem mais cidades, separam o que se quer na saída e o relógio de outro aparelho do que o arquivo tem, e entendem exemplos ("10:01 é a chuva entre 10:00 e 10:01"). Em 232 frases, leem 241 de 284 informações sem errar nenhuma (a versão 1.9.0 lia 153 e errava 21).
- `descricoes_treino.py`: descrições sorteadas, com armadilhas, em português, inglês e espanhol, para o próximo treino do modelo e para testar as regras.
- Quando recusa, o agente diz o que faltou e o que mandar.
- `scripts/testar_estacoes_reais.py`, `scripts/avaliar_campo.py` e `scripts/avaliar_descricoes.py`, com os resultados em `benchmarks/results/campo_2026-12-23/`.
- Resultado da 2ª rodada de treino (`benchmarks/results/sdumont_treino_2026-12-20/`): 14/18 com o modelo sozinho, contra 15/18 da 1ª; nos formatos inéditos, 2 de 5. O modelo em uso continua o `ficha-7b`. Análise em `docs/ficha.md`.
- `scripts/refazer_respostas.py`: refaz sem GPU as respostas gravadas no SDumont, com o modelo sozinho e com o agente completo.

### Mudado

- O modelo recebe a ficha já conferida e corrigida, com o que as regras leram na descrição.
- Sem pontos de controle, o que a descrição diz de um jeito só vale mais que a leitura do modelo, com aviso. Com isso, os modelos gravados no SDumont acertam todos os formatos também sem pontos de controle.
- A virada da meia-noite, ou de um arquivo para o outro, decide entre dia e mês; com o ano na frente não há mais o aviso de dúvida.
- Validador: um intervalo que começa até meio passo depois do minuto nominal é aviso, não erro.
- `3-baixar-resultados.cmd`: não atualiza o código do SDumont com job na fila ou rodando, e traz o estado dos jobs junto dos logs.

### Corrigido

- `-Inf` virava contagem de gotas.
- "É preciso somar 4 horas para ter UTC" era lido como UTC.
- Uma descrição com "dd/mm" trocava o mês pelo dia numa data `aaaa-mm-dd`.
- Uma ficha com o dia trocado com o mês passava na conferência quando o arquivo cruzava a meia-noite.

## [1.9.0] - 2026-12-22

A rotina diária do ATTO-Campina pronta para rodar sozinha numa máquina Linux, e a ficha que se corrige pela física, sem modelo. Detalhes em `docs/atto.md` e `docs/ficha.md`.

### Adicionado

- Rotina diária (`atto-campina --ontem`): volta aos dias anteriores até eles se completarem, com o livro dos dias em `estado.json`; só refaz o que mudou; uma trava contra duas rodadas ao mesmo tempo; `logs/`; `--recuperar`, `--refazer`.
- Parsivel² pelos blocos brutos do FTP (`Parsivel/*.gz`), divididos por dia: os arquivos diários do grupo pararam em 26/08/2026.
- Coleta com 4 conexões, novas tentativas, conferência do tamanho e do que mudou no servidor; sem rede, usa o espelho.
- E-mail por ocorrência: avisa uma vez, lembra uma vez por semana e diz quando voltou ao normal.
- Relatório da semana em PDF (`atto-campina --semana`), com os três aparelhos.
- `atto-campina --rastrear arquivo.nc`: do NetCDF ao bruto e à URL, conferindo os SHA-256 e gerando o NetCDF de novo.
- `atto-campina --verificar`: Python, pacotes, disco, relógio, FTP, e-mail, agendamento e última rodada.
- Instalador para Linux (`implantacao/instalar.sh`): sem root e sem GPU, com systemd ou cron.
- Painel com a disponibilidade dos dados, os relatórios da semana e o que está por chegar; chat que responde sobre períodos, com as contas feitas em Python.
- Auditoria: alerta quando um aparelho deixa de ver a chuva em 3 ou mais dias chuvosos (como o pluviômetro da estação em janeiro de 2024), "ainda por chegar", último dado no FTP com o limite de cada aparelho.
- Correção da ficha pela física (`geracao_netcdf/reparo.py`): a leitura que falha é refeita a partir do arquivo; só serve a divisão cuja chuva bate com o RI do aparelho. `--sem-reparo` desliga.
- O fuso, o início/fim do intervalo e a ordem da data lidos na descrição por regras, sem modelo (`geracao_netcdf/descricao.py`); com modelo, um aviso quando a ficha dele diz outra coisa.
- Campo `ausentes` na ficha (códigos como -9999), preenchido pelos detectores.
- `bench --agente-completo`: mede o agente como ele roda no comando `novo`. Sem a opção, o benchmark continua medindo o modelo sozinho.
- `scripts/avaliar_reparo.py`: a correção em formatos aleatórios, com ou sem estragos de campo. Resultado em `benchmarks/results/reparo_2026-12-22/`.
- `aparelho-novo --registrados`: confere o relógio contra o RD-80 e avisa quando o "aparelho novo" é um sensor já registrado (o caso do pluviômetro da `Curadoria_Pluviometro/`, que é o da estação).
- `ruff` nas dependências de desenvolvimento e no CI, com o `shellcheck` do instalador.

### Mudado

- Um dia incompleto cujo resto ainda pode chegar é "ainda por chegar", e não alerta.
- O relógio de cada aparelho é conferido dia a dia, com a regra calibrada em janeiro de 2024 (1 minuto de defasagem é visto em 20 dos 23 dias de chuva, sem alarme falso).
- NetCDF reprovado vai para `<aparelho>/reprovados/`, sem substituir o bom.
- Cores das figuras conferidas para daltonismo; cada grandeza da estação no próprio painel.
- Anti-repetição do agente do plug-in: o mesmo erro com outro código também conta, e a temperatura sobe para 1,0 se a repetição continua.
- Dia e mês trocados: os pontos de controle, a descrição e as datas no futuro decidem; se nada decide, o relatório avisa.
- Modelo fora do ar não derruba o `novo` nem o `aparelho-novo`: valem as fichas dos detectores, com aviso.

### Corrigido

- O leitor do RD-80 caía com o arquivo que a queda de energia deixou com bytes nulos no fim (`RD-20240306-180700.txt`, no FTP). A linha cortada também não derruba mais o dia.
- Uma ficha sem a coluna RI, com as contagens deslocadas de uma coluna, passava com um simples aviso; agora é reprovada, dizendo quais são as certas.
- Arquivo vazio, só com o cabeçalho, com o cabeçalho repetido no meio, com BOM ou em UTF-16 não reprova mais os outros.
- Separador dentro de aspas nos nomes das colunas.
- A hora que se repete no fim do horário de verão é resolvida pela ordem dos registros.
- Sem rede, a coleta esquecia os arquivos `.txt` do RD-80.
- O painel não abria quando rodado da pasta do repositório.

## [1.8.0] - 2026-12-20

A 2ª rodada de treino do modelo da ficha, pronta para o SDumont2nd: retorno que mostra o arquivo, mais variedade no gerador, exemplos de correção e cinco formatos inéditos para a avaliação. Também o 7B treinado no Ollama de um PC, com o mesmo resultado do SDumont. Detalhes em `docs/ficha.md`.

### Adicionado

- Exemplos de correção no treino (`python -m geracao_netcdf.treino --correcoes 0.35`): uma ficha com um erro comum, o retorno que a conferência daria a ela e a ficha certa, como na 2ª tentativa do agente; a perda fica só na ficha certa.
- Gerador de treino com colunas alinhadas com espaços, arquivo sem linha de nomes, linhas de identificação antes dos nomes, linhas de unidades e de processamento depois deles, aspas, colunas a mais e segundos desde 1970.
- Cinco formatos inéditos (`geracao_netcdf/sintetico_ineditos.py`, `--conjunto ineditos`, fichas certas em `benchmarks/geracao/fichas_ineditos/`), cada um com algo que o gerador nunca faz; os testes conferem isso.
- `conferencia.conferir_leitura`: as etapas que não gravam NetCDF (leitura, prévia e coerência), usadas também pelo gerador de treino.
- Job da 2ª rodada (`sdumont/treino.srm`, `RODADA=r2`): modelo em `modelos/ficha-7b-r2`, avaliado nos 18 formatos ao lado do 7B base, do `ficha-7b` da 1ª rodada e do 14B nos inéditos.
- Teste do 7B treinado sem GPU (`sdumont/cpu.srm`, `bash sdumont/preparar.sh cpu`, `7-testar-sem-gpu.cmd`): a avaliação nos 13 formatos com o modelo só na CPU, com o que se instala com pip. Resultado de 09/12 (`benchmarks/results/sdumont_cpu_2026-12-09/`): 7/7 e 4/6, igual à GPU, com cerca de 1 minuto por arquivo em 16 threads.
- Kit para levar o 7B treinado ao Ollama: os passos da conversão para GGUF (Q8_0) com o llama.cpp, rodados à mão no SDumont2nd (`COMPRIMIR.txt`, `8-terminal-sdumont.cmd`), e o `9-modelo-no-ollama.cmd`, que baixa o arquivo e cria o `ficha-7b` e o `ficha-7b-cpu` com os `Modelfile-*` (formato ChatML do Qwen2.5, conferido contra o template do tokenizer).
- Teste no PC com o Ollama (`10-testar-no-pc.cmd`, `testar_no_pc.py`): os 13 formatos no Windows, comparados formato a formato com o SDumont, num ambiente Python próprio (`pc\.venv`). O `11-testar-na-placa-de-video.cmd` faz o mesmo com o `ficha-7b` na placa de vídeo, sem digitar a opção 2. Resultado de 16/12 (`benchmarks/results/pc_ollama_2026-12-16/`): 7/7 e 4/6, igual ao SDumont, só no processador de um PC comum (uns 4 minutos por formato) e numa RTX 4070 (uns 10 s); 14 e 13 das 17 respostas idênticas às do SDumont.
- As 17 respostas do 7B treinado no SDumont (`benchmarks/geracao/respostas_ficha-7b/`), iguais na GPU e na CPU, e o `tests/test_respostas_do_7b.py`, que as refaz sem o modelo e espera 7/7 e 4/6.
- CI também no Windows, com Python 3.14: passa, inclusive as respostas gravadas, com o pandas 3.

### Mudado

- Retorno da conferência na leitura: com cabeçalho e dados de tamanhos diferentes, as primeiras linhas numeradas (com o número de campos de cada uma) e a 1ª linha de dados campo a campo; com uma coluna que falta, o valor de cada coluna na 1ª linha de dados.
- `scripts/treinar_lora.py`: `--max-len` 6144 por padrão (os exemplos de correção chegam a uns 5 mil tokens).
- `comparar`: o modelo treinado leva o nome da pasta dele (`ficha-7b-r2`), não `fundido`.
- `Modelfile-*`: penalidade de repetição 1.1 sobre a conversa inteira, como o `transformers` fez no SDumont com o `generation_config.json` do Qwen2.5-Coder (o padrão do Ollama olha só os últimos 64 tokens).

### Corrigido

- `status_sdumont.py`: a pasta de resultados sai com `/` também quando o script roda no Windows (só o teste rodava lá).

## [1.7.1] - 2026-12-09

O treino do modelo da ficha rodou no SDumont2nd: o 7B treinado chega ao nível do 14B. Detalhes em `docs/ficha.md`.

### Adicionado

- Resultado do treino (`benchmarks/results/sdumont_treino_2026-12-09/`): o 7B ajustado com LoRA acerta 7/7 no benchmark e 4/6 nos formatos novos, tudo na 1ª tentativa e sem entregar NetCDF errado, com ou sem pontos de controle (o 7B sem treino: 6/7 e 3/6, e um NetCDF errado entregue sem pontos de controle).
- Atalho `6-rodar-treino.cmd` no kit do Windows; o painel e o `preparar.sh resultados` acompanham o treino.

### Corrigido

- SDumont2nd: os jobs do treino rodavam com o Python do anaconda, sem o ambiente. O job herdava do nó de login o `CONDA_PREFIX` do ambiente já ativado, e com ele o conda do nó só "reativava", sem pôr o ambiente na frente do PATH. O `sdumont/ambiente.sh` apaga esse estado num job e garante o Python do ambiente; o `preparar.sh treino` submete sem o conda ativado.
- `pd.Timedelta(minutes=...)` e afins viraram `pd.Timedelta(n, unit=...)`: com o numpy 2.5 e o pandas 2.3 do SDumont2nd, a forma com palavra-chave avisa que vai deixar de funcionar (milhares de linhas no log do treino).
- Kit do Windows: cada atalho pede a senha uma vez só e para com um aviso se ela for recusada (5 senhas erradas bloqueiam a conta).

## [1.7.0] - 2026-12-03

O resto do agente do ATTO-Campina pedido na reunião de 03/12: aviso por e-mail, figuras, painel com chat, a estação meteorológica, aparelho novo pelo agente e o treino do modelo. Detalhes em `docs/atto.md`.

### Adicionado

- Aviso por e-mail (`geracao_netcdf/aviso.py`, `atto-campina --avisar` e `--testar-email`): manda os alertas novos com o relatório; a configuração fica fora do repositório e a senha só numa variável de ambiente; o mesmo alerta não volta em menos de 24 h.
- Figuras (`geracao_netcdf/figuras.py`): por dia (chuva dos aparelhos, distribuição de gotas no tempo, temperatura, umidade, pressão, vento) e do período (chuva por dia e acumulada, velocidade x tamanho das gotas do Parsivel² com a curva de Atlas).
- Painel com chat (`atto-campina-painel`, extra `[painel]`): situação de cada aparelho, alertas, figuras, tabela diária, NetCDFs para baixar e um chat que responde da tabela e da auditoria, sem modelo ou com modelo em CPU (Ollama) ou por API.
- Ficha da física (`geracao_netcdf/fisica_ficha.py`): aparelho de física simples descrito por um JSON (coluna, unidade de origem e de destino, operação, faixa válida), com o esquema ARM 1.3 gerado da ficha.
- Estação meteorológica do ATTO (`aparelhos/met_campina/`), só com as duas fichas: NetCDF com nota 100; relógio conferido pela chuva do RD-80.
- Aparelho novo pelo agente (`aparelho-novo`): propõe as fichas de leitura e da física (TOA5 reconhecido pelo cabeçalho), o modelo opcional as confere contra a descrição, e a conferência aprova ou devolve; aprovado, grava o aparelho pronto para registrar.
- Auditoria: faixas válidas, sensor travado, chuva do dia de um aparelho contra os outros e relógio de qualquer aparelho contra o RD-80, com a tolerância do pluviômetro de báscula.
- Treino (`geracao_netcdf/treino.py`, `scripts/treinar_lora.py`, `sdumont/treino.srm`, `preparar.sh treino`): formatos aleatórios com a ficha certa por construção, LoRA com a perda só na resposta, e avaliação nos 13 formatos do benchmark, que ficam fora do treino.

## [1.6.0] - 2026-12-03

Primeira etapa do agente autônomo do ATTO-Campina pedido na reunião de 03/12: buscar o dado bruto, gerar o NetCDF, auditar e avisar. Detalhes em `docs/atto.md`.

### Adicionado

- `atto-campina` (`python -m geracao_netcdf.atto`): para cada aparelho e dia, baixa do FTP do LFA/USP o que falta, gera o NetCDF e audita; `--ontem` confere também se o dado continua chegando. Grava `auditoria.json` e `AUDITORIA.md` e sai com código 1 quando há alerta. Não usa GPU nem modelo.
- `geracao_netcdf/coleta.py`: espelho do FTP com manifesto (URL, data no servidor, tamanho, SHA-256); um arquivo já baixado não é baixado de novo.
- `geracao_netcdf/auditoria.py`: cobertura do dia, coerência com o que o próprio aparelho calcula (Parsivel²: intensidade, refletividade e número de partículas; RD-80: RI), status do sensor, número de série, validador, relógio de um aparelho contra o outro, dado que parou de chegar.
- Parsivel² como aparelho registrado: leitor do telegrama do logger do ATTO (`aparelhos/parsivel2/telegrama.py`) e plug-in com a física da ARM. Ordem do espectro, fuso (UTC) e marca do horário (fim do minuto) conferidos com o dado real e com o RD-80 do mesmo sítio. Esquema no padrão ARM 1.3 (nota 100): `time_bounds`, redação 1.3 dos qc_*, NETCDF4_CLASSIC, número de série lido do telegrama.
- No núcleo: o plug-in pode devolver atributos globais do dia (`globais`), como o número de série.

### Resultados

- Janeiro de 2024: 62 NetCDFs (RD-80 e Parsivel²), todos aprovados; coerência com o próprio aparelho nos 23 dias de chuva; relógios dos dois aparelhos batem (correlação 0,993).
- O Parsivel² foi trocado entre 2024 (série 390637) e 2026 (452948).
- Em 03/12/2026 o RD-80 estava sem arquivo novo no FTP desde as 08:00 UTC: o primeiro alerta de verdade.

## [1.5.0] - 2026-12-03

Remodelagem: o modelo deixa de escrever código. Para um formato de arquivo novo, ele confere a **ficha de leitura** (JSON) proposta pelos detectores; um leitor genérico e a física já validada fazem o resto, e uma conferência em camadas decide se o NetCDF pode ser entregue. Detalhes e resultados em `docs/ficha.md`.

### Adicionado

- `python -m geracao_netcdf.novo`: dar o aparelho (arquivos, descrição e, de preferência, pontos de controle) e receber os NetCDFs, a ficha aprovada e um `RELATORIO.md`. Reprovado, nenhum NetCDF é entregue e o relatório diz como corrigir; com `--ficha`, uma ficha aprovada é usada de novo, sem modelo. Recusa com mensagem clara um aparelho sem física validada.
- `geracao_netcdf/ficha.py`: a ficha (separador, decimal, cabeçalho, colunas de data e hora, formato, fuso, início ou fim do intervalo, colunas do aparelho) e o leitor genérico, que devolve a tabela canônica com o tempo em UTC. Uma ficha inválida volta com todos os problemas de uma vez.
- `geracao_netcdf/deteccao.py`: detectores que propõem a ficha e anotam o que o arquivo não diz (fuso, início ou fim).
- `geracao_netcdf/conferencia.py`: prévia da tabela, coerência física (no RD-80, a chuva calculada das contagens contra a coluna RI do aparelho), validador e pontos de controle. Um deslocamento de horas inteiras nos pontos de controle vira fuso, e um de um intervalo troca início por fim, sem modelo.
- `geracao_netcdf/agente_ficha.py`: o modelo recebe a ficha proposta, as notas dos detectores, a descrição e uma amostra, e responde só com a ficha em JSON; cada falha volta com o que corrigir.
- Modos `ficha` e `ficha_sem_modelo` no benchmark, e `--conjunto novos`: 6 formatos escritos depois dos detectores, que foram congelados antes de vê-los (TOA5 do Campbell, colunas por espaços sem cabeçalho, época Unix, Latin-1 com acentos, hora de Manaus no fim do intervalo, data americana na hora de Brasília). As fichas certas dos 13 formatos estão em `benchmarks/geracao/fichas*/`.
- Grade da ficha no SDumont2nd (`sdumont/ficha.srm`, `bash sdumont/preparar.sh ficha`, atalho `5-rodar-ficha.cmd`); o painel acompanha a grade mais recente, da comparação ou da ficha.

### Resultados

- Só os detectores, 7 formatos do benchmark: 7/7 com pontos de controle; 6/7 sem.
- Só os detectores, 6 formatos novos: 3/6 com pontos de controle, e os 3 restantes reprovados (nenhum entregue errado); 1/6 sem.
- Com a ficha certa: 7/7 e 6/6, com e sem pontos de controle. A ficha basta; o que falta nos formatos novos é o que se pede ao modelo.

## [1.4.0] - 2026-12-03

### Adicionado

- Kit para Windows em `sdumont/windows/`: atalhos `.cmd` para preparar, acompanhar e baixar os resultados pelo SSH do Windows, e um painel local em Streamlit que acompanha preparação, teste e rodadas (estado no Slurm, motivo de espera, formatos concluídos, acertos e logs). O painel só lê, guarda a senha só na memória, não repete uma senha recusada e confere a chave do servidor.
- Resultados da grade no SDumont2nd em `benchmarks/results/sdumont_2026-12-02/` (resumos, comparação, logs, tentativas do agente e classificação dos erros) e a análise em `docs/comparacao_modelos.md`.
- `scripts/classificar_erros.py`: classifica as tentativas que falharam pelo erro devolvido ao modelo e marca as que vêm de APIs removidas no pandas 3.
- `bash sdumont/preparar.sh reenviar <job> <tarefas>`: cancela só as tarefas indicadas e as submete de novo com memória explícita, na mesma pasta de resultados.

### Alterado

- O contrato do plug-in mostrado ao modelo pede que o módulo importe tudo o mais que usar e, se copiar algo de um exemplo, copie junto os imports. Na grade de 02/12, 17 das 35 primeiras tentativas com exemplo copiaram `factorial(6) / pi` do exemplo sem o `from math import factorial, pi` e quebraram com `NameError`: o cabeçalho do contrato parecia a lista completa de imports.
- O ambiente do SDumont2nd fixa o pandas 2 (`pandas>=2.2,<3`). O pandas 3 removeu o jeito de juntar data e hora na leitura que os modelos aprenderam (`parse_dates` com dicionário ou lista de listas), e isso derrubou 45% das tentativas do modo do zero na grade de 02/12. O teste confere a versão, e o log de cada rodada passa a registrar as versões de torch, transformers, pandas e numpy.
- `sdumont/submeter.sh` pede 64 GB de memória por GPU (`MEM_POR_GPU`). Sem memória explícita, o 32B (2 GPUs) ficou mais de uma hora na fila com `QOSMaxMemoryPerNode` enquanto as rodadas de 1 GPU passavam.

### Corrigido

- O teste do SDumont2nd (`sdumont/teste.srm`) exigia que o 7B acertasse o formato na rodada curta de 2 tentativas. Como o benchmark sai com código 1 quando o modelo erra, o primeiro teste (job 841925) falhou e a grade, que dependia dele, nem começou. Agora o teste só exige que o modelo carregue e responda, e mostra o fim do erro quando ele erra.
- Na grade (`sdumont/comparacao.srm`), uma rodada que chega ao fim termina como concluída mesmo errando algum formato; antes toda rodada imperfeita apareceria como falha no Slurm.

## [1.3.0] - 2026-12-02

### Adicionado

- Scripts para rodar a comparação de modelos no SDumont2nd, do LNCC (GPUs H100), em `sdumont/`: preparação do ambiente e dos modelos no nó de login (os nós de computação não acessam a internet), teste de 20 min na fila de desenvolvimento, grade em *array* do Slurm (Qwen2.5-Coder 7B, 14B e 32B, nos dois modos, mais a ablação sem anti-repetição) e coleta dos resultados. Passo a passo em `sdumont/README.md`. `bash sdumont/preparar.sh tudo` faz tudo em sequência e submete a grade dependendo do teste (`--dependency=afterok`), para ela só começar se o teste terminar bem.

### Alterado

- `geracao_netcdf.comparar` marca as rodadas sem anti-repetição, para a ablação não se confundir com a rodada principal.

## [1.2.0] - 2026-11-28

Correções a partir das primeiras rodadas com modelos de verdade (`docs/comparacao_modelos.md`).

### Adicionado

- Anti-repetição no agente: se o modelo devolve o mesmo código de uma tentativa anterior, o retorno avisa e as tentativas restantes passam a amostrar (temperatura 0,7). Nas rodadas de 28/11, 41 de 63 novas tentativas repetiam a anterior. `--sem-anti-repeticao` refaz o comportamento antigo.
- O benchmark registra as respostas repetidas por formato, e `geracao_netcdf.comparar` mostra o total por rodada.
- O notebook `comparacao_modelos.ipynb` imprime o resumo de cada rodada assim que ela termina (linha `RESUMO_JSON`) e traz os tempos medidos numa T4.
- `scripts/resumos_da_saida_do_notebook.py`: recupera os resumos a partir da saída de texto do notebook, quando a sessão do Colab acaba antes.
- Resultados das rodadas de 28/11/2026 em `benchmarks/results/2026-11-28_colab_t4/`, com a reexecução parcial do 7B já com estas correções (`v120_7B_parcial.txt`), e a análise em `docs/comparacao_modelos.md`.

### Corrigido

- O contrato do plug-in mostrado ao modelo anotava `list[pathlib.Path]` e `-> pandas.DataFrame` sem importar esses nomes. Quem copiava as assinaturas falhava com `NameError` ao importar o módulo: foi o erro das 35 tentativas do 7B no modo do zero. Agora o contrato traz os imports e usa `Path`, `pd` e `np`.

## [1.1.0] - 2026-11-28

### Adicionado

- `gerar -p DD/MM/AAAA` (ou `--por-nome`): lê só os arquivos com o dia, a véspera ou o dia seguinte no nome e gera só o dia pedido, como o `-p` do `JOSS_gen_netCDF.py`. Reconhece datas AAAAMMDD e o padrão `RD-aammdd-` do DISDRODATA.
- `geracao_netcdf.comparar`: junta os `resumo.json` de várias rodadas do benchmark numa tabela (Markdown e CSV), uma linha por modelo e modo.
- Notebook `comparacao_modelos.ipynb`: roda o benchmark com o Qwen2.5-Coder 7B e 14B nos dois modos, numa GPU T4 gratuita do Colab, e monta a tabela. Não usa o Google Drive.
- `docs/decisoes_do_grupo.md`: propostas para os 11 avisos do padrão ARM, a trilha `observation_*` e os testes de qualidade do RD-80 (botão TEST, vento e tempo morto), com as fontes.
- Esquema `netCDF_info_proposta_arm.json` do RD-80, gerado por `scripts/esquema_rd80_proposta_arm.py`: passa no padrão ARM 1.3 sem avisos e não muda nenhum valor.
- `gerar --formato` (NETCDF4, NETCDF4_CLASSIC ou NETCDF3_64BIT_OFFSET), com aviso claro se o esquema tiver tipos que o modelo clássico não aceita. No esquema, `netcdf_format` define o formato padrão e `plugin_name` renomeia uma variável sem mexer no plug-in.

### Corrigido

- A compressão aumentava o arquivo: com o bloco (*chunk*) padrão da biblioteca na dimensão ilimitada `time`, o RD-80 diário tinha de 372 a 425 KB, mais que em netCDF-3 (362 KB). Agora cada variável é gravada num bloco só por dia, e o arquivo tem de 104 a 152 KB.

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
