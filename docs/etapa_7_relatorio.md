# NOX_FLOW — Relatório da etapa 7

Data do gate: 2026-08-13.

## Objetivo e escopo

A M7 transforma as capacidades M2–M6 em um produto desktop coeso. O core de análise, descoberta,
transcrição, mídia e fila continua sendo a fonte de verdade. A apresentação consome casos de uso e
facades; não executa SQL, yt-dlp, FFmpeg, ffprobe nem replica políticas de retry, deduplicação,
formatos ou publicação.

Permaneceram fora do escopo: catálogo/biblioteca, contas, cookies, cloud, IA, empacotamento,
instalador e auto-update. Não foi criada migration: as preferências pertencem ao `config.json`
tipado e o Histórico consulta `jobs`/`artifact_tasks` já existentes na revisão `0004_m6_queue`.

## Arquitetura da interface

`DESIGN.md` é o contrato visual e de interação. O shell PySide6 usa sidebar compacta e
`QStackedWidget` com seis destinos:

1. Início — entrada única e classificação real de vídeo, Shorts, playlist ou canal;
2. Resultados — itens, filtros, seleção e configuração real de vídeo/MP3/legendas;
3. Downloads — representação paginada da fila M6;
4. Histórico — consulta paginada das operações persistentes;
5. Configurações — preferências tipadas e validadas;
6. Diagnóstico — ambiente, dependências, banco, diretórios, espaço e logs limitados.

O tema centralizado em `presentation/theme.py` usa fundo quase preto, superfícies discretas e azul
elétrico. Model/view continua obrigatório para listas grandes. Operações lentas permanecem em
`QThread` ou facades assíncronas; generations e execution tokens descartam callbacks obsoletos.

## Telas e componentes

- Início roteia a URL pelo classificador do domínio, mantém foco inicial e aceita Enter/Ctrl+L.
- Resultados reutiliza `SourceTableModel`, `SelectionModel`, `MediaPanel` e `TranscriptPanel`.
  Formatos e faixas exibidos continuam vindo da descoberta real; transcode permanece explícito.
- Downloads acrescenta busca/filtros, estado vazio, métricas e capabilities conservadoras sem criar
  outra fila. A busca completa percorre páginas assíncronas de 200 registros.
- Histórico usa `HistoryService` e `HistoryUiFacade`; busca/filtros e paginação são SQL. Abrir
  arquivo/pasta reconsulta o ID, rejeita absoluto, traversal, UNC/drive, symlink escape, inexistente
  e qualquer destino fora de `results`.
- Configurações persistem destino, concorrência 1–4 (default 2) e defaults explícitos de mídia,
  MP3 e legenda. A gravação é atômica e uma tentativa inválida não substitui configuração válida.
- Diagnóstico apresenta NOX_FLOW/Python/SO, yt-dlp, FFmpeg, ffprobe, DB/schema, diretórios,
  escrita e espaço. Logs leem somente o tail de 64 KiB/200 linhas e sanitizam a saída.

## Acessibilidade e escala

O shell fornece foco inicial na URL, foco visual, nomes acessíveis nas ações/campos principais,
navegação por Tab/Shift+Tab, Enter/Espaço e atalhos Ctrl+L/Ctrl+1/Ctrl+2/Ctrl+3. Estados não usam
somente cor.

Smokes offscreen em 1024×640 com `QT_SCALE_FACTOR` 1.00, 1.25, 1.50 e 1.75 mantiveram janela
1024×640, navegação e ação primária visíveis. As larguras mínimas lógicas observadas por página
foram: Início 278, Resultados 642, Downloads 549, Histórico 664, Configurações 559 e Diagnóstico
586 px, além da sidebar. A validação visual em escala real do sistema/monitor e o smoke Windows
permanecem manuais e não foram executados neste ambiente Linux offscreen.

## Performance

Medição local determinística dos modelos, sem rede ou downloads reais:

| Volume | Resultados: carga | Resultados: selecionar | Downloads: busca completa | Histórico: 1ª página |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 0,124 ms | 1,570 ms | 0,405 ms / 1 página | 9,415 ms / 1 linha |
| 100 | 0,030 ms | 0,114 ms | 0,607 ms / 1 página | 2,393 ms / 100 linhas |
| 1.000 | 0,101 ms | 0,414 ms | 4,863 ms / 5 páginas | 2,900 ms / 100 linhas |
| 10.000 | 1,464 ms | 5,926 ms | 163,386 ms / 50 páginas | 2,802 ms / 100 linhas |

