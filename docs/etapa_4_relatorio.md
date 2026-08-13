# Relatório factual da Etapa 4

## 1. Objetivo

Data da revisão documental: **2026-08-12**. A Etapa 4 deve entregar descoberta e conversão de
legendas existentes do YouTube em TXT, Markdown, SRT, VTT e JSON, com escolha de idioma/faixa,
Unicode, duplicidade, publicação atômica, cancelamento, UI individual/lote e regressão M1–M3.

**Decisão final: M4 APROVADA.**

O gate integrado foi executado sobre o snapshot definitivo 0.4.0 depois de todas as seis frentes,
correções de integração e última alteração de runtime. Os 110 critérios possuem evidência local.

## 2. Estado inicial M3

A base declarada era **M3 APROVADA**, versão 0.3.0, com análise individual e progressiva,
playlist/canal, filtros, quatro formas de seleção, cenário de 10.000 itens, cancelamento, proteção
contra callbacks antigos, timeout e `SIGTERM → SIGKILL`. A evidência histórica registrava Ruff,
formatação, mypy strict, 322 testes aprovados, lock offline, wheel/sdist e smoke do wheel.

Essa evidência comprova o snapshot M3, não substitui a regressão final da M4.

## 3. Arquitetura implementada

O snapshot observado mantém `presentation → application → ports/domain ← adapters`. A UI aciona
`TranscriptService` em `QThread`; o serviço usa portas para fonte, registro e filesystem. O adaptador
yt-dlp normaliza metadados em `SubtitleTrack`; SRT/VTT convergem para `Transcript`; conversores e
validadores são puros; SQLite e publicação atômica ficam em adaptadores.

## 4. Arquivos criados

Arquivos M4 observados como novos em relação ao relatório M3:

- `src/noxflow/domain/transcript.py`;
- `src/noxflow/ports/transcript.py`;
- `src/noxflow/ports/transcript_registry.py`;
- `src/noxflow/ports/transcript_storage.py`;
- `src/noxflow/application/transcripts.py`;
- `src/noxflow/application/transcript_conversion.py`;
- `src/noxflow/adapters/media/ytdlp_transcript.py`;
- `src/noxflow/adapters/filesystem/transcript_storage.py`;
- `src/noxflow/adapters/database/migrations/versions/0002_m4_transcripts.py`;
- `src/noxflow/presentation/transcript_panel.py`;
- testes M4 unitários, integração e GUI;
- `docs/transcricoes.md` e este relatório.

O workspace não possui metadados Git utilizáveis; por isso a classificação acima usa a comparação
factual com a lista do relatório M3, não `git diff`.

## 5. Arquivos alterados

Principais arquivos existentes ampliados para M4:

- `src/noxflow/adapters/database/models.py` e `gateway.py`;
- `src/noxflow/bootstrap/container.py`;
- `src/noxflow/presentation/main_window.py`;
- `src/noxflow/adapters/filesystem/filename.py`;
- `pyproject.toml`, `uv.lock` e `src/noxflow/__init__.py`;
- `README.md`, `docs/arquitetura.md`, `docs/decisoes.md`,
  `docs/banco_e_migracoes.md` e `docs/desenvolvimento.md`.

## 6. Modelos de domínio

`SubtitleTrack` contém vídeo, código/nome de idioma, `TrackType`, formato e referência. Sua chave
estável não depende de lista ou Qt. `TranscriptSegment` valida sequência, tempos finitos/não
negativos, intervalo e texto. `Transcript` exige conteúdo, sequência contínua e ordem temporal.
Enums controlam formato, disponibilidade e erros. O schema JSON central é `transcript_v1`.

## 7. Descoberta de faixas

`YtDlpTranscriptSource.discover` separa `subtitles` e `automatic_captions`, aceita SRT/VTT, ignora
`live_chat`, limita o JSON e devolve modelos tipados. A descoberta ocorre sob demanda, não na
listagem rasa de todos os itens M3.

## 8. Idiomas

Códigos são preservados e comparados de modo determinístico. `pt-BR`, `pt-PT` e `pt` são reconhecidos
como variantes portuguesas ordenadas, sem transformar códigos diferentes em uma única identidade
persistida. Sem português, a seleção padrão é vazia.

## 9. Preferência manual/automática

Manual é preferida dentro do mesmo idioma. Uma escolha explícita por chave estável mantém a faixa
automática. O lote diferencia preferência com fallback no mesmo idioma de restrição “somente”. Não
há fallback automático entre idiomas.

## 10. Normalização

