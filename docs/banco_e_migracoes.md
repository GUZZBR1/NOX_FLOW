# Banco e migrações

O banco é SQLite, com foreign keys habilitadas em toda conexão e `busy_timeout` de cinco segundos.
O produto usa Alembic; `create_all()` não faz parte do bootstrap. Datas são texto RFC 3339 em UTC;
o adaptador rejeita `datetime` sem timezone e normaliza valores conscientes para UTC.

## Revisões

- `0001_m1_foundation`: contrato inicial da fundação;
- `0002_m4_transcripts`: persistência técnica de faixas e artefatos de transcrição.
- `0003_m5_media`: persistência técnica e integridade de vídeo e MP3;
- `0004_m6_queue`: Jobs, subtarefas, attempts, retry, progresso e recovery persistentes.

A revisão M4 aplica upgrade sobre um banco M3 sem reescrever os dados existentes. O downgrade
remove somente o contrato M4 e devolve `schema_info.schema_version` a 1. Migrações usam lock de
thread, lock de arquivo e recursos empacotados; não dependem do diretório de execução.

## Tabelas da fundação

- `sources`: identidade externa e tipo de vídeo/playlist/canal;
- `videos`: identidade e metadados mínimos de vídeo;
- `source_videos`: relação N:N ordenável entre fontes e vídeos;
- `subtitle_tracks`: faixas manuais ou automáticas descobertas;
- `analysis_runs`: contrato técnico de análises, sem executor persistente M4;
- `jobs`: agrupador persistente e ordenado da fila M6;
- `artifacts`: referências genéricas para artefatos futuros;
- `attempts`: histórico imutável de execuções das subtarefas;
- `settings`: preferências mutáveis futuras;
- `schema_info`: identidade `noxflow` e geração lógica do contrato persistente.

## Alterações em `subtitle_tracks`

A revisão M4 preserva `(video_id, language, kind)` como identidade e acrescenta:

- `source_format`: `srt` ou `vtt` quando conhecido;
- `source_reference`: referência controlada da fonte;
- `availability`: `unknown`, `available` ou `unavailable`.

Cada nova descoberta faz upsert do vídeo e das faixas. Faixas antes conhecidas e ausentes na nova
descoberta podem ser marcadas `unavailable`. O banco guarda somente o subconjunto útil; não persiste
o dicionário bruto do yt-dlp nem o conteúdo da legenda.

## `transcript_artifacts`

Cada arquivo final tem registro próprio. A chave única é:

```text
video_id
+ artifact_type = transcript
+ language
+ track_type
+ transcript_format
+ schema_version
```

Os campos de estado são controlados por checks:

- `status`: `planned`, `preparing`, `processing`, `validating`, `completed`, `cancelled`, `failed`
  ou `missing`;
- `integrity`: `unknown`, `valid`, `invalid` ou `missing`;
- `track_type`: `manual` ou `automatic`;
- `transcript_format`: `txt`, `markdown`, `srt`, `vtt` ou `json`.

Um registro `completed` exige `integrity = valid`, caminho relativo e tamanho positivo. O gateway
faz upsert pela identidade, mantém o ID do registro e atualiza `updated_at`.

## Duplicidade não depende somente do banco

Antes de reutilizar um registro concluído, a aplicação pede ao filesystem que confira:

1. caminho relativo dentro de `Transcricoes`;
2. ausência de `..`, caminho absoluto e symlink;
3. arquivo existente;
4. tamanho exatamente igual ao registrado;
5. UTF-8 sem BOM;
6. estrutura válida para o formato.

Arquivo ausente atualiza o registro para `missing/missing`. Arquivo inválido atualiza para
`failed/invalid`. Nenhum dos dois bloqueia regeneração. Idioma, tipo, formato ou versão diferentes
produzem identidades independentes.

## Transações e fronteira

`SqliteDatabaseGateway` implementa `TranscriptRegistryPort`. Descoberta e registro de artefato usam
métodos tipados; aplicação, domínio e apresentação não importam SQLAlchemy. O gateway também expõe
uma transação explícita para agrupar vídeo e faixas e faz rollback integral em falha.

Depois da migração, o diagnóstico executa `quick_check`, `foreign_key_check`, confere tabelas e
colunas, exige a revisão `0004_m6_queue` e `schema_info.schema_version = 4`. Corrupção ou
esquema parcial gera erro e preserva o arquivo.

## `media_artifacts`

A identidade de vídeo inclui perfil, altura, FPS, codecs, contêiner, seletor e schema. A identidade
de áudio inclui vídeo, MP3 e bitrate. Estados distinguem `valid`, `missing` e `invalid`; caminho e
tamanho são técnicos. Upgrade preserva tabelas M1–M4; downgrade para `0002_m4_transcripts` remove
somente `media_artifacts` e restaura a geração lógica 2.

## `jobs`, `artifact_tasks` e `attempts` na M6

`jobs` agora guarda sequência FIFO única, vídeo externo, título, estado, plano JSON/versionado,
erro, necessidade de recovery e tempos. Estados permitidos: `queued`, `running`, `pausing`,
`paused`, `completed`, `partial`, `failed`, `cancelled` e `recovering`.

`artifact_tasks` é a unidade executável. Guarda ordem dentro do Job, tipo (`video`, `audio` ou
`transcript`), classe de recurso, estado, plano, identidade de artefato, orçamento/contador de
attempts, vencimento do retry, token/worker, progresso medido, erro sanitizado, decisão de recovery,
destino relativo, staging e tempos. A identidade possui índice único parcial enquanto `running`,
impedindo duas publicações concorrentes da mesma saída.

`attempts` passa a pertencer à subtarefa e conserva toda execução: número, token único, worker,
início/fim, resultado e erro. Retry manual não remove linhas antigas. O upgrade converte Jobs M1–M5
e cria uma subtarefa compatível para cada placeholder legado; dados de vídeo, transcrição e mídia
continuam intactos. O downgrade volta a `0003_m5_media` com a representação legada possível.

## Operações transacionais da fila

- criação persiste Job, subtarefas e snapshots em uma transação;
- claim FIFO muda tarefa para `RUNNING`, incrementa contador, gera token/attempt e inicia Job;
- conclusão fecha attempt e tarefa pelo token e recalcula o Job na mesma transação;
- progresso aceita somente token e attempt atuais e rejeita regressão;
- cancelamento fecha attempts vivos e agrega Jobs, sem tocar artefatos concluídos;
- startup interrompe attempts/tarefas abandonados e marca Jobs para recovery antes do scheduler;
- retry vencido muda `RETRY_WAIT → READY`; retry manual abre novo ciclo sem apagar histórico.

## Escopo persistente atual

Resultados de playlist/canal e seleção M3 continuam em memória até o usuário confirmar a fila. A
M6 persiste somente execução técnica; não cria catálogo navegável, busca full-text, monitoramento,
sincronização ou histórico final da M7.
