# Registro de decisões

## D-001 — fonte arquitetural disponível

Os arquivos `ARQUITETURA_NOXFLOW_JSON.md`, `Plano_Mestre_NoxFlow_V1.md` e
`Arquitetura_YT_Download_V1.md` não estavam presentes. A especificação integral da Etapa 1 fornecida
na sessão foi adotada como autoridade, sem inventar conteúdo ausente.

## D-002 — preservação da M0

`noxflow_probe` e `test-results/` foram mantidos. A fundação usa um novo pacote `noxflow`; nenhum
fluxo de análise ou download foi movido para ele. Foram adaptadas apenas propriedades comprovadas:
subprocessos sem shell, timeouts, separação de legendas e mensagens seguras.

## D-003 — configuração versus settings

`config.json` contém somente configuração necessária antes do banco (`log_level`). `settings` fica
vazia e receberá apenas preferências mutáveis posteriores ao bootstrap. Não há duas fontes de
verdade para a mesma chave.

## D-004 — schema_info versus Alembic

`alembic_version` controla revisão física. `schema_info` identifica o contrato NoxFlow e sua geração
lógica. A separação é testada pelo diagnóstico, que reporta ambos.

## D-005 — concorrência de migração

Um lock em memória serializa threads e um lock de arquivo serializa processos locais concorrentes,
enquanto o SQLite usa `busy_timeout`. O lock é liberado pelo sistema se o processo terminar e seu
arquivo marcador pode permanecer com segurança ao lado do banco. Coordenação distribuída e fila
permanecem fora da M1.

## D-006 — política de tempo

SQLite não preserva timezone com `DateTime` nativo. A migração usa RFC 3339 UTC e o tipo SQLAlchemy
`UtcDateTime` rejeita valores ingênuos, converte entradas conscientes e devolve `timezone.utc`.

## D-007 — análise M2 por subprocesso isolado

Como os documentos arquiteturais citados não estavam disponíveis, a integração M2 usa
`python -m yt_dlp` atrás de `VideoAnalysisPort`. A escolha permite argumentos auditáveis,
`shell=False`, timeout e cancelamento sem importar yt-dlp nas camadas internas. Configuração do
usuário, plugins, cache, runtimes JS e componentes remotos são desabilitados; nenhum recurso de
download é habilitado. No Linux, uma sessão própria permite encerrar somente a árvore iniciada pela
análise.

## D-008 — resultados M2 somente em memória

A especificação disponível não exige histórico nesta etapa. O schema M1 não foi alterado e o JSON
bruto não é persistido. Criar repositórios ou migrações agora anteciparia fila e histórico.

## D-009 — thumbnail não carregada

A URL da thumbnail é apresentada somente como metadado. Carregar a imagem exigiria uma segunda
requisição, política de redirecionamento e limites próprios, sem ser necessário para validar M2.

## D-010 — streaming M3 em lotes

Playlist e canal são lidos como JSON por linha com `--flat-playlist`. O caso de uso entrega lotes de
até 64 itens ou após 16 ms, reduzindo sinais Qt sem atrasar o primeiro resultado. Gerações e
cancelamento cooperativo impedem que uma execução anterior contamine a seguinte.

## D-011 — seleção e cache M3 em memória

Seleção usa `video_id`; filtros nunca são fonte de verdade. Um conjunto por execução elimina itens
duplicados e é descartado no fim. Não existe cache persistente ou catálogo porque a análise rasa não
repete enriquecimento por item e o schema existente não precisa de mudança.

## D-012 — lista model/view sem thumbnails

A apresentação usa `QAbstractTableModel` e `QSortFilterProxyModel`, sem widget por linha e sem
download de thumbnail. Essa escolha foi validada localmente com 10.000 itens e mantém a M3 fora do
escopo de mídia das etapas seguintes.

## D-013 — descoberta de legenda sob demanda

A análise rasa de playlist/canal não consulta faixas para cada item. A M4 descobre legendas ao
abrir o fluxo de um vídeo ou ao processar sequencialmente uma seleção. Assim, disponibilidade
desconhecida não é confundida com ausência e a M3 não passa a fazer milhares de consultas externas.

## D-014 — SRT/VTT como formatos-fonte internos

