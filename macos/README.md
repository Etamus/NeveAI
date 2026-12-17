# Neve no macOS

Distribuicao isolada. Os scripts do Windows, `.env`, banco, modelos e dependencias
da raiz nao sao alterados. Todos os arquivos gerados ficam em `macos/.runtime/`.

A Interpretacao de codigo fica indisponivel no macOS enquanto nao existir
isolamento de processos equivalente ao Job Object do Windows. Isso nao afeta
a integracao Arquivos, a previa de artefatos ou a inferencia normal do chat.

## Instalar e iniciar

Recomendado: Apple Silicon nativo, macOS 14+, internet e espaco livre para as
dependencias e modelos escolhidos. Nao use Terminal/Python sob Rosetta.

1. Copie o projeto completo para o Mac, incluindo esta pasta.
2. Abra `instalar.command` ou **Instalar Neve.app**. O inicializador prepara o
   Python local e abre o instalador nativo.
3. Selecione imagem/musica e clique em **Instalar / Reparar**.
4. Abra `iniciar.command`. Fechar a janela encerra somente o backend e os
   subprocessos iniciados por essa instancia.

No Apple Silicon, o instalador prepara ComfyUI e ACE-Step quando as
respectivas opcoes estao marcadas. Os pesos sao baixados no primeiro uso
de cada gerador. Se o instalador precisar compilar o llama.cpp para o Mac,
instale os Command Line Tools com `xcode-select --install`.

Para abrir sem Terminal, use **Instalar Neve.app** e **Iniciar Neve.app**. O ZIP
`Inicializadores-macOS.zip` preserva permissoes dos executaveis; extraia-o na raiz
do projeto (ele contem apenas esta pasta, nao o projeto completo). Se o Gatekeeper
bloquear um app nao assinado, use o fluxo de **Abrir** / **Privacidade e Seguranca**
do macOS. Nao e necessario desativar o Gatekeeper globalmente.
Para regenerar o ZIP a partir dos scripts desta copia: `python macos/package_launchers.py`.

Os apps podem ser reconstruidos localmente com os Command Line Tools e
`macos/.runtime/venv/bin/python macos/build_launchers.py`. Esse comando usa
`osacompile`, Clang e assinatura local do macOS, preservando os inicializadores anteriores em
`.runtime/original-launchers/`. A assinatura local nao substitui notarizacao
Apple: a primeira abertura pode exigir autorizacao do macOS. Se ela nao concluir,
use `bash macos/iniciar.command`.

Se o transporte dos arquivos perder a permissao de execucao, rode
`/bin/bash macos/instalar.command` a partir da raiz do projeto. A primeira
execucao pelo Terminal restaura as permissoes dos inicializadores. Tambem
e possivel recuperar as permissoes manualmente:

```bash
chmod +x macos/*.command macos/*.sh macos/*.app/Contents/MacOS/* macos/native/Neve.app/Contents/MacOS/NeveHost
```

Alternativa sem depender da permissao Finder:

```bash
bash macos/instalar.command
bash macos/iniciar.command
```

Nao e necessario instalar Homebrew nem usar sudo.
O instalador so marca sucesso depois de iniciar o backend real e verificar
frontend/configuracao HTTP. Uma falha impede o estado de instalacao concluida.

## Microfone

Ao iniciar o ditado ou o modo de voz na janela da Neve, autorize o microfone
no aviso do macOS. A permissao e associada ao app **Neve**. Para alterar uma
decisao anterior, abra **Ajustes do Sistema > Privacidade e Seguranca >
Microfone**. No modo navegador, a permissao pertence ao navegador.

## Isolamento

- Python gerenciado por uv, venv, Node, npm, cache e ferramentas ficam nesta pasta.
- FFmpeg/FFprobe nativos sao verificados por SHA-256; Pandoc vem no wheel nativo.
- O instalador usa uma lista permitida para copiar codigo e assets para `.runtime/app`.
  A adaptacao ocorre em uma pasta temporaria antes de substituir o codigo. Nao importa
  `.env`, dados, `.git`, venv, `node_modules`, o frontend publicado ou executaveis Windows.
- Conversas do Mac ficam em `.runtime/data/neve.db`. Nao compartilhe o banco ativo
  entre Windows/macOS. O primeiro acesso usa o perfil automatico local da Neve;
  nao publique esta instancia na rede.
- Coloque GGUFs em `.runtime/app/models/` e projetores em `.runtime/app/components/mmproj/`.
  `components/dspark/` e `components/engram/` guardam pesos auxiliares, nao modelos de chat.
  O reparo preserva esses diretorios, projetores legados, o `.env` local e os dados.
- Ha trava de execucao: instalar/reparar e iniciar nao podem manipular o mesmo
  ambiente simultaneamente. Porta ocupada gera erro, sem matar outro aplicativo.
- O servidor escuta somente `127.0.0.1:8080`. Nao e exposto a rede por padrao.
- Adaptacoes de plataforma sao aplicadas somente a copia de execucao.
- O indicador de memoria mostra RAM unificada no Apple Silicon, nao VRAM NVIDIA.

## Atualizar ou reparar

1. Como administrador, abra **Configuracoes > Atualizacoes > Instalacoes**.
   A Neve consulta a release oficial. O llama.cpp consulta as releases para
   a arquitetura do Mac e verifica o SHA-256 dos binarios publicados.
2. Clique em **Atualizar agora** no componente desejado ou em **Atualizar tudo**.
   A Neve pode ser usada enquanto o pacote e baixado.
3. Quando o download terminar, clique em **Reiniciar agora**. O inicializador
   encerra a propria instancia, aplica a atualizacao, verifica o backend e
   reabre a Neve. O log da aplicacao da atualizacao fica em
   `.runtime/logs/install.log`.

