# M8 — relatório técnico do Release Candidate

## Resultado

Classificação: **APROVADA COM RESSALVAS**.

O NoxFlow `1.0.0rc1` foi reconstruído a partir da árvore atual e reinstalado localmente como aplicação
Windows x64 `onedir`, ZIP e instalador por usuário. O smoke funcional obrigatório do aplicativo
congelado foi concluído ponta a ponta com evidência objetiva: vídeo, MP3 com merge, legenda,
recuperação da fila após término abrupto, bloqueio de segunda instância e comportamento com FFmpeg
ausente. Não houve publicação, commit, push ou PR. A interface congelada não foi redesenhada e
nenhuma funcionalidade de produto foi adicionada.

**RC PRONTO = SIM**, condicionado às ressalvas de assinatura, revisão jurídica e ao REL-P1 aberto de
usabilidade da recuperação, descrito abaixo.

## O que mudou nesta rodada

A rodada anterior deixou o gate M8 aberto por não ter concluído o smoke frozen. Ao executá-lo agora
apareceu um defeito real e determinante:

- **REL-P0 — artefato defasado em relação à fonte (corrigido por reconstrução).** No build de
  2026-08-28 o arquivo `src/noxflow/adapters/media/ffmpeg.py` estava limpo em relação ao `HEAD`, ou
  seja, o binário empacotado ainda continha `-frames:v 1` nos argumentos de incorporação de capa do
  MP3. Com esse argumento o FFmpeg encerra a saída após o primeiro quadro de vídeo e grava apenas um
  quadro de áudio: todo Job de MP3 no aplicativo congelado terminava em `media_invalid`
  ("O MP3 final não passou pela verificação de integridade") produzindo `verified.mp3` de
  25.376 bytes e 0,026 s. A árvore de trabalho atual já havia removido esses dois argumentos, então
  **nenhuma alteração de código foi feita nesta rodada**; o problema era exclusivamente de
  proveniência do artefato. Após reconstruir e reinstalar, o MP3 passou a ser gerado corretamente.

Diagnóstico usado para separar fonte de bundle, antes de qualquer mudança:

1. reprodução do pipeline MP3 com os adaptadores de fonte (`FFmpegMediaProcessor` +
   `YtDlpMediaDownloader`) na venv de desenvolvimento: **válido**, 482.415 bytes, 19,06 s, 192 kbps,
   capa embutida, zero falhas de verificação;
2. captura da linha de comando real emitida pelo aplicativo congelado, que revelou o
   `-frames:v 1` ausente na fonte;
3. execução manual do mesmo comando sem `-frames:v 1` sobre os arquivos capturados do staging:
   **válido**, 482.415 bytes, 19,06 s.

Conclusão: bug de bundle defasado, não bug de fonte, não ambiente, não upstream.

Evidências desta investigação: `test-results/m8/gate3_video_merge_mp3.json` e
`gate5_mp3_cover.json`/`gate5_mp3_cover2.json` (falhas `media_invalid` no build antigo, com o
`verified.mp3` de 25.376 bytes capturado do staging) e `test-results/m8/mp3_trace.txt` (linha de
comando real do FFmpeg emitida pelo aplicativo congelado, contendo `-frames:v 1`). Como confirmação
adicional, o payload reconstruído não contém mais a cadeia `frames:v` em nenhum arquivo de
`_internal`.

## Ambiente da validação

- Windows 11 Home 10.0.26200, x64, usuário sem privilégios elevados;
- CPython 3.12.13 x64, PySide6 6.11.1, SQLAlchemy 2.0.51, Alembic 1.18.5, yt-dlp 2026.07.04
  (idêntico no helper congelado e na fonte);
- **FFmpeg e ffprobe disponibilizados externamente via `PATH`**, sem redistribuição e sem mudança de
  política: `Gyan.FFmpeg 9.0-full_build` em
  `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg_...\ffmpeg-9.0-full_build\bin`, presente no
  `Path` de usuário. `ffmpeg -version` e `ffprobe -version` respondem `9.0-full_build`;