O adaptador escolhe somente SRT ou WebVTT existentes e converte ambos para `Transcript`. Os cinco
formatos finais nunca interpretam diretamente o payload yt-dlp. Metadados externos são limitados a
8 MiB e uma legenda-fonte acima de 16 MiB é rejeitada. Não foi adicionada dependência de parsing.

## D-015 — preferência de idioma separada de escolha explícita

A seleção inicial considera apenas `pt-BR`, `pt-PT` e `pt`, nessa ordem, e prefere manual dentro da
variante. Sem português, não há escolha. A identidade explícita contém vídeo, código normalizado e
tipo; revalidá-la antes da obtenção impede troca silenciosa quando a faixa remota desaparece.

## D-016 — JSON `transcript_v1` e tempo em milissegundos

A versão do documento não acompanha automaticamente a versão do aplicativo. O JSON usa
`transcript_v1`, ordenação determinística de chaves e `time_unit = milliseconds`. Essa versão também
participa da identidade persistida do artefato.

## D-017 — UTF-8 sem BOM e conversores puros

Todos os artefatos finais usam UTF-8 sem BOM. Parsing, conversão e validação recebem e devolvem
objetos ou texto, sem I/O, timestamps de geração ou IDs aleatórios. A escrita e a publicação ficam
exclusivamente no adaptador de filesystem.

## D-018 — staging separado e publicação atômica

Transcrições são escritas em `results/.partial/Transcricoes`, sincronizadas e validadas antes de
`os.replace` para `results/Transcricoes/<idioma>`. Nomes usam o sanitizador comum, ID do vídeo, tipo
e versão de esquema. Colisões externas recebem nome alternativo em vez de sobrescrita intencional.

## D-019 — registro específico de artefato de transcrição

A revisão `0002_m4_transcripts` amplia faixas e cria `transcript_artifacts` porque a tabela genérica
`artifacts` não representa idioma, tipo, formato, versão e integridade na mesma identidade. O novo
registro mantém caminho relativo e metadados técnicos; não armazena conteúdo nem cria catálogo.

## D-020 — lote M4 sequencial

Itens selecionados na M3 são processados sequencialmente, com política global explícita de idioma,
tipo e formato e resultado isolado por vídeo. Concorrência configurável, retry, pausa, recuperação e
fila persistente continuam reservados à M6.

## D-021 — nenhuma geração de texto ou mídia

A M4 usa exclusivamente legendas já existentes. Whisper, LLM, tradução, FFmpeg, download de áudio,
download de vídeo e qualquer fallback a transcrição de fala permanecem fora do produto desta etapa.

## D-022 — plano canônico e escolha real M5

Perfis não carregam expressões yt-dlp. `FormatPlanner` recebe `MediaFormat` normalizado e devolve
`VideoOutputPlan` com streams, contêiner, merge/remux/transcodes, estimativa e avisos. Ordenação e
desempates explícitos tornam o plano independente da ordem externa.

## D-023 — perda somente quando explicitamente necessária

Melhor qualidade pode usar WebM/MKV. Merge/remux preserva streams. O perfil compatível converte
somente Opus para AAC quando H.264 já pode ser copiado; transcode de vídeo é declarado e confirmado.

## D-024 — capa MP3 best-effort verificável

A capa é padrão, mas sua falha não invalida áudio e metadados íntegros. O resultado contém aviso e
ffprobe exige capa somente quando o processamento informou incorporação real.

## D-025 — persistência técnica, não fila

`0003_m5_media` adiciona somente identidades e integridade de artefatos de vídeo/MP3. A operação de
lote é sequencial e isolada; nenhum scheduler, retry geral, pausa ou recuperação M6 foi criado.

## D-026 — Job agrupador e ArtifactTask executável

Um Job preserva a intenção confirmada para um vídeo; cada vídeo, MP3 ou transcrição é uma
`ArtifactTask` independente. Isso permite `PARTIAL`, cancelamento isolado e retry sem invalidar
artefatos irmãos. IDs UUID persistentes e sequências do banco substituem posição visual/thread ID.

## D-027 — scheduler interno, persistente e limitado

Uma aplicação desktop local não justifica Celery, Redis ou serviço externo. `QueueScheduler` usa
SQLite como fonte de trabalho e cria somente 1–4 threads fixas. O padrão é 2; configurações fora de
1–4 falham. FIFO é suficiente na M6 e evita uma prioridade sem requisito de produto.

