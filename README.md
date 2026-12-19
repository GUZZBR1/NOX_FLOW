# NoxFlow V1 — produto desktop local para YouTube

O NoxFlow é um aplicativo desktop local para analisar vídeos, playlists e canais, selecionar
itens, enfileirar saídas persistentes, exportar legendas existentes e produzir vídeo ou MP3 com
qualidade real verificada. Use-o
somente com conteúdo que você tenha autorização para obter. O aplicativo não contorna DRM, não
faz login, não usa cookies, não cria texto com IA e não usa API paga.

## Ambiente

- CPython 3.12 x64;
- PySide6 6.11.1;
- SQLAlchemy 2.0.51 e Alembic 1.18.5;
- yt-dlp 2026.8.19;
- FFmpeg e ffprobe externos para processamento e validação M5.

```bash
uv sync --extra dev
noxflow-gui
```

A interface possui as áreas **Início**, **Produção** e **Histórico**, além de
**Configurações** (que reúne Preferências e Diagnóstico). Cole uma URL única no Início; o produto
reconhece vídeo, Shorts, playlist ou canal e encaminha ao fluxo real correspondente. Produção
reúne, atrás de um rail de ícones sempre visível, o Link (nova URL sem sair da tela), o Processo
(listagem progressiva, filtros, seleção e configuração de mídia/legendas) e o Download (fila
persistente). As transcrições exportam TXT,
Markdown, SRT, VTT e JSON a partir de legendas existentes. A mídia descobre formatos somente sob
demanda e oferece:

- compatibilidade máxima até 1080p;
- melhor qualidade realmente disponível;
- somente resoluções que podem ser produzidas;
- MP3 de 128, 192, 256 ou 320 kbps, com 192 kbps e capa ativados por padrão.

As opções mostram resolução, FPS, codec, HDR, contêiner e tamanho quando conhecidos. Tamanho
aproximado não é apresentado como exato. Merge/remux prefere cópia da stream de vídeo; conversão
isolada de áudio para AAC não recodifica vídeo. Transcode de vídeo exige aviso e confirmação.

Todo download usa staging. FFmpeg/ffprobe validam streams, codec, contêiner, duração, tamanho,
bitrate, metadados e capa aplicáveis antes da publicação atômica. Espaço é verificado antes e em
pontos seguros. Duplicidade inclui qualidade ou bitrate e só é aceita quando arquivo e ffprobe
confirmam integridade. Cancelamento encerra yt-dlp/FFmpeg e não publica parcial.

## Downloads e histórico

Os botões **Adicionar à fila** persistem um Job por vídeo; vídeo, MP3 e transcrição são subtarefas
independentes. A seção **Download** (dentro de Produção) mantém ordem FIFO, concorrência padrão 2
(configurável entre 1 e 4),
no máximo um FFmpeg pesado simultâneo, pausa sem destruir o trabalho corrente, cancelamento por
artefato/Job/global, retry transitório com backoff 2/5 s e attempts auditáveis. Jobs sobrevivem ao
fechamento. No startup, tarefas abandonadas entram em recovery antes de o scheduler ser liberado;
o usuário pode reiniciar ou cancelar, sem tratar `.partial` como sucesso. **Histórico** consulta as
operações persistidas sem criar uma biblioteca; arquivos movidos, removidos ou fora do diretório
validado não são abertos.

O tema escuro usa navegação lateral compacta. O fluxo principal possui suporte a teclado e o
layout automatizado é verificado em 1024×640 e escalas Qt de 100–175%.

## Qualidade

```bash
ruff check .
ruff format --check .
mypy
pytest -q
uv lock --check --offline
uv build --offline
```

Consulte [fila de downloads](docs/fila_downloads.md), [vídeo e MP3](docs/video_mp3.md),
[transcrições](docs/transcricoes.md),
[arquitetura](docs/arquitetura.md), [banco](docs/banco_e_migracoes.md),
[desenvolvimento](docs/desenvolvimento.md) e o [relatório M6](docs/etapa_6_relatorio.md).
Consulte também o [contrato de design](DESIGN.md) e o [relatório M7](docs/etapa_7_relatorio.md).

## Baixar músicas com um comando

Requer o ambiente do projeto (`uv sync --extra dev`). No Windows, rode pelo WSL: o script é bash.

```bash
scripts/baixar.sh "https://www.youtube.com/watch?v=VIDEO_ID"
scripts/baixar.sh "https://www.youtube.com/playlist?list=LISTA" "I:\Músicas Mario"
```

- Baixa em MP3 192 kbps para `~/Music/NoxFlow`.
- Com destino, exporta depois. Não sobrescreve nada e pula o que já foi exportado para aquele destino.
- Opções: `--limite N` (só as N primeiras da playlist), `--workers N` (1 a 4), `--bitrate N`.

Detalhes em [módulo de IA](docs/modulo_ia.md).

## Módulo de IA

O `noxflow-ai` deixa agentes de IA pedirem uma música pelo nome. O módulo busca, escolhe o
melhor candidato, baixa só o áudio e entrega um MP3 verificado em `~/Music/NoxFlow`. Ele expõe
`search_song` e `download_song` por MCP (`noxflow-ai serve`) e comandos JSON equivalentes. Veja
[módulo de IA](docs/modulo_ia.md).

## Release Candidate para Windows

A documentação local da M8 descreve o RC `1.0.0rc1`, ainda não publicado. Consulte o
[guia de instalação e uso](docs/guia_usuario_m8.md), o
[relatório técnico M8](docs/etapa_8_relatorio.md) e o
[inventário de terceiros](THIRD_PARTY_NOTICES.md). FFmpeg e ffprobe permanecem externos e devem
estar disponíveis no `PATH`; Python e yt-dlp não precisam ser instalados pelo usuário do RC.