- smoke isolado com `NOXFLOW_RC_SMOKE_ROOT` apontando para `%TEMP%\NoxFlowM8\smoke`, fora do
  diretório de instalação, com subdiretórios acentuados e com espaço (`configuração`, `temporário`,
  `banco com espaço.sqlite3`).

A automação de evidência (UI Automation sobre a árvore acessível do Qt, consultas SQLite somente
leitura e inspeção de processos) está em `test-results/m8/`, diretório já ignorado pelo Git. Ela não
faz parte do produto e não altera nenhum arquivo versionado.

## Gate 1 — segunda instância (frozen)

Evidência: `test-results/m8/gate1_second_instance.json`.

Com a primeira instância aberta sobre o mesmo diretório de dados, a segunda instância abriu somente o
aviso modal `NoxFlow já está aberto` (janela `Qt6111QWindowIcon`), **zero janelas principais**, e
encerrou com **código de saída 1** após o aviso ser fechado. A primeira instância permaneceu viva e
responsiva, navegou entre páginas pelo teclado depois do bloqueio, e o banco ficou intacto:
`PRAGMA integrity_check = ok` antes e depois, 4 Jobs antes e depois, 286.720 bytes antes e depois.
Fechada a primeira instância (código de saída 0, zero processos remanescentes), a reabertura ocorreu
normalmente, sem diálogo de bloqueio — o lock do arquivo `dados/instance.lock` foi liberado pelo
encerramento do processo.

## Gate 2 — recuperação da fila (frozen)

Evidência final: `test-results/m8/gate2_rc2_recovery_finish.json`. As leituras de banco anteriores ao
término abrupto e imediatamente após a reabertura foram feitas ao vivo durante a execução e estão
transcritas abaixo.

Sequência executada no aplicativo instalado:

1. Job de vídeo de "Big Buck Bunny 60fps 4K" enfileirado pela GUI;
2. estado `running` confirmado no banco com o artefato em `running` e 2.096.128 bytes já gravados;
3. encerramento **abrupto** por `Stop-Process -Force`, sem `WM_CLOSE` e sem shutdown gracioso;
4. após o término: `PRAGMA integrity_check = ok`, **zero processos órfãos** de `yt-dlp`, `ffmpeg` ou
   `ffprobe` — o Job Object com `KILL_ON_JOB_CLOSE` derrubou a árvore do yt-dlp junto com o pai — e o
   staging `.partial` limpo;
5. reabertura: a tarefa foi marcada `interrupted` com `error_code=interrupted`, a tentativa ficou
   `interrupted`, o Job passou a `recovering` com o progresso de 2.096.128 bytes preservado, e a
   página Downloads exibiu o painel "Recuperação após interrupção" com o diagnóstico
   "Nenhum arquivo final registrado; reinício seguro.";
6. resolução por "Reiniciar": `recovery_decision=restart`, segunda tentativa
   (`attempts_started=2`), Job `completed` em 30 s, artefato publicado em
   `Blender/Videos/2014-11-10 - Big Buck Bunny ... [aqz-KE-bpKQ].mp4` com 288.738.691 bytes,
   `integrity=valid`;
7. estado final: tabela de recuperação vazia, contadores `Concluídos: 4 / Falharam: 0 /
   Cancelados: 0`, staging vazio, zero arquivos `.part`/`.ytdl`/`.temp`, zero processos órfãos,
   `integrity_check = ok`.

O mecanismo de recuperação está correto. A **interação** com ele não está — ver REL-P1 abaixo.

## Gate 3 — vídeo real pela GUI congelada

Evidência: `test-results/m8/gate3_rc2_video.json`.

URL analisada pela página Início, 11 formatos reais descobertos, perfil "Compatibilidade máxima —
até 1080p". O plano persistido registra `needs_merge=true` com `video_format_id=133` e
`audio_format_id=140`, ou seja, o caminho exercitado inclui merge por FFmpeg (`resource_class`
`ffmpeg_light`).