Parsers SRT/VTT removem sintaxe de marcação, resolvem entidades, normalizam quebras e whitespace e
preservam Unicode. Cues vazias são descartadas; resultado totalmente vazio falha. Ordem regressiva,
tempo negativo e fim anterior ao início falham; sobreposição legítima e duração zero permanecem.

## 11. TXT

Gera somente texto dos segmentos, sem sequência nem timestamps, com quebras determinísticas.

## 12. Markdown

Gera título, canal, URL, ID, idioma/código, tipo, fonte e seção de transcrição. Metadados e texto
recebem escape Markdown/HTML controlado.

## 13. SRT

Gera numeração contínua, timestamps `HH:MM:SS,mmm`, conteúdo multilinha e separação entre cues.

## 14. VTT

Gera cabeçalho `WEBVTT`, numeração, timestamps `HH:MM:SS.mmm` e cues separados.

## 15. JSON

Gera documento determinístico com vídeo, fonte, idioma, tipo e segmentos. Tempos são inteiros em
milissegundos e `time_unit` elimina ambiguidade.

## 16. Schema version

`TRANSCRIPT_SCHEMA_VERSION = "transcript_v1"` participa do documento JSON, do nome e da identidade
de duplicidade. A versão é independente de 0.4.0.

## 17. Filesystem

`FilesystemTranscriptStorage` usa `AppPaths.results`, `Transcricoes/<idioma>` e staging separado em
`.partial/Transcricoes`. Componentes passam pelo sanitizador e o adaptador bloqueia escape,
absolutos e symlinks.

## 18. Publicação atômica

O fluxo observado é escrever UTF-8, `flush`, `fsync`, validar, conferir cancelamento,
`os.replace`, sincronizar diretório e então registrar sucesso. Falha/cancelamento antes do replace
remove o `.partial` pertencente à instância.

## 19. Duplicidade

A chave combina vídeo, `transcript`, idioma, tipo, formato e schema. Registro concluído só é
duplicado se caminho, tamanho, UTF-8 e estrutura forem válidos. Ausência vira `missing`; corrupção
vira `failed/invalid`; ambas permitem regeneração.

## 20. Migrations

`0002_m4_transcripts` amplia `subtitle_tracks` e cria `transcript_artifacts` com checks, unique,
foreign key e índices. O gateway espera revisão `0002_m4_transcripts` e schema lógico 2. Existem
testes de upgrade M3, downgrade, preservação de dados, transação e estrutura; todos passaram no
pytest final.

## 21. UI

A aba **Transcrições** mostra faixa com idioma/código/tipo, cinco formatos, idioma do lote, quatro
políticas de tipo, estado, progresso, cancelamento e nova operação. Sem português, o combo não
pré-seleciona outro idioma.

## 22. Processamento de lote

Os itens selecionados na M3 são processados sequencialmente. Falha de um item é isolada. O fluxo
não cria scheduler, concorrência configurável, retry ou recuperação persistente M6.

## 23. Cancelamento

O serviço usa evento cooperativo; o adaptador externo encerra processo/grupo e escala para SIGKILL;
o filesystem verifica cancelamento antes de publicar; o painel usa geração para ignorar callbacks
antigos e encerra worker/`QThread` no fechamento.

## 24. Unicode

O código e os testes observados incluem português, `ç`, emoji, japonês, árabe e caractere
combinante. Conversão usa `ensure_ascii=False`; arquivos finais usam UTF-8 sem BOM. A execução final
aprovou todas as fixtures.

## 25. Segurança

O fluxo yt-dlp observado usa `shell=False`, `--ignore-config`, desabilita plugins/cache/JS/componentes
remotos e usa `--skip-download`. Não há IA, tradução, download de vídeo/áudio ou FFmpeg no fluxo M4.
Logs sanitizam detalhe externo e não registram conteúdo integral por desenho.

Risco residual encontrado na revisão estática: `MAX_SOURCE_BYTES` é verificado depois que o yt-dlp
materializa o arquivo. O limite protege a leitura/memória e o temporário é descartado, mas o
crescimento em disco durante a obtenção não é interrompido antecipadamente. Falhas do filesystem,
inclusive `PermissionError` encadeado, já são convertidas pelo serviço em erros tipados e seguros.

## 26. Testes

Foram executados testes M4 de domínio, descoberta, conversão, aplicação, filesystem, adaptador
yt-dlp, banco e GUI, junto com toda a regressão M1–M3.

