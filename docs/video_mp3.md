# Vídeo e MP3 — Etapa 5

## Qualidades e perfis

A análise M5 consulta formatos completos somente para o vídeo individual ou item que será
preparado. O modelo interno preserva ID técnico, resolução, FPS, codecs, faixa dinâmica,
contêiner, tamanho exato/aproximado e bitrates conhecidos; o payload bruto do yt-dlp não atravessa
o adaptador.

**Compatibilidade máxima — até 1080p** prefere MP4, H.264 e AAC reais. Se a melhor stream compatível
tiver áudio Opus, somente o áudio é convertido para AAC e o vídeo permanece em stream copy. Se o
vídeo exigir recodificação, o plano declara isso e a UI pede confirmação. **Melhor qualidade**
preserva a maior resolução/FPS/HDR real e pode resultar em WebM ou MKV. **Resolução** nunca cai
silenciosamente para outra altura. Desempates são estáveis e independem da ordem do yt-dlp.

O rótulo usa somente fatos conhecidos, por exemplo `1080p • 60 FPS • H.264 • MP4 • ~250 MB`.
Ausência de FPS, HDR ou tamanho permanece ausência. Para streams separadas, a estimativa soma vídeo,
áudio e overhead conservador; não promete precisão.

## Download e processamento

O yt-dlp recebe somente o ID ou os IDs de formato do plano e grava arquivos sem pós-processamento
em staging. Live em andamento, login, cookies, configuração pessoal, plugins e shell permanecem
desabilitados. Vídeo progressive íntegro pode seguir diretamente à validação; streams separadas são
mescladas. Remux e merge usam `-c copy` quando o contêiner suporta os codecs. H.264 + Opus no perfil
compatível usa `-c:v copy -c:a aac`. Transcode de vídeo é explícito, custoso e potencialmente
perdedor; nunca ocorre apenas para embelezar a extensão.

## MP3

Os bitrates controlados são 128, 192, 256 e 320 kbps; 192 é o padrão. A melhor stream somente-áudio
é escolhida, evitando baixar vídeo. Converter fonte inferior para 320 kbps não aumenta fidelidade.
Quando conhecidos, são gravados título, artista/canal, data, URL e ID do YouTube. Unicode é
preservado e metadados são argumentos estruturados, nunca shell.

A miniatura é opcional e ativada por padrão. Ela é obtida somente ao gerar MP3. Falha de obtenção ou
incorporação segue política best-effort: o MP3 pode concluir com aviso e a validação passa a esperar
ausência de capa, sem afirmar que ela foi incorporada. Intermediários ficam no staging.

## Integridade, espaço e duplicidade

ffprobe normaliza JSON limitado em modelos tipados. Vídeo exige contêiner, stream de vídeo, áudio
quando esperado, duração coerente e tamanho mínimo. MP3 exige stream MP3, bitrate dentro da
tolerância, duração, metadados esperados e capa somente quando efetivamente incorporada. JSON
inválido, stream ausente, arquivo vazio ou duração muito divergente reprova.

O cálculo de espaço inclui downloads, saída, processamento e margem. Estimativa desconhecida não
vira falsa precisão; checkpoints detectam queda abaixo da margem. ENOSPC gera erro `DISK_FULL`,
limpa staging e não cria nome final.

Vídeos usam identidade com vídeo, perfil/altura, contêiner, codecs, FPS e seletor; MP3 usa vídeo e
bitrate. Registro concluído só é duplicado se caminho, tamanho e nova validação confirmarem o
arquivo. Ausência vira `missing`; corrupção vira `invalid`; ambos permitem regeneração. Colisões
criam nome alternativo e nomes mantêm o ID do YouTube sob `Canal/Videos` ou `Canal/Audio`.

## Limitações deliberadas

- sem live em andamento, conteúdo privado, login, cookies ou DRM;
- sem scheduler, paralelismo configurável, retry geral, pausa ou recuperação M6;
- sem catálogo M7 e sem bundling/licença final de FFmpeg M8;
- testes comuns são offline; fumaça real de rede é opcional;
- compatibilidade final no Windows será tratada em etapa posterior.
