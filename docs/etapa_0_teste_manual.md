# Etapa 0 — roteiro de teste manual

## Regras de evidência

Execute em PowerShell no Windows 10/11 x64. Use somente conteúdo público autorizado. Antes de cada
caso, anote data/hora, URL ou um identificador anonimizado, versões do ambiente, comando e código de
saída. Salve o JSON e a listagem dos arquivos em uma pasta datada dentro de `test-results/`. Não
registre cookies, tokens ou cabeçalhos. Limpeza segura significa apagar somente a pasta específica
criada para o caso depois de copiar as evidências; preserve `.part` quando o caso testar retomada.

Prepare o ambiente conforme o README, copie `real-cases.toml.example` para `real-cases.toml` e
substitua placeholders por URLs adequadas.

## M0-01 — diagnóstico

- Preparação: abra o PowerShell com o venv ativo e FFmpeg/ffprobe no `PATH`.
- Comando: `noxflow-probe --output test-results\m0-01 diagnose`.
- Esperado: `ok: true`, Python 3.12 x64, versões/localizações dos três componentes e espaço livre.
- Evidência: JSON integral e saídas de `ffmpeg -version` e `ffprobe -version`.
- Limpeza: mantenha o JSON; não há mídia.

## M0-02 — vídeo individual, formatos e inspeção

- Preparação: escolha vídeo curto, público, não ao vivo e autorizado.
- Comandos: `classify URL --confirm`, `inspect URL`, `formats URL`.
- Esperado: tipo `video`; ID/título/canal/duração/URL/estado; formatos com resolução, FPS, codecs,
  HDR/extensão e tamanho conhecido/aproximado quando disponível. Nenhum arquivo de mídia criado.
- Evidência: os três JSONs e pasta de saída vazia de mídia.
- Limpeza: apague apenas artefatos deste caso.

## M0-03 — playlist pequena

- Preparação: playlist pública pequena e autorizada.
- Comandos: `classify URL --confirm`; `inspect URL --flat --max-items 20`.
- Esperado: tipo `playlist`, ID/título/quantidade conhecida e no máximo 20 entradas superficiais;
  nenhuma mídia baixada.
- Evidência: JSON, tempo de execução e ausência de mídia.
- Limpeza: somente a pasta do caso.

## M0-04 — canal

- Preparação: página `/channel/UC...`, `/@handle` ou `/@handle/videos` pública.
- Comandos: `classify URL --confirm`; `inspect URL --flat --max-items 5`.
- Esperado: tipo `channel`, metadados disponíveis e limite de cinco itens sem percorrer o canal.
- Evidência: JSON e duração do comando.
- Limpeza: somente a pasta do caso.

## M0-05 — legenda manual

- Preparação: vídeo com legenda manual identificada por `subtitles URL`.
- Comandos: `subtitle-download URL IDIOMA`; depois `validate subtitle ARQUIVO.vtt`.
- Esperado: faixa marcada `manual`; arquivo UTF-8 não vazio, com acentos preservados e validação
  `valid: true`. `live_chat` nunca aparece.
- Evidência: JSON, hash/tamanho e pequeno trecho não sensível que demonstre acentuação.
- Limpeza: apague o arquivo final após registrar evidências.

## M0-06 — legenda automática

- Preparação: vídeo com faixa em `automatic_captions`.
- Comandos: `subtitle-download URL IDIOMA --automatic`; `validate subtitle ARQUIVO.vtt`.
- Esperado/evidência/limpeza: iguais ao caso anterior, com tipo `automatic` comprovado.

## M0-07 — vídeo muxado

- Preparação: origem cujo formato selecionado contenha áudio e vídeo juntos.
- Comandos: `formats URL`; `video URL --selection progressive --max-height 360`;
  `validate video ARQUIVO`.
- Esperado: arquivo final somente após validação, áudio+vídeo, duração/resolução coerentes.
- Evidência: formato escolhido, JSON de validação, tamanho e hash.
- Limpeza: arquivo final e resíduos não retomáveis específicos do caso.

