# NoxFlow V1 — relatório factual da Etapa 0

## Resumo executivo

Execução real concluída em **2026-08-11**. A prova foi orquestrada pelo WSL2, mas Python, yt-dlp,
FFmpeg, ffprobe, downloads, pós-processamento, validação e testes finais foram executados como
processos nativos do Windows 11 x64.

**Decisão formal: M0 APROVADA.** Os vinte critérios reavaliados possuem evidência real,
determinística ou documental proporcional ao requisito. Nenhuma parte da Etapa 1 foi iniciada.

## Ambiente e versões

| Componente | Evidência observada |
|---|---|
| Windows | Windows 11, build 26200, AMD64 |
| Python | CPython 3.12.13 x64, instalação gerenciada pelo uv |
| yt-dlp | 2026.07.04, distribuição 2026.7.4 |
| FFmpeg | 9.0 full build, Gyan.FFmpeg instalado pelo catálogo winget |
| ffprobe | 9.0 full build, mesmo pacote winget |
| Ruff | 0.16.2 |
| mypy | 2.3.0, modo estrito |
| pytest | 9.1.1 |
| Espaço livre no diagnóstico | aproximadamente 114 GB |

O diagnóstico retornou `ok: true`, localizou e executou FFmpeg/ffprobe e informou diretórios
temporário/de resultados e espaço livre. O hash do pacote FFmpeg foi verificado pelo winget durante
a instalação. Nenhum binário foi incluído no projeto.

## Casos públicos autorizados

| Uso | URL | Licença/autorização |
|---|---|---|
| Vídeo progressivo, adaptativo e retomada | https://www.youtube.com/watch?v=YE7VzlLtp-4 | Big Buck Bunny, Blender, CC BY confirmada em fonte oficial |
| Legenda manual | https://www.youtube.com/watch?v=js9xt6P8zVQ | Tears of Steel, obra CC BY 3.0; download autorizado |
| MP3 e legenda automática | https://www.youtube.com/watch?v=DTi8wZ1a1TA | CC Attribution informada diretamente pelos metadados |
| Ausência de legendas | https://www.youtube.com/watch?v=2JyGBG9dUmw | Spring, Blender Open Movie, CC BY 4.0; download autorizado |
| Playlist rasa | https://www.youtube.com/playlist?list=PLa1F2ddGya_-BWR_N2h2Wip6NqrC_TqCy | inspeção somente, 2 itens |
| Canal limitado | https://www.youtube.com/@BlenderOfficial | inspeção somente, limite de 5 itens |

As URLs ficam também em `real-cases.toml`, explicitamente ignorado por `.gitignore`. O diretório não
foi inicializado como repositório Git, portanto não havia índice Git para executar `check-ignore`;
a regra literal `real-cases.toml` foi confirmada no arquivo de exclusões.

## Inspeção anterior aos downloads

- Big Buck Bunny: formato progressivo 18 (H.264/AAC, 640×360) e faixas adaptativas de áudio/vídeo.
- Tears of Steel: 24 idiomas manuais em `subtitles`, incluindo `en` e `pt-BR`.
- Vídeo de teste yt-dlp: `subtitles` vazio; original `en-orig` em `automatic_captions`; as outras
  156 entradas eram traduções derivadas disponibilizadas pelo YouTube.
- Spring: `subtitles` e `automatic_captions` vazios.
- Playlist: ID reconhecido, título `Studio`, 2 itens conhecidos, nenhuma mídia baixada.
- Canal: classificado como canal e extraído superficialmente com `playlistend=5`, sem enumeração ou
  download do canal inteiro.

O campo `license` do yt-dlp estava ausente em alguns uploads mesmo quando a licença da obra era
confirmada pela fonte oficial. A CLI passou a expor esse campo sem inventar valor.

## Artefatos e evidências ffprobe

Todos os arquivos ficaram sob `test-results/`, ignorado. A tabela usa apenas nomes, sem caminhos
pessoais.

