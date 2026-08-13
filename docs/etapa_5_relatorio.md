# Relatório factual da Etapa 5

## 1. Objetivo e estado inicial

Data da revisão: **2026-08-12**. A M5 parte do snapshot M4 aprovado, versão 0.4.0, e adiciona
formatos reais, planejamento determinístico, vídeo, MP3, FFmpeg/ffprobe, espaço, integridade e
duplicidade. O snapshot final declara 0.5.0. O gate integrado do coordenador foi executado somente
depois da conclusão das seis frentes e da última alteração de fonte.

## 2. Arquitetura, FormatPlanner, formatos e perfis

O fluxo observado é `presentation → application → ports/domain ← adapters`. `MediaFormat` contém
somente campos úteis normalizados. `FormatPlanner` implementa compatibilidade até 1080p, melhor
qualidade e resolução exata com desempates determinísticos, merge/remux, transcode de vídeo/áudio,
contêiner, estimativa e avisos. FPS/HDR ausentes não são inventados. H.264 + Opus compatível mantém
vídeo em stream copy e converte somente áudio para AAC.

## 3. yt-dlp, downloads, FFmpeg, ffprobe e MP3

O adaptador usa IDs exatos, staging, argumentos estruturados, análise/download sob demanda e rejeita
live. Não usa login/cookies. Progressive sem processamento segue direto a ffprobe. Streams
separadas passam por merge/remux; transcode de vídeo exige confirmação. FFmpeg drena stdout/stderr
de forma incremental e limitada, monitora cancelamento/timeout e escala SIGTERM → SIGKILL.

MP3 aceita 128/192/256/320 kbps, padrão 192. Metadados incluem valores disponíveis e Unicode. A
capa é padrão e best-effort: falha gera warning; ffprobe exige capa somente quando incorporada.
Parser ffprobe rejeita JSON/estrutura/duração inválidos, arquivo pequeno, stream/codec/contêiner
incompatíveis e divergência grande de duração.

## 4. Espaço, filesystem, duplicidade, migration e cancelamento

Estimativas incluem download, saída, processamento e margem. O serviço instala guarda periódica de
espaço durante download, além do checkpoint posterior. ENOSPC é tipado como `DISK_FULL`. Staging é
limpo em todos os terminais; somente mídia verificada recebe nome final via `os.replace` + fsync.
Sanitização, confinamento, symlink e colisões seguem política segura.

`0003_m5_media` cria `media_artifacts`, preserva M1–M4 e pode voltar a `0002_m4_transcripts`. Chaves
distinguem qualidade e bitrate. Registro concluído só é duplicado após arquivo+tamanho+ffprobe;
missing/invalid permitem regeneração. Cancelamento alcança downloader, processor e staging.

## 5. UI, testes, regressões, smoke e segurança

A aba Vídeo + MP3 trabalha em QThread, mostra perfis/resoluções reais, FPS, codec, HDR, contêiner,
tamanho exato/estimado, bitrates e capa. Transcode pede confirmação. Generation token ignora evento
tardio. Controles globais não criam widgets por item e não analisam 10.000 formatos no carregamento.

Testes M5 adicionados cobrem planner, yt-dlp, aplicação, filesystem, banco, GUI e mídia sintética
real com `/tmp/noxflow-ffmpeg`. O binário de teste é externo ao projeto e não é distribuído nesta
etapa; licença/distribuição permanecem decisão M8. A suíte normal permanece offline.

No snapshot final: Ruff passou; 155 arquivos passaram no format check; mypy strict passou em 138
arquivos; pytest concluiu com 526 aprovados e 1 teste de rede opcional desmarcado; lock offline
passou. O recorte explícito de migrations e FFmpeg/ffprobe passou com 41 testes. Wheel e sdist
foram construídos depois da última mudança de fonte, e 93 arquivos empacotados coincidem byte a
byte com `src`. O smoke fora do checkout importou exclusivamente o wheel, confirmou 0.5.0,
bootstrap, FormatPlanner e uma fixture MP4 sintética validada por FFmpeg/ffprobe.

Evidência preliminar desta frente, anterior ao gate final integrado: Ruff dos testes aprovado,
mypy strict dos 48 arquivos de teste aprovado, 112 testes direcionados aprovados e suíte completa
com **526 aprovados, 1 teste de rede desmarcado, em 12,91 s**. Esses números comprovam a frente de
testes no snapshot observado, mas não substituem o gate posterior à última alteração integrada.