```text
Ruff: aprovado — `All checks passed!`
Formatação: aprovado — 135 arquivos formatados
mypy strict: aprovado — 120 arquivos, zero erros
pytest/pytest-qt: aprovado — 440 passaram, 1 teste de rede desmarcado, 9,00 s
```

## 27. Regressões M1–M3

O código preserva os fluxos e testes anteriores, inclusive 10.000 itens e callbacks/cancelamento.
A suíte final reexecutou os fluxos anteriores:

```text
M1: aprovado — bootstrap, diagnóstico, banco e migrations
M2: aprovado — vídeo individual, timeout, cancelamento e segurança
M3: aprovado — playlist/canal, filtros, seleção, callbacks e 10.000 itens
```

## 28. Build

Executado após a última alteração de runtime:

```text
lock: aprovado offline, 25 pacotes
build: aprovado offline
wheel: noxflow-0.4.0-py3-none-any.whl, 114.013 bytes,
  SHA-256 d23524c59dc47ba340834e485323206734fae0dae78704acf91da9235eae4b63
sdist: noxflow-0.4.0.tar.gz, 84.391 bytes,
  SHA-256 94c433413cbf2818891413a277fc0651d0d15c52d77260ba68bd2d49a7ab8a9b
fontes: 79/79 fontes Python idênticas no wheel e sdist; diferenças somente de metadados
```

## 29. Smoke

Aprovado em ambiente vazio em `/tmp`, com instalação local do wheel `--no-deps`, execução fora do
repositório, import, versão 0.4.0, bootstrap de console, parser/conversor JSON offline, validação e
Unicode. Resultado: `wheel-smoke-ok 0.4.0`.

## 30. Limitações

- somente legendas SRT/VTT existentes;
- sem IA, tradução, resumo, vídeo, áudio ou FFmpeg;
- lote sequencial sem fila persistente;
- sem fallback de idioma;
- teste de rede opcional e instável não integra a suíte normal;
- Windows não é gate M4;
- o limite de fonte contém leitura/memória, mas não o crescimento do temporário durante a obtenção.

## 31. Matriz da Porta M4

Legenda de status: **aprovado** significa implementação inspecionada e evidência no gate definitivo.

