# Arquitetura das análises, transcrições, mídia, fila e produto M2–M7

## Direção de dependências

O fluxo de interação permanece apresentação → aplicação → portas/domínio. A direção de importação
é:

```text
presentation ──> application ──> ports + domain
       bootstrap ──> todas as camadas (composition root)
adapters ──> ports + domain
```

- `domain`: enums, valores, vídeo, origem, seleção, transcrição e erros sem frameworks;
- `ports`: protocolos internos para análises, fonte de legenda, registro e filesystem;
- `application`: casos de uso sem widgets, subprocessos, SQL ou caminhos concretos;
- `adapters`: QStandardPaths, SQLite/Alembic, filesystem e subprocessos yt-dlp;
- `presentation`: janela e painéis PySide6, sem adaptadores concretos;
- `bootstrap`: composição explícita e ciclo de vida.

Um teste AST impede imports proibidos. O pacote `noxflow_probe` permanece isolado como prova M0;
seus fluxos experimentais de mídia não participam das análises nem das transcrições M2–M4.

## Vídeo individual e origem progressiva

```text
GUI → VideoAnalysis → VideoAnalysisPort → YtDlpVideoAnalyzer → VideoMetadata
GUI → SourceAnalysis → SourceAnalysisPort → YtDlpSourceAnalyzer → SourceItem em lotes
```

Os adaptadores convertem JSON externo limitado na fronteira. Playlist e canal usam análise rasa,
lotes de até 64 itens ou 16 ms, deduplicação por ID e resultados parciais. A apresentação usa
`QAbstractTableModel` e `QSortFilterProxyModel`; seleção e filtros não executam infraestrutura.

## Fluxo de transcrição

```text
TranscriptPanel (QThread)
        ↓
TranscriptService
        ├── TranscriptSourcePort ──> YtDlpTranscriptSource
        ├── funções puras ─────────> parse / normalize / convert / validate
        ├── TranscriptStorage ─────> FilesystemTranscriptStorage
        └── TranscriptRegistryPort > SqliteDatabaseGateway
```

O `TranscriptService` coordena descoberta, persistência das faixas, escolha, revalidação da faixa
exata, obtenção, parsing, conversão, validação, inspeção de duplicidade, publicação e registro do
sucesso. A UI conhece modelos e casos de uso, mas não conhece yt-dlp, SQLAlchemy, arquivos parciais
ou SQL.

### Descoberta sob demanda

A listagem rasa M3 não consulta as faixas de cada vídeo. A descoberta detalhada ocorre para o vídeo
individual ou durante a preparação sequencial dos itens selecionados. Isso evita N consultas caras
ao carregar um canal grande e preserva o estado implícito `UNKNOWN` até a descoberta.

O adaptador separa `subtitles` de `automatic_captions`, ignora `live_chat`, aceita somente SRT/VTT e
transforma o payload em `SubtitleTrack`. O dicionário bruto não atravessa a porta. A identidade
estável é `(video_id, language_code normalizado, track_type)`.

### Domínio e normalização

`Transcript` contém metadados controlados e uma tupla de `TranscriptSegment`. Cada segmento exige
sequência positiva, tempo finito e não negativo, `end >= start` e texto útil. A transcrição exige
sequência contínua e ordem temporal estável, preservando sobreposições legítimas e permitindo
segmentos de duração zero.

SRT e WebVTT são convertidos para esse único modelo. A normalização padroniza quebras de linha e
whitespace redundante, remove a sintaxe HTML das cues sem executar conteúdo e preserva Unicode.
Fonte vazia ou temporalmente inválida falha antes da conversão.

### Conversores e validadores

As operações `Transcript → TXT/Markdown/SRT/VTT/JSON` são determinísticas e não fazem I/O. Os
validadores também operam sobre `str`, o que permite testar conteúdo antes da publicação e ao
revalidar um artefato existente. `transcript_v1` é a versão central do JSON e da chave de
duplicidade; tempos JSON usam milissegundos inteiros.

