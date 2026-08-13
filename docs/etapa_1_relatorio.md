# Relatório factual da Etapa 1

## Resumo executivo

Data: **2026-08-11**.

A fundação definitiva foi implementada sem iniciar recursos das etapas 2 a 8. A prova M0 foi
preservada e o novo pacote `noxflow` passou nas verificações locais de arquitetura, migração,
SQLite, configuração, diagnóstico e PySide6.

**Decisão provisória: M1 APROVADA COM RESSALVAS.** Tudo o que pertence à Etapa 1 e pode ser
comprovado no Linux foi implementado e validado. yt-dlp foi detectado pela coleta real; a ausência
local de FFmpeg/ffprobe foi reportada como aviso seguro e seus demais cenários permanecem cobertos
por mocks. A detecção integrada dessas duas ferramentas e a ausência de console do launcher gráfico
permanecem pendentes de validação no Windows. Nenhum acesso ao Windows ocorreu nesta rodada.

**Estado de continuidade em 2026-08-11:** `APROVADA PARA CONTINUIDADE NO LINUX — validação final
do Windows adiada.` As três pendências Windows permanecem factuais e não foram reclassificadas.

## Referências e estado inicial

Não estavam presentes `ARQUITETURA_NOXFLOW_JSON.md`, `Plano_Mestre_NoxFlow_V1.md`,
`Arquitetura_YT_Download_V1.md` nem um `AGENTS.md` físico no diretório. A especificação fornecida na
sessão foi a autoridade. O diretório também não era um repositório Git; portanto não houve commit,
push, PR ou índice a alterar. Arquivos `.omx`, a M0 e 154 MB de mídia ignorada foram preservados.

Baseline anterior às alterações:

```text
ruff check .                  aprovado
ruff format --check .         26 arquivos formatados
mypy --no-incremental         23 arquivos sem problemas
pytest -q                     25 aprovados, 1 desmarcado
```

## Ambiente e versões locais

| Componente | Versão |
|---|---|
| Ambiente local | Linux 6.6.87.2 WSL2 x86_64, glibc 2.39 |
| Python | CPython 3.12.3, 64 bits |
| PySide6 | 6.11.1 |
| SQLAlchemy | 2.0.51 |
| Alembic | 1.18.5 |
| yt-dlp | 2026.07.04 |
| pytest | 9.1.1 |
| pytest-qt | 4.5.0 |
| mypy | 2.3.0 |
| Ruff | 0.16.2 |

As versões novas foram confrontadas com os metadados oficiais do PyPI e fixadas no projeto. O
`uv.lock` foi atualizado. O wheel e o sdist foram construídos offline; um smoke importou o pacote
diretamente do wheel, aplicou a migração empacotada e confirmou a revisão `0001_m1_foundation`.

## Arquitetura implementada

```text
src/noxflow/
├── domain/          tipos, enums, valores e erros sem frameworks
├── ports/           protocolos internos da fundação
├── application/     caso de uso RunDiagnostics
├── config/          configuração e caminhos tipados
├── adapters/
│   ├── database/    SQLAlchemy, SQLite e migrações Alembic empacotadas
│   ├── diagnostics/ agregação técnica
│   ├── filesystem/  QStandardPaths, JSON atômico e logs
│   └── media/       inspeção cancelável de ferramentas
├── presentation/    janela, diálogo, trabalhador e erro global PySide6
└── bootstrap/       composition roots gráfico, diagnóstico e migração
```

O teste de fronteiras analisa a AST e impede dependências externas no domínio/portas/aplicação e
imports de adaptadores na apresentação. O bootstrap é o único composition root.

## Banco e migração

A revisão `0001_m1_foundation` cria `sources`, `videos`, `source_videos`, `subtitle_tracks`,
`analysis_runs`, `jobs`, `artifacts`, `attempts`, `settings` e `schema_info`, além da tabela Alembic.
Foreign keys, checks, uniques e índices foram inspecionados. Não há blobs, segredos ou registros
fictícios; somente `schema_info('noxflow', 1)` identifica o contrato.

`alembic_version` controla a revisão física. `schema_info.schema_version` representa a geração
lógica e não replica a revisão. Foram comprovados banco inexistente, reaplicação idempotente,
revisão atual, caminho Unicode/com espaços, independência do diretório corrente, foreign keys,
constraint inválida, persistência mínima, rollback, UTC consciente, corrupção/esquema parcial
preservados, comparação do metadata e inicializações concorrentes em threads e processos. O lock de
arquivo possui ramos POSIX e Windows; apenas o ramo POSIX foi executado nesta sessão.

## Diagnóstico e interface