- estados do Job: `running` → `completed`;
- artefato: `jawed/Videos/2005-04-24 - Me at the zoo [jNQXAC9IVRw].mp4`, **744.360 bytes** (> 0);
- `ffprobe`: contêiner `mov,mp4,m4a`, vídeo `h264` 320x240, áudio `aac`, duração 19,063583 s;
- `media_artifacts`: `status=completed`, `integrity=valid`;
- Histórico exibiu o item como "Concluído" com o caminho correto;
- staging `.partial` vazio, **zero arquivos `.part`**, zero processos órfãos, `integrity_check = ok`.

## Gate 4 — legenda real pela GUI congelada

Evidência: `test-results/m8/gate4_rc2_transcript.json`.

A descoberta encontrou **2 faixas manuais reais** (`German (de) — manual`, `English (en) — manual`).
Foi escolhida a faixa inglesa e o formato SubRip (.srt). O idioma configurado (`pt`) foi corretamente
reportado como "preferência configurada; indisponível neste vídeo", sem falhar em silêncio.

- Job `completed`, tarefa `transcript` `completed`;
- artefato: `Transcricoes/en/Me at the zoo [jNQXAC9IVRw] [manual-transcript_v1].srt`,
  **415 bytes** (não vazio), 27 linhas;
- `transcript_artifacts`: `language=en`, `track_type=manual`, `transcript_format=srt`,
  `status=completed`, `integrity=valid`;
- encoding: UTF-8 válido, round-trip byte a byte exato, **sem BOM**; conteúdo íntegro
  (`1 / 00:00:01,200 --> 00:00:03,360 / All right, so here we are, in front of the elephants`);
- Histórico exibiu o item; staging vazio, zero temporários inesperados, zero órfãos.

## Gate 5 — FFmpeg, MP3 e merge

Evidência: `test-results/m8/gate5_rc2_mp3.json` (presente) e `gate5_no_ffmpeg.json` (ausente).

**FFmpeg presente.** O diagnóstico do aplicativo detecta `ffmpeg` e `ffprobe` pelo `PATH`. O Job de
MP3 pela GUI congelada terminou `completed`:

- artefato `jawed/Audio/2005-04-24 - Me at the zoo [jNQXAC9IVRw].mp3`, **482.415 bytes**,
  `integrity=valid`, `audio_bitrate_kbps=192`, `profile_key=mp3:192`;
- `ffprobe` do resultado: contêiner `mp3`, stream `mp3` a 192.000 bps, capa `mjpeg` como
  `attached_pic`, duração 19,063583 s;
- merge validado no gate 3 (plano `needs_merge=true`, saída `h264`+`aac` remuxada em MP4);
- staging limpo, zero `.part`, zero processos órfãos.

**FFmpeg ausente.** Repetido com um `PATH` sem nenhum diretório de FFmpeg e com raiz de dados
separada:

- o aplicativo **abre normalmente** (`NoxFlow 1.0.0rc1`);
- o Diagnóstico informa corretamente: `Estado geral: Atenção necessária`,
  `ffmpeg: indisponível (não encontrado no PATH)`, `ffprobe: indisponível (não encontrado no PATH)`,
  mais as consequências explícitas — "merge, remux e conversão de áudio/vídeo ficam indisponíveis" e
  "a validação final de mídia fica indisponível" (texto completo em
  `test-results/m8/gate5_no_ffmpeg_diagnostics.txt`);
- análise de URL e descoberta de formatos continuam funcionando (dependem só do yt-dlp);
- o Job dependente **falha de forma controlada**: `error_code=ffmpeg_unavailable`, mensagem
  "O FFmpeg não está disponível. Instale-o e confirme que está no PATH.";
- o aplicativo continua vivo e responsivo, nenhum artefato parcial é publicado, staging vazio,
  `integrity_check = ok`, e o fechamento é limpo.

## HTTP 403 do YouTube

O 403 relatado na rodada anterior **não se reproduz**. Com o mesmo yt-dlp `2026.07.04` nos dois lados:

- **frozen**: o helper `tools\yt-dlp\yt-dlp.exe` baixou o vídeo de teste diretamente (629.172 bytes) e
  a GUI congelada concluiu quatro Jobs reais, incluindo 288.738.691 bytes de vídeo 1080p;