| Artefato | Tamanho | Evidência principal | SHA-256 |
|---|---:|---|---|
| Big Buck Bunny progressivo | 25.333.815 B | MP4, H.264 640×360/24 fps + AAC estéreo, 596,47 s | `14a7856e2c8e2df790b36af80e04acfcb0a22bd727c6b79978e1d7cf499e2a2b` |
| Big Buck Bunny separado | 32.888.367 B | MP4 remuxado, AV1 256×144/24 fps + AAC 5.1, 596,54 s | `d8854fc25cc2091f68df9bfeed490e3e8c9cf0681148cd412c3739ab336fab7f` |
| Big Buck Bunny retomado | 101.267.553 B | MP4 remuxado, AV1 1920×1080/24 fps + AAC 5.1, 596,54 s | `d3febf46ae8080beea1de15cc70fb21f0c3f1e42becfddde4497c46012d20f8e` |
| MP3 128 | 287.031 B | áudio MP3 128.000 bps, 9,89 s | `669df2ab67b8ab743534348800cb9c39ea5f85181426a7e079502ebbd8e3296c` |
| MP3 192 | 366.711 B | áudio MP3 192.000 bps, 9,89 s | `4f88622724315469121108792473415eabe31997d8ea2246e1a01492a0c05a90` |
| MP3 256 | 446.391 B | áudio MP3 256.000 bps, 9,89 s | `da8985897218ef3b9bb92b3a69c71f6d651a9f9663d7439dbf594de1aa891194` |
| MP3 320 | 526.071 B | áudio MP3 320.000 bps, 9,89 s | `f559cc516fba025c883afbe047b425039f3ca5540c6cdb0164cdde278c53c0e5` |
| Legenda manual pt-BR | 4.583 B | VTT, UTF-8, 239 linhas, caracteres não ASCII | `11758b220f02ba17801ce65102c318d718921a4c62bdcb46f290f79aa384346a` |
| Legenda automática en-orig | 658 B | VTT, UTF-8, 16 linhas | `7e7d58f4bae0cb608d67627280f59ec76868fcccf0049fae50a793970fa1e7ac` |

Os quatro MP3 continham título e artista/canal (`yt-dlp Viewers`). A thumbnail foi incorporada como
PNG com `attached_pic=1`; não havia fluxo de vídeo temporal indevido. O bitrate global do contêiner
é maior por causa da capa, mas o bitrate do fluxo de áudio corresponde exatamente a 128/192/256/320
kbps. Converter uma origem já comprimida para bitrate superior não recupera qualidade perdida.

## Interrupção e retomada

O download adaptativo 1080p foi limitado temporariamente a 128 KiB/s. Antes da interrupção havia
somente `.partial/video/YE7VzlLtp-4.f399-sr.mp4.part`, com **6.290.204 bytes**, e nenhum arquivo final.
O Ctrl+C enviado pelo PTY WSL não foi propagado ao processo Windows; foi encerrado exclusivamente o
PID da prova. O parcial permaneceu. A repetição do mesmo comando, sem limite, consumiu/removeu o
parcial e publicou somente após ffprobe aprovar o arquivo final de 101.267.553 bytes.

Assim, foi comprovado o comportamento de interrupção sem falso final e a conclusão posterior com o
recurso `continuedl` do yt-dlp. A limitação de Ctrl+C é da ponte de terminal WSL, não do processo
nativo executado diretamente em PowerShell.

## Falhas e segurança

- URL sintaticamente inválida: código 2 e classificação `invalid`.
- ID inexistente: código `unavailable`, sem traceback.
- Spring sem a faixa solicitada: código `subtitle_unavailable` e mensagem compreensível.
- Timeout e falha de resolução: mocks determinísticos atravessando a CLI e validando códigos
  `timeout` e `network`.
- Interrupção: mock determinístico preserva `.part`; execução real confirmou ausência de final.
- Nenhum firewall, DNS, proxy ou TLS foi modificado.
- A API Python do yt-dlp foi usada; subprocessos usam listas explícitas e nunca `shell=True`.

## Nomes no NTFS

Um processo Python nativo criou, em diretório temporário NTFS, nomes sanitizados para caracteres
proibidos, pontos/espaços finais, `CON`, `PRN`, `AUX`, `NUL`, `COM1`, `LPT1`, título de 400
caracteres, acentos, emojis e colisão. Todos foram criados com sucesso. O nome truncado ficou em 180
unidades UTF-16 e a colisão recebeu sufixo estável. O diretório temporário foi removido ao final.

