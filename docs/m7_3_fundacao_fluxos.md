# M7.3 — Fundação dos novos fluxos

## Objetivo e limites

Esta subetapa remove os quatro bloqueios estruturais anteriores ao redesenho: política única de URL, execução exclusiva pela fila, coordenação de análise fora da `MainWindow` e uma intenção composta de revisão. Não altera aparência, versão, schema, migrations, rota Resultados ou plataforma suportada.

## Estado inicial protegido

- Branch: `main`.
- HEAD: `57d2e7ca8f2281b636f8d547317e6229d04c7493`.
- Índice inicial: 29 arquivos (`28 M`, `1 A`), 1.576 inserções e 192 remoções.
- Baseline focado anterior às edições: 79 testes aprovados.
- O índice não foi alterado nesta execução. Não houve reset, restore, checkout, commit, push ou PR.

Os 29 caminhos preexistentes no stage eram: `docs/etapa_7_relatorio.md`, `scripts/m71_smoke_windows.ps1`, `src/noxflow/adapters/media/{owned_subprocess,ytdlp_media,ytdlp_source,ytdlp_transcript,ytdlp_video}.py`, `src/noxflow/application/{queue_artifacts,queue_service,transcripts}.py`, `src/noxflow/domain/transcript.py`, `src/noxflow/presentation/{main_window,media_panel,theme,transcript_panel}.py`, `src/noxflow_probe/{diagnostics,validation}.py`, `tests/gui/{test_media_gui,test_settings_diagnostics_gui_m7,test_transcript_gui}.py`, `tests/integration/{test_ffmpeg_shutdown_m71,test_source_analysis_integration}.py` e `tests/unit/{test_queue_service_m6,test_transcript_application,test_transcript_discovery,test_validation,test_ytdlp_source_adapter,test_ytdlp_transcript_adapter,test_ytdlp_video_adapter}.py`.

## Política final de URL

`noxflow.domain.source_url.resolve()` é a fonte canônica. O retorno imutável `SourceUrlResolution` separa a origem primária do `playlist_context` opcional.

- Um vídeo válido sempre é a rota primária, mesmo com `list=`.
- A URL canônica do vídeo não contém a playlist, preservando o comportamento individual equivalente a `--no-playlist`.
- O contexto da playlist permanece disponível para uma ação secundária futura.
- `watch?list=`, `/playlist`, canais, handles, Shorts, embed e live mantêm rotas determinísticas.
- O probe adapta o mesmo resultado do domínio; não possui parser paralelo nem usa rede.
- Host, esquema, credenciais, porta, tamanho, espaços e identificadores são validados por allow-list.

## Fronteira queue-only

`MediaPanel` e `TranscriptPanel` não recebem mais operações de geração direta. Foram removidos os métodos, estados, workers, sinais e botões ocultos que iniciavam download, transcode, MP3 ou escrita de legenda. A composição em `bootstrap/gui.py` também deixou de injetar `generate_video`, `generate_mp3`, `generate` e `generate_batch` na apresentação.

Discovery, planejamento, estimativas, seleção e submissão assíncrona foram preservados. As únicas ações produtivas expostas nos painéis geram comandos persistidos pela facade/`QueueService`; os executores usados pelo scheduler permanecem intactos. Um teste arquitetural impede a reintrodução dos entrypoints diretos.

## Controlador de fluxo

`presentation/flow_state.py` define um snapshot imutável e transições explícitas da jornada, sem duplicar estado de Job. `presentation/analysis_flow.py` centraliza classificação, URL canônica, roteamento, cancelamento, substituição de requisição, preservação de parcial e descarte de eventos pertencentes a outro painel.

`MainWindow` continua sendo o shell: compõe páginas, traduz `route_requested` em navegação e administra o fechamento. Ela não lê controles privados dos painéis. APIs públicas aditivas (`analyze_url`, `is_busy`, `apply_defaults`, `refresh_actions` e `entry_activated`) preservam automação e lifecycle sem acoplamento interno. A página Resultados foi mantida.

## Intenção composta e mapper

`application/review_intent.py` contém contratos `frozen`/`slots`, sem Qt:

