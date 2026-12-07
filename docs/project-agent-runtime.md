# Runtime opcional de edição de arquivos

Na conversa, escolha a ação de edição em um arquivo de texto ou artefato
compatível e descreva a alteração. O editor recebe o conteúdo selecionado
e, se a alteração for aplicada, entrega um novo arquivo. O original permanece
disponível. Uma mensagem comum não ativa o editor: ele não é um modo de
criação de projetos, um shell ou um exportador de ZIP. A validação de
formatos reconhecidos é estática: não executa o conteúdo editado.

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
O editor não instala nem abre um navegador. Não use Node/npm do PATH,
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

### Migração do pacote com Pi

O worker de reparo não importa Pi. No pacote sem Pi, a sonda exige somente
`css-tree`, `eslint` e `parse5` e recusa módulos Pi remanescentes. A versão
do esquema do marcador continua 1: os novos hashes de manifesto e lock já
distinguem os dois pacotes. Não copie nem edite o marcador manualmente.

Distribua os manifestos, a sonda e o par ZIP/checksum da mesma montagem.
Antes da troca, teste a instalação limpa e a migração offline com
`--previous-bundle` apontando para o ZIP antigo e seu checksum ao lado.
Na instalação existente, aguarde uma janela sem correções em andamento antes
de trocar a embalagem e executar `install --offline --keep-node` e `verify`.
O Node compartilhado não é substituído. Guarde o conjunto anterior completo
até a verificação final: um ZIP antigo sozinho não repara um manifesto novo.
