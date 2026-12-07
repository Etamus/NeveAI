# OCR e busca nos anexos

**PDFs.** A Neve aproveita o texto já presente no PDF. Em páginas digitalizadas ou mistas, tenta recuperar o texto que só existe na imagem e informa quando a leitura foi parcial. Não é necessário configurar uma GPU, uma chave de API ou um serviço de OCR. Documentos com pouco contraste, múltiplas colunas, manuscritos ou tabelas sem bordas ainda precisam de conferência. As referências de página são preservadas na extração nova, inclusive quando o chat recebe o documento inteiro.

**Texto colado.** O uso normal preserva o texto integral, inclusive código, sem abrir um modelo de embeddings só para anexá-lo. A indexação continua disponível para recuperação focada ou inclusão em uma base de conhecimento.

**Limites de leitura.** O OCR processa no máximo 30 páginas que precisam dele por documento. Para PDFs com mais de 32 MiB, 200 páginas ou 4 milhões de caracteres, o chat continua com o texto nativo sem tentar OCR em todo o arquivo. Para analisar um escaneamento maior, divida-o. A integração de edição de arquivos é mais restrita: não deve aplicar alterações com base numa leitura parcial.

**Tabelas.** No Windows, para um único PDF anexado, uma pergunta como “Qual é o total da tabela da página 2?” também pode recuperar as associações entre cabeçalhos mesclados e valores. É um suplemento de leitura, não um substituto do texto da página. Só entra quando a estrutura pode ser determinada: exige texto nativo e linhas de grade; não adivinha a estrutura de uma foto de tabela. [Limites e exemplos](../backend/PDF_TABLES.md).

**Recuperação focada.** A busca em anexos indexados combina semelhança de significado e termos literais, inclusive identificadores de registros. A busca lexical é limitada em memória: em índices grandes não se carrega todo o documento para responder a cada pergunta. O mesmo pedido reutiliza o vetor da consulta entre anexos com o mesmo modelo. Para desativar a busca híbrida automática de anexos, use `NEVE_RAG_FILE_HYBRID=off`; uma configuração explícita de `ENABLE_RAG_HYBRID_SEARCH` prevalece.

**Modelo de busca.** O modelo configurado continua sendo o padrão. Memórias, bases de conhecimento, modelos de chat e índices antigos não são migrados. Para novos anexos grandes (a partir de 18 mil caracteres) que normalmente usariam o MiniLM padrão, há um perfil multilíngue opcional de CPU:

| `NEVE_RAG_DOCUMENT_MODEL` | Comportamento |
| --- | --- |
| `off` (padrão) | Não procura nem baixa o E5. Usa o modelo de embeddings já configurado. |
| `cached` ou `auto` | Usa o E5 apenas se os arquivos da revisão testada já estiverem no cache e houver recursos. |
| `e5` | Permite baixar aquela revisão em segundo plano. Não bloqueia o envio esperando o download. O modo offline continua sendo respeitado. |

O perfil usa o [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) em ONNX INT8, sem GPU. A seleção exige AVX-512 VNNI, pelo menos 8 GiB de RAM e 3 GiB disponíveis; a sessão é liberada após dois minutos sem uso. Cada índice guarda a identificação do seu encoder. Se aquele encoder ficar indisponível, a busca pode recorrer aos termos do texto em vez de comparar vetores incompatíveis.

**Resultados reproduzíveis.** Consulte o [comparativo de 56 consultas](../scripts/fixtures/document_retrieval/README.md) e o [ensaio de OCR em CPU](reports/2026-12-04-ocr-runtime.md) para precisão e consumo, incluindo as falhas observadas. O teste integrado [verify_document_rag.py](../scripts/verify_document_rag.py) verifica upload, recuperação focada, texto integral, citação da página e isolamento entre usuários em armazenamento temporário. Não modifica seus documentos.

Na mesma amostra, passando pelo índice Chroma e pela busca de produção (`verify_document_rag.py --rankings`), a preferência automática por referências literais raras acertou em primeiro lugar os oito códigos e os oito valores numéricos. No total das 56 perguntas, passou de 23 para 26 acertos em primeiro lugar com MiniLM e de 27 para 30 com E5, comparada à combinação fixa de pesos no mesmo caminho. Não houve ganho entre os três primeiros resultados nessa comparação. O teste inclui paráfrases e consultas entre idiomas, não só identificadores.
