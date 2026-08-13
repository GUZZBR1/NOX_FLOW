# Relatório factual da Etapa 3

## 1. Objetivo e decisão

Data: **2026-08-12**. Ambiente: Linux/WSL2, CPython 3.12.3.

A Etapa 3 conclui suporte a playlist/canal, análise progressiva, cancelamento parcial, tabela
model/view, filtros combinados, seleção em massa e escala de 10.000 itens sem implementar download,
legendas, fila ou qualquer função M4+.

**Decisão: M3 APROVADA.**

## 2. Estado inicial

A M2 estava aprovada com 159 testes. Ao iniciar a auditoria M3, já existia uma implementação parcial
e 313 testes passavam, porém Ruff tinha 62 ocorrências, mypy não passava, resultados finais tinham
contagem zero, estados recuperáveis/cancelados eram classificados incorretamente, o timeout de
origem podia bloquear em `readline`, documentação era M2 e os artefatos 0.2.0 não continham M3.

## 3. Escopo implementado

- classificação/normalização segura de VIDEO, PLAYLIST e CHANNEL;
- streaming de playlist/canal via yt-dlp raso e sem mídia;
- lotes de até 64 itens ou 16 ms, estados finais explícitos e itens parciais preservados;
- cancelamento antes/durante o worker, watchdog de timeout e encerramento do grupo POSIX;
- modelos tipados de origem/item, indisponibilidade segura e deduplicação por `video_id`;
- tabela Qt virtualizada, cinco famílias de filtros e quatro ações de seleção;
- contadores visíveis/totais e confirmação acima de 50 itens;
- testes locais de 10.000 itens no modelo e no painel completo.

## 4. Arquitetura

O fluxo permanece `presentation → application → ports/domain ← adapters`. A UI usa `QThread` e não
conhece yt-dlp, subprocesso, SQL ou banco concreto. O adaptador converte cada JSON externo para
`SourceItem` antes de chamar a porta. Gerações estão presentes no caso de uso e nos sinais Qt.

## 5. Arquivos

Criados nesta conclusão:

- `docs/playlist_canal.md`;
- `docs/etapa_3_relatorio.md`;
- `tests/integration/test_source_analysis_integration.py`.

Principais arquivos M3 revisados/alterados:

- `domain/source.py`, `domain/source_url.py`, `domain/selection.py`;
- `ports/source.py`, `application/source_analysis.py`, `adapters/media/ytdlp_source.py`;
- `presentation/source_analysis.py`, `source_table_model.py`, `source_selection_bar.py`;
- testes unitários/GUI M3, `README.md`, `pyproject.toml`, `uv.lock` e documentação arquitetural.

## 6. Banco, cache e migrações

Nenhuma migração foi necessária. O schema M1 já possui contratos de fontes/vídeos, mas a M3 não
cria catálogo. Resultados, seleção, índice linha/ID e cache de deduplicação existem somente durante a
sessão, limitados ao número de itens conhecidos, e são descartados ao limpar/encerrar.

## 7. Filtros

`QSortFilterProxyModel` combina título Unicode case-insensitive, intervalo de data, duração mínima e
máxima, disponibilidade e estado local com AND. Data/duração ausente é excluída quando o filtro
correspondente está ativo. Alterar filtros não altera o conjunto de seleção.

## 8. Seleção e contadores

Seleção individual e em massa usa `video_id`. “Tudo visível” respeita o proxy; “toda a origem” usa
todos os itens conhecidos e pede confirmação acima de 50; “desmarcar visíveis” preserva ocultos;
“desmarcar tudo” limpa globalmente. O painel mostra analisados, visíveis, selecionados visíveis e
selecionados totais. Mudanças em massa geram uma faixa `dataChanged`, não 10.000 sinais individuais.

## 9. Análise progressiva, erros e cancelamento

O stdout é lido linha a linha e convertido na fronteira. O caso de uso agrupa callbacks e retorna
itens/contagem reais. NETWORK/TIMEOUT/NO_RESULTS/PROCESS_FAILED são recuperáveis; cancelamento vira
`CANCELLED_PARTIAL`; falhas estruturais permanecem fatais. Cancelamento solicitado antes do worker
é preservado, itens já entregues permanecem e callbacks de geração antiga são ignorados. Se o
subprocesso resistir ao SIGTERM, o adaptador escala para SIGKILL após 50 ms e mantém a classificação
de cancelamento; uma integração real cobre esse cenário adversarial.

## 10. Performance e memória