## Fonte externa e processos

`YtDlpTranscriptSource` executa `python -m yt_dlp` com argumentos em lista, `shell=False`, nova
sessão POSIX, `--ignore-config`, `--no-plugin-dirs`, `--no-cache-dir`, `--no-js-runtimes`,
`--no-remote-components`, `--skip-download` e `--no-playlist`.

A descoberta limita stdout a 8 MiB. A obtenção usa um `TemporaryDirectory`, nome controlado pelo ID,
SRT/VTT exato e limite final de 16 MiB. Timeout e cancelamento encerram o grupo com
`SIGTERM → SIGKILL` no Linux. O adaptador devolve somente `TranscriptSource`, nunca vídeo, áudio ou
payload yt-dlp bruto.

## Filesystem e publicação

`FilesystemTranscriptStorage` trabalha somente sob `AppPaths.results`:

```text
results/
  .partial/Transcricoes/<idioma>/...partial
  Transcricoes/<idioma>/...txt|md|srt|vtt|json
```

O adaptador sanitiza componentes, limita nomes, bloqueia caminho absoluto, `..` e symlinks e cria
nome alternativo para colisões. Escreve UTF-8 sem BOM em staging, faz `fsync`, valida o conteúdo,
verifica cancelamento, publica com `os.replace` e sincroniza o diretório. Somente então a aplicação
registra o artefato como concluído.

Na inspeção de duplicidade, o arquivo precisa existir dentro de `Transcricoes`, ter o tamanho
registrado, decodificar como UTF-8 sem BOM e passar pelo validador do formato. Ausência e corrupção
atualizam estados técnicos e permitem regeneração.

## Persistência M4

A revisão `0002_m4_transcripts` amplia `subtitle_tracks` com formato, referência e disponibilidade e
cria `transcript_artifacts`. A identidade única combina vídeo, `artifact_type`, idioma, tipo de
faixa, formato e versão de esquema. O gateway implementa a porta; as camadas internas não importam
SQLAlchemy.

O registro guarda metadados técnicos e caminhos relativos, nunca o conteúdo da transcrição. A
etapa não cria catálogo, indexação de texto, histórico visual ou fila persistente.

## Threading, cancelamento e encerramento

Descoberta, obtenção, parsing, conversão, escrita e lote rodam em um `QObject` movido para
`QThread`. Somente sinais retornam à apresentação. O painel mantém uma geração por execução e
ignora eventos antigos. Cancelamento sinaliza o serviço, o subprocesso e o staging; o fechamento da
janela aguarda o encerramento assíncrono sem publicar arquivo parcial.

O lote M4 é sequencial e isolado por vídeo. Isso mantém a interface responsiva sem antecipar fila,
retries, concorrência configurável ou recuperação persistente da M6.

## Limites arquiteturais

- nenhum domínio importa PySide6, SQLAlchemy, yt-dlp ou subprocessos;
- nenhuma apresentação executa yt-dlp, SQL ou conversores de formato;
- nenhum conversor grava arquivo;
- nenhum adaptador de filesystem decide idioma ou faixa;
- nenhuma legenda é obtida durante a análise rasa inicial de playlist/canal;
- M5 não implementa IA, tradução, catálogo ou fila persistente M6.

## Fluxo de mídia M5

```text
MediaPanel (QThread)
  → MediaService
    → FormatPlanner
    → MediaDownloadPort → YtDlpMediaDownloader
    → MediaProcessor → FFmpegMediaProcessor + ffprobe tipado
    → MediaStorage → FilesystemMediaStorage
    → MediaArtifactRegistry → SQLite
```

O planner transforma formatos normalizados e perfil em `VideoOutputPlan` determinístico. A UI não
monta comandos e exige confirmação para transcode. O serviço faz preflight, espaço, duplicidade,
download exato, processamento necessário, verificação, publicação e registro. Progressive sem
processamento evita FFmpeg, mas nunca evita ffprobe. Processos drenam saídas com limites, polling de
timeout/cancelamento e escalonamento SIGTERM → SIGKILL.

