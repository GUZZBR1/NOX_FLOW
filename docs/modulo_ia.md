# Módulo de IA: pedir músicas por agentes

O `noxflow-ai` expõe o pipeline de download do NoxFlow a agentes de IA. Um agente pede uma
música pelo nome; o módulo busca no YouTube, escolhe o melhor candidato, baixa só o áudio e
entrega um MP3 verificado no destino padrão.

O módulo não adiciona IA ao produto. Não há LLM, geração de texto ou API paga dentro do NoxFlow:
a IA é cliente, e o NoxFlow é a ferramenta.

Use somente conteúdo que você tenha autorização para obter.

## Uso rápido

```bash
uv sync --extra dev
.venv/bin/noxflow-ai search "Queen Bohemian Rhapsody" --limit 5
.venv/bin/noxflow-ai download "Queen Bohemian Rhapsody"
.venv/bin/noxflow-ai download --url "https://www.youtube.com/watch?v=VIDEO_ID" --bitrate 256
```

Lote (uma execução, várias URLs, paralelo no mesmo processo):

```bash
.venv/bin/noxflow-ai batch urls.txt --bitrate 192 --workers 4
```

`urls.txt` tem uma URL de vídeo por linha; linhas com `#` são ignoradas. A saída traz um item por
URL. Use `--workers` de 1 a 4 (padrão 4).

Opções do lote:

- `--retries N` (padrão 2): novas tentativas em falhas transitórias. Vídeo indisponível ou
  privado não é repetido.
- `--results ARQ.jsonl`: grava uma linha por URL assim que termina; sobrevive a interrupções.
- URLs com o mesmo ID de vídeo são baixadas uma vez só (`duplicates_skipped` no resultado).
- Se o YouTube pedir verificação "not a bot", todos os workers pausam (60 s, dobrando até 15 min).
- Cada tentativa traz `technical_detail` com o stderr do yt-dlp, para diagnóstico.

Saída sempre JSON em stdout. Código de saída:

| código | significado |
|---|---|
| 0 | busca feita ou música obtida (`completed` ou `duplicate`) |
| 1 | download não obteve a música (`failed` ou `cancelled`) |
| 2 | entrada inválida, ferramenta ausente ou erro interno |

## Conectar a um cliente MCP

O servidor usa MCP por stdio (JSON-RPC, uma mensagem por linha). Em clientes como Claude Code,
registre o comando absoluto do venv do projeto:

```bash
claude mcp add --transport stdio noxflow -- /CAMINHO/DO/REPO/.venv/bin/noxflow-ai serve
```

Ou, num `.mcp.json`:

```json
{
  "mcpServers": {
    "noxflow": {
      "command": "/CAMINHO/DO/REPO/.venv/bin/noxflow-ai",
      "args": ["serve"]
    }
  }
}
```

Substitua `/CAMINHO/DO/REPO` pelo diretório do projeto. `serve` não escreve nada em stdout além
do protocolo; logs vão para o arquivo de log do NoxFlow.

## Ferramentas

### `search_song`

Somente leitura. Entrada: `query` (texto, 1–200 caracteres, obrigatório) e `limit` (1–10, padrão 5).
Retorna candidatos ranqueados, cada um com `video_id`, `title`, `channel`, `duration_seconds`,
`url`, `score` e `reasons`. Não baixa nada.

### `download_song`

Entrada: `query` **ou** `url` (um único vídeo; playlist e canal são recusados), `bitrate` (128,
192, 256 ou 320; padrão 320) e `attempts` (1–5; padrão 3).

Retorna `status` (`completed`, `duplicate`, `failed` ou `cancelled`), `file_path` absoluto,
metadados, `score`, `reasons`, `warnings` e `attempts` (uma entrada por candidato que falhou, com
código de erro).

