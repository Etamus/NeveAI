<img width="1400" height="350" alt="Banner" src="https://github.com/user-attachments/assets/8d8de5c3-2c9d-4777-92da-efcb70ea1ac3" />

---

**NeveAI** é um ecossistema local de orquestração de IA privacy-first, desenvolvido para oferecer uma experiência de alta performance na execução de LLMs de forma acessível, privada e independente. O projeto busca reduzir a dependência de grandes plataformas, assinaturas caras e APIs externas, oferecendo ao usuário uma alternativa própria para conversar com modelos, trabalhar com documentos, automatizar tarefas e explorar o potencial da inteligência artificial diretamente no computador. O projeto consolida funcionalidades avançadas de nível empresarial em um ambiente completamente offline, integrando um backend assíncrono em FastAPI a uma interface reativa em SvelteKit 5 e utilizando o motor llama.cpp para viabilizar o suporte a modelos GGUF com aceleração de hardware via CUDA/Vulkan.

---

<img width="1911" height="1002" alt="{EDCD70FE-72AB-41CE-B5DB-7055EC07B751}" src="https://github.com/user-attachments/assets/bcba34fd-4966-4274-ad83-137e9fb6e68c" />

---

<img width="1639" height="533" alt="{41FF4EB0-A18D-441F-B35C-887D69396E7D}" src="https://github.com/user-attachments/assets/c66b5397-2750-4342-aadb-e1fd6856bfaf" />

---

## Visão Geral

| Atributo | Detalhe |
|---|---|
| Frontend | SvelteKit 2 + Svelte 5 + Tailwind CSS 4.2.1 |
| Backend | FastAPI + Uvicorn + Python 3.11/3.12 |
| Banco de dados | SQLite via SQLAlchemy + Alembic |
| Inferência local | llama.cpp (binários baixados pelo instalador) |
| Porta padrão | 8080 |
| OS | Windows (principal); Linux/macOS somente com adaptações |

---

## Instalação

### Pré-requisitos

- **Python 3.11 ou 3.12** instalado e no PATH
- **Node.js 18+** instalado e no PATH (Opcional)
- Conexão com a internet (apenas durante a instalação)

### Executar o instalador

```bat
instalar.bat → Instalar
```

<h1 align="center">
<img width="965" alt="1" src="https://github.com/user-attachments/assets/ea305b51-5a17-49cb-8697-cc4001423c61" />
</h1>

O instalador realiza automaticamente as seguintes ações:

1. **Detecta a GPU** — NVIDIA (identifica a série e configura CUDA), AMD (HIP/ROCm ou Vulkan) ou CPU
2. **Baixa o llama.cpp** mais recente do GitHub (binários compilados para o hardware detectado)
3. **Cria o ambiente virtual Python** (`backend/neveai/venv/`) e instala todas as dependências (PyTorch, FastAPI, ChromaDB, Whisper, etc.)
4. **Instala as dependências Node.js** (`npm install`)
5. **Compila e faz deploy do frontend** (`npm run build` + cópia para `backend/neveai/frontend/`)
6. **Cria as pastas necessárias** (`models/`, `mmproj/`, `backend/data/`, `logs/`)
7. **Cria o arquivo `.env`** com configurações padrão (se ainda não existir)

O Modo de voz inclui o perfil padrão em `backend/neveai/voice_assets/neve.voice.gguf`.
O instalador valida que o perfil está no pacote. O NeveDuplex e seu runtime são baixados no primeiro uso do modo de voz; não é necessário distribuir nem importar o WAV de referência.

---

## Atualizando a NeveAI

Abra **Configurações > Atualizações** e selecione NeveAI, llama.cpp ou ambos.

1. **Atualizar agora** baixa e verifica os pacotes oficiais, mostrando o progresso sem fechar a interface.
2. Ao terminar o download, o card oferece **Reiniciar**. Nenhum arquivo da instalação é trocado antes desse clique.
3. O launcher abre sua janela de progresso, encerra somente os processos desta instalação e aplica os pacotes preparados.
4. A atualização preserva chats, arquivos, modelos, ambientes e `.env`. O motor transacional mantém backup e rollback para falhas na aplicação dos arquivos.
5. A NeveAI atualiza dependências/build quando necessário, valida a instalação e abre novamente a interface. O llama.cpp pode ser atualizado independentemente, preservando o tipo de aceleração instalado.