## M0-08 — faixas separadas e mescla

- Preparação: origem com melhor vídeo e áudio em formatos separados.
- Comandos: `video URL --selection separate --max-height 144`; `validate video ARQUIVO`.
- Esperado: log do `yt-dlp`/FFmpeg demonstra duas faixas e mescla; saída contém ambos os fluxos,
  sem resolução acima de 1080p. Prefere remux/cópia quando compatível.
- Evidência: lista de formatos, JSON ffprobe e extensões temporária/final.
- Limpeza: como M0-07.

## M0-09 a M0-12 — MP3 128/192/256/320

- Preparação: a mesma origem curta autorizada com thumbnail e canal/artista.
- Comando por bitrate: `noxflow-probe --output test-results\mp3-BR mp3 URL --bitrate BR`, seguido de
  `validate mp3 ARQUIVO.mp3`.
- Esperado: codec MP3, áudio sem vídeo indevido (capa anexada é permitida), duração válida, bitrate
  observado próximo ao solicitado e tags de título/artista; thumbnail incorporada quando disponível.
- Evidência: um JSON/hash/tamanho por bitrate e tags/bitrate do ffprobe.
- Limpeza: uma pasta por bitrate. Registre que bitrate maior não melhora a fonte comprimida.

## M0-13 — interrupção e retomada

- Preparação: vídeo público grande o bastante; pasta exclusiva e conexão normal.
- Comando: inicie `video URL --selection separate --max-height 1080 --limit-rate-kib 128`;
  interrompa uma vez com Ctrl+C durante a transferência; liste `test-results\.partial`; repita o
  comando sem `--limit-rate-kib`.
- Esperado: primeira execução retorna 130, mantém `.part` reconhecível e não cria mídia na raiz da
  saída; segunda execução informa retomada e, ao terminar, publica apenas o arquivo validado.
- Evidência: JSON/console antes e depois, tamanho do `.part`, ausência de arquivo final e validação
  final. Em orquestração WSL, Ctrl+C pode não atravessar o PTY; nesse caso encerre somente o PID do
  processo da prova e registre essa limitação.
- Limpeza: não apague o parcial entre as execuções; ao final apague somente a pasta deste caso.

## M0-14 — falhas de rede e disponibilidade

- Preparação: nenhuma alteração de firewall/rede. Use uma URL sintaticamente inválida, um ID
  inexistente e, para timeout/conexão, execute os testes determinísticos/mocks da suíte.
- Comandos: `classify invalida`; `inspect URL_INEXISTENTE`; `pytest -q`.
- Esperado: códigos/mensagens compreensíveis, sem traceback em modo normal; detalhes apenas com
  `--debug`; nenhum arquivo final falso.
- Evidência: stdout/stderr e códigos de saída. Não force DNS/firewall real.
- Limpeza: resíduos não retomáveis apenas na pasta do caso.

## M0-15 — nomes problemáticos e colisões

- Preparação: rode `pytest -q tests/unit/test_windows_paths.py`; nos casos reais, selecione títulos
  autorizados que exercitem Unicode quando possível.
- Esperado: caracteres proibidos/controle substituídos, pontos/espaços finais removidos, reservados
  prefixados, vazio substituído, extensão preservada, truncamento com ID estável, acentos/emojis
  mantidos e colisões determinísticas.
- Evidência: saída pytest e nomes finais criados no NTFS.
- Limpeza: arquivos do caso.

## M0-16 — validação e encerramento

- Preparação: reúna um vídeo muxado/mesclado, quatro MP3 e duas legendas.
- Comandos: `validate` apropriado para cada arquivo; `ruff check .`; `ruff format --check .`;
  `mypy`; `pytest -q`.
- Esperado: todos `valid: true` e todas as verificações de qualidade com código 0.
- Evidência: JSONs e saídas completas das quatro verificações.
- Limpeza: somente após copiar evidências; remova as pastas de mídia controladas, nunca diretórios
  amplos ou parciais que ainda serão retomados.