O relatório tipado contém Python, arquitetura, sistema, versão do NoxFlow, yt-dlp, FFmpeg, ffprobe,
banco, revisão, caminhos sanitizados e espaço livre. Subprocessos usam listas explícitas,
`shell=False`, timeout, cancelamento e `CREATE_NO_WINDOW` no Windows. A coleta real local encontrou
yt-dlp e a revisão do banco; FFmpeg/ffprobe não existem no WSL e produziram aviso, como esperado.

A janela mínima e o diálogo abriram em modo offscreen, configuração limitada ao ambiente de testes.
O diagnóstico real foi executado em `QThread`, retornou à UI e encerrou sem processo externo órfão.
Testes GUI cobrem abertura, diálogo único, foco, responsividade, resultado, erro seguro, clipboard
sanitizado, fechamento durante coleta e fechamento da janela principal sem sinal tardio para widgets
encerrados.

## Correções durante a implementação

1. A transação do Alembic era revertida após um `PRAGMA`; um commit explícito antes do contexto de
   migração corrigiu a revisão vazia e recebeu teste de criação/idempotência.
2. A entrada não visual passou a mapear falha de bootstrap para JSON seguro, sem traceback.
3. Resultados futuros passaram a usar `DownloadLocation`, não um caminho construído manualmente.
4. A migração passou a usar lock entre threads e processos locais; quatro processos simultâneos
   convergem para a mesma revisão.
5. O diagnóstico passou a rejeitar revisão, versão lógica ou estrutura parcial mesmo quando o
   marcador Alembic parece atual, além de executar `quick_check` e `foreign_key_check`.
6. Datas persistentes passaram a RFC 3339 UTC com rejeição de valores sem timezone.
7. Temporários passaram a ser derivados de `QStandardPaths.TempLocation`.
8. Saídas vazias ou não reconhecíveis de FFmpeg/ffprobe deixaram de ser aceitas como versões.
9. Sanitização passou a cobrir também cabeçalhos Authorization/Cookie e stdout cp1252 passou a ser
   reconfigurado para JSON UTF-8.
10. As CLIs de diagnóstico e migração passaram a mapear todas as falhas sem traceback público.
11. O encerramento passou a limitar a um diálogo, desconectar sinais, cancelar o subprocesso e
    aguardar a thread, inclusive ao fechar a janela principal.
12. O bootstrap passou a ativar um logger INFO de contingência antes de ler a configuração e a
    reconfigurá-lo depois, preservando detalhes sanitizados até em falhas de configuração.
13. Os entry points de console e GUI receberam testes próprios de grupo, alvo importável e
    independência de caminho com espaços e Unicode.
14. O teste do inspetor externo passou a fixar a lista de argumentos quando o executável está em um
    caminho com espaço.
15. A suíte GUI passou a verificar título/versão exatos e a percorrer a fundação real — migração,
    diagnóstico e retorno pelo trabalhador — em diretório temporário isolado.

## Arquivos alterados

Como o diretório fornecido não possui metadados Git, o inventário foi apurado pela superfície da
Etapa 1, sem atribuir arquivos preexistentes da M0 como alterações desta etapa:

- raiz e empacotamento: `pyproject.toml`, `uv.lock`, `README.md` e `.gitignore`;
- documentação: `docs/arquitetura.md`, `docs/banco_e_migracoes.md`, `docs/desenvolvimento.md`,
  `docs/etapa_1_smoke_windows.md` e este relatório;
- produto: `src/noxflow/__init__.py`, `src/noxflow/__main__.py` e todos os módulos sob
  `src/noxflow/{domain,ports,application,config,adapters,presentation,bootstrap}`;
- migração empacotada: `src/noxflow/adapters/database/migrations/`, incluindo `env.py`,
  `script.py.mako` e a revisão `versions/0001_initial_foundation.py`;
- testes da M1: módulos sob `tests/{unit,integration,gui}` e os fixtures de
  `tests/conftest.py` relacionados à fundação definitiva, incluindo `tests/unit/test_launchers.py`,
  `tests/unit/test_foundation_diagnostics.py` e `tests/gui/test_foundation_gui.py`;
- ambiente local: `.gitignore` passou a excluir também `.venv-windows-m1/`; nenhum ambiente foi
  removido ou movido.

## Verificações finais locais

```text
ruff check .                  aprovado
ruff format --check .         82 arquivos formatados
mypy --no-incremental         73 arquivos, zero problemas em modo strict
pytest -q                     83 aprovados, 1 desmarcado
migração e integração SQLite  aprovadas
testes unitários              65 aprovados
integração de banco           11 aprovados
pytest-qt                     7 aprovados
teste de arquitetura          aprovado
testes de launchers           3 aprovados
smoke da janela               aprovado em modo offscreen
smoke do diálogo real         aprovado; revisão 0001_m1_foundation
wheel e sdist                 construídos offline
smoke do wheel                migração, revisão e entry points aprovados
```

