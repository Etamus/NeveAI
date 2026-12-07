import { describe, expect, it, vi } from 'vitest';
import { normalizeLlamaCppErrorMessage } from './llamacpp';

vi.mock('$lib/constants', () => ({ NEVEAI_BASE_URL: '' }));

describe('MTP load errors', () => {
	const current = 'Este modelo não tem suporte a MTP. Defina outra decodificação e tente novamente.';
	it.each([
		current,
		'Este modelo não tem suporte a MTP neste runtime. Selecione Auto ou Ngram em Decodificação especulativa e tente carregar novamente.',
		new Error('failed to measure MTP context memory'),
		'creating MTP draft context failed'
	])('normalizes current, legacy and native failures', error => {
		expect(normalizeLlamaCppErrorMessage(error)).toBe(current);
	});
	it('preserves unrelated error messages', () => {
		expect(normalizeLlamaCppErrorMessage('Modelo ausente.')).toBe('Modelo ausente.');
	});
});
