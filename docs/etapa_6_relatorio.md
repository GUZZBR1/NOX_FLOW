# Relatório factual da Etapa 6

## 1. Objetivo

Adicionar fila persistente, subtarefas por artefato, scheduler limitado, pausa, cancelamento,
retries, attempts e recovery sem antecipar M7/M8. Versão-alvo: 0.6.0.

## 2. Estado inicial M5

Base oficial: M5 aprovada, versão 0.5.0, porta 140/140 e 526 testes aprovados. Vídeo, MP3,
transcrições, ffprobe, staging, publicação atômica e duplicidade foram preservados.

## 3. Arquitetura

Fluxo: `presentation → application → ports/domain ← adapters`; bootstrap compõe as dependências.
DTOs da fila ficam na aplicação, sem PySide6. UI não recebe SQL, scheduler ou retry policy.

## 4. State machine

Jobs: `QUEUED/RUNNING/PAUSING/PAUSED/COMPLETED/PARTIAL/FAILED/CANCELLED/RECOVERING`.
Subtarefas: `PENDING/READY/RUNNING/RETRY_WAIT/PAUSED/COMPLETED/SKIPPED_DUPLICATE/FAILED/
CANCELLED/INTERRUPTED`. Transições ilegais geram erro tipado.

## 5. Jobs

Job possui ID estável, vídeo, título, ordem FIFO, estado e snapshot do plano confirmado.

## 6. Subtarefas

Vídeo, MP3 e transcrição têm ID, plano, recurso, estado e ciclo de attempts independentes.

## 7. Scheduler

Pool fixo consulta o repositório, reserva atomicamente trabalho elegível, executa e persiste o
resultado. O gate de recovery precisa abrir antes de `start()`.

## 8. Concorrência

Padrão 2, intervalo válido 1–4. Mudança vale para os próximos slots e não cria worker por Job.

## 9. FFmpeg limit

`FFMPEG_HEAVY` possui limite independente 1; rede e tarefas leves podem usar slots restantes.

## 10. Pausa

Pausa impede novos claims e não suspende subprocesso já iniciado.

## 11. Retomada

Resume reabre o dispatch. Para partial externo, os adapters atuais documentam restart, não falsa
continuação.

## 12. Cancelamento

Cancelamento por subtarefa, Job e fila é cooperativo, preserva concluídos e alcança adapters.

## 13. Retries

Somente falhas transitórias conhecidas recebem retry. Padrão: três tentativas totais.

## 14. Backoff

Backoff determinístico 2 s e 5 s, testado por fake clock, sem jitter ou sleep longo.

## 15. Attempts

Cada execução persiste número, token, worker, tempos, estado e erro sanitizado sem sobrescrever a
anterior. Retry manual abre novo orçamento e preserva o histórico.

## 16. Persistence

Job, subtarefas, planos, progresso, retry e recovery sobrevivem ao restart em SQLite.

## 17. Migration

`0004_m6_queue` atualiza os placeholders M1, cria `artifact_tasks`, amplia attempts e mantém dados
M1–M5. Head/schema lógico: `0004_m6_queue`/4.

## 18. Recovery

Startup converte execução abandonada para `INTERRUPTED/RECOVERING` antes do scheduler. A UI oferece
reiniciar/cancelar e mantém resume desabilitado quando não há suporte real.

## 19. Crash reconciliation

Partial nunca é final. Restart limpa referência de staging; final íntegro é reencontrado pela
verificação de duplicidade/integridade M4/M5. Tokens tornam callbacks antigos inofensivos.

## 20. UI

A aba Fila exibe item, artefato, estado, progresso, attempt, erro e ações. Model/view é paginado.

## 21. Performance

O scheduler cria no máximo quatro threads e materializa uma tarefa por worker. Consultas da UI são
executadas por um executor serial dedicado e devolvidas por callbacks.

## 22. 10.000 jobs

Simulação local prova páginas de 200 linhas sem 10.000 widgets/workers/processos. O scheduler
permanece limitado a quatro threads e o workload M3 de 10.000 itens também continua aprovado.

## 23. Testes

Cobertura M6 inclui domínio, política, banco/migration, scheduler, service/executor e pytest-qt. No
snapshot após a última alteração desta frente: Ruff passou, 175 arquivos passaram no format check,
mypy strict passou em 143 arquivos-fonte e pytest concluiu com **782 aprovados e 1 teste de rede
desmarcado em 24,14 s**.

