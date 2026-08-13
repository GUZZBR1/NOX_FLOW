# Fila persistente de downloads e transcrições

## Jobs e subtarefas

Um Job representa a intenção confirmada para um vídeo. Cada saída é uma `ArtifactTask`
independente — vídeo, MP3 ou transcrição — com ID estável, plano JSON versionado e estado próprio.
A mera seleção na listagem não inicia download: os botões **Adicionar à fila** persistem o Job e
suas subtarefas. Um Job já persistido conserva o plano escolhido mesmo se preferências globais
mudarem depois.

Artefatos concluídos ou duplicados íntegros contam como sucesso. Se algumas subtarefas terminarem
com sucesso e outras falharem ou forem canceladas, o Job fica `PARTIAL`; os arquivos já concluídos
não são apagados. `SKIPPED_DUPLICATE` representa reutilização validada, nunca uma falha.

## Ordem e concorrência

O scheduler consulta o SQLite e reserva trabalho em FIFO pela sequência do Job e da subtarefa. A
concorrência padrão é 2 e aceita valores de 1 a 4. Alterações durante execução valem para os
próximos slots; tarefas já em andamento não são clonadas nem interrompidas. O pool contém no máximo
quatro threads, independentemente de haver 10 ou 10.000 registros.

Tarefas são classificadas como `NETWORK`, `FFMPEG_LIGHT`, `FFMPEG_HEAVY` ou `FILESYSTEM`. Mesmo com
concorrência geral 4, há no máximo uma operação `FFMPEG_HEAVY` simultânea. SQLite usa conexões e
transações curtas por operação; a reserva cria a tentativa e muda a tarefa para `RUNNING` na mesma
transação. Uma identidade de artefato em execução é exclusiva.

## Pausa, retomada e cancelamento

**Pausar fila** fecha o portão de novas reservas. Uma operação já iniciada termina segundo sua
política normal; o aplicativo não suspende subprocessos arbitrariamente. **Retomar fila** reabre o
portão. Pausa, portanto, não cancela nem descarta progresso.

É possível cancelar uma subtarefa, um Job ou toda a fila. Trabalho pendente é marcado cancelado e
trabalho ativo recebe cancelamento cooperativo, que alcança yt-dlp/FFmpeg e mantém o escalonamento
`SIGTERM → SIGKILL` dos adaptadores. Cancelar um Job não afeta outros Jobs; arquivos concluídos são
preservados. **Cancelar fila** exige confirmação explícita na UI.

## Retries, backoff e attempts

O padrão são três tentativas totais: uma inicial e até dois retries automáticos. Apenas erros
transitórios conhecidos — rede, HTTP temporário, timeout ou saída de processo recuperável — entram
em retry. Vídeo privado/removido, qualidade ou legenda ausente, DRM, disco cheio, permissão e plano
inválido terminam sem retry automático.

O backoff determinístico é 2 s antes da segunda tentativa e 5 s antes da terceira. Não há jitter.
Cada attempt guarda número, início, fim, worker, token, resultado, erro tipado e código externo
sanitizado; registros anteriores não são sobrescritos e o contador sobrevive ao restart. Ao esgotar
o orçamento, a tarefa termina `FAILED/RETRY_EXHAUSTED`. **Tentar novamente** é uma decisão manual:
abre um novo ciclo de até três tentativas, preservando o histórico anterior.

## Recovery após crash ou reinício

Antes de liberar o scheduler no startup, trabalho abandonado é tornado honesto: attempts em
execução viram `INTERRUPTED`, tarefas ficam interrompidas e o Job entra em `RECOVERING`. A UI só
mostra recovery quando há candidatos e oferece **Reiniciar** ou **Cancelar**. A opção **Retomar**
fica desabilitada porque os adaptadores atuais não prometem continuação parcial segura.

Recovery não considera `.partial` um resultado final. **Reiniciar** remove a referência de staging
descartável e volta apenas a subtarefa escolhida para `READY`; FFmpeg e conversores locais começam
novamente. **Cancelar** preserva artefatos concluídos. A verificação de duplicidade e integridade da
M4/M5 continua ocorrendo durante a nova tentativa, de modo que um final íntegro publicado antes do
crash pode convergir para `SKIPPED_DUPLICATE` sem novo download. Aplicar recovery repetidamente não
altera o estado já resolvido.

## Progresso e interface

Cada attempt pode registrar bytes, total, velocidade e ETA somente quando medidos. Progresso não
regride dentro da mesma tentativa; uma nova tentativa é identificada por outro número. O Job mostra
artefatos concluídos sobre o total, sem inventar pesos. A fila mostra pendentes, em execução,
concluídos, falhos e cancelados.

A aba **Fila** usa `QAbstractTableModel`, pagina 200 linhas por vez e não cria widget ou worker por
registro. Ela exibe item, artefato, estado, progresso, tentativa e erro curto, além de pausa,
retomada, cancelamentos, retry manual e decisões de recovery.

## Fechamento e limites

Ao fechar, o scheduler deixa de reservar, cancela cooperativamente operações ativas e aguarda até
o limite configurado. Tokens de execução impedem callbacks tardios de concluir uma tentativa que
já foi cancelada ou interrompida. Se um handler não cooperar dentro do prazo, o banco registra o
abandono para recovery no próximo startup.

Limites da M6: aplicação local de usuário único; concorrência 1–4; FFmpeg pesado 1; três tentativas
automáticas por ciclo; backoff 2/5 s; recovery visível limitado a 500 candidatos por consulta; sem
Celery/Redis/serviço externo; sem filtros/histórico final da M7; sem instalador ou FFmpeg empacotado
da M8; sem login, cookies, DRM, IA ou API paga.
