export const CONTEXT_SIZE_ERROR_MESSAGE = 'O tamanho do contexto foi excedido.';

export function normalizeContextSizeErrorMessage(value: unknown): string {
	let text: string;
	try { text = typeof value === 'string' ? value : JSON.stringify(value) ?? ''; }
	catch { text = String(value ?? ''); }
	const lower = text.toLowerCase();
	return text.includes(CONTEXT_SIZE_ERROR_MESSAGE) ||
		lower.includes('exceed_context_size_error') || lower.includes('context size has been exceeded') ||
		lower.includes('exceeds the available context size') ||
		lower.includes('a solicitação excede a quantidade de tokens disponíveis') ||
		(lower.includes('n_prompt_tokens') && lower.includes('n_ctx'))
		? CONTEXT_SIZE_ERROR_MESSAGE : text;
}

export const isContextSizeError = (error: unknown) =>
	normalizeContextSizeErrorMessage(error) === CONTEXT_SIZE_ERROR_MESSAGE;