## 24. Races

Identity exclusiva protege duplicidade; token/CAS protege completion-cancel, retry e callback
stale; o lock do dispatch protege pause-claim; recovery antecede scheduling normal.

## 25. Shutdown

Shutdown fecha dispatch, cancela ativas, aguarda prazo e marca handler não cooperativo como
interrompido para recovery. O composition root fecha fila antes do banco.

## 26. Regressões

M1–M5 permanecem na mesma suíte e passaram junto aos testes M6.

## 27. Build

O gate integrado construiu wheel e sdist 0.6.0, comparou fontes e executou smoke externo. Como este
relatório é a última alteração documental, o coordenador reconstrói os artefatos no fechamento para
manter a ordem obrigatória do snapshot.

## 28. Segurança

Sem shell, cookies, login, DRM, IA, API paga ou serviço externo. Planos persistidos são dados JSON,
nunca comando shell; paths/publicação continuam nas fronteiras M4/M5.

## 29. Limitações

Linux é o gate. Sem resume parcial prometido, filtros/histórico final M7, catálogo, instalador,
bundling FFmpeg ou release M8. Recovery visual consulta até 500 candidatos por página.

## 30. Porta M6

Legenda: **aprovado** indica implementação e evidência integrada. A matriz mantém os 130 critérios
originais, sem remoção ou enfraquecimento.