O teste desmarcado é o teste opcional de rede preservado da M0. A M1 não depende de rede.

## Rodada final de validação Linux

O ambiente Linux foi sincronizado por `uv sync --frozen --extra dev`, sem alteração do lockfile ou
instalação global. Além do gate completo, foram executados separadamente testes de banco/migração,
diagnóstico, arquitetura, interface e launchers.

A coleta real, usando caminhos temporários substituídos pelo adaptador de teste, retornou:

- estado geral `warning`, pois FFmpeg e ffprobe não existem no `PATH` deste Linux;
- yt-dlp disponível, versão `2026.07.04`;
- FFmpeg e ffprobe indisponíveis com detalhe `não encontrado no PATH`;
- banco disponível, revisão `0001_m1_foundation` e versão lógica 1;
- seis categorias de caminhos, sem dependência do diretório corrente.

Os testes determinísticos cobrem ferramenta disponível/ausente, versão válida, saída inesperada,
timeout, erro de execução, sanitização, argumentos explícitos, `shell=False` e agregação. A ausência
específica de binários neste Linux não é usada como prova negativa do comportamento no Windows.

Os launchers são entry points padrões do pacote: `noxflow`, `noxflow-diagnose` e
`noxflow-migrate` em `console_scripts`, e `noxflow-gui` em `gui_scripts`. Três novos testes conferem
grupos, alvos importáveis, ausência de caminhos absolutos e carregamento após mudar para diretório
com espaços e Unicode. O wheel reconstruído offline preservou os quatro entry points nos grupos
corretos. O modo sem console permanece pendente de validação real no Windows. O roteiro único para
essa execução está em `docs/etapa_1_smoke_windows.md`.

## Matriz da Porta M1

| # | Critério | Estado | Evidência |
|---:|---|---|---|
| 1 | estrutura de camadas | aprovado | novo pacote e teste AST |
| 2 | domínio independente | aprovado | somente biblioteca padrão/domínio |
| 3 | portas e adaptadores | aprovado | protocolos e implementações separados |
| 4 | QStandardPaths | aprovado | adaptador Qt e injeção substituível |
| 5 | configuração segura | aprovado | defaults, validação e gravação atômica |
| 6 | logs rotativos/sanitizados | aprovado | UTF-8, limite, backups e testes |
| 7 | SQLite funcional | aprovado | integração e persistência mínima |
| 8 | migração inicial | aprovado | revisão aplicada por Alembic |
| 9 | segunda inicialização | aprovado | mesma revisão, sem duplicação |
| 10 | esquema completo | aprovado | dez tabelas previstas |
| 11 | foreign keys/constraints | aprovado | PRAGMA e inspeção/teste de violação |
| 12 | diagnóstico tipado | aprovado | DTOs de domínio e agregação |
| 13 | yt-dlp detectado | aprovado | versão 2026.07.04 na coleta real Linux e mocks |
| 14 | FFmpeg detectado | pendente de validação no Windows | ausência Linux segura; cenários em mocks |
| 15 | ffprobe detectado | pendente de validação no Windows | ausência Linux segura; cenários em mocks |
| 16 | janela mínima | aprovado | smoke e pytest-qt |
| 17 | UI responsiva | aprovado | trabalhador em QThread e teste |
| 18 | erro global | aprovado | excepthook visual e logs técnicos |
| 19 | fechamento limpo | aprovado | cancelamento, espera e ausência de sinais tardios no Linux |
| 20 | sem console no Windows | pendente de validação no Windows | `gui_scripts` e alvo validados estaticamente |
| 21 | Ruff | aprovado | zero ocorrências |
| 22 | format check | aprovado | todos os arquivos formatados |
| 23 | mypy strict | aprovado | zero problemas |
| 24 | pytest | aprovado | 83 aprovados; rede desmarcada por padrão |
| 25 | pytest-qt | aprovado | sete testes GUI, um com fundação real |
| 26 | documentação factual | aprovado | README e documentação da M1 atualizados |

## Limitações e itens adiados

- A rodada Windows restante deve confirmar detecção integrada de FFmpeg/ffprobe, launcher gráfico
  sem console, janela/reabertura, diagnóstico, idempotência, logs, caminhos e o ramo `msvcrt` do
  lock. O roteiro único também confirma encerramento sem órfãos.
- URL, metadados funcionais, mídia, legendas, playlist, canal, fila, acabamento e instalador continuam
  expressamente adiados para suas etapas próprias.
- A interface é intencionalmente temporária e não representa o design final.

## Recomendação

A continuidade funcional no Linux está autorizada. A validação final do Windows continua limitada
ao roteiro `docs/etapa_1_smoke_windows.md` e não ocorreu durante a Etapa 2.