Downloads e Histórico não criam widget por linha. Histórico mantém 100 linhas por página;
Downloads mantém páginas de 200. Os testes de Resultados também preservam budgets de 1.500 ms
para carga, 400 ms para filtro e 300 ms para seleção de 10 mil itens.

## Testes e regressão

Foram adicionados testes unitários, integração e pytest-qt para shell, seis telas, teclado,
1024×640, matriz 1/100/1.000/10.000, settings, paths, diagnóstico/logs, histórico seguro,
Downloads, stale callbacks e paginação. A suíte principal continua offline; o único teste de rede
continua desmarcado.

O resultado exato do gate final é registrado na seção “Gate final” após a última execução. Os 15
testes de integração de mídia sintética são ignorados quando os binários controlados
`/tmp/noxflow-ffmpeg/{ffmpeg,ffprobe}` não existem; o ambiente atual também não possui FFmpeg ou
ffprobe no PATH.

## Agentes

- Arquitetura/auditoria: mapeou composition root, interfaces M2–M6, riscos de shutdown e ownership;
  somente leitura.
- UI/design/acessibilidade: mediu o layout M6 (mínimo anterior 1053 px), definiu o conteúdo do
  `DESIGN.md` e auditou teclado/escala; somente leitura.
- Testes/gates: estabeleceu baseline M6, inventariou lacunas e comandos; somente leitura.
- Histórico: implementou portas, service, query paginada, página e testes.
- Configurações/Diagnóstico: implementou config/store/service, páginas, diagnóstico/logs e testes.
- Downloads: aprimorou exclusivamente painel/modelo M6 e testes, preservando o core.
- Agente principal: contrato de design, shell, Início/Resultados, tema, wiring, acessibilidade,
  integração, documentação e verificação global.

## Limitações

- O smoke visual real em Windows e em monitores configurados em 125–175% não ocorreu; a matriz
  automatizada usou o plugin offscreen do Qt.
- FFmpeg/ffprobe não estão instalados no ambiente, portanto 15 testes sintéticos M5 ficaram SKIP.
- Abrir arquivo/pasta usa o handler local do sistema e só pode ser validado sem lançar aplicação
  externa nos testes automatizados.
- Não há repositório Git funcional neste diretório (`.git` ausente/inválido); diff/commit não
  participaram do gate.

## Gate final

- Ruff: PASS — `All checks passed!`
- Formatação: PASS — 194 arquivos formatados.
- mypy strict: PASS — 173 arquivos, zero issues.
- pytest offline: PASS — **814 passed, 15 skipped, 1 deselected, 0 failed, 0 xfailed** em
  29,62 s. Os skips são exclusivamente a integração M5 dependente dos binários controlados.
- `uv lock --check --offline`: PASS — 25 pacotes resolvidos.
- `uv build --offline`: PASS com o cache padrão existente; sdist e wheel 0.6.0 produzidos. A
  tentativa com um cache temporário vazio falhou por ausência de setuptools offline e não indica
  falha do projeto.
- processos yt-dlp/FFmpeg/ffprobe órfãos: PASS — nenhum processo encontrado após o gate.

## Critérios M7

| Critério | Estado | Evidência resumida |
| --- | --- | --- |
| fluxo principal pela GUI | PASS | Início → Resultados → fila/Downloads |
| seis telas ligadas ao core | PASS | shell e wiring da Foundation |
| nenhuma duplicação relevante do core | PASS | boundaries + facades/casos de uso |
| seleção/configuração em lote | PASS | M3/M4/M5 reutilizados e regressão |
| Downloads usa M6 | PASS | `QueueUiFacade`, paginação e tokens preservados |
| Histórico real e seguro | PASS | SQL paginado + revalidação de path |
| Configurações reais/persistentes | PASS | JSON tipado/atômico + concurrency runtime |
| Diagnóstico/logs | PASS | página assíncrona + tail limitado/sanitizado |
| volumes 1/100/1.000/10.000 | PASS | matriz automatizada e medições acima |
| teclado/foco/sem traps essenciais | NÃO VALIDADO | Home/atalhos cobertos; fluxo integral não automatizado |
| 1024×640 | NÃO VALIDADO | shell/Home cobertos; fluxo integral por todas as ações não comprovado |
| escala Qt 100–175% | PASS | quatro processos offscreen com `QT_SCALE_FACTOR` |
| escala real do SO/monitor | NÃO VALIDADO | ambiente gráfico físico indisponível |
| UI responsiva/callbacks obsoletos | PASS | QThread/facades/generations + regressão |
| shutdown/processos órfãos | NÃO VALIDADO | componentes e enqueue cobertos; FFmpeg ativo indisponível |
| regressão M2–M6 | PASS | suíte offline completa sem falhas |
| FFmpeg sintético M5 neste ambiente | NÃO VALIDADO | 15 skips; binários controlados ausentes |
| Ruff/formatação/mypy | PASS | gates finais acima |
| suíte offline selecionada | PASS | 814 passed, 15 skips, zero failures |
| migration M7 | PASS | não criada; schema existente suficiente |
| documentação | PASS | DESIGN, README, arquitetura, decisões e relatório |
| smoke Windows | NÃO VALIDADO | ambiente Windows indisponível |