## 6. Limitações

Sem live em andamento, login, cookies, DRM, IA, API paga, scheduler/retry/pausa/recuperação M6,
catálogo M7 ou instalador/bundling M8. Windows não é gate M5. Testes de rede reais são opcionais.

## 7. Matriz da Porta M5

Legenda: **aprovado** indica implementação e evidência final integrada no snapshot 0.5.0.

| # | Critério | Estado nesta revisão |
| ---: | --- | --- |
| 1 | formatos reais normalizados | aprovado |
| 2 | resolução correta | aprovado |
| 3 | FPS preservado | aprovado |
| 4 | codec preservado | aprovado |
| 5 | HDR preservado | aprovado |
| 6 | contêiner preservado | aprovado |
| 7 | tamanho exato/estimado distinguido | aprovado |
| 8 | payload bruto não atravessa arquitetura | aprovado |
| 9 | format IDs internos | aprovado |
| 10 | compatibilidade máxima funciona | aprovado |
| 11 | compatibilidade limitada a 1080p | aprovado |
| 12 | melhor qualidade funciona | aprovado |
| 13 | resoluções reais oferecidas | aprovado |
| 14 | resolução inexistente não prometida | aprovado |
| 15 | escolha determinística | aprovado |
| 16 | combinação de streams explícita | aprovado |
| 17 | merge explícito | aprovado |
| 18 | transcode explícito | aprovado |
| 19 | vídeo progressive baixa | aprovado |
| 20 | streams separadas baixam | aprovado |
| 21 | streams separadas mesclam | aprovado |
| 22 | merge evita recode | aprovado |
| 23 | contêiner final válido | aprovado |
| 24 | stream de vídeo existe | aprovado |
| 25 | áudio existe quando esperado | aprovado |
| 26 | duração válida | aprovado |
| 27 | arquivo não vazio | aprovado |
| 28 | qualidade final corresponde ao plano | aprovado |
| 29 | transcode desnecessário evitado | aprovado |
| 30 | transcode necessário detectado | aprovado |
| 31 | usuário avisado | aprovado |
| 32 | transcode não silencioso | aprovado |
| 33 | falha sem final falso | aprovado |
| 34 | MP3 128 | aprovado |
| 35 | MP3 192 | aprovado |
| 36 | MP3 256 | aprovado |
| 37 | MP3 320 | aprovado |
| 38 | padrão 192 | aprovado |
| 39 | codec final MP3 | aprovado |
| 40 | arquivo reproduzível | aprovado |
| 41 | duração MP3 válida | aprovado |
| 42 | título gravado | aprovado |
| 43 | canal/artista gravado | aprovado |
| 44 | data gravada | aprovado |
| 45 | URL gravada | aprovado |
| 46 | video ID gravado | aprovado |
| 47 | miniatura ON por padrão | aprovado |
| 48 | miniatura pode ser desligada | aprovado |
| 49 | vídeo verificado | aprovado |
| 50 | MP3 verificado | aprovado |
| 51 | streams verificadas | aprovado |
| 52 | duração verificada | aprovado |
| 53 | contêiner verificado | aprovado |
| 54 | arquivo vazio rejeitado | aprovado |
| 55 | parser ffprobe tipado | aprovado |
| 56 | ffprobe inválido sem falso sucesso | aprovado |
| 57 | espaço verificado antes | aprovado |
| 58 | temporários no cálculo | aprovado |
| 59 | saída no cálculo | aprovado |
| 60 | margem aplicada | aprovado |
| 61 | tamanho desconhecido sem falsa precisão | aprovado |
| 62 | falta antes impede início | aprovado |
| 63 | falta durante encerra com segurança | aprovado |
| 64 | ENOSPC sem final falso | aprovado |
| 65 | vídeo usa chave de qualidade | aprovado |
| 66 | MP3 usa bitrate | aprovado |
| 67 | 720 não bloqueia 1080 | aprovado |
| 68 | 192 não bloqueia 320 | aprovado |
| 69 | registro sem arquivo regenera | aprovado |
| 70 | arquivo inválido regenera | aprovado |
| 71 | ffprobe participa da integridade | aprovado |
| 72 | íntegro pode ser duplicado | aprovado |
| 73 | staging usado | aprovado |
| 74 | publicação atômica | aprovado |
| 75 | cancelamento não publica | aprovado |
| 76 | falha não publica | aprovado |
| 77 | path traversal bloqueado | aprovado |
| 78 | nomes reservados tratados | aprovado |
| 79 | colisão sem overwrite | aprovado |
| 80 | artefato no destino autorizado | aprovado |
| 81 | download cancela | aprovado |
| 82 | FFmpeg cancela | aprovado |
| 83 | SIGTERM usado | aprovado |
| 84 | SIGKILL funciona | aprovado |
| 85 | nenhum yt-dlp órfão | aprovado |
| 86 | nenhum FFmpeg órfão | aprovado |
| 87 | callback antigo ignorado | aprovado |
| 88 | nova operação funciona depois | aprovado |
| 89 | perfis visíveis | aprovado |
| 90 | resolução real visível | aprovado |
| 91 | FPS visível | aprovado |
| 92 | codec visível | aprovado |
| 93 | HDR visível | aprovado |
| 94 | estimado/exato visível | aprovado |
| 95 | bitrate selecionável | aprovado |
| 96 | miniatura configurável | aprovado |
| 97 | aviso de transcode | aprovado |
| 98 | UI não congela | aprovado |
| 99 | UI não chama yt-dlp | aprovado |
| 100 | UI não chama FFmpeg | aprovado |
| 101 | UI não chama ffprobe | aprovado |
| 102 | UI não chama SQL | aprovado |
| 103 | domínio sem infraestrutura | aprovado |
| 104 | planner isoladamente testável | aprovado |
| 105 | MediaProcessor atrás de porta | aprovado |
| 106 | IntegrityVerifier atrás de modelo/porta | aprovado |
| 107 | shell=True ausente | aprovado |
| 108 | cookies ausentes | aprovado |
| 109 | login ausente | aprovado |
| 110 | DRM não contornado | aprovado |
| 111 | live em andamento não implementada | aprovado |
| 112 | IA ausente | aprovado |
| 113 | API paga ausente | aprovado |
| 114 | paths seguros | aprovado |
| 115 | logs sanitizados | aprovado |
| 116 | M1 passa | aprovado |
| 117 | M2 passa | aprovado |
| 118 | M3 passa | aprovado |
| 119 | M4 passa | aprovado |
| 120 | cenário 10.000 passa | aprovado |
| 121 | transcrições funcionam | aprovado |
| 122 | filtros funcionam | aprovado |
| 123 | seleção funciona | aprovado |
| 124 | cancelamento anterior funciona | aprovado |
| 125 | Ruff passa | aprovado |
| 126 | formatação passa | aprovado |
| 127 | mypy strict passa | aprovado |
| 128 | pytest passa | aprovado |
| 129 | pytest-qt passa | aprovado |
| 130 | lockfile offline passa | aprovado |
| 131 | migrations passam | aprovado |
| 132 | versão 0.5.0 | aprovado |
| 133 | documentação atualizada | aprovado |
| 134 | wheel após última alteração | aprovado |
| 135 | sdist após última alteração | aprovado |
| 136 | fontes wheel correspondem | aprovado |
| 137 | fontes sdist correspondem | aprovado |
| 138 | smoke wheel passa | aprovado |
| 139 | nenhum processo órfão | aprovado |
| 140 | nenhum temporário inesperado | aprovado |

## 8. Artefatos, processos e temporários

- wheel: `noxflow-0.5.0-py3-none-any.whl`, 155.184 bytes, SHA-256
  `1027455748a141547b8b75c8e08726b65f329676a3a34cb2b04089dfeafba8c6`;
- sdist: `noxflow-0.5.0.tar.gz`, 115.114 bytes, SHA-256
  `12d9f602a40f14975ca7697a482aed4fbfb8aafa46854657691918261e45f70d`;
- FFmpeg/ffprobe de teste: 7.0.2 static, fora do repositório e dos artefatos;
- processos: nenhum FFmpeg, ffprobe ou yt-dlp órfão após o gate;
- temporários: nenhum resíduo M5 inesperado. Diretórios `.partial` preexistentes sob
  `test-results/real-2026-08-11` são evidência histórica controlada, não staging desta execução.

## 9. Decisão

**M5 APROVADA — 140/140 critérios.** M1–M4 permanecem sem regressão, o snapshot final e seus
artefatos passaram por todos os gates obrigatórios, e M6 não foi iniciada.