O `instalar.bat` continua responsável por instalar, reparar e publicar builds; atualizações ficam dentro da interface.

---

## Iniciando a NeveAI

Ao terminar a instalação no Windows, clique em **Iniciar** para abrir o NeveAI diretamente. Nas próximas vezes, use:

```bat
iniciar.bat
```

O script:
1. Verifica e gerencia somente os processos desta instalação
2. Inicia o backend Uvicorn em segundo plano (que já serve o frontend compilado)
3. Aguarda o health check (`http://localhost:8080/health`) por até 120 segundos
4. Abre o NeveAI em uma **janela de app isolada** via `neve_window.py`, com WebView2 Fixed incluído na instalação

Acesse manualmente se preferir: **http://localhost:8080**

---

## Modelos

<h1 align="center">
<img width="700" alt="Guia de Hardware Atualizado" src="https://github.com/user-attachments/assets/13c6a0eb-8e72-4560-ab12-0fcdd7cb8342" />
</h1>

---

### Modelos de linguagem (LLM)

Coloque arquivos `.gguf` em:

```
NeveAI\models\
```

Os modelos são carregados dinamicamente pelo painel de modelos da interface. O llama.cpp é iniciado automaticamente ao carregar um modelo, com auto-detecção do arquivo mmproj correspondente quando disponível.

### Projeções multimodais (visão)

Coloque arquivos mmproj em:

```
NeveAI\mmproj\
```

O backend auto-detecta o mmproj compatível pelo prefixo do nome do modelo (ex: `Qwen3.5 9B.gguf` → `Qwen3.5 9B Mmproj F16.gguf`).

---

## Estrutura do Projeto

```
NeveAI/
├── instalar.bat              # Abre o Neve Hub para instalar, reparar ou buildar
├── depurar.bat               # Inicia o NeveAI mantendo o console de diagnóstico
├── launchers/                # Scripts PowerShell e VBS usados pelos launchers
├── version.txt               # Versão (tag) atualmente instalada
├── iniciar.bat               # Inicia o backend e abre a janela de app
├── neve_window.py            # Abre o NeveAI em janela Chromium isolada
├── .env                      # Variáveis de ambiente (gerado pelo instalar)
├── .gitignore                # Exclui pastas pesadas (venv, build, models, etc.)
│
├── src/                      # Código-fonte do frontend SvelteKit
│   ├── routes/               # Páginas e layouts
│   └── lib/
│       └── components/
│           ├── chat/         # Interface de chat, modelos, mensagens
│           ├── layout/       # Sidebar, navbar, modais globais
│           ├── workspace/    # Editor de modelos, prompts, knowledge
│           ├── admin/        # Painel administrativo
│           └── common/       # Componentes reutilizáveis
│
├── backend/
│   ├── data/                 # Caches de runtime
│   └── neveai/
│       ├── main.py           # Entry point FastAPI
│       ├── config.py         # Configuração global
│       ├── routers/          # Endpoints REST (chat, models, audio, images...)
│       ├── socket/           # WebSocket (python-socketio)
│       ├── retrieval/        # Motor RAG (ChromaDB, embeddings, BM25)
│       ├── migrations/       # Alembic migrations
│       ├── venv/             # Ambiente virtual Python [gerado pelo instalar]
│       ├── frontend/         # Frontend compilado [gerado pelo instalar]
│       └── data/             # uploads/, vector_db/, cache/, neve.db [runtime]
│
├── build/                    # Saída do npm run build [gerado, não commitado]
├── models/                   # Arquivos .gguf (usuário baixa os seus)
├── mmproj/                   # Projeções multimodais .gguf
├── llamacpp-server/
│   └── bin/                  # Binários llama.cpp [baixados pelo instalar]
├── logs/                     # Logs de runtime [não commitado]
└── static/                   # Assets estáticos do frontend (pyodide, wasm...)
```
---

## Funcionalidades

### Chat & Modelos
- Streaming de respostas em tempo real via WebSocket
- **Modo Rápido / Raciocínio** — alternável com descrição no dropdown
- **Contador de tokens** com alerta visual por faixa de uso
- Auto-carga de modelo ao enviar mensagem (modal de seleção de contexto)
- Auto-detecção de mmproj compatível (sem configuração manual)
- Histórico de conversas com pastas e arquivamento
- Edição e regeneração de mensagens individuais