Staging e publicação permanecem no adaptador de filesystem. O domínio não importa subprocess,
PySide6 ou SQLAlchemy; apresentação não importa adapters, yt-dlp, FFmpeg, ffprobe ou SQL.

## Fila persistente M6

```text
MediaPanel / TranscriptPanel ──confirma──> QueueService
QueuePanel ──callbacks────────> QueueService ──> QueueRepository
                                      │
                                      └──> QueueScheduler ──> QueueTaskExecutor
                                                               │
                                                               └──> serviços M4/M5 frescos
SQLiteGateway <── ports/queue.py <── domínio queue.py
```

`domain/queue.py` define IDs estáveis, Jobs, subtarefas, estados, transições, progresso e eventos
sem frameworks. `queue_policy.py` contém concorrência e retry determinísticos. `QueueService`
serializa planos JSON canônicos, persiste trabalho confirmado e entrega DTOs assíncronos à UI.
DTOs e protocolo da view ficam em `application/queue_view.py`; assim a aplicação não importa
PySide6 e a apresentação não recebe repository, scheduler ou SQL.

`QueueScheduler` possui um pool fixo de 1–4 threads, reserva uma tarefa FIFO por vez através da
porta e nunca materializa future/thread por registro. A pausa fecha o portão de claims; o limite
geral e o semáforo pesado são independentes. Cada execução carrega token, attempt e cancelamento
cooperativo. Atualização de progresso e conclusão usam comparação do token, descartando callback
de uma tentativa antiga.

`ArtifactQueueExecutor` desserializa o snapshot tipado e cria adaptadores/serviços mutáveis por
attempt. yt-dlp, FFmpeg, filesystem e SQLite continuam fora da UI. O bootstrap primeiro migra,
concilia execuções abandonadas e só então abre o scheduler; no fechamento, para scheduler/fila
antes de fechar o banco.

## Recovery e consistência

`0004_m6_queue` transforma os placeholders M1 em fila: `jobs` recebe sequência/plano/estado;
`artifact_tasks` guarda unidade, recurso, retry, progresso, token, staging e destino; `attempts`
preserva cada execução. Claim, attempt e estado `RUNNING` são uma transação. Conclusão da tarefa,
conclusão do attempt e agregação do Job também convergem transacionalmente.

O startup converte trabalho vivo antigo para `INTERRUPTED/RECOVERING` antes de agendar. Recovery
é decisão explícita. Como os adaptadores atuais não oferecem continuidade parcial comprovada,
`.partial` reinicia ou é cancelado; um final íntegro é reencontrado pela deduplicação/validação M5.
Tokens e a restrição parcial por identidade protegem races de cancelamento, retry e duplicidade.

## Produto desktop M7

O shell M7 organiza seis páginas em sidebar + `QStackedWidget`, mas não altera a direção de
dependências. Início classifica a URL com o domínio e despacha aos painéis M2/M3. Resultados reúne
os modelos M3 e configuradores M4/M5. Downloads continua usando exclusivamente `QueueUiFacade`.

Histórico introduz uma porta neutra, `HistoryService` assíncrono e uma query SQL paginada sobre os
Jobs/subtarefas existentes. A apresentação nunca recebe o gateway. A abertura de artefatos
reconsulta a operação e valida o path resolvido sob `AppPaths.results`.

Configurações usam `AppConfig` + JSON atômico; estado visual efêmero não é persistido. Concorrência
é aplicada pelo método público do scheduler e destino entra no composition root no próximo startup.
Diagnóstico continua usando DTO de domínio e agora expõe escrita/espaço e tail sanitizado de logs.

`DESIGN.md` centraliza identidade, componentes, acessibilidade e comportamento responsivo; o QSS
fica em `presentation/theme.py`. A revisão M7 não cria migration e preserva `0004_m6_queue`.