O cenário determinístico de 10.000 vídeos cobre carga, filtros simples/compostos, acesso à última
linha, seleção individual, tudo visível, toda a origem, limpeza e contadores. Há uma lista de itens,
um índice ID/linha e conjuntos de IDs; não há widget por linha, JSON bruto, thumbnail, mídia ou cache
sem limite. O Qt cria apenas a visualização necessária às linhas visíveis.

## 11. Testes unitários, integração e pytest-qt

- unidade: URL/domínio/aplicação/adaptador/modelo/filtros/seleção/10.000;
- integração: subprocesso real sintético com streaming, timeout em stdout bloqueado, cancelamento de
  árvore POSIX e ausência de mídia;
- pytest-qt: playlist/canal, progressão, filtros, contadores, seleção, confirmação, cancelamento,
  nova execução, fechamento e painel com 10.000 itens;
- regressão: toda a suíte M1/M2/M3 executada.

## 12. Segurança e escopo

O fluxo usa lista de argumentos, `shell=False`, `--ignore-config`, `--no-plugin-dirs`,
`--no-cache-dir`, `--no-js-runtimes`, `--no-remote-components`, `--skip-download` e
`--flat-playlist`. Não usa cookies/login/autenticação. Linhas/stdout/stderr/textos têm limites,
detalhes são sanitizados e valores ausentes são normalizados. Não há FFmpeg, mídia, legenda,
transcrição, thumbnail, fila, IA ou função M4+.

## 13. Gate final

Executado após a última alteração de fonte:

```text
ruff check .                  aprovado
ruff format --check .         114 arquivos formatados
mypy                          101 arquivos, zero erros (strict)
pytest -q                     322 aprovados, 1 rede desmarcado
uv lock --check --offline     25 pacotes, íntegro
uv build --offline            wheel e sdist 0.3.0 construídos
```

O cache global do uv tornou-se somente leitura; o gate offline usou uma cópia temporária gravável do
mesmo cache, sem rede e sem alterar dependências. O teste de rede comum permaneceu desmarcado.

## 14. Artefatos e smoke

- `noxflow-0.3.0-py3-none-any.whl`: 80.433 bytes, SHA-256
  `fbf72b73363259fdf21c82adeb8087576f148c6d99b5ffac762fda8113065fd6`;
- `noxflow-0.3.0.tar.gz`: 57.883 bytes, SHA-256
  `ad83973f8adb85ecad34cf5daf49d3d064b28ba659d423bb0f7b347be5db4727`.

Os 68 arquivos Python de `src/` foram comparados byte a byte com wheel e sdist: zero diferenças.
Um ambiente uv vazio instalou o wheel local com `--no-deps`; import, versão 0.3.0 e parsing de
playlist passaram. Os artefatos 0.2.0 obsoletos foram removidos de `dist/` e podem ser reconstruídos
a partir do snapshot M2, se necessário.

## 15. Processos, mídia e limitações

Após os gates, não havia processo yt-dlp/NoxFlow ativo. A M3 não criou mídia. Os arquivos de mídia
existentes em `test-results/real-2026-08-11` são evidência M0 anterior e foram preservados.

Limitações intencionais: total de canal pode ser desconhecido; progresso é indeterminado nesse caso;
item sem ID estável não pode ser selecionado e é ignorado; conteúdo privado/autenticado/bloqueado não
é contornado; nenhuma validação Windows foi feita, conforme o escopo.

## 16. Matriz da Porta M3

| # | Critério | Estado | Evidência |
|---:|---|---|---|
| 1–5 | vídeo, playlist, canal e rejeições seguras | aprovado | domínio/URL e testes |
| 6–14 | progressão, cancelamento, parcial, nova análise, órfãos | aprovado | aplicação, GUI e integração |
| 15–20 | limites arquiteturais e normalização | aprovado | AST, portas e adaptador |
| 21–24 | model/view, sem widget por linha, carga gradual, volume | aprovado | tabela e testes 10k |
| 25–31 | título/data/duração/disponibilidade/estado/combinação/seleção | aprovado | proxy e testes |
| 32–41 | quatro operações, confirmação, identidade e contadores | aprovado | seleção, GUI e 10k |
| 42–46 | escala e memória controlada | aprovado | testes unitário e painel 10k |
| 47–50 | sem shell/cookies/mídia/M4+ | aprovado | argumentos, integração e revisão |
| 51–60 | lint, formato, mypy, pytest, regressão, lock e docs | aprovado | gate final |
| 61–65 | build final, equivalência, smoke e bloqueios | aprovado | hashes, 68/68 e smoke wheel |

## 17. Resultado final

Todos os 65 critérios aplicáveis da Porta M3 estão aprovados. Não há pendência interna conhecida e
nenhuma funcionalidade da M4 foi iniciada.

**M3 APROVADA**
