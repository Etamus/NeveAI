# Runtime opcional de edição de arquivos

Abra **Seletor de modelos > Predefinições** e ative **Agente de programação**.
Envie o pedido na barra normal. A criação passa pelo fluxo normal da LLM.
Quando a resposta termina e contém HTML completo, o agente verifica o código
final e, se corrigir uma falha, substitui apenas o trecho correspondente.
A resposta, o card e o nome do artefato continuam no formato normal do chat.
Pedidos de alteração usam a última revisão de código da conversa ativa.
Se a edição não produzir uma revisão válida, o chat registra a falha e o mesmo
modelo gera uma nova resposta no fluxo normal. O agente verifica uma vez o
arquivo completo da nova resposta, reutilizando o teste que falhou no original
quando houver um. Se não puder verificar, registra isso. O original não é
sobrescrito, e cancelar a tarefa não aciona esse fallback.
Perguntas, documentos e outras integrações não
entram nesse fluxo. Não há chip de programação ou anexo especial de edição.
Na prévia, **Copiar** apenas copia o texto do erro. Nenhuma interação da prévia
é capturada para edição. A validação no navegador mostra até duas capturas por
tarefa nas etapas do chat, sem enviá-las ao modelo. Em conversas salvas, as
capturas usam o armazenamento autenticado de arquivos; no chat temporário elas
permanecem na sessão.

O Pi usa o modelo llama.cpp já carregado. O worker mantém a revisão candidata
em memória e só oferece ferramentas de leitura, busca, substituição e teste.
Não executa shell, não instala pacotes e não usa serviços externos. Quando o
Chromium isolado está disponível, a prévia também é testada. Análise estática e
teste executado são relatados separadamente; nenhum teste prova uma aplicação
inteira. O editor não usa anexos de documentos ou planilhas.

Somente Windows x64. Instalar/Reparar e a atualizacao do NeveAI preparam o
runtime de correção em uma etapa separada. Uma falha nessa etapa gera um aviso; nao desfaz
a atualizacao do app e nao impede chat ou inferencia. Uma instalacao feita
por uma versao antiga do atualizador pode precisar de uma execucao de Reparar.
Nao ha instalacao no inicio do servidor, no chat ou durante uma tarefa.

## Contrato do processo pai

Caminhos relativos a **raiz da instalacao**, nunca ao diretorio de trabalho:

| Recurso | Caminho |
| --- | --- |
| Executavel | `tools/nodejs/node.exe` (x64, Node 22.19+) |
| Ponte Python | `neveai.utils.artifact_edit` |
| Entrada | `backend/project_agent/run.mjs` |
| Dependencias | `backend/project_agent/node_modules` |
| Marcador | `backend/project_agent/node_modules/.neve-runtime/ready.json` |

Antes de iniciar uma tarefa, exija Windows x64, o Node local e um marcador
JSON com `schema: 1`, `platform: "win32-x64"`, `lockSha256` e `packageSha256`.
Os dois ultimos valores sao o SHA-256 hexadecimal minusculo dos **bytes** de
`backend/project_agent/package-lock.json` e `package.json`, respectivamente.
Nao modifique finais de linha entre a montagem do pacote e a distribuicao.

O marcador atesta as dependencias, **nao** o isolamento do processo. A ponte
de edição exige o Windows Job Object antes de enviar o conteúdo ao worker.
O editor não instala um navegador. A validação usa um Chromium compatível já
disponível, com isolamento obrigatório, sem acesso à rede. Não use Node/npm do PATH,
`NODE_PATH`, `npx` ou execução sem isolamento como alternativa. No macOS e nas demais plataformas
nao ha provisionamento nem execucao desse runtime.

## Instalar ou diagnosticar

O bootstrap requer Python 3.11 e apenas a biblioteca padrao. Use `install`
para preparar o runtime, ou `verify` para verificá-lo sem reparar nem baixar nada:

```powershell
py -3.11 -I scripts/project_agent_runtime.py install
py -3.11 -I scripts/project_agent_runtime.py verify
```