## Versão e decisão

- Versão antes: `0.6.0`.
- Versão depois: `0.6.0`.
- Justificativa: o código M7 está integrado e os gates disponíveis passaram, mas a regra da etapa
  permite `0.7.0` somente após aprovação integral. Permanecem sem validação integral: teclado
  ponta a ponta, todas as ações em 1024×640, escala em monitor real, shutdown com FFmpeg ativo,
  smoke Windows e os 15 testes FFmpeg dependentes de binários externos.

Classificação: **M7 REPROVADA**.

Motivo exato: a implementação e todos os gates disponíveis passam, mas critérios obrigatórios não
foram integralmente comprovados neste ambiente: fluxo completo somente por teclado, todas as ações
essenciais em 1024×640, escala real do SO/monitor, shutdown com FFmpeg ativo e smoke Windows. Os 15
testes M5 com FFmpeg/ffprobe controlados também permaneceram SKIP. A versão não pode avançar até
essas evidências existirem.

---

## Fechamento M7.1 — 2026-08-13

### 1. Resumo

A M7.1 não adicionou funcionalidade nem iniciou a M8. Partiu do snapshot acima, removeu os skips
FFmpeg, provou shutdown com FFmpeg real, ampliou a automação de teclado e tornou os probes de
1024×640/escala reproduzíveis. Também corrigiu o diálogo de diagnóstico, que excedia a área lógica
equivalente a 1024×640 em 150% e 175%.

O estado final automatizado é saudável. A aprovação formal, porém, continua bloqueada apenas pelas
evidências que realmente exigem ambiente externo: teste físico em 1024×640/100–175%, teclado no
window manager real e smoke Windows. Esses itens não foram convertidos em PASS por inferência.

### 2. Agentes utilizados

| Agente | Função e tarefa | Arquivos/correções | Evidência |
| --- | --- | --- | --- |
| `m71_gate_audit` | baseline independente, gates, skips, banco e build | somente leitura | 814/15/1 inicial; lock/build/DB PASS |
| `m71_ffmpeg_shutdown` | FFmpeg M5 e shutdown/processos | `test_ffmpeg_shutdown_m71.py` | 20/20 PASS; PGID encerrado |
| `m71_gui_windows` | escala, 1024×640 e roteiro Windows | probe, teste multiprocesso, roteiro/checklist; diálogo responsivo | 4 escalas técnicas PASS |
| `m71_keyboard_e2e` | fluxo sem mouse automatizado | ampliou teste de 4 para 14 cenários | 14/14 PASS, repetido |
| `m71_qt_segfault` | investigação independente do crash transitório do gate | diagnóstico de lifecycle/estabilidade | registrado na revisão final abaixo |
| agente principal | integração, setup reprodutível, gates e documentação | fixture cross-platform, scripts e relatório | gate final integrado |

### 3. FFmpeg / ffprobe

O Linux x86_64 usou o build estático BtbN `N-126086-ge5ecfe8970-20260812`, origem indicada pela
página oficial de downloads do FFmpeg. O script `scripts/setup_m71_ffmpeg.sh` fixa o release
`autobuild-2026-08-12-13-15`, valida SHA-256
`cf55934e9faa1969bff4c3fc1e1352707c9c9384e4d7986388830a8c8a726913` e instala somente os dois
executáveis em `/tmp/noxflow-ffmpeg`. O tar/binários não são distribuídos pelo projeto.

