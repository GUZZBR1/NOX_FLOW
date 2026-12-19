# Desenvolvimento

## Preparação

O projeto exige Python 3.12. Instale o ambiente local sem dependências globais:

```bash
uv sync --extra dev
```

FFmpeg e ffprobe são externos e obrigatórios para processamento/validação de mídia M5. Transcrições
M4 continuam sem depender deles.

## Entradas

- `noxflow-gui`: aplicativo gráfico;
- `noxflow-diagnose`: diagnóstico JSON não visual;
- `noxflow-migrate`: aplicação explícita das migrações;
- `noxflow-probe`: prova M0 preservada, fora dos fluxos M1–M4.
- `noxflow-ai`: módulo de música para agentes de IA (servidor MCP por stdio e comandos JSON);
  ver [módulo de IA](modulo_ia.md).

As entradas `noxflow`, `noxflow-diagnose` e `noxflow-migrate` pertencem a `console_scripts`;
`noxflow-gui` pertence a `gui_scripts`. Imports não executam migrações, subprocessos nem criação de
diretórios.

## Fluxos M2 e M3

`VideoAnalysis` depende de `VideoAnalysisPort`; `SourceAnalysis` depende de `SourceAnalysisPort`.
Os adaptadores yt-dlp usam argumentos explícitos, `shell=False`, estado pessoal desabilitado,
`--skip-download`, timeout, grupos canceláveis e limites de saída. Playlist/canal é transmitido em
lotes para modelo/proxy Qt. Resultados, filtros e seleção M3 vivem em memória.

## Fluxo M4

O composition root cria:

```text
TranscriptService(
  YtDlpTranscriptSource,
  FilesystemTranscriptStorage,
  SqliteDatabaseGateway,
)
```

O serviço descobre e persiste faixas, aplica a política de idioma, revalida a identidade escolhida,
obtém a fonte, faz parsing, converte, valida, inspeciona duplicidade, publica e registra sucesso. O
painel executa operações em `QThread` e processa lotes sequencialmente.

Parsing, conversão e validação ficam em `application/transcript_conversion.py` e não fazem I/O.
SRT e WebVTT convergem para `domain/transcript.py`. O JSON usa `transcript_v1` e milissegundos.

O adaptador externo aceita somente SRT/VTT, limita metadados a 8 MiB e fonte a 16 MiB, usa
diretório temporário controlado e não baixa mídia. O filesystem escreve UTF-8 sem BOM em staging,
valida, faz `fsync` e publica atomicamente dentro do diretório de resultados.

## Testes

A suíte normal é offline. Fixtures e fakes cobrem descoberta manual/automática, `live_chat`, idiomas,
políticas de seleção, parsing SRT/VTT, HTML/entities, Unicode, cinco conversores, schema JSON,
duplicidade, arquivo ausente/corrompido, publicação atômica, colisão, symlink, cancelamento, timeout,
SIGTERM/SIGKILL, migração M3→M4, downgrade, lote e GUI.

Arquivos principais:

- `tests/unit/test_transcript_domain.py`;
- `tests/unit/test_transcript_discovery.py`;
- `tests/unit/test_transcript_conversion.py`;
- `tests/unit/test_transcript_application.py`;
- `tests/unit/test_transcript_storage.py`;
- `tests/unit/test_ytdlp_transcript_adapter.py`;
- `tests/integration/test_transcript_database.py`;
- `tests/gui/test_transcript_gui.py`.

O teste marcado `network` continua separado. O cenário M3 de 10.000 itens permanece local e não
cria milhares de operações de transcrição, pois a descoberta é sob demanda e os controles são
globais ao painel.

### M5 offline