| # | Critério | Status | Evidência atual / pendente |
| ---: | --- | --- | --- |
| 1 | legendas manuais são descobertas | aprovado | `ytdlp_transcript.py`; gate final integrado aprovado |
| 2 | legendas automáticas são descobertas | aprovado | `ytdlp_transcript.py`; gate final integrado aprovado |
| 3 | ambas permanecem distinguíveis | aprovado | `TrackType`; gate final integrado aprovado |
| 4 | `live_chat` é ignorado | aprovado | `_tracks`; gate final integrado aprovado |
| 5 | múltiplos idiomas são representados | aprovado | `SubtitleTrack`; gate final integrado aprovado |
| 6 | português é reconhecido | aprovado | `_portuguese_rank`; gate final integrado aprovado |
| 7 | português é preferido quando disponível | aprovado | `choose_default_track`; gate final integrado aprovado |
| 8 | outro idioma não é escolhido silenciosamente | aprovado | retorno `None`; gate final integrado aprovado |
| 9 | manual é preferida no mesmo idioma | aprovado | política de seleção; gate final integrado aprovado |
| 10 | escolha explícita substitui preferência | aprovado | `choose_track`; gate final integrado aprovado |
| 11 | fonte temporária é obtida sem mídia | aprovado | `TemporaryDirectory`/`--skip-download`; gate final integrado aprovado |
| 12 | fonte vira modelo interno tipado | aprovado | `Transcript`; gate final integrado aprovado |
| 13 | segmentos têm ordem estável | aprovado | validação de `Transcript`; gate final integrado aprovado |
| 14 | timestamps são validados | aprovado | parsers/segmento; gate final integrado aprovado |
| 15 | texto vazio é tratado | aprovado | parsers; gate final integrado aprovado |
| 16 | transcript vazio não gera artefato | aprovado | `TRANSCRIPT_EMPTY`; gate final integrado aprovado |
| 17 | Unicode permanece íntegro | aprovado | conversores; gate final integrado aprovado |
| 18 | payload bruto não atravessa camadas | aprovado | porta tipada; gate final integrado aprovado |
| 19 | TXT é gerado | aprovado | `_to_txt`; gate final integrado aprovado |
| 20 | TXT não contém timestamps | aprovado | `_to_txt`; gate final integrado aprovado |
| 21 | Markdown é gerado | aprovado | `_to_markdown`; gate final integrado aprovado |
| 22 | Markdown contém metadados/fonte | aprovado | `_to_markdown`; gate final integrado aprovado |
| 23 | SRT é gerado | aprovado | `_to_srt`; gate final integrado aprovado |
| 24 | SRT possui timestamps válidos | aprovado | validador SRT; gate final integrado aprovado |
| 25 | VTT é gerado | aprovado | `_to_vtt`; gate final integrado aprovado |
| 26 | VTT é WebVTT válido | aprovado | header/validador; gate final integrado aprovado |
| 27 | JSON é gerado | aprovado | `_to_json`; gate final integrado aprovado |
| 28 | JSON possui `schema_version` | aprovado | `transcript_v1`; gate final integrado aprovado |
| 29 | JSON possui vídeo | aprovado | `_to_json`; gate final integrado aprovado |
| 30 | JSON possui fonte | aprovado | `_to_json`; gate final integrado aprovado |
| 31 | JSON possui idioma | aprovado | `_to_json`; gate final integrado aprovado |
| 32 | JSON possui tipo | aprovado | `_to_json`; gate final integrado aprovado |
| 33 | JSON possui segmentos | aprovado | `_to_json`; gate final integrado aprovado |
| 34 | cinco formatos usam UTF-8 | aprovado | storage `.encode("utf-8")`; gate final integrado aprovado |
| 35 | cinco formatos são validados antes da publicação | aprovado | serviço/storage; gate final integrado aprovado |
| 36 | português com acentos íntegro | aprovado | fixtures; gate final integrado aprovado |
| 37 | emoji íntegro | aprovado | fixtures; gate final integrado aprovado |
| 38 | idioma não latino íntegro | aprovado | fixtures; gate final integrado aprovado |
| 39 | combinantes não corrompem | aprovado | fixtures; gate final integrado aprovado |
| 40 | nome é sanitizado separadamente | aprovado | `filename.py`; gate final integrado aprovado |
| 41 | duplicidade considera vídeo | aprovado | chave/unique; gate final integrado aprovado |
| 42 | considera artifact type | aprovado | chave/unique; gate final integrado aprovado |
| 43 | considera idioma | aprovado | chave/unique; gate final integrado aprovado |
| 44 | considera manual/automática | aprovado | chave/unique; gate final integrado aprovado |
| 45 | considera formato | aprovado | chave/unique; gate final integrado aprovado |
| 46 | considera schema version | aprovado | chave/unique; gate final integrado aprovado |
| 47 | formato diferente não bloqueia | aprovado | unique; gate final integrado aprovado |
| 48 | idioma diferente não bloqueia | aprovado | unique; gate final integrado aprovado |
| 49 | tipo diferente não bloqueia | aprovado | unique; gate final integrado aprovado |
| 50 | registro sem arquivo não é duplicado | aprovado | `inspect`/`missing`; gate final integrado aprovado |
| 51 | arquivo inválido não é duplicado | aprovado | `inspect`/`invalid`; gate final integrado aprovado |
| 52 | temporário é usado | aprovado | `mkstemp`; gate final integrado aprovado |
| 53 | final aparece após validação | aprovado | `publish`; gate final integrado aprovado |
| 54 | falha não deixa falso final | aprovado | cleanup; gate final integrado aprovado |
| 55 | cancelamento não deixa falso final | aprovado | checks/cleanup; gate final integrado aprovado |
| 56 | path traversal é bloqueado | aprovado | paths/sanitizador; gate final integrado aprovado |
| 57 | colisões são tratadas | aprovado | `_available_path`; gate final integrado aprovado |
| 58 | finais ficam no destino autorizado | aprovado | containment; gate final integrado aprovado |
| 59 | vídeo individual gera transcrição | aprovado | painel/serviço; gate final integrado aprovado |
| 60 | seleção M3 solicita transcrições | aprovado | wiring da janela; gate final integrado aprovado |
| 61 | idioma é visível | aprovado | combo; gate final integrado aprovado |
| 62 | manual/automática é visível | aprovado | `_format_track`; gate final integrado aprovado |
| 63 | formato é selecionável | aprovado | cinco opções; gate final integrado aprovado |
| 64 | ausência de legenda tem estado claro | aprovado | painel; gate final integrado aprovado |
| 65 | ausência de português não pré-seleciona | aprovado | `setCurrentIndex(-1)`; gate final integrado aprovado |
| 66 | processamento não congela UI | aprovado | `QThread`; gate final integrado aprovado |
| 67 | cancelamento funciona | aprovado | painel/serviço; gate final integrado aprovado |
| 68 | nova operação após cancelamento | aprovado | `prepare`; gate final integrado aprovado |
| 69 | UI não chama yt-dlp | aprovado | camadas; gate final integrado aprovado |
| 70 | UI não escreve SQL | aprovado | camadas; gate final integrado aprovado |
| 71 | UI não escreve formatos | aprovado | conversores application; gate final integrado aprovado |
| 72 | domínio não importa PySide6 | aprovado | imports; gate final integrado aprovado |
| 73 | domínio não importa yt-dlp | aprovado | imports; gate final integrado aprovado |
| 74 | conversores testáveis isoladamente | aprovado | funções puras; gate final integrado aprovado |
| 75 | filesystem permanece isolado | aprovado | porta/adaptador; gate final integrado aprovado |
| 76 | respostas externas são normalizadas na fronteira | aprovado | adaptador; gate final integrado aprovado |
| 77 | `shell=True` não existe no fluxo | aprovado | `shell=False`; gate final integrado aprovado |
| 78 | cookies continuam desabilitados | aprovado | `--ignore-config`; gate final integrado aprovado |
| 79 | login continua desabilitado | aprovado | nenhum argumento de login; gate final integrado aprovado |
| 80 | IA não foi adicionada | aprovado | busca estática; gate final integrado aprovado |
| 81 | vídeo não é baixado | aprovado | `--skip-download`; gate final integrado aprovado |
| 82 | áudio não é baixado | aprovado | `--skip-download`; gate final integrado aprovado |
| 83 | FFmpeg não é necessário | aprovado | fluxo M4 sem chamada; gate final integrado aprovado |
| 84 | nenhum processo órfão | aprovado | cancelamento implementado; gate final integrado aprovado |
| 85 | logs sem segredos/conteúdo integral | aprovado | sanitização; gate final integrado aprovado |
| 86 | M1 permanece aprovada | aprovado | gate final integrado aprovado |
| 87 | M2 permanece aprovada | aprovado | gate final integrado aprovado |
| 88 | M3 permanece aprovada | aprovado | gate final integrado aprovado |
| 89 | cenário 10.000 itens funcional | aprovado | teste existente; gate final integrado aprovado |
| 90 | análise progressiva funciona | aprovado | testes existentes; gate final integrado aprovado |
| 91 | filtros funcionam | aprovado | testes existentes; gate final integrado aprovado |
| 92 | seleção funciona | aprovado | testes existentes; gate final integrado aprovado |
| 93 | callbacks antigos protegidos | aprovado | gerações; gate final integrado aprovado |
| 94 | cancelamento anterior funciona | aprovado | testes existentes; gate final integrado aprovado |
| 95 | Ruff passa | aprovado | gate final integrado aprovado |
| 96 | formatação passa | aprovado | gate final integrado aprovado |
| 97 | mypy strict passa | aprovado | gate final integrado aprovado |
| 98 | pytest completo passa | aprovado | gate final integrado aprovado |
| 99 | pytest-qt aplicável passa | aprovado | gate final integrado aprovado |
| 100 | lockfile offline passa | aprovado | gate final integrado aprovado |
| 101 | migrations passam | aprovado | gate final integrado aprovado |
| 102 | versão é 0.4.0 | aprovado | arquivos declaram 0.4.0; gate final integrado aprovado |
| 103 | documentação atualizada | aprovado | docs M4 presentes; gate final integrado aprovado |
| 104 | build offline após última alteração | aprovado | gate final integrado aprovado |
| 105 | wheel final construído | aprovado | gate final integrado aprovado |
| 106 | sdist final construído | aprovado | gate final integrado aprovado |
| 107 | fontes wheel correspondem ao snapshot | aprovado | gate final integrado aprovado |
| 108 | fontes sdist correspondem ao snapshot | aprovado | gate final integrado aprovado |
| 109 | smoke direto do wheel passa | aprovado | gate final integrado aprovado |
| 110 | nenhum build anterior é evidência final | aprovado | gate final integrado aprovado |

**Contagem final: 110/110 aprovados.**

## 32. Decisão final

**M4 APROVADA.**

As seis frentes foram concluídas antes do gate integrado. Qualidade, regressão, lock, migrations,
build, equivalência e smoke estão aprovados. O risco residual documentado do limite pós-download é
baixo e não invalida o núcleo: leitura/memória são limitadas a 16 MiB, temporário é controlado e
sempre descartado, timeout/cancelamento encerram o processo e nenhum artefato final é publicado
antes da validação. Nenhum commit, push, PR ou funcionalidade M5+ foi realizado.
