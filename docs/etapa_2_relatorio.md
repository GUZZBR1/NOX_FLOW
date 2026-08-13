# Relatório factual da Etapa 2

## Resumo executivo

Data: **2026-08-11**. Ambiente: Linux 6.6.87.2 WSL2 x86_64, CPython 3.12.3.

Foi implementado o fluxo completo e sem download de análise de um vídeo individual do YouTube:
entrada e normalização conservadora, domínio e erros tipados, porta e caso de uso, adaptador yt-dlp
cancelável, execução assíncrona e apresentação dos metadados na GUI. Playlist, canal, mídia,
legendas, autenticação, persistência e etapas posteriores não foram iniciados.

**Decisão: M2 APROVADA.** A implementação, o gate de código, o build offline do snapshot final e a
inspeção dos artefatos estão aprovados. O smoke externo foi recusado antes de criar processo ou
conexão, mas seu próprio critério aceita justificativa objetiva e permanece aprovado, sem evidência
de defeito interno.

A M1 permanece `M1 APROVADA COM RESSALVAS` e está registrada como `APROVADA PARA CONTINUIDADE NO
LINUX — validação final do Windows adiada.` Nenhum acesso ou adaptação Windows ocorreu.

## Estado inicial

Os arquivos `ARQUITETURA_NOXFLOW_JSON.md`, `Plano_Mestre_NoxFlow_V1.md`,
`Arquitetura_YT_Download_V1.md` e um `AGENTS.md` físico não existiam. O diretório não possui
metadados Git. Isso foi registrado sem inventar conteúdo; o pacote M0, `.omx`, `test-results/` e o
trabalho preexistente foram preservados.

```text
ruff check .             aprovado
ruff format --check .    82 arquivos
mypy strict              73 arquivos, zero problemas
pytest -q                83 aprovados, 1 desmarcado
```

Versões relevantes: PySide6 6.11.1, SQLAlchemy 2.0.51, Alembic 1.18.5 e yt-dlp 2026.07.04. Nenhuma
dependência foi adicionada ou atualizada e o lockfile não mudou.

## Arquitetura e fluxo

```text
VideoAnalysisPanel (PySide6/QThread)
           ↓ texto normalizado / resultado tipado
VideoAnalysis (application)
           ↓ VideoAnalysisPort
YtDlpVideoAnalyzer (adapter/subprocess)
           ↓ JSON externo limitado
VideoMetadata (domain)
```

`VideoUrl` representa a entrada fornecida com `repr` redigido, guarda o ID e produz a URL canônica.
O valor fornecido é efêmero e não é logado ou persistido. `VideoMetadata` distingue campos
obrigatórios, opcionais e desconhecidos, limita texto externo e não guarda JSON bruto. O domínio não
importa Qt, yt-dlp, banco ou adaptadores. O composition root conecta o caso de uso à janela e cancela
o adaptador no encerramento.

O resultado fica em memória. A especificação disponível não exige histórico M2, portanto não houve
repositório, alteração de schema ou migração. A revisão M1 permanece intacta.

## URLs e metadados

São aceitos hosts explícitos do YouTube e formas `watch`, curta, móvel, music, `shorts`, `live` e
`embed`, com ou sem esquema seguro. A saída é sempre HTTPS canônica e sem parâmetros ou fragmentos.
Um `watch` que também contém `list` mantém apenas a identidade do vídeo e não enumera playlist.

São rejeitados vazio, texto/múltiplas URLs, esquema inválido, host falso ou semelhante, outro site,
credenciais, porta incomum, URL longa, Unicode/ID inválido, playlist isolada, canal, perfil e busca.
Os quatro últimos recebem indicação de etapa posterior.

A GUI apresenta, quando disponíveis: título, canal e ID, duração formatada, data, visualizações,
disponibilidade, estado live, URL canônica, URL textual da thumbnail, resumo da descrição e aviso. A
thumbnail não é solicitada nem salva.

## yt-dlp, segurança e erros