Em uma instalacao online, o bootstrap usa o Node portatil compativel do
aplicativo ou a [distribuicao Node fixada por SHA-256](https://nodejs.org/dist/v22.23.5/SHASUMS256.txt).
O npm desse Node executa `ci` com o lock privado do editor, sem scripts de
instalacao, sem configuracao/cache pessoais e sem usar o frontend. O bootstrap
confere as importações locais do manifesto e testa os analisadores
css-tree, ESLint e parse5, além do protocolo de entrada do editor. Só então publica o marcador.
Reparar valida e reutiliza uma instalacao integra.

Para testar uma edição com entradas fixas, sem iniciar servidor ou carregar
um modelo, execute na raiz de uma instalação preparada:

```powershell
& .\tools\nodejs\node.exe scripts/test_artifact_edit_worker.mjs
```

O teste mantém o canal de entrada aberto para verificar que um pedido sem
fonte é recusado antes da inferência. Em seguida, fornece uma resposta
simulada de substituição exata e compara todo o JSON corrigido.

## Montar e testar a distribuicao offline

Em Windows x64 com rede, execute na **mesma arvore de fontes da release**:

```powershell
py -3.11 -I scripts/project_agent_runtime.py pack --output packages/project-agent-win-x64.zip
py -3.11 scripts/test_project_agent_ship.py --bundle packages/project-agent-win-x64.zip
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test_update_core.ps1
```

Distribua o ZIP **e** `packages/project-agent-win-x64.zip.sha256` pelo mesmo
canal confiavel que distribui a release; o checksum detecta corrupcao, nao
autentica o editor. O instalador detecta esse par automaticamente. Para
**proibir** qualquer download, inclusive quando o par esta ausente:

```powershell
py -3.11 -I scripts/project_agent_runtime.py install --offline
```

Para um arquivo em outro local, use `install --offline --bundle CAMINHO.zip`
com o checksum ao lado. A instalacao offline apenas confere, extrai e testa;
nao executa npm. O pacote contem a distribuicao portatil do Node, as dependencias
de producao com suas licencas. Não inclui Chromium nem QuickJS. Nao contem cache npm,
perfis do browser, modelos, dados do usuario nem dependencias do frontend.
As fontes do editor e os dois manifestos continuam na release principal.
Os nomes internos `project_agent` e `project-agent-win-x64.zip` permanecem
os mesmos para manter a compatibilidade com o instalador.

O teste de distribuicao usa uma raiz nova com espacos no nome, sem PATH nem
caches pessoais utilizaveis e sem os provisionadores de rede. Exercita o
worker local sem inferência, reparo offline, hashes invalidos, troca de lock, perda de
um analisador e a recusa de plataforma sem sandbox. Para testar a migração,
adicione `--previous-bundle CAMINHO_ANTERIOR.zip` ao teste de distribuição.
O instalador mantém o formato de arquivo e substitui apenas os módulos privados
quando o Node instalado é compatível. Para impedir qualquer instalação ou substituição
do Node compartilhado, use `install --offline --keep-node`. Um pacote antigo não
é aceito com o lock novo. A falha de qualquer verificacao
deve bloquear a publicacao do pacote opcional.

### Migração do pacote do editor

O agente usa `@earendil-works/pi-agent-core` e `@earendil-works/pi-ai` sob
demanda. A sonda confere as dependências privadas. A versão do esquema do
marcador continua 1: os hashes de manifesto e lock distinguem os pacotes.
Não copie nem edite o marcador manualmente.

Distribua os manifestos, a sonda e o par ZIP/checksum da mesma montagem.
Antes da troca, teste a instalação limpa e a migração offline com
`--previous-bundle` apontando para o ZIP antigo e seu checksum ao lado.
Na instalação existente, aguarde uma janela sem correções em andamento antes
de trocar a embalagem e executar `install --offline --keep-node` e `verify`.
O Node compartilhado não é substituído. Guarde o conjunto anterior completo
até a verificação final: um ZIP antigo sozinho não repara um manifesto novo.