- setup reproduzível: PASS;
- `test_ffmpeg_media_m5.py`: **19 passed**, incluindo os 15 antes ignorados e 4 parsers;
- suíte final com binários presentes: **zero skips**.

Sem binários controlados, a visão explícita permaneceu segura e informativa: **4 passed, 15
skipped**, todos com o path ausente no motivo. Com o ambiente controlado, os mesmos 15 foram
executados e aprovados; não houve rede em nenhuma das duas visões.

A fixture mantém o default Linux e aceita `NOXFLOW_TEST_FFMPEG`/`NOXFLOW_TEST_FFPROBE` para usar
executáveis controlados no Windows.

### 4. Shutdown

`test_ffmpeg_shutdown_m71.py` executa fonte `lavfi` infinita com `-re` pelo processor real, aguarda
objetivamente o processo vivo, confirma `PID == PGID`, encerra pelo caminho
`QueueScheduler.shutdown → CancellationSignal → FFmpegMediaProcessor.cancel` e exige:

- shutdown dentro de 5 segundos;
- task persistida como `CANCELLED`;
- zero workers ativos;
- nenhum membro vivo no grupo criado pelo teste.

Resultado: **PASS — 2 passed**. O segundo cenário prova que o orçamento total de 30 ms inclui um
callback de cancelamento bloqueante. Nenhum `killall`, busca/morte por nome, `sleep` cego ou
processo externo ao teste foi usado.

### 5. Teclado

A automação pytest-qt cobre 14 cenários: vídeo e playlist por Enter, Ctrl+L, sidebar, Ctrl+2,
tabs de Resultados, configuração de vídeo/MP3/capa, legenda/formato/enqueue, Downloads com Ctrl+F,
seleção/cancelamento, Histórico, Configurações, Diagnóstico, Esc, foco e nomes acessíveis.

- automação lógica Qt: **PASS — 14 passed**, repetida;
- teclado/window manager/leitor de tela reais: **NÃO VALIDADO**.

O checklist físico mínimo está em `docs/etapa_7_1_validacao_gui_windows.md`.

### 6. 1024×640

O probe cria Foundation isolada, percorre as seis páginas e tabs de Resultados e verifica todos os
controles essenciais como presentes e visíveis ou alcançáveis por scroll. O diálogo responsivo
passou a medir 553×334 na área lógica de 585×366 usada para representar 1024×640 a 175%.

- geometria técnica offscreen: **PASS**;
- monitor físico 1024×640 com todas as ações: **NÃO VALIDADO**.

### 7. Escala

| Escala | Processo Qt offscreen | Área lógica | Diálogo | Monitor físico |
| --- | --- | ---: | ---: | --- |
| 100% | PASS | 1024×640 | 660×500 | NÃO VALIDADO |
| 125% | PASS | 819×512 | 660×480 | NÃO VALIDADO |
| 150% | PASS | 683×427 | 651×395 | NÃO VALIDADO |
| 175% | PASS | 585×366 | 553×334 | NÃO VALIDADO |

Cada escala foi executada em processo novo com `QT_SCALE_FACTOR`; o DPR observado coincidiu com a
escala pedida. Isso comprova o comportamento técnico do Qt, não substitui monitor/driver físico.

### 8. Windows

Não há host Windows acessível nesta execução. Resultado: **NÃO VALIDADO**.

Foi criado `scripts/m71_smoke_windows.ps1`, que isola APPDATA/LOCALAPPDATA em path temporário com
espaços e Unicode, executa lock/sync/gates, resolve FFmpeg/ffprobe controlados, roda as quatro
escalas com backend `windows`, abre o app, coleta checklist de URL/mídia/fila/histórico/shutdown e
mantém um rastreador contínuo da árvore de PIDs durante toda a interação e valida somente os
descendentes pertencentes ao smoke. Artefatos esperados:
`m71-windows-smoke.log` e `m71-windows-results.json`.

### 9. Qualidade

Gate integrado final com FFmpeg presente:

- Ruff: **PASS — `All checks passed!`**;
- formatação: **PASS — 199 arquivos**;
- mypy strict: **PASS — 177 arquivos, zero issues**;
- pytest offline selecionado: **PASS — 849 passed, 0 skipped, 1 deselected**;
- execução integral anterior ao último teste de orçamento: **PASS — 848 passed, 0 skipped, 1
  deselected**.

