# Análise de vídeo individual

## Escopo

A Etapa 2 consulta somente metadados de um vídeo individual do YouTube. Ela não baixa vídeo,
áudio, legenda ou thumbnail; não usa cookies, login, autenticação ou configuração pessoal do
yt-dlp; e não aceita playlist, canal, perfil, busca ou outro site.

## URLs

Hosts aceitos: `youtube.com`, `www.youtube.com`, `m.youtube.com`, `music.youtube.com` e
`youtu.be`. Formas aceitas: `watch?v=ID`, URL curta e rotas `shorts/ID`, `live/ID` e `embed/ID`.
HTTP e ausência de esquema são normalizados para HTTPS. Parâmetros adicionais e fragmentos são
removidos da representação interna; uma URL `watch` com `v` e `list` preserva somente o vídeo e
nunca enumera a playlist.

O parser rejeita entrada vazia, texto ou múltiplas URLs, URL maior que 2.048 caracteres, esquema ou
host fora da allowlist, credenciais, porta incomum, ID diferente de 11 caracteres ASCII e rotas fora
do escopo. Playlist isolada e rotas de canal/perfil/busca recebem uma mensagem de etapa posterior.

## Extração e segurança

O caso de uso recebe texto e entrega `VideoMetadata`. O adaptador executa uma lista de argumentos,
sem shell:

```text
python -m yt_dlp --ignore-config --no-plugin-dirs --no-cache-dir
  --no-js-runtimes --no-remote-components --skip-download --no-playlist
  --dump-single-json --quiet --no-warnings URL_NORMALIZADA
```

O processo recebe sessão/grupo próprio no Linux. Timeout, cancelamento e limite encerram somente
esse grupo, inclusive eventuais filhos. O cancelamento é idempotente, stdout é limitado a 8 MiB e
stderr técnico a 4 KiB e sanitizado. O ID devolvido deve ser idêntico ao solicitado. JSON
malformado, não-objeto, sem título ou com identidade divergente é rejeitado. A descrição retida no
modelo é limitada a 4.000 caracteres e a GUI exibe no máximo 280.

Erros externos são convertidos em códigos internos para ferramenta ausente/incompatível, rede,
timeout, vídeo inexistente, privado, bloqueado por região, restrito, resposta inválida, limite de
saída, processo e cancelamento. A GUI mostra mensagens acionáveis; detalhes sanitizados ficam no
log.

## Metadados apresentados

- título e vídeo ID implícito na URL normalizada;
- canal e ID do canal, quando presentes;
- duração e duração formatada;
- data de upload, visualizações e disponibilidade;
- estado live, estreia futura ou transmissão concluída;
- URL da página;
- URL remota da thumbnail apenas como texto;
- descrição resumida e aviso de disponibilidade.

Ausência e tipo inesperado em campo opcional viram `None`, não string vazia ou zero. Título e ID são
obrigatórios. O JSON bruto não atravessa a porta nem é persistido.

## Estados e concorrência

O painel usa `IDLE`, `VALIDATING`, `ANALYZING`, `COMPLETED`, `WARNING`, `FAILED`, `CANCELLING` e
`CANCELLED`. Durante validação/análise, campo, analisar e limpar ficam bloqueados; cancelar fica
disponível somente durante a análise. Clique duplo não cria segundo trabalho.

Cada execução recebe uma geração. Respostas de gerações antigas ou posteriores ao cancelamento são
descartadas. O caso de uso roda em `QThread`; somente sinais tipados alteram widgets. Ao fechar, o
painel desconecta resultados, solicita cancelamento e ignora temporariamente o fechamento sem
bloquear a GUI; quando a thread termina, conclui o fechamento automaticamente. Depois de sucesso,
aviso, erro ou cancelamento, outra análise pode começar.

## Persistência e reprodução

A M2 mantém o resultado em memória. Não altera o banco nem a revisão Alembic da M1.

```bash
uv sync --extra dev
noxflow-gui
pytest -q tests/unit/test_video_domain.py tests/unit/test_ytdlp_video_adapter.py
pytest -q tests/integration/test_video_analysis_integration.py
pytest -q tests/gui/test_video_analysis_gui.py
```
