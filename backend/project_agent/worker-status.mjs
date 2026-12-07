// Only controlled descriptions cross the UI boundary. Raw model/tool/parser
// diagnostics stay in repair feedback, where their details are useful.
export const portuguese=start=>typeof start?.lang==='string' && /^pt(?:[-_]|$)/i.test(start.lang);
const reasons=[
  [/Invalid inclusive line|Overlapping exact replacements/,'The proposed edit ranges were invalid or overlapping.','Os intervalos de edição propostos eram inválidos ou se sobrepunham.'],
  [/Offline preview dependency/,'This preview needs a resource that is unavailable offline. The original was preserved.','A prévia precisa de um recurso indisponível offline. O original foi preservado.'],
  [/browser verification failed/i,'The browser still reported an error or the requested check did not pass.','O navegador ainda encontrou um erro ou o teste do comportamento solicitado não passou.'],
  [/browser|chromium|playwright|screenshot/i,'The offline browser could not verify the preview.','Não foi possível verificar a prévia no navegador local.'],
  [/Unsupported web part/,'This code format does not have a validator.','Não há validador para esse formato de código.'],
  [/source index/,'Could not locate the requested code within this context.','Não foi possível localizar o código solicitado dentro deste contexto.'],
  [/Missing or oversized preview diagnostic/,'A nonempty preview diagnostic of at most 16 KiB is required.','Informe um diagnóstico da prévia de até 16 KiB.'],
  [/Preview reference still unresolved/,'The patch did not resolve the reported reference without introducing another.','A alteração não resolveu a referência relatada sem introduzir outra.'],
  [/Preview repair not verified/,'The evidence did not confirm a repair of the reported error.','Os trechos alterados não confirmaram a correção do erro relatado.'],
  [/cancel|abort/i,'The correction was cancelled.','A corre\u00e7\u00e3o foi cancelada.'],
  [/45-minute|45 minutos/,'The correction exceeded its 45-minute deadline.','A corre\u00e7\u00e3o excedeu o prazo de 45 minutos.'],
  [/Timed out waiting|closed input|input failed/i,'The connection closed before the correction finished.','A conex\u00e3o foi encerrada antes do fim da corre\u00e7\u00e3o.'],
  [/NDJSON|Unexpected message type|inference ID/,'The editor received an invalid message.','O editor recebeu uma mensagem inv\u00e1lida.'],
  [/4 MiB/,'The document must contain valid, nonempty text of at most 4 MiB.','O documento precisa conter texto v\u00e1lido, n\u00e3o vazio, de at\u00e9 4 MiB.'],
  [/text document filename/,'Use a text filename, not a path or an archive.','Use o nome de um arquivo de texto, sem caminho nem arquivo compactado.'],
  [/1 MiB|nonempty text request/,'Provide a nonempty correction request of at most 1 MiB.','Descreva a corre\u00e7\u00e3o em um pedido de at\u00e9 1 MiB.'],
  [/one bounded excerpt|unique quoted literal/,'Cannot identify one target in the complete document for this context. Provide a unique quoted literal, identifier, or line and column.','N\u00e3o foi poss\u00edvel identificar um \u00fanico trecho. Informe um texto exato entre aspas, um identificador \u00fanico ou a linha e a coluna.'],
  [/global budget|global token|context or|context\/token|context window|context too small|token budget|or\u00e7amento|espa\u00e7o dispon\u00edvel|limite de contexto/i,'The request exceeded the context or global budget. Shorten the request or increase the budget.','O pedido excedeu o limite dispon\u00edvel. Encurte o pedido ou aumente o limite de contexto ou de tokens.'],
  [/tool call limit|too many tool calls|turn limit/i,'The correction reached its model or tool call limit.','A corre\u00e7\u00e3o atingiu o limite de chamadas ao modelo ou \u00e0s ferramentas.'],
  [/not submitted|no change submitted|no evidence|not enough evidence/i,'No completed edit was submitted. Specify the section to change.','Nenhuma altera\u00e7\u00e3o foi conclu\u00edda. Indique o trecho a corrigir.'],
  [/ambiguous|excerpt missing/i,'The requested replacement was missing or ambiguous. Identify a unique passage.','O texto a substituir n\u00e3o foi encontrado ou aparece mais de uma vez. Indique um trecho \u00fanico.'],
  [/outside the selected/,'The proposed change was outside the selected excerpt.','A altera\u00e7\u00e3o proposta estava fora dos trechos consultados.'],
  [/unchanged/,'The proposed replacement was unchanged.','A substitui\u00e7\u00e3o proposta n\u00e3o alterou o texto.'],
  [/rewrite|smaller, nonempty/,'The proposed rewrite was too broad for a targeted correction.','A substitui\u00e7\u00e3o proposta era ampla demais para uma corre\u00e7\u00e3o pontual.'],
  [/Incomplete patch|truncated|incomplete batch/i,'The model returned an incomplete edit. No partial batch was accepted.','O modelo devolveu uma altera\u00e7\u00e3o incompleta. Nenhuma parte desse lote foi aceita.'],
  [/JSON edit|exact replacement|old\/new|Invalid call|Batch discarded/i,'The model did not return a valid JSON edit list.','O modelo n\u00e3o devolveu uma lista v\u00e1lida de substitui\u00e7\u00f5es.'],
  [/static check/i,'The static check could not finish within its limits.','A verifica\u00e7\u00e3o est\u00e1tica n\u00e3o terminou dentro dos limites.'],
  [/model ID|language label|token limit\.|single document correction request/i,'The document correction request contains invalid settings.','O pedido de corre\u00e7\u00e3o cont\u00e9m configura\u00e7\u00f5es inv\u00e1lidas.'],
  [/infer|completion|modelo|model/i,'The local model did not return a usable completion.','O modelo local n\u00e3o devolveu uma resposta utiliz\u00e1vel.']
];
export function visibleReason(error,pt) {
  const text=String(error?.message ?? error ?? '').slice(0,480);
  const at=/^(JavaScript|HTML|CSS) (\d{1,8}):(\d{1,8}):/.exec(text);
  if(at) return pt?'A verifica\u00e7\u00e3o de '+at[1]+' falhou na linha '+at[2]+', coluna '+at[3]+'.':
    at[1]+' validation failed at line '+at[2]+', column '+at[3]+'.';
  const block=/^(Invalid JSON \(block starts at line |Unclosed (?:style|script) at line )(\d{1,8})/.exec(text);
  if(block) return (text.startsWith('Invalid JSON')?(pt?'JSON inv\u00e1lido no bloco iniciado na linha ':'Invalid JSON in the block starting at line '):
    (pt?'Elemento HTML sem fechamento na linha ':'Unclosed HTML element at line '))+block[2]+'.';
  const found=reasons.find(([pattern])=>pattern.test(text));
  return found?found[pt?2:1]:pt?'N\u00e3o foi poss\u00edvel concluir a corre\u00e7\u00e3o do documento.':'The document correction could not be completed.';
}