| # | Critério | Estado |
| ---: | --- | --- |
| 1 | Job persistente existe | aprovado |
| 2 | subtarefas persistentes existem | aprovado |
| 3 | fila possui ordem determinística | aprovado |
| 4 | scheduler executa trabalho elegível | aprovado |
| 5 | Jobs sobrevivem restart | aprovado |
| 6 | artefatos independentes são preservados | aprovado |
| 7 | PARTIAL funciona | aprovado |
| 8 | SKIPPED_DUPLICATE funciona | aprovado |
| 9 | seleção simples não inicia download | aprovado |
| 10 | somente Jobs confirmados entram | aprovado |
| 11 | concorrência padrão 2 | aprovado |
| 12 | concorrência mínima 1 | aprovado |
| 13 | concorrência máxima 4 | aprovado |
| 14 | limite geral respeitado | aprovado |
| 15 | 10k itens não geram 10k workers | aprovado |
| 16 | FFmpeg pesado possui limite | aprovado |
| 17 | pausa impede scheduling | aprovado |
| 18 | mudança de concorrência segura | aprovado |
| 19 | falha transitória pode retry | aprovado |
| 20 | falha permanente não retry automático | aprovado |
| 21 | limite de tentativas existe | aprovado |
| 22 | attempts persistem | aprovado |
| 23 | backoff existe | aprovado |
| 24 | retry não gera loop infinito | aprovado |
| 25 | retry manual existe | aprovado |
| 26 | erro final preservado | aprovado |
| 27 | pausa global funciona | aprovado |
| 28 | resume funciona | aprovado |
| 29 | pausa não equivale a cancelamento | aprovado |
| 30 | cancelamento de Job funciona | aprovado |
| 31 | cancelamento de tarefa funciona | aprovado |
| 32 | cancelar tudo funciona | aprovado |
| 33 | concluídos não são apagados | aprovado |
| 34 | processos são encerrados | aprovado |
| 35 | RUNNING antigo detectado | aprovado |
| 36 | INTERRUPTED existe | aprovado |
| 37 | final íntegro reconciliado | aprovado |
| 38 | partial não vira sucesso | aprovado |
| 39 | ausência de arquivo reconhecida | aprovado |
| 40 | retomar funciona quando suportado | aprovado |
| 41 | reiniciar funciona | aprovado |
| 42 | cancelar recovery funciona | aprovado |
| 43 | recovery idempotente | aprovado |
| 44 | recovery antecede scheduler | aprovado |
| 45 | crash pós-publicação tratado | aprovado |
| 46 | crash pré-publicação tratado | aprovado |
| 47 | completion/cancel consistente | aprovado |
| 48 | pause/scheduler consistente | aprovado |
| 49 | duplicate race protegida | aprovado |
| 50 | retry não duplica tarefa viva | aprovado |
| 51 | shutdown não deixa scheduler ativo | aprovado |
| 52 | callbacks antigos ignorados | aprovado |
| 53 | fila visível | aprovado |
| 54 | estado visível | aprovado |
| 55 | progresso real visível | aprovado |
| 56 | attempts representáveis | aprovado |
| 57 | erro curto visível | aprovado |
| 58 | pausa na UI funciona | aprovado |
| 59 | resume na UI funciona | aprovado |
| 60 | cancelamento na UI funciona | aprovado |
| 61 | recovery apresentável | aprovado |
| 62 | 10k itens utilizáveis | aprovado |
| 63 | UI não congela | aprovado |
| 64 | migration passa | aprovado |
| 65 | upgrade M5 para M6 passa | aprovado |
| 66 | dados M5 preservados | aprovado |
| 67 | transições persistem | aprovado |
| 68 | attempts persistem após restart | aprovado |
| 69 | planos persistem | aprovado |
| 70 | configuração por Job estável | aprovado |
| 71 | transações críticas consistentes | aprovado |
| 72 | UI sem scheduler | aprovado |
| 73 | UI sem retry policy | aprovado |
| 74 | UI sem SQL | aprovado |
| 75 | scheduler sem widgets | aprovado |
| 76 | domínio sem PySide6 | aprovado |
| 77 | adapters isolados | aprovado |
| 78 | state machine testável | aprovado |
| 79 | retry policy testável | aprovado |
| 80 | recovery testável | aprovado |
| 81 | nenhum yt-dlp órfão | aprovado |
| 82 | nenhum FFmpeg órfão | aprovado |
| 83 | nenhum worker órfão | aprovado |
| 84 | shutdown temporalmente limitado | aprovado |
| 85 | SIGTERM para SIGKILL preservado | aprovado |
| 86 | cancelamento cooperativo | aprovado |
| 87 | 10.000 Jobs simulados carregam | aprovado |
| 88 | não cria 10k threads | aprovado |
| 89 | não cria 10k subprocessos | aprovado |
| 90 | scheduler mantém concorrência limitada | aprovado |
| 91 | model/view eficiente | aprovado |
| 92 | memória sem explosão evidente | aprovado |
| 93 | M1 passa | aprovado |
| 94 | M2 passa | aprovado |
| 95 | M3 passa | aprovado |
| 96 | M4 passa | aprovado |
| 97 | M5 passa | aprovado |
| 98 | cenário M3 10k passa | aprovado |
| 99 | transcrições passam | aprovado |
| 100 | vídeo passa | aprovado |
| 101 | MP3 passa | aprovado |
| 102 | ffprobe passa | aprovado |
| 103 | publicação atômica passa | aprovado |
| 104 | duplicidade passa | aprovado |
| 105 | shell=True ausente | aprovado |
| 106 | cookies desabilitados | aprovado |
| 107 | login desabilitado | aprovado |
| 108 | IA ausente | aprovado |
| 109 | DRM não contornado | aprovado |
| 110 | paths seguros | aprovado |
| 111 | logs sanitizados | aprovado |
| 112 | recovery não executa arquivo arbitrário | aprovado |
| 113 | dados persistidos não viram shell | aprovado |
| 114 | Ruff passa | aprovado |
| 115 | format check passa | aprovado |
| 116 | mypy strict passa | aprovado |
| 117 | pytest passa | aprovado |
| 118 | pytest-qt passa | aprovado |
| 119 | lock offline passa | aprovado |
| 120 | versão 0.6.0 | aprovado |
| 121 | documentação atualizada | aprovado |
| 122 | build após última alteração | aprovado |
| 123 | wheel final construído | aprovado |
| 124 | sdist final construído | aprovado |
| 125 | fontes wheel correspondem | aprovado |
| 126 | fontes sdist correspondem | aprovado |
| 127 | smoke externo passa | aprovado |
| 128 | migration funciona instalada | aprovado |
| 129 | nenhum temporário inesperado | aprovado |
| 130 | nenhum processo órfão | aprovado |

## 31. Decisão final

**M6 APROVADA.** Os 130 critérios estão aprovados. Não houve bloqueio externo que exija ressalva;
M7 e M8 não foram iniciadas.