- origem e um ou vários itens;
- plano exato de vídeo, formatos descobertos e confirmação de transcode;
- perfil MP3, bitrate e thumbnail;
- faixas, idiomas, políticas e todos os formatos de legenda existentes;
- estimativas conhecidas/desconhecidas, indisponibilidade, avisos e artefatos já processados;
- versão `1` e JSON canônico determinístico.

`ReviewIntentMapper` só converte o snapshot em `EnqueueMediaCommand`, `EnqueueTranscriptCommand` e `EnqueueTranscriptBatchCommand`. Vídeo+MP3 compartilham o comando de mídia; legendas podem gerar Jobs próprios conforme os contratos existentes. O mapper não chama serviços, não executa I/O e deixa a deduplicação final para a fila. Transcode sem confirmação é bloqueado.

## Compatibilidade e arquivos

Arquivos novos: `src/noxflow/application/review_intent.py`, `src/noxflow/presentation/{analysis_flow,flow_state}.py`, `tests/gui/test_analysis_flow.py`, `tests/unit/{test_flow_state,test_review_intent_m73}.py` e este relatório.

Arquivos existentes adaptados nesta subetapa: política e probe de URL; `bootstrap/gui.py`; `home_page.py`; `main_window.py`; painéis de vídeo, origem, mídia e legendas; probe manual; testes de arquitetura, URL, shell, teclado, mídia e legendas. Alterações preexistentes staged nesses caminhos continuam preservadas no índice.

## Verificação

- Ruff format check: 206 arquivos formatados.
- Ruff lint: aprovado.
- mypy strict: 184 arquivos, zero erros.
- pytest integral sem rede: **884 passed, 22 skipped, 1 deselected**.
- GUI: **111 passed**.
- playlist/canal/URL/10k focado: **76 passed, 2 skipped**.
- fila focada: **262 passed**.
- banco/migrations: **33 passed**.
- mídia e legendas: **186 passed, 18 skipped**.
- revisão estrutural focada final: **105 passed**.

A primeira regressão integral encontrou um teste de automação direta cujo painel permanecia oculto; a compatibilidade foi restaurada por um sinal público `entry_activated`, e a execução integral seguinte ficou verde.

## Revisão crítica

- P0: nenhum.
- P1: nenhum remanescente no escopo.
- P2: nenhum remanescente no escopo.
- P1 corrigido: as entradas URL próprias dos painéis ainda contornavam inicialmente o controlador. `set_flow_dispatch` agora encaminha botão e Enter ao mesmo `submit_url`; `analyze_url` é a API interna pública usada pelo controlador sem recursão.
- P2 corrigido: `list=` repetido numa URL cujo vídeo era válido podia ser ignorado. Toda chave de roteamento repetida agora é rejeitada antes da precedência vídeo/playlist.
- P3 corrigido: botões batch ocultos de enqueue eram uma superfície duplicada, embora não executassem geração. Foram removidos; o único botão primário escolhe enqueue individual ou selecionado.
- P3 aceito: os estados locais dos painéis continuam existindo ao lado do snapshot da jornada, deliberadamente, pois representam a operação do widget e não o Job. Manter a tradução centralizada no controlador.
- P3 fora do escopo: busca de Downloads server-side, coalescing de progresso, janela filesystem/DB, retomada parcial real, timeline persistida e acessibilidade visual completa permanecem para etapas próprias.

As buscas finais não encontraram `shell=True`, dependência nova, acesso novo da apresentação a yt-dlp/FFmpeg/SQL, geração direta conectada ou acesso privado da `MainWindow` aos quatro painéis. O head Alembic continua `0004_m6_queue`, o schema esperado continua 4 e a versão continua 0.6.0.

## Limitações e pendências

Não foram executados testes opcionais de rede nem validação física Linux/tecnologia assistiva. Não há persistência de drafts, resume parcial, catálogo ou mudança visual. O contexto de playlist é preservado no contrato de resolução, mas sua futura ação secundária ainda não faz parte desta subetapa.

## Veredito

**M7.3 APROVADA.** Os quatro bloqueios estruturais estão cobertos, a suíte integral está verde e o trabalho preexistente permanece no stage.