- **source**: `\.venv\Scripts\python.exe -m yt_dlp`, através do adaptador de produção, baixou o
  stream de áudio 140 (309.288 bytes) e a miniatura do mesmo vídeo sem erro.

Conclusão: o 403 era condição transitória/externa do YouTube, não regressão do bundle. Os dois
ambientes usam a mesma versão e os mesmos flags de hardening (`--ignore-config`, `--no-plugin-dirs`,
`--no-cache-dir`, `--no-js-runtimes`, `--no-remote-components`, `--no-playlist`).

## Build reproduzível

```powershell
uv sync --extra dev
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_release.ps1
```

## Artefatos finais (reconstruídos em 2026-09-03T11:07:32Z)

Payload standalone: 175.854.270 bytes, 1.391 arquivos. Runtime `_internal`: 122.039.340 bytes.
Helper yt-dlp: 43.956.553 bytes. A raiz do payload traz `LICENSE`, `README.txt`,
`THIRD_PARTY_NOTICES.md`, `VERSION.txt`, `docs/USER_GUIDE.md` e `licenses/`.

| Artefato | Tamanho | SHA-256 |
|---|---:|---|
| `NoxFlow-1.0.0rc1-windows-x64.zip` | 77.464.261 | `b074a1cb3f2b5467f3417e792f8fb216934f97611810880190d3c09472025684` |
| `NoxFlow-Setup-1.0.0rc1-windows-x64.exe` | 57.679.419 | `fd9681b6d3aedeccdbfbb545b847be6e69b1c3a7713286030f2bc83635051958` |
| `BUILD_MANIFEST.json` | 494.304 | `4ba912ea044bbb5c21ce72c2686a8698015deac9c071bafaa13e92d192de6752` |

Os hashes anteriores (`f751446e…`, `e82834ab…`) referem-se ao build defasado e **não devem ser
promovidos**.

## Gate de regressão

Executado sobre a mesma árvore que gerou o artefato:

- Ruff `check src tests`: PASS;
- `ruff format --check`: 192 arquivos já formatados;
- mypy strict `--no-incremental`: 192 arquivos, zero erros;
- pytest completo: **944 passed, 6 skipped, 1 deselected em 45,23 s**;
- testes GUI (`tests/gui`): 125 passed em 7,30 s;
- distribuição/frozen (`test_distribution_runtime`, `test_release_contract_m8`, `test_rc_smoke_paths`,
  `test_instance_lock`): 17 passed em 2,35 s;
- `git diff --check`: PASS.

Observação operacional: nesta máquina o pytest precisa de `--basetemp` em diretório novo e de
`-p no:cacheprovider`; reutilizar `%TEMP%\pytest-of-<usuário>` e `.pytest_cache` preexistentes gera
`PermissionError` de ambiente, não falha de teste.

## Achados

### REL-P0

- **Artefato do RC defasado em relação à fonte, quebrando 100% dos Jobs de MP3 no aplicativo
  congelado.** Causa: `-frames:v 1` presente no binário empacotado e ausente na fonte atual.
  Resolvido por reconstrução e reinstalação; nenhum código foi alterado. Nenhum outro REL-P0 aberto.

### REL-P1

