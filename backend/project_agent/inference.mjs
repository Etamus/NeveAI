const bytes = v => Buffer.byteLength(JSON.stringify(v));
function bodyFor(model, messages, cap) {
  const body = {model, stream:false, messages, max_tokens:cap, temperature:0.2,
    thinking_budget_tokens:1024, chat_template_kwargs:{enable_thinking:true,preserve_thinking:false}};
  return body;
}
const integer = (v, fallback, cap) => {
  if (v === undefined) return fallback;
  if (!Number.isSafeInteger(v) || v < 1) throw Error('Invalid token limit.');
  return Math.min(v, cap);
};
const unbox = s => s.trim().replace(/^\x60\x60\x60(?:json)?\s*([\s\S]*?)\s*\x60\x60\x60$/i, '$1');
export function jsonText(s) {
  if (typeof s !== 'string') throw Error('Expected JSON text.');
  return JSON.parse(unbox(s.replace(/^\s*<think>[\s\S]*?<\/think>\s*/i, '')));
}

export class Inference {
  constructor(start, request, signal) {
    if (typeof start.model !== 'string' || !start.model || start.model.length > 256) throw Error('Invalid model ID.');
    this.model = start.model;
    this.context = integer(start.contextWindow, 32768, 262144);
    this.remaining = integer(start.maxTokens, 65536, 1048576);
    this.request = request;
    this.signal = signal;
    this.count = 0;
  }
  async callCompact(messages, cap, thinking=0, reserve=0, json=false) {
    // Python tokenizes the rendered chat template before inference and clamps
    // max_tokens to both real budgets. HTTP/NDJSON metadata is not model input.
    const room=Math.min(this.context,this.remaining-reserve);
    if (room<128) throw Error('Context or global token budget exhausted.');
    const body=bodyFor(this.model,messages,Math.min(cap,room-32));
    if(json) body.response_format=json===true?{type:'json_object'}:
      {type:'json_schema',json_schema:{name:'edit_verdict',strict:true,schema:json}};
    body.thinking_budget_tokens=Math.min(thinking,Math.floor(body.max_tokens/2));
    body.chat_template_kwargs.enable_thinking=body.thinking_budget_tokens>0;
    // Without a usage receipt, conservatively charge the entire reserved turn.
    return this.dispatch(body,room,()=>room);
  }
  async dispatch(body,reserved,fallbackUsage) {
    this.signal?.throwIfAborted();
    if (++this.count > 36) throw Error('Inference turn limit reached.');
    this.remaining -= reserved;
    let response;
    try { response=await this.request(body,this.signal); }
    catch(e) {
      // Only the bridge's exact pre-generation refusal consumed no tokens.
      if (preflightRefusal(e)) this.remaining+=reserved;
      throw e;
    }
    const c = response?.choices?.[0];
    if (!c?.message || !['stop','tool_calls','function_call','length',null,undefined].includes(c.finish_reason)) throw Error('Parent inference did not return a usable completion.');
    const u = response.usage ?? {};
    const used = Number.isSafeInteger(u.total_tokens) && u.total_tokens > 0 ? u.total_tokens :
      Number.isSafeInteger(u.prompt_tokens) && u.prompt_tokens > 0 && Number.isSafeInteger(u.completion_tokens) && u.completion_tokens >= 0 ?
        u.prompt_tokens + u.completion_tokens : fallbackUsage(c.message);
    this.remaining += reserved - used;
    if (this.remaining < 0) throw Error('Backend reported usage exceeding the global budget.');
    return c;
  }
}

export const preflightRefusal=e=>['Context or task token limit reached.',
  'A tarefa atingiu o limite de contexto ou de tokens.'].includes(e?.message);