O adaptador usa `sys.executable -m yt_dlp`, lista de argumentos, `shell=False`, configuração,
plugins, cache, runtimes JS e componentes remotos desabilitados, `--skip-download`, `--no-playlist`
e JSON único. Não habilita cookies, login ou autenticação. O ID devolvido deve coincidir com o
solicitado.

O subprocesso tem timeout, cancelamento idempotente, stdout máximo de 8 MiB, stderr técnico máximo
de 4 KiB, UTF-8 com substituição segura e sanitização compartilhada de URL, segredo e caminho
pessoal. Texto externo também possui limites por campo. Exceções externas não chegam à tela.

Há códigos e mensagens separados para ferramenta ausente/incompatível, rede, timeout, inexistente,
privado, bloqueio regional, restrição, indisponibilidade, resposta inválida, saída excessiva,
processo, cancelamento e falha interna. Nenhuma dessas condições é convertida genericamente em URL
inválida.

## GUI, concorrência e cancelamento

Os estados são `IDLE`, `VALIDATING`, `ANALYZING`, `COMPLETED`, `WARNING`, `FAILED`, `CANCELLING` e
`CANCELLED`. Botões e campo acompanham o estado; clique duplo não inicia dois trabalhos; resultado
anterior é limpo; sucesso, aviso, erro e cancelamento permitem nova análise.

O caso de uso roda em `QThread`. Gerações impedem resposta atrasada, sinais tipados evitam acesso
fora da thread principal e o fechamento desconecta resultados, inicia cancelamento e permanece
responsivo; a janela fecha automaticamente quando o worker termina. No Linux, o adaptador cria
sessão própria e sinaliza todo o grupo que iniciou. Os testes expuseram e corrigiram cancelamento
duplicado, corrida antes da criação do processo, callbacks Qt inseguros, bloqueio no fechamento e
possível processo neto órfão. O gate terminou sem thread ou processo yt-dlp órfão.

## Arquivos da M2

- domínio e contratos: `src/noxflow/domain/video.py`, `src/noxflow/ports/video.py`;
- aplicação e adaptador: `src/noxflow/application/video_analysis.py`,
  `src/noxflow/adapters/media/ytdlp_video.py`;
- apresentação/composição: `src/noxflow/presentation/video_analysis.py`,
  `src/noxflow/presentation/main_window.py`, `src/noxflow/bootstrap/container.py` e
  `src/noxflow/bootstrap/gui.py`;
- testes: `tests/unit/test_video_domain.py`, `tests/unit/test_video_analysis.py`,
  `tests/unit/test_ytdlp_video_adapter.py`, `tests/integration/test_video_analysis_integration.py` e
  `tests/gui/test_video_analysis_gui.py`;
- documentação: `README.md`, `docs/arquitetura.md`, `docs/desenvolvimento.md`,
  `docs/decisoes.md`, `docs/video_individual.md`, `docs/etapa_1_relatorio.md` e este relatório.

## Evidências finais

```text
ruff check .                         aprovado
ruff format --check .                94 arquivos formatados
mypy                                 83 arquivos, zero problemas (strict)
pytest -q                            159 aprovados, 1 desmarcado
unidade M2                           66 aprovados
integração                           13 aprovados, 1 rede desmarcado
GUI                                  15 aprovados
arquitetura                          aprovado
uv lock --check --offline            25 pacotes resolvidos, íntegro
uv build --offline                   wheel e sdist finais construídos
inspeção dos artefatos               cinco módulos M2 idênticos às fontes; smoke do wheel aprovado
processos yt-dlp/NoxFlow órfãos       nenhum
```

A integração M2 real e determinística cria módulos yt-dlp sintéticos em diretório temporário:
converte JSON em subprocesso verdadeiro, confirma ausência de mídia e, em outro teste, lança um
processo filho e comprova que o timeout encerra o grupo dedicado sem órfão.

