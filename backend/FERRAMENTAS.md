# Documentos no Ferramentas

Os motores rodam localmente. A conversa ainda interpreta pedidos abertos; os motores geram e verificam o arquivo. Edições de anexos produzem outra cópia. A validação estrutural não é um parecer sobre a exatidão do conteúdo, das fórmulas ou do layout em todas as versões do Office.

| Pedido de exemplo | Caminho |
| --- | --- |
| “Faça um PDF com uma tabela mensal e um gráfico de barras desses valores.” | Typst gera texto selecionável, cabeçalhos de tabela repetidos e gráficos vetoriais. A fonte dos relatórios gerados fica no registro local do arquivo para edições posteriores. Um PDF externo não é tratado como se tivesse essa fonte. |
| “Substitua \"rascunho\" por \"final\" com controle de alterações.” | Para um DOCX anexo com uma ocorrência inequívoca em parágrafo simples, a cópia traz inserção e exclusão que podem ser aceitas ou rejeitadas no Word. Edições comuns não ativam esse modo. [Requisitos e limites](OFFICEAGENT.md). |
| “Crie uma macro VBA manual que coloque a célula A1 em negrito.” | pyOpenVBA escreve módulos em XLSM/XLSB. Para um anexo, compara o pacote e reabre o VBA sem executar. Aceita mensagens, valores literais, negrito e ajuste de largura. Não é um compilador nem um executor de VBA arbitrário. |
| “Leia a planilha anexa e prepare um resumo em PDF.” | Células de XLSM/XLSB continuam sendo dados para consulta ou conversão. Isso **não** autoriza editar ou executar macros. A alteração de células de uma pasta binária XLSB não é suportada. |

## Piloto de planilhas XLSX

Spreadsheet-RL-4B é opcional. A configuração padrão mantém o caminho anterior de XLSX. O piloto propõe dados, não código executável: aceita tabelas pequenas com valores explícitos e atribuições a uma célula existente em uma única aba. Propostas incompatíveis, indisponibilidade do motor ou falta de pesos retornam ao fluxo habitual.

No Windows, a partir da raiz, para verificar os pesos da integração:

```powershell
Push-Location backend
.\neveai\venv\Scripts\python.exe -m neveai.utils.spreadsheet_rl_weights verify
Pop-Location
```

Em uma instalação nova, substitua `verify` por `prepare` para baixar cerca de 2,72 GB e validar o SHA-256 da revisão fixada. Nenhum peso é baixado durante o chat. Para experimentar, defina `NEVEAI_SPREADSHEET_RL=pilot` no ambiente **antes de iniciar o backend**. O padrão é CPU; `NEVEAI_SPREADSHEET_RL_DEVICE=cuda` solicita CUDA. O modelo fica fora da pasta dos modelos de conversa e não substitui o modelo selecionado. Remova a variável e reinicie para desativá-lo.

## Verificação no chat

Ativar Ferramentas disponibiliza o editor, mas não obriga a gerar um arquivo. O modelo local distingue conversa, leitura de um anexo, criação independente e edição a partir de um arquivo. A decisão usa o turno atual e um histórico curto: anexos anteriores não são instruções para repetir uma tarefa. Quando falta informação, o próprio modelo conversa com o usuário, sem publicar uma cópia ou substituir o pedido por uma frase pronta. A verificação de origem, formato e alterações continua separada dessa conversa.

Um pedido de edição não autoriza trocar o formato do anexo. Ao discutir uma melhoria aberta de VBA, o assistente pode usar nomes de rotinas inspecionados na pasta, sem executar a macro. Um pedido explícito de relatório pode usar as células da mesma pasta.

Para corrigir uma conexão SAP, é possível indicar a Sub ou o nome do fluxo (por exemplo, “Na rotina Estoque, ajuste a conexão SAP”). O reparo procura a atribuição da sessão nessa rotina, não em todas as macros da pasta. Se o pedido também incluir o percurso e o botão tiver uma sequência simples de abertura, login, trabalho e logoff, a cópia usa uma sessão já aberta e confirmada, mantendo o trabalho e a gravação seguintes. Um percurso SAP não é um novo endereço de arquivo ou uma nova transação. O motor confere a cópia reabrindo o VBA, sem acessar o SAP.

Para testar essa distinção no chat, execute `scripts/test_tools_engines_live.py --macro-scope-only caminho/planilha.xlsb`. O teste envia uma cópia descartável, verifica que o pedido aberto não gerou arquivo e confere os valores lidos de um XLSM em um PDF solicitado explicitamente.

### Revisão de VBA e confirmação no chat

- **Pedido com alvo:** `vba_function_review.request(prompt)` retorna `(identificador, permite_corrigir)` ou `None`. “Revise a função functionLogonSAP” autoriza leitura; “Revise e corrija a função functionLogonSAP” também permite a correção local. O nome não autoriza abrir SAP ou diagnosticar autenticação.
- **Continuação:** confirmar uma proposta de leitura inspeciona a rotina indicada. Para a revisão com cópia, a proposta de edição identifica o arquivo, a rotina, a versão do original, a operação prevista e a mensagem apresentada. O servidor revalida o acesso e recalcula a proposta antes de editar. A confirmação em um ramo da conversa não se transfere a outro.
- **Leitura:** abrir o snapshot autorizado e chamar `macro_workbooks.review_vba_function(snapshot, target)` (em thread no servidor assíncrono). A resposta tem `summary` e `proposal`; exibir só o resumo. O editor leu as declarações e o corpo reais. Não enviar `snapshot.elements`, módulos, literais ou bytes ao modelo. Ausência de proposta não é falha de autenticação nem sucesso de reparo.
- **Escrita:** o executor recalcula a diferença nos bytes originais e reabre a cópia XLSM/XLSB antes de publicar. A revisão pode explicitar um tipo local já implícito (`As Variant`), remover uma declaração escalar local inicialmente não utilizada ou uma diretiva consecutiva idêntica de supressão de erros. A explicação corresponde à alteração encontrada. A revisão não executa o código nem verifica o login no SAP. Sem mudança verificável, não há cópia.

`scripts/test_tools_engines_live.py --standard-xlsx` verifica o caminho padrão em conversas descartáveis, baixa os resultados e compara os originais. Para testar um backend com o piloto ligado, omita `--standard-xlsx` e indique o arquivo de log com `--backend-log`: o teste exige evidência de que o especialista participou, não só a existência de uma planilha válida.