Uma tentativa anterior encerrou com segfault nativo Qt durante um teste GUI. Ela não foi ocultada:
o teste isolado passou 10/10 e cinco sequências com o arquivo M7.1 passaram 75/75. O diagnóstico
apontou uma janela de teardown no teste, que observava `COMPLETED` antes de a QThread zerar; o teste
foi endurecido para aguardar `_thread is None`. O gate integral pós-correções passou 849/0/1.

### 10. Build

- `uv lock --check --offline`: **PASS — 25 pacotes**;
- `uv build --offline`: **PASS**;
- sdist: `noxflow-0.6.0.tar.gz`;
- wheel: `noxflow-0.6.0-py3-none-any.whl`;
- metadata do wheel: `Version: 0.6.0`.

### 11. Processos

Após M5, shutdown, probes e gates, a inspeção por linha de comando não encontrou processos
NOX_FLOW de yt-dlp, `/tmp/noxflow-ffmpeg/ffmpeg` ou `ffprobe`. Resultado: **PASS — zero órfãos
pertencentes ao NOX_FLOW/testes**.

### 12. Banco

Nenhuma mudança persistente exigiu schema novo. A cadeia permanece em `0004_m6_queue`, schema 4;
nenhuma migration M7/M7.1 foi criada. O recorte de banco da auditoria passou 33 testes.

### 13. Versão

- antes: `0.6.0`;
- depois: `0.6.0`.

Não houve bump porque critérios físicos obrigatórios e Windows permanecem sem evidência real.

### 14. Critérios M7.1

| Critério | Ambiente | Tipo | Resultado | Evidência |
| --- | --- | --- | --- | --- |
| 15 integrações FFmpeg | Linux | automático | PASS | M5 19/19, zero skips |
| Shutdown FFmpeg ativo | Linux | integração | PASS | scheduler/processor real, PGID vazio |
| Fluxo teclado lógico | GUI offscreen | automático | PASS | 14/14 cenários |
| Fluxo teclado físico | Linux/Windows | manual | NÃO VALIDADO | checklist não preenchido |
| 1024×640 técnico | Qt offscreen | automático | PASS | seis páginas, tabs e diálogo |
| 1024×640 físico | monitor | manual | NÃO VALIDADO | checklist não preenchido |
| 100% técnico | Qt offscreen | automático | PASS | DPR 1.0 |
| 125% técnico | Qt offscreen | automático | PASS | DPR 1.25 |
| 150% técnico | Qt offscreen | automático | PASS | DPR 1.5 |
| 175% técnico | Qt offscreen | automático | PASS | DPR 1.75 |
| 100–175% físico | monitor | manual | NÃO VALIDADO | checklist não preenchido |
| Smoke Windows | Windows | integração/manual | NÃO VALIDADO | roteiro pronto, sem host/log |
| Ruff/formatação/mypy | Linux | automático | PASS | 199/177, zero falhas |
| pytest completo offline | Linux | automático | PASS | 849/0/1 final; 848/0/1 anterior |
| lock/build | Linux | automático | PASS | 25 pacotes, wheel+sdist |
| processos órfãos | Linux | automático | PASS | zero processos próprios |
| regressão M2–M6 | Linux | automático | PASS | suíte integral sem falha |
| P1/P2 conhecidos | revisão | inspeção/teste | PASS | diálogo P2 corrigido; nenhum P1 aberto |

### 15. Decisão

**M7 REPROVADA**.

Bloqueios restantes, e somente eles:

1. fluxo completo somente por teclado em ambiente gráfico físico — **NÃO VALIDADO**;
2. todas as ações essenciais em monitor físico 1024×640 — **NÃO VALIDADO**;
3. escalas físicas 100%, 125%, 150% e 175% — **NÃO VALIDADO**;
4. smoke M7.1 em Windows com log/JSON preenchidos — **NÃO VALIDADO**.

FFmpeg, shutdown real, suíte sem skips, qualidade, build, lock, banco e processos órfãos estão
comprovados. A versão permanece 0.6.0 e a M8 não foi iniciada.

---

## Continuação M7.1 nativa no Windows — 2026-08-13

### Ambiente e setup

- Windows 11 Home 25H2, build `26200.9168`, AMD64; PowerShell Desktop 5.1.26100.9168.
- CPython 3.12.13 x64 gerenciado pelo uv; `.venv` Windows reconstruída do zero.
- uv 0.12.0; `uv sync --frozen --extra dev`: PASS, 25 pacotes compatíveis.
- PySide6 6.11.1 e yt-dlp 2026.07.04 importados pela `.venv`.
- FFmpeg/ffprobe BtbN GPL `N-125875-g5d4d3bdc61-20260731`, instalados via WinGet com
  verificação de hash do pacote.