Não há parâmetro de destino. As ferramentas não aceitam caminho de saída; ver
[Destino padrão](#destino-padrão).

## Como escolhe a música

Com `query`, o módulo busca `attempts + 4` vídeos (máximo 25), ranqueia e tenta os primeiros
`attempts`. Critérios em `domain/music.py`:

- termos da busca presentes no título ou no canal: até +60;
- canal de artista do YouTube Music (sufixo "- Topic"): +20; canal VEVO: +10;
- título com "official audio", "video oficial" etc. quando o usuário não pediu: +8;
- canal relacionado aos termos da busca: +10;
- duração: 60–600 s +10; sem duração −10; < 60 s −40; 900–1800 s −20; > 1800 s −50;
- penalidades quando a versão não foi pedida na busca: ao vivo −15, karaokê −20, cover −15,
  tutorial/reação −25, instrumental −10, remix/mashup −10, slowed/reverb/nightcore/8D −10.

Empates seguem a ordem de busca do YouTube e, por fim, o ID do vídeo. O mesmo pedido produz
sempre a mesma ordem. Cada nota vem com os motivos em `reasons`.

## Otimizações do download

- **Só áudio.** O pipeline baixa a melhor trilha de áudio (`FormatPlanner.best_audio`); vídeo
  nunca é baixado.
- **MP3 com FFmpeg** em CBR no bitrate pedido, com capa e metadados. Sem recodificação de vídeo.
- **Verificação antes de publicar.** Staging em `.partial`, ffprobe valida codec, duração, bitrate,
  capa e metadados; só então a publicação é atômica.
- **Deduplicação.** Uma música já baixada no mesmo bitrate volta como `duplicate`, sem download.
- **Fallback entre candidatos.** Falhas do vídeo (formato indisponível, stream sem áudio, mídia
  inválida, rede, duração divergente) passam ao próximo candidato. Falhas do ambiente (FFmpeg
  ausente, sem espaço, destino sem permissão, timeout) param o pedido, porque outro vídeo não as
  resolve.
- **Sem duplicar em paralelo.** Dois pedidos da mesma música e bitrate esperam um pelo outro; o
  segundo encontra o arquivo verificado.
- **Cancelamento por chamada.** `cancel()` interrompe os downloads em andamento, sem afetar os
  pedidos que começarem depois.
- **Servidor concorrente.** Até 2 chamadas de ferramenta em paralelo: uma busca não espera um
  download longo.

## Exportar para pendrive (ou outra pasta)

```bash
.venv/bin/noxflow-ai export --dest "I:\\Músicas Mario" --dry-run   # só mostra o plano
.venv/bin/noxflow-ai export --dest "I:\\Músicas Mario"             # copia e confere
```

- Copia todas as músicas baixadas em ordem de download, com nome limpo (`Título.mp3`, sem o ID).
- Nunca sobrescreve: colisão de nome (sem diferenciar maiúsculas) recebe ` (2)`, ` (3)`.
- Cada cópia só conta se o tamanho no destino bater com o da origem.
- Os IDs exportados ficam registrados por destino em `export_manifest.json` (pasta de dados do
  NoxFlow). Exportações seguintes pulam esses IDs; use `--include-exported` para forçar.
- `batch --skip-exported "I:\\Músicas Mario"` pula, antes de baixar, os vídeos já exportados.
- Destino com letra de unidade (`I:\`) usa PowerShell pelo WSL; pasta local usa cópia direta.

## Destino padrão

Os arquivos vão para `~/Music/NoxFlow` (no Windows, `%USERPROFILE%\Music\NoxFlow`). A constante
é `DEFAULT_AI_RESULTS` em `bootstrap/music_ai.py`.

O destino não muda sozinho:

- o `destination` do `config.json` do GUI **não** afeta a IA;
- nenhuma ferramenta MCP nem flag da CLI aceita outro destino;
- só muda por alteração explícita do código, a pedido do usuário.

O banco e os logs continuam na pasta de dados do NoxFlow, a mesma do GUI.

## Limites e trade-offs

- **Histórico do GUI.** As mídias ficam no destino da IA. A visão Histórico do GUI só abre
  arquivos sob a pasta de resultados dele (D-036), então não abre esses downloads.
- **Sem lock de instância.** A IA roda com o GUI aberto. A migração do banco é serializada por
  arquivo (D-005).
- **Recuperação do GUI.** Ao iniciar, o GUI apaga `.partial/Media` das tarefas abandonadas. Se ele
  for aberto durante um download da IA, esse download falha sem publicar arquivo parcial.
- **Dependências externas.** `ffmpeg` e `ffprobe` no `PATH`. O busca e o download dependem do
  yt-dlp; quando o YouTube muda, atualize o pacote fixado em `pyproject.toml`.
- **Ranking heurístico.** Pode errar em músicas com títulos atípicos. Use `search_song` ou
  `url` para escolher manualmente quando o resultado não for o esperado.
- **Mesma música em outro bitrate** gera outro arquivo, com sufixo ` (2)` no nome, como no GUI.

## Testes

```bash
.venv/bin/pytest -q                 # unitários, sem rede
.venv/bin/pytest -q -m network      # busca e download reais (usa uma faixa Creative Commons)
```

Os testes de rede ficam fora do conjunto padrão (`addopts = "-m 'not network'"`).