Planner, yt-dlp, aplicação, filesystem, banco e GUI usam fixtures/fakes determinísticos. Testes de
mídia local usam explicitamente `/tmp/noxflow-ffmpeg/ffmpeg` e `ffprobe`, geram vídeo, áudio e capa
sintéticos pequenos e não acessam YouTube. Eles cobrem stream copy, transcode, quatro bitrates,
Unicode, metadados, capa ON/OFF/falha, parser ffprobe, duração, espaço, ENOSPC, atomicidade,
duplicidade, lote, cancelamento, callback tardio e lazy-load com 10.000 itens. Se os binários
controlados não existirem, apenas esses testes pulam com motivo explícito.

No Linux x86_64, prepare os binários controlados com `scripts/setup_m71_ffmpeg.sh`. O script baixa
um build BtbN imutável indicado pela página oficial do FFmpeg, valida o SHA-256 fixado e instala
somente `ffmpeg`/`ffprobe` em `/tmp/noxflow-ffmpeg`; nenhum binário é distribuído pelo projeto. Em
outros ambientes, informe executáveis confiáveis por `NOXFLOW_TEST_FFMPEG` e
`NOXFLOW_TEST_FFPROBE`.

### M6 offline

Os testes M6 usam SQLite e filesystem temporários, fake clock, handlers locais e `threading.Event`.
Não há rede nem espera pelo backoff real. Os recortes cobrem todas as transições importantes,
planos JSON, FIFO, concorrência 1/2/4, FFmpeg pesado 1, pausa/retomada, cancelamentos, retry
transitório/permanente/esgotado/manual, attempts, token stale, recovery, idempotência, duplicate
race, shutdown limitado, Jobs multi-artefato e model/view paginado com 10.000 entradas.

Arquivos principais:

- `tests/unit/test_queue_domain_m6.py`;
- `tests/unit/test_queue_service_m6.py`;
- `tests/integration/test_queue_database_m6.py`;
- `tests/integration/test_queue_scheduler_m6.py`;
- `tests/gui/test_queue_gui_m6.py`.

O bootstrap executa `QueueService.recover_startup()` depois da migration e antes de liberar o
scheduler. Em testes de serviços, use executor falso; não instale Celery/Redis nem chame mídia real.
Ao testar handlers, preserve cancelamento cooperativo e o execution token.

## Gate final

Execute somente depois da última alteração de código, migração, recurso ou configuração de build:

```bash
ruff check .
ruff format --check .
mypy
pytest -q
uv lock --check --offline
uv build --offline
```

Em seguida, valide revisão/upgrade/downgrade, versão, wheel, sdist, correspondência das fontes,
smoke do wheel sem o diretório-fonte, processos órfãos, temporários e ausência de mídia. Registre os
comandos e saídas em `docs/etapa_6_relatorio.md`; não reutilize build anterior à última alteração.

## Restrições de contribuição M4

- não adicionar IA, speech-to-text, tradução ou resumo;
- não baixar vídeo, áudio ou MP3;
- não usar FFmpeg no fluxo de transcrição;
- não adicionar dependência sem justificativa;
- não criar fila M6, catálogo M7 ou empacotamento M8;
- não registrar cookies, tokens ou conteúdo integral da transcrição em logs;
- manter filesystem, SQLite e yt-dlp atrás de portas.

## Restrições M5

- não adicionar scheduler, concorrência configurável, pausa ou retry M6;
- não tornar pytest dependente de rede;
- não publicar mídia sem ffprobe;
- não distribuir FFmpeg nesta etapa; registrar versão/licença do binário usado no gate;
- manter yt-dlp, FFmpeg, ffprobe, filesystem e SQLite atrás de portas.

## Restrições M6

- não adicionar Celery, Redis, RQ, Dramatiq ou serviço externo;
- não chamar restart de resume; os adapters atuais reiniciam staging;
- não executar scheduler/retry/SQL na apresentação;
- não criar thread/future/processo por Job persistido;
- não tornar pytest dependente de internet ou `sleep` de backoff real;
- não antecipar histórico/filtros/UX final M7 nem instalador/bundling M8.