Os comandos globais `python`/`python3` são aliases inválidos da Microsoft Store e o launcher `py`
não está instalado; o projeto usa a `.venv`/uv e não depende desses aliases.

### Correções Windows comprovadas

- O teste de shutdown FFmpeg deixou de ser POSIX-only. No Windows ele captura o `Popen`/PID
  pertencente ao NoxFlow, prova que está vivo antes do shutdown e encerrado depois, sem matar por
  nome ou enumerar processos globais.
- Subprocessos yt-dlp agora usam ownership cross-platform centralizado: sessão/grupo no POSIX e
  Job Object com `KILL_ON_JOB_CLOSE` no Windows. Uma integração nativa cria um descendente real e
  comprova que o cancelamento encerra a árvore pertencente.
- A captura de FFmpeg/ffprobe e filhos Python passou a decodificar UTF-8 explicitamente. Isso
  removeu o `UnicodeDecodeError` de CP1252 reproduzido em path com espaços e Unicode.
- Uma janela de teardown de `QThread` em `MediaPanel` foi corrigida. Antes da correção houve abort
  nativo intermitente; depois, 300 execuções focadas de lifecycle passaram sem abort.
- O script Windows deixou de aceitar prompts agregados/falsos positivos: registra checks
  individuais, sequência, timestamps, artefatos, PIDs próprios, medições e cleanup mesmo em erro.
  O arquivo usa UTF-8 com BOM para Windows PowerShell 5.1.

### Gate Windows final automatizado

- Ruff: **PASS** — `All checks passed!`.
- Formatação: **PASS** — 200 arquivos.
- mypy strict: **PASS** — 178 arquivos, zero issues.
- pytest offline com FFmpeg/ffprobe controlados: **PASS — 849 passed, 6 skipped, 1 deselected**
  em 46,25 s. Os seis skips restantes são provas explicitamente POSIX, dois casos de symlink
  indisponível no checkout Windows e um caso de SIGKILL inexistente no Windows; nenhum é skip M5.
- `test_ffmpeg_media_m5.py`: **19/19 PASS**; os 15 casos antes ignorados executaram.
- FFmpeg ativo + shutdown: **2/2 PASS** no Windows.
- `uv lock --check --offline`: **PASS**, 25 pacotes.
- `uv build --offline`: **PASS**; wheel e sdist `0.6.0`.
- Wheel: metadata `Version: 0.6.0`, migration `0004_m6_queue` e `py.typed` presentes.
- Banco temporário: revision `0004_m6_queue`, schema 4, integridade **PASS**.
- Processos NoxFlow/yt-dlp/FFmpeg/ffprobe órfãos após o gate: **zero**.

O roteiro `-AutomatedOnly` foi executado com backend Qt `windows` e produziu
`m71-windows-evidence/m71-windows-smoke.log` e
`m71-windows-evidence/m71-windows-automatic-results.json`. Os quatro probes técnicos
100/125/150/175% passaram, mas o JSON mantém corretamente teclado, 1024×640 e escala físicos como
`NÃO VALIDADO`.

### Smoke real parcial de rede e Unicode

Em `m71-windows-evidence/Vídeos São José`, usando um vídeo público, foram comprovados:

- análise real de URL e 30 formatos;
- vídeo 256×144 H.264/AAC, 5.571.480 bytes, validado por ffprobe;
- MP3 128 kbps com metadata e capa, 3.783.794 bytes, validado por ffprobe;
- legenda manual PT-BR VTT estruturalmente válida;
- path absoluto contendo espaços e caracteres Unicode.

O teste de rede separado passou 1/1. Shorts, playlist/canal, fluxo completo da fila, retry,
persistência de configurações e abertura física de arquivo/pasta não receberam uma execução
manual integral nesta continuação e permanecem `NÃO VALIDADO` no smoke de produto.

### Evidência física restante

O host possui monitores 1920×1080 e 1024×768; o segundo oferece área útil 1024×720 em DPI
96 (100%). Foi possível iniciar o entrypoint nativo e medir uma área cliente 1024×640, mas o
monitor não oferece modo de desktop 1024×640. O script endurecido rejeita 1024×768 como prova
física 1024×640. As escalas reais 125%, 150% e 175% também não foram configuradas/observadas.