O atualizador usa a pasta `.runtime`, onde ficam conversas, modelos e as
versoes instaladas. Para reaplicar a interface desta copia ou reparar a
instalacao, feche a Neve e abra **Instalar Neve.app** ou `instalar.command`.

## Recursos

| Recurso | Caminho macOS |
| --- | --- |
| Chat, GGUF, visao e raciocinio | llama.cpp nativo; Metal em Apple Silicon |
| Contexto, KV, DE e MTP | Mantidos; disponibilidade depende do modelo/backend llama.cpp |
| Pesquisa web/profunda, ferramentas e documentos | Mesma aplicacao; dependencias nativas e OfficeCLI |
| PDF, OCR e busca de arquivos | pypdfium2, RapidOCR/ONNX em CPU e BM25; o worker opcional de tabelas complexas do Windows nao e instalado |
| Upload e preparacao de midia | PyAV nativo; MP4, MOV, WebM, MKV e AVI, com transcricao quando houver audio |
| Embeddings | PyTorch MPS quando disponivel; CPU de fallback |
| Transcricao local | faster-whisper em CPU (CTranslate2 nao usa MPS) |
| Voz Haru e ditado | Haru usa o pacote Metal em Apple Silicon. No Intel, o botao Haru fica oculto; o ditado por CPU continua disponivel |
| Neve Studio | Edicao, exportacao, transcricao, falantes e ferramentas compativeis com CPU. Os pesos opcionais sao preparados pelo instalador; RIFE, apagamento CUDA e extensao por video generativo nao sao preparados no Mac |
| Neve Image 2 / 2.6 | ComfyUI e GGUF em MPS no Apple Silicon, sem wheel CUDA; requer memoria suficiente |
| Musica | ACE-Step 1.5 Turbo com MLX/MPS em Apple Silicon, em ambiente proprio |
| DSpark e cache MoE de Engram em GPU | Os diretorios existem, mas esses modos de aceleracao nao estao disponiveis em Metal |
| Video MiniMax H3 | O pipeline desta versao exige CUDA e GPU NVIDIA Blackwell |
| Geracao 3D | Pixal3D no ComfyUI com Metal em Apple Silicon |
| Artefatos e Interpretacao de codigo | Previa e codigo dos artefatos usam a interface web. A interpretacao automatica fica oculta porque o worker atual exige isolamento e validacao do Windows |

Os modelos de imagem sao grandes; suporte de plataforma nao significa caber em
qualquer Mac. Falhas por memoria nao devem ser confundidas com incompatibilidade.
O fallback de operacoes PyTorch MPS esta habilitado, mas operacoes nao implementadas
ou problemas upstream podem exigir atualizacao dos respectivos runtimes.

O bootstrap parte de `backend/requirements-runtime.txt`, sem importar os locks
Windows de OCR/tabelas. Intel usa llama.cpp CPU/Accelerate, PyTorch 2.2.2,
Transformers 4.46, Hub anterior a 1 e OpenCV compativel com NumPy 1.26.
Apple Silicon e o alvo principal. O caminho ComfyUI MPS exige Apple
Silicon; no Intel a interface nao oferece os modelos Neve Image. Dependencias sem wheels
Intel podem impedir instalacao e precisam ser diagnosticadas, nao ignoradas.

## Diagnostico e testes

```bash
bash macos/diagnosticar.command
bash macos/diagnosticar.command --smoke
bash macos/instalar.command --cli --no-images
bash macos/iniciar.command --browser
```

`--smoke` inicia a instancia real, valida sua identidade, frontend e configuracao
HTTP e a encerra. Nao testa inferencia de modelos ou todas as geracoes.

Depois de instalar em um Mac e fechar a Neve: `bash macos/test-native.sh`.
O teste verifica dependencias, HTTP, o binario do llama.cpp, Cocoa, disponibilidade
de MPS, FFmpeg/FFprobe, Pandoc e uma chamada OCR em CPU. Se o instalador registrou
os pesos do Studio como preparados, confere esses arquivos offline tambem.
A resposta HTTP nao comprova inferencia em Metal.

Logs: `.runtime/logs/install.log` e `.runtime/logs/backend.log`.
Preparacao inicial: `.runtime/logs/bootstrap-install.log`; inicializador:
`.runtime/logs/bootstrap-start.log`. Em falhas, aparece um alerta com as ultimas
linhas e a opcao de abrir o log. No Terminal, o erro permanece ate pressionar Enter.

Se apos autorizar no Gatekeeper nenhuma janela aparecer, abra o Terminal, digite
`/bin/bash ` (com espaco), arraste `instalar.command` para ele e pressione Enter.
Na primeira execucao e necessario baixar Python e a ponte Cocoa antes da janela.
Envie as ultimas linhas de `bootstrap-install.log` para diagnosticar; nao remova
protecoes do sistema nem use comandos de exclusao global de quarentena.
Versoes instaladas: `.runtime/installation.json` e `.runtime/requirements-installed.lock`.

Os testes automatizados incluem isolamento, deteccao das ferramentas de imagem
e precedencia da rota de identificacao do backend sobre a interface. `test-native.sh`
valida a instalacao no Mac real. Inferencia depende de um modelo baixado e deve
ser testada separadamente; o teste HTTP nao comprova geracao de imagens ou musica.
O workflow manual **macOS native installation** exercita a instalacao base e o
diagnostico em runners Apple Silicon e Intel, sem baixar os modelos opcionais.

Referencias oficiais:
- https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md
- https://github.com/leejet/stable-diffusion.cpp/blob/master/docs/build.md
- https://github.com/Comfy-Org/ComfyUI#installing
- https://github.com/ace-step/ACE-Step-1.5
- https://pywebview.flowrl.com/guide/installation