- **Aberto — a resolução de recuperação é praticamente inacionável pelo usuário.**
  `_periodic_refresh` chama `_request_recovery()` a cada 1000 ms
  ([queue_panel.py:322-327](../src/noxflow/presentation/queue_panel.py#L322-L327)) e
  `RecoveryTableModel.set_rows` reconstrói o modelo com `beginResetModel`/`endResetModel`
  ([queue_model.py:426-429](../src/noxflow/presentation/queue_model.py#L426-L429)), o que limpa a
  seleção do `QTableView`. Como "Retomar", "Reiniciar" e "Cancelar" só ficam habilitados enquanto há
  linha selecionada
  ([queue_panel.py:577-580](../src/noxflow/presentation/queue_panel.py#L577-L580)), o usuário tem
  menos de um segundo entre selecionar a linha e acionar a decisão. Observado empiricamente: três
  tentativas com cerca de um segundo entre o clique na linha e o clique no botão não produziram
  efeito algum, sem qualquer mensagem; a resolução só ocorreu com os dois cliques consecutivos.
  Não foi corrigido nesta rodada porque a correção é alteração de UI, fora do escopo declarado do
  M8. Deve ser resolvido antes da V1, preservando a seleção entre atualizações (por exemplo,
  reemitindo apenas `dataChanged` ou restaurando a seleção por `task_id` após o reset).

### REL-P2

- O detalhe técnico das falhas de mídia (`technical_detail`, que já carrega a lista exata de
  verificações reprovadas) não é persistido em `artifact_tasks`/`attempts` nem registrado em log. No
  diagnóstico do REL-P0 isso obrigou a capturar a linha de comando do processo em execução para
  descobrir a causa. Persistir esse campo reduziria muito o custo de suporte.
- O script de build aceita árvore suja sem exigir confirmação e sem registrar o hash do conteúdo da
  fonte empacotada. O `BUILD_MANIFEST.json` grava `dirty: true` e o `status_porcelain`, o que foi
  suficiente para provar a defasagem depois do fato, mas não a impede.

### REL-P3

- Sem certificado de code signing; o instalador está `NotSigned` e o SmartScreen pode alertar.
- Sem medição confiável de memória e tempo de inicialização.
- Sem validação física entre monitores de DPI diferente nesta rodada.

## Dívidas obrigatórias antes da V1

1. Corrigir o REL-P1 da seleção na tabela de recuperação e cobrir com teste de GUI.
2. Fazer o build recusar (ou exigir confirmação explícita para) árvore suja, e registrar a
   proveniência do conteúdo empacotado, para que um artefato nunca mais divirja da fonte validada.
3. Obter certificado de code signing e assinar o executável após o PyInstaller e o instalador após o
   Inno, regerando os hashes.
4. Concluir a revisão jurídica da licença proprietária do NoxFlow e do inventário de terceiros. Os
   textos de LGPL-3.0 e GPL-3.0 já acompanham o pacote em `licenses/`, mas a conformidade LGPL do
   Qt/PySide6 precisa de validação formal.
5. Persistir o detalhe técnico das falhas de mídia (REL-P2).

## Opcionais pós-V1

- Validação em máquina limpa, VM ou Windows Sandbox.
- Medição de memória e tempo de inicialização.
- Teste físico multi-DPI e multi-monitor.
- Empacotar um smoke frozen automatizado reaproveitando a instrumentação de `test-results/m8/`.

## Regressões funcionais

Nenhuma. A suíte completa cobre análise, seleção, ReviewIntent, fila, histórico, configurações,
diagnóstico, cancelamento, retry, recovery, shutdown e instance lock, e nesta rodada os fluxos de
vídeo, MP3, merge e legenda foram além disso confirmados de ponta a ponta no aplicativo congelado
com arquivos reais validados por `ffprobe`.

## Licenças, assinatura e publicação

O inventário está em `THIRD_PARTY_NOTICES.md` e acompanha o bundle, junto com `licenses/` e
`docs/USER_GUIDE.md` na raiz do payload. FFmpeg não é redistribuído: continua sendo descoberto pelo
`PATH`. Não existe certificado real e nenhuma assinatura foi fabricada. O ponto de assinatura
continua sendo após o PyInstaller e antes do ZIP/Inno, seguido da assinatura do instalador e nova
geração de hashes.

Não houve publicação, commit, push ou PR. Nenhum trabalho posterior à M8 foi iniciado.

## Conclusão

**RC PRONTO = SIM**, com ressalvas. Os artefatos reconstruídos em 2026-09-03 passam no smoke
funcional obrigatório do aplicativo congelado e no gate completo de regressão. Recomendação:
**A — pronto para a etapa final da V1**, tratando primeiro o REL-P1 da recuperação e as demais
dívidas obrigatórias listadas acima. Os artefatos do build de 2026-08-28 devem ser descartados.