## D-028 — FFmpeg pesado possui slot próprio

`FFMPEG_HEAVY` tem limite 1 mesmo se a concorrência geral for 4. Operações de rede e FFmpeg leve
podem preencher os demais slots. A política é explícita e testável, evitando quatro transcodes
simultâneos por acidente.

## D-029 — pausa fecha dispatch, não congela processo

Pausa impede novas reservas e deixa operações ativas convergirem. Suspender arbitrariamente
yt-dlp/FFmpeg adicionaria risco de deadlock, temporário inconsistente e comportamento diferente por
sistema operacional. Retomar apenas reabre o portão.

## D-030 — três attempts e backoff 2/5 segundos

O ciclo automático contém uma tentativa inicial e dois retries. Somente falhas transitórias
classificadas recebem backoff determinístico de 2 s e 5 s; falhas permanentes terminam imediatamente.
Retry manual zera o orçamento do novo ciclo, mas não apaga o histórico de attempts.

## D-031 — recovery antes do scheduler e sem falsa retomada

O bootstrap interrompe trabalho abandonado antes de liberar workers. Os adapters M4/M5 atuais
reiniciam staging; por isso a UI não promete resume parcial. `RESTART` limpa a referência de staging
e reexecuta somente a tarefa; `CANCEL` preserva artefatos irmãos. Final válido é reconhecido pela
verificação de duplicidade/integridade já existente.

## D-032 — progresso por attempt e agregado discreto

Bytes, total, velocidade e ETA são exibidos apenas quando medidos. Progresso de um attempt não
regride e token antigo não atualiza o atual. Sem pesos defensáveis, o Job mostra “N de M artefatos”
em vez de percentual inventado.

## D-033 — DTOs de fila na aplicação e model/view paginado

`application/queue_view.py` expõe snapshots e callbacks, sem PySide6. `QueuePanel` usa
`QAbstractTableModel` e páginas de 200 registros. A apresentação não recebe repository/scheduler e
10.000 registros não produzem 10.000 widgets, futures, threads ou subprocessos.

## D-034 — shell de produto sem reescrever painéis

A M7 troca a navegação técnica por sidebar e seis páginas, mas reutiliza os painéis e casos de uso
M2–M6. Início apenas classifica e despacha; Resultados compõe seleção e configuração existentes.

## D-035 — preferências em JSON, histórico no schema existente

Defaults do usuário ficam no `config.json` tipado e atômico; não justificam migration. Histórico é
uma visão paginada de Jobs/subtarefas já persistidos e não cria catálogo de vídeos.

## D-036 — abertura de artefato por identidade revalidada

A UI envia somente o ID da operação. O serviço reconsulta o relative path, rejeita caminhos
absolutos/traversal/UNC/symlink escape e exige arquivo existente sob `results` antes de delegar ao
handler do sistema.

## D-037 — design central e desempenho antes de efeitos

`DESIGN.md` é a fonte de verdade e `presentation/theme.py` é o único stylesheet global. Tabelas
continuam model/view; nenhuma animação foi adicionada à fila, resultados ou histórico.

## D-038 — módulo de IA como interface, não como geração

O módulo `noxflow-ai` deixa agentes pedirem músicas por nome. Ele reutiliza `MediaService`, o
pipeline M5 de áudio, o registro SQLite e a verificação ffprobe. Não adiciona LLM, geração de texto
nem API paga; D-021 segue válido.

- Exposição por MCP stdio escrito à mão (JSON-RPC, sem SDK): evita nova dependência no build
  congelado.
- Composição headless em `bootstrap/music_ai.py`: sem Qt além de `QtCore`, sem lock de instância,
  com o mesmo banco da aplicação.
- Destino padrão fixo (`~/Music/NoxFlow`). O `destination` do GUI não o altera e nenhuma
  ferramenta aceita outro destino; muda só por alteração explícita a pedido do usuário.
- Busca por `ytsearchN:` com ranking determinístico em `domain/music.py` e motivos expostos.
- Cancelamento e trava por música são por chamada, não por instância.

Consequências: histórico do GUI não abre mídias fora do seu destino (D-036); ver
`docs/modulo_ia.md`.