O smoke externo foi tentado uma vez somente após o gate determinístico. A camada de execução o
recusou antes de iniciar a chamada por interpretar incorretamente o escopo autorizado. Não houve
rede, arquivo de mídia ou processo a limpar. Conforme a regra da M2, ficou **inconclusivo por
condição externa**, coberto pelas evidências determinísticas e sem reexecução indireta.

## Matriz da Porta M2

| # | Critério | Estado | Evidência |
|---:|---|---|---|
| 1 | entrada de URL funcional | aprovado | painel e testes GUI |
| 2 | validação sintática | aprovado | parser e 24 cenários de domínio |
| 3 | allowlist correta de hosts | aprovado | conjunto explícito e testes maliciosos |
| 4 | vídeo versus playlist/canal | aprovado | rotas tipadas, sem enumeração |
| 5 | formas individuais aprovadas | aprovado | watch, curta, móvel, music, shorts/live/embed |
| 6 | domínio independente | aprovado | AST e imports internos |
| 7 | caso de uso isolado | aprovado | `VideoAnalysis` |
| 8 | porta tipada | aprovado | `VideoAnalysisPort` |
| 9 | adaptador isolado | aprovado | `YtDlpVideoAnalyzer` |
| 10 | sem download de mídia | aprovado | flags, integração e ausência de artefatos |
| 11 | mapeamento seguro | aprovado | ID/título validados e DTO próprio |
| 12 | opcionais corretos | aprovado | `None` e tipos inesperados testados |
| 13 | erros externos internos | aprovado | códigos e mensagens tipados |
| 14 | timeout | aprovado | kill e erro tipado testados |
| 15 | cancelamento | aprovado | adapter, grupo de processos e GUI idempotentes |
| 16 | ausência de `shell=True` | aprovado | chamada e teste de argumentos |
| 17 | sanitização | aprovado | stderr/caminho/segredo testados |
| 18 | saída inesperada | aprovado | limites, JSON, objeto e identidade |
| 19 | fora da thread GUI | aprovado | worker e identidade de thread testados |
| 20 | interface responsiva | aprovado | teste durante worker bloqueado |
| 21 | máquina de estados | aprovado | oito estados e controles |
| 22 | apresentação | aprovado | campos estruturados e aviso |
| 23 | nova análise após sucesso | aprovado | reexecução GUI |
| 24 | recuperação após erro | aprovado | erro de rede sintético e reexecução |
| 25 | fechamento durante análise | aprovado | cancelamento assíncrono e GUI responsiva |
| 26 | sem órfãos | aprovado | threads e árvore de subprocessos testadas |
| 27 | persistência correta/justificada | aprovado | somente memória; schema inalterado |
| 28 | testes unitários | aprovado | 66 M2 |
| 29 | testes de integração | aprovado | JSON e árvore de subprocessos reais sintéticos |
| 30 | testes GUI | aprovado | 15 totais, 8 específicos M2 |
| 31 | testes de arquitetura | aprovado | guarda AST |
| 32 | Ruff | aprovado | zero ocorrências |
| 33 | formatação | aprovado | 94 arquivos |
| 34 | mypy strict | aprovado | 83 arquivos |
| 35 | pytest | aprovado | 159 aprovados |
| 36 | build offline | aprovado | wheel e sdist finais construídos e comparados às fontes |
| 37 | lockfile íntegro | aprovado | `uv lock --check --offline` |
| 38 | documentação factual | aprovado | seis documentos atualizados/criados |
| 39 | smoke ou justificativa objetiva | aprovado | tentativa única recusada antes da execução |
| 40 | sem antecipar etapas seguintes | aprovado | sem download, playlist, canal ou histórico |

## Limitações e recomendação

O comportamento real do catálogo/rede permanece sujeito ao YouTube e ao yt-dlp; o smoke externo
deve ser repetido somente quando a camada de execução permitir, sem enfraquecer a suíte. A URL da
thumbnail é apenas texto. Não existe persistência de resultados nem suporte a conteúdo múltiplo.

A M2 está apta a encerrar. **Não iniciar a M3 sem nova autorização.**
