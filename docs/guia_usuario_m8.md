# NoxFlow 1.0.0rc1 — guia de instalação e uso no Windows

Este guia descreve o Release Candidate (RC) local do NoxFlow para Windows 11 x64. O RC é uma
pré-versão para validação: não é a V1 final e não foi publicado. Use o NoxFlow somente para obter
conteúdo que você esteja autorizado a acessar.

## Requisitos

- Windows 11 x64;
- conexão com a internet para analisar URLs e realizar downloads;
- espaço livre para o download e para os arquivos temporários da operação;
- `ffmpeg.exe` e `ffprobe.exe` instalados separadamente e disponíveis no `PATH` do usuário ou do
  sistema.

O instalador já inclui o aplicativo, o runtime Python necessário e o helper do yt-dlp. Não é
necessário instalar Python nem yt-dlp. FFmpeg e ffprobe **não** fazem parte do pacote M8.

## Instalação

1. Obtenha localmente o instalador `NoxFlow-Setup-1.0.0rc1-windows-x64.exe` e o arquivo de hashes
   produzido
   junto com o RC.
2. Compare o SHA-256 do instalador com a entrada correspondente no arquivo de hashes:

   ```powershell
   Get-FileHash .\NoxFlow-Setup-1.0.0rc1-windows-x64.exe -Algorithm SHA256
   ```

3. Execute o instalador. A instalação é feita somente para o usuário atual.
4. Escolha se deseja criar o atalho oferecido e conclua a instalação.
5. Abra **NoxFlow** pelo Menu Iniciar, pelo atalho ou pelo executável instalado.

O RC não possui certificado de assinatura de código. Por isso, o Windows SmartScreen ou um
antivírus pode exibir um alerta de reputação. Confira a origem local e o SHA-256 antes de decidir
executar o arquivo. Não desative proteções do Windows para instalar o NoxFlow.

## Instalar FFmpeg e ffprobe

O NoxFlow procura os comandos `ffmpeg` e `ffprobe` no `PATH`. Os dois devem pertencer à mesma
instalação confiável do FFmpeg. Depois de instalá-los conforme as instruções do distribuidor
escolhido, feche e reabra o NoxFlow para que ele receba o `PATH` atualizado.

Confirme a instalação em um novo PowerShell:

```powershell
ffmpeg -version
ffprobe -version
```

Em seguida, abra **Diagnóstico** no NoxFlow e execute a verificação. O aplicativo continua abrindo
sem essas ferramentas, mas a produção e a validação final de vídeo/MP3 ficam indisponíveis.

## Primeiros passos

1. Em **Início**, cole uma URL de vídeo, Shorts, playlist ou canal do YouTube.
2. Selecione **Analisar**. Para playlists e canais, resultados podem aparecer progressivamente.
3. Em **Resultados**, filtre e marque os itens desejados.
4. Escolha o artefato:
   - **Vídeo**: selecione uma qualidade realmente disponível;
   - **MP3**: selecione 128, 192, 256 ou 320 kbps e, se desejado, capa/metadados;
   - **Legenda**: selecione idioma, faixa disponível e formato TXT, Markdown, SRT, VTT ou JSON.
5. Selecione **Adicionar à fila**.
6. Em **Downloads**, acompanhe progresso, pausa, cancelamento, falha e nova tentativa.
7. Em **Histórico**, consulte operações persistidas e abra arquivos ainda presentes no destino.

O NoxFlow não faz login, não usa cookies e não contorna conteúdo privado, restrito ou protegido.
Uma legenda só pode ser exportada quando o vídeo oferece uma faixa compatível.

## Arquivos e dados do usuário

O NoxFlow separa a instalação dos dados graváveis. Os caminhos exatos em uso aparecem em
**Diagnóstico**. Em uma instalação padrão, a organização é:

- dados locais, banco SQLite, fila, histórico, lock e logs: área local de dados do NoxFlow sob
  `%LOCALAPPDATA%`;
- configuração (`config.json`): área local de configuração do NoxFlow;
- cache: área local de cache indicada pelo Windows/Qt;
- temporários gerais: `%TEMP%\NoxFlow`;
- downloads, arquivos finais e staging: pasta escolhida em **Configurações**; por padrão,
  `%USERPROFILE%\Downloads\NoxFlow`;
- staging interno: subpasta `.partial` do destino de downloads.

Não edite o banco, o arquivo de configuração ou `.partial` enquanto o aplicativo estiver aberto.
Um arquivo em `.partial` não é considerado concluído. O histórico não substitui backup.

## Diagnóstico

Abra **Diagnóstico** para conferir:

- versão do NoxFlow, Python incorporado e arquitetura;
- disponibilidade e versão do yt-dlp;
- disponibilidade, versão e localização de FFmpeg e ffprobe;
- caminhos reais de dados, configuração, logs, cache, temporários e downloads;
- estado e versão do banco de dados.

Use **Copiar resumo** ao pedir suporte e revise o texto antes de compartilhá-lo. Consulte também
`noxflow.log` no diretório de logs mostrado pela página.

## Problemas comuns

### FFmpeg ou ffprobe não encontrado

Confirme ambos os comandos em um novo PowerShell. Se funcionarem no terminal, encerre todas as
instâncias do NoxFlow e abra-o novamente. Confira **Diagnóstico**. Não copie executáveis
aleatórios para a pasta do NoxFlow.

### URL inválida ou conteúdo indisponível

Cole uma URL completa e suportada. Conteúdo removido, privado, com restrição de região, de idade
ou que exija autenticação pode não ser analisado. O NoxFlow não oferece login ou cookies.

### Sem internet ou erro do YouTube

Verifique conexão, DNS, proxy ou firewall e tente novamente. Mudanças no serviço podem exigir uma
versão futura; o RC não faz atualização silenciosa do helper yt-dlp.

### Não há legenda

Confira os idiomas e tipos de faixa descobertos. O NoxFlow exporta apenas legendas existentes; ele
não transcreve áudio com IA.

### Sem espaço em disco ou sem permissão

Libere espaço para o arquivo final e o staging, ou escolha em **Configurações** um destino gravável.
Evite destinos que exijam privilégios administrativos.

### Download interrompido

Abra **Downloads**. Após uma interrupção, o NoxFlow reconcilia a fila e pode oferecer reinício ou
cancelamento. Use **Tentar novamente** quando a falha for transitória.

### Uma segunda janela não abre

Isso é esperado: o NoxFlow permite uma instância por perfil de usuário para proteger banco e fila.

## Desinstalação

1. Feche o NoxFlow e aguarde o encerramento das operações.
2. Em **Configurações > Aplicativos > Aplicativos instalados**, localize **NoxFlow** e selecione
   **Desinstalar**.
3. O desinstalador remove arquivos instalados, atalhos e a entrada do aplicativo.

Por segurança, a desinstalação **preserva** banco, configurações, logs, cache e arquivos baixados.
Para uma remoção total, identifique os caminhos em **Diagnóstico**, faça backup do que desejar e,
somente depois da desinstalação, remova manualmente as pastas de dados do NoxFlow e o destino de
downloads. Nunca remova uma pasta de downloads compartilhada sem revisar seu conteúdo.