### Interface
- Sidebar retrátil com busca, projetos e histórico
- Campo de digitação compacto (pill) ou expandido
- **Painel de artefatos** (código, gráficos, HTML renderizado)
- Tema claro/escuro

### Entrada
- Upload de arquivos: PDF, DOCX, PPTX, imagens, áudios, vídeos, códigos, planilhas
- Modo de voz local com NeveDuplex: o botão de voz aparece quando a barra está vazia.
  O NeveDuplex inicia a conversa com uma abertura espontânea.

Importar ou remover uma voz no modal reinicia a conversa em andamento com o
perfil selecionado. O upload é convertido em um perfil local privado; o áudio
enviado não é mantido. Remover o perfil importado volta à voz padrão.

A voz padrão vem de `backend/neveai/voice_assets/neve.voice.gguf`, distribuído
com o projeto.

### RAG (Retrieval-Augmented Generation)
- Base de conhecimento vetorial com ChromaDB
- Busca híbrida BM25 + semântica
- OCR para PDFs e imagens escaneadas (RapidOCR)
- Embeddings locais (sentence-transformers) ou via API

### Outras Funcionalidades
- **Busca na web** via SearXNG (sem chave de API)
- **Execução de código Python** via Pyodide (WebAssembly, no browser)
- **Geração e edição de imagens local** com Neve Image 2 (ComfyUI isolado em 8 passos) e Neve Image 2.6 (maior qualidade de edição)
- **Criar modelo** com Neve3D, gerando um modelo pronto para uso em impressoras 3D e com visualização e ajustes direto da interface
- **Geração de músicas local** via Neve-Step 1.5 Turbo local, com orientação de estilo, letras em português e player integrado
- **Geração de vídeos local** com Neve Video 1.5 (texto ou imagem de referência) e Neve Studio (editor de vídeo).
- **Aprender:** Um tutor local para conversar, direcionado a ensinar sobre temas diversos.
- **Ferramentas para documentos** com geração assistida pela LLM e OfficeCLI para saídas DOCX, XLSX e PPTX, mantendo o pipeline interno como fallback
- **MCP (Model Context Protocol)** v1.26 para ferramentas externas

---

## Stack Tecnológica

### Frontend

| Tecnologia | Versão |
|---|---|
| Svelte | 5.0.0 |
| SvelteKit | 2.5.27 |
| TypeScript | 5.5.4 |
| Vite | 5.4.21 |
| Tailwind CSS | 4.2.1 |
| TipTap (editor) | 3.0.7+ |
| CodeMirror | 6.x |
| Pyodide | Embutido |

### Backend

| Tecnologia | Versão |
|---|---|
| Python | 3.11 / 3.12 |
| FastAPI | 0.135.1 |
| Uvicorn | 0.41.0 |
| Pydantic | 2.12.5 |
| SQLAlchemy | 2.0.48 |
| ChromaDB | — |
| MCP SDK | 1.26.0 |

---

## Desenvolvimento

### Compilar e fazer deploy manualmente

```powershell
cd "c:\NeveAI"
npm run build
Copy-Item -Path "build\*" -Destination "backend\neveai\frontend" -Recurse -Force
```

Ou de forma automática via
```bat
instalar.bat → Buildar
```

<h1 align="center">
<img width="965" alt="2" src="https://github.com/user-attachments/assets/ab49981a-ea90-48a7-9ea8-819bddc9ec2f" />
</h1>

### Dev mode (hot reload)

```powershell
# Terminal 1 — Backend
cd "c:\NeveAI\backend"
..\backend\neveai\venv\Scripts\python -m uvicorn neveai.main:app --host 0.0.0.0 --port 8080 --reload

# Terminal 2 — Frontend
cd "c:\NeveAI"
npm run dev

Frontend de dev disponível em `http://localhost:5173` (proxy para o backend em 8080).
```

---

## Informações Legais

Copyright (c) 2026 Mateus Lopes. Todos os direitos reservados.

"NeveAI" e sua identidade visual são marcas/propriedade de Mateus Lopes. Este repositório é a fonte oficial do projeto. Qualquer cópia, redistribuição ou modificação deve preservar a atribuição ao autor original conforme LICENSE.txt.