| Critério pendente | Resultado Windows | Evidência |
| --- | --- | --- |
| 15 integrações FFmpeg M5 | PASS | M5 19/19, zero skips M5 |
| shutdown FFmpeg ativo | PASS | PID/handle próprio encerrado; 2/2 |
| árvore yt-dlp/filhos no cancelamento | PASS | Job Object + integração nativa |
| teclado automatizado | PASS | suíte pytest-qt incluída no gate 849 |
| teclado físico completo | NÃO VALIDADO | checklist manual não executado integralmente |
| 1024×640 técnico | PASS | backend Qt Windows e probes |
| desktop físico 1024×640 | NÃO VALIDADO | monitor disponível é 1024×768 |
| escala técnica 100–175% | PASS | quatro processos Qt Windows |
| escala real 100% | PASS | DPI 96 observado no monitor real |
| escala real 125/150/175% | NÃO VALIDADO | não configurada no sistema |
| vídeo/MP3/legenda/Unicode | PASS | artefatos reais validados por ffprobe/VTT |
| smoke completo do produto | NÃO VALIDADO | fluxo manual integral não concluído |

### Versão e decisão desta continuação

- Versão antes: `0.6.0`.
- Versão depois: `0.6.0`.
- Nenhuma migration M7.1 foi criada.

Os bloqueadores de código Windows encontrados foram corrigidos e os gates automatizados passam,
mas a regra da etapa proíbe inferir PASS físico. Permanecem sem evidência real integral o desktop
1024×640, escalas 125–175%, fluxo físico de teclado e o smoke manual completo. Por isso não há
bump para `0.7.0`.

Classificação da continuação Windows: **M7 REPROVADA**.
# Refinamento M7.2

## Problema e causa

A validação física revelou que a preferência genérica `pt` era encaminhada para a mesma
função usada pela seleção explícita de uma faixa. Como essa função exige igualdade exata,
uma faixa real `pt-BR` era rejeitada e a interface mostrava apenas o nome humano
`Portuguese (Brazil)` na mensagem. O nome não era a causa: faltava separar preferência
compatível de identidade explícita.

## Legendas e idiomas

- A seleção explícita continua exata e preserva o identificador real retornado pelo yt-dlp.
- A preferência `pt` aceita variantes portuguesas com ordem determinística `pt-BR`, `pt` e
  demais `pt-*`; uma preferência regional pode cair para `pt` quando a política permite.
- O modo de lote `Todos os idiomas` gera somente faixas descobertas, uma por idioma real,
  respeitando preferência manual/automática e deduplicação.
- `live_chat` permanece excluído. Manual e automática continuam sendo tipos de fonte;
  TXT, Markdown, SRT, VTT e JSON continuam sendo formatos de saída.
- A UI agora separa `Fonte da legenda`, `Idioma`, `Legenda disponível` e `Formato`, usa nomes
  humanos acompanhados da tag quando útil e preenche os idiomas individuais dinamicamente.

## UX anterior e nova

Os painéis de Legendas e Vídeo/MP3 exibiam simultaneamente execução imediata, operação em
lote e dois botões de fila. A superfície M7.2 mantém os use cases existentes, mas apresenta
um único botão primário `Adicionar à fila`, cujo texto e destino acompanham a seleção
atual. `Cancelar` aparece somente durante operação cancelável e `Nova operação` permanece
secundária. A área vazia de resultados foi reduzida.

## MP3 e erros

Com `Gerar MP3` desmarcado, qualidade e capa ficam funcional e visualmente desabilitadas.
Ao reativar MP3, ambos são habilitados imediatamente e preservam bitrate/capa escolhidos na
operação. Falhas inesperadas de mídia continuam registradas com traceback nos logs, enquanto
a interface oferece causa resumida quando segura e orienta o usuário ao Diagnóstico nos
demais casos.

## Testes

Foram adicionadas regressões para compatibilidade `pt`/`pt-BR`, fallback regional, idiomas
não portugueses, escolha explícita estrita, todos os idiomas/deduplicação, estados MP3 e
o botão primário unificado. O gate final M7.2 registrou Ruff e format aprovados, mypy strict
aprovado, 848 testes aprovados (22 skips existentes, 1 teste de rede desmarcado) e build
offline da versão `0.6.0` aprovado.