A execução revelou que PowerShell 5.1 usa CP1252 por padrão e não imprimia emoji. A CLI agora
reconfigura stdout para UTF-8; um teste de regressão cobre esse caso.

## Correções motivadas pela bateria real

1. `inspect` passou a retornar a licença informada pelo yt-dlp.
2. `video` ganhou seleções explícitas `progressive`, `separate` e `best`.
3. `video` ganhou limite opcional de taxa para teste reproduzível de interrupção.
4. Ausência de legenda passou de erro genérico para `subtitle_unavailable`.
5. Saída JSON passou a configurar UTF-8 no Windows.

Cada correção recebeu teste de regressão; não houve refatoração ampla nem dependência nova.

## Matriz final — 20 critérios

| # | Critério | Estado | Evidência |
|---:|---|---|---|
| 1 | classificação real de vídeo, playlist e canal | aprovado | três tipos reconhecidos em URLs reais |
| 2 | inspeção sem download completo | aprovado | `skip_download`, playlist 2 itens e canal limitado a 5 |
| 3 | formatos | aprovado | progressivo 18 e faixas adaptativas listadas |
| 4 | legenda manual | aprovado | Tears of Steel pt-BR VTT válido |
| 5 | legenda automática | aprovado | yt-dlp test `en-orig` VTT válido |
| 6 | vídeo muxado | aprovado | formato 18, H.264/AAC 360p |
| 7 | faixas separadas e mesclagem | aprovado | AV1 + AAC unidos por FFmpeg sem recodificação |
| 8 | MP3 nos quatro bitrates | aprovado | bitrates de fluxo exatos |
| 9 | tags e capa | aprovado | título, artista e `attached_pic=1` nos quatro arquivos |
| 10 | validação por ffprobe | aprovado | todos os sete arquivos de mídia válidos |
| 11 | interrupção sem arquivo final falso | aprovado | somente `.part` de 6.290.204 B após encerramento |
| 12 | retomada | aprovado | repetição concluiu e validou 1080p |
| 13 | nomes no NTFS | aprovado | todos os casos criados em NTFS |
| 14 | erros seguros | aprovado | inválida, inexistente, sem legenda e mocks sem traceback |
| 15 | Ruff | aprovado | `All checks passed!` |
| 16 | formatação | aprovado | 23 arquivos já formatados |
| 17 | mypy strict | aprovado | 23 arquivos, zero problemas |
| 18 | pytest determinístico | aprovado | 25 aprovados, 1 de rede desmarcado por padrão |
| 19 | testes de rede autorizados | aprovado | 1 aprovado com URL CC localmente configurada |
| 20 | documentação factual | aprovado | README, roteiro e este relatório atualizados |

## Comandos finais e resultados

```text
ruff check src tests
All checks passed!

ruff format --check src tests
23 files already formatted

mypy --no-incremental src tests
Success: no issues found in 23 source files

pytest -q
25 passed, 1 deselected

pytest -q -m network -o addopts= tests/integration/test_network_optional.py
1 passed
```

Os mesmos resultados determinísticos foram obtidos no Linux/WSL e no Python nativo do Windows.

## Limitações restantes

- YouTube e yt-dlp mudam externamente; os testes reais representam o estado de 2026-08-11.
- Algumas licenças não são retornadas no campo `license`; nesses casos foi usada fonte primária e
  autorização explícita, sem inventar metadado.
- Tamanhos anteriores ao download continuam aproximados quando a origem não informa tamanho exato.
- O teste real de interrupção usou encerramento específico de PID porque o PTY WSL não propagou
  Ctrl+C; o roteiro mantém Ctrl+C para PowerShell direto.
- A origem MP3 era comprimida; bitrates superiores aumentam tamanho, não qualidade original.

## Recomendação

A Porta M0 elimina os riscos técnicos externos definidos para esta etapa. Recomenda-se **autorizar
formalmente o avanço** antes de iniciar a Etapa 1. Nenhuma fundação definitiva, interface PySide6,
banco, empacotamento ou outra etapa posterior foi criada.
