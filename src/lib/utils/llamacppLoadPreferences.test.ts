import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
	getEngramMode, setEngramMode,
	getSpeculativeMethod,
	SPECULATIVE_METHODS,
	setSpeculativeMethod,
	isSpeculativeSpeedEnabled,
	setSpeculativeSpeedEnabled,
	initializeSpeculativePreferences,
	getContextCompactionPreference,
	setContextCompactionPreference,
	getLocalModelLoadPreferences,
	getLocalModelAccelerationMode,
	setLocalModelAccelerationMode,
	setResponseSpeed,
	setLocalModelTokenPredictionPreference,
	setLocalModelSpeculativePreference,
	setLocalModelContextPreference,
	setLocalModelVisionPreference,
	setLocalModelCachePreference,
	setLocalModelGpuPriorityPreference,
	RESPONSE_SPEED_CHANGED
} from './llamacppLoadPreferences';

beforeEach(() => {
	const values = new Map<string, string>();
	vi.stubGlobal('localStorage', {
		getItem: (key: string) => values.get(key) ?? null,
		setItem: (key: string, value: string) => values.set(key, String(value)),
		removeItem: (key: string) => values.delete(key)
	});
	vi.stubGlobal('window', { dispatchEvent: vi.fn() });
});

it('shares Engram placement across models and ignores invalid saved modes', () => {
	localStorage.setItem('llamacpp_engram_mode:local/b', 'ram');
	expect(getEngramMode()).toBe('auto');
	setEngramMode('ssd-moe');
	expect(getEngramMode()).toBe('ssd-moe');
	expect(localStorage.getItem('llamacpp_engram_mode')).toBe('ssd-moe');
	localStorage.setItem('llamacpp_engram_mode', 'bogus');
	expect(getEngramMode()).toBe('auto');
	setEngramMode('auto');
	expect(localStorage.getItem('llamacpp_engram_mode')).toBeNull();
});

describe('Context compaction preference', () => {
	it('is opt-in and independent of the load profile', () => {
		expect(getContextCompactionPreference()).toBe(false);
		const before = getLocalModelLoadPreferences();
		setContextCompactionPreference(true);
		expect(getContextCompactionPreference()).toBe(true);
		expect(getLocalModelLoadPreferences()).toEqual(before);
		setContextCompactionPreference(false);
		expect(getContextCompactionPreference()).toBe(false);
		expect(getLocalModelLoadPreferences()).toEqual(before);
	});
	it('ignores malformed persisted values', () => {
		for (const value of ['false', '1', 'on', 'invalid']) {
			localStorage.setItem('llamacpp_context_compaction', value);
			expect(getContextCompactionPreference()).toBe(false);
		}
	});
});

describe('Speculative decoding method and independent activation', () => {
	it('offers DSpark immediately after MTP and restores the saved choice on reload', () => {
		expect(SPECULATIVE_METHODS).toEqual(['auto', 'ngram', 'mtp', 'dspark']);
		localStorage.setItem('llamacpp_speculative_method', 'dspark');
		localStorage.setItem('llamacpp_speculative_enabled', 'true');
		initializeSpeculativePreferences();
		expect(getLocalModelLoadPreferences()).toMatchObject({speculative: 'dspark', tokenPrediction: 'off'});
	});
	it('starts at Auto without enabling acceleration', () => {
		initializeSpeculativePreferences();
		expect(getSpeculativeMethod()).toBe('auto');
		expect(isSpeculativeSpeedEnabled()).toBe(false);
		expect(getLocalModelLoadPreferences()).toMatchObject({ speculative: 'off', tokenPrediction: 'off' });
	});
	it.each(['auto', 'ngram', 'mtp', 'dspark'] as const)('uses %s only when speed is enabled', (method) => {
		initializeSpeculativePreferences();
		const before = getLocalModelLoadPreferences();
		setSpeculativeMethod(method);
		expect(getLocalModelLoadPreferences()).toEqual(before);
		setSpeculativeSpeedEnabled(true);
		expect(getLocalModelLoadPreferences()).toEqual({ ...before,
			speculative: method === 'ngram' ? 'high' : method === 'dspark' ? 'dspark' : 'off',
			tokenPrediction: method === 'auto' ? 'auto' : method === 'mtp' ? 'on' : 'off' });
		setSpeculativeSpeedEnabled(false);
		expect(getLocalModelLoadPreferences()).toEqual(before);
		expect(getSpeculativeMethod()).toBe(method);
		initializeSpeculativePreferences();
		expect(getSpeculativeMethod()).toBe(method);
	});
	it('ignores the retired preference without disabling the saved method', () => {
		initializeSpeculativePreferences();
		setSpeculativeMethod('mtp');setSpeculativeSpeedEnabled(true);
		localStorage.setItem('llamacpp_context_shift', 'on');
		initializeSpeculativePreferences();
		expect(getLocalModelLoadPreferences().tokenPrediction).toBe('on');
		expect(isSpeculativeSpeedEnabled()).toBe(true);
		expect(getSpeculativeMethod()).toBe('mtp');
	});
	it.each(['fast', 'high', 'low'])('migrates legacy %s to enabled Auto without touching unrelated settings', (mode) => {
		if(mode === 'fast')localStorage.setItem('neveai.responseSpeed', mode);
		else localStorage.setItem('llamacpp_speculative_decoding', mode);
		initializeSpeculativePreferences();
		expect(getSpeculativeMethod()).toBe('auto');
		expect(isSpeculativeSpeedEnabled()).toBe(true);
		expect(getLocalModelLoadPreferences().tokenPrediction).toBe('auto');
	});
});

describe('GPU execution preference', () => {
	it('is opt-in and survives reopening without changing other preferences', () => {
		expect(getLocalModelLoadPreferences().prioritizeGpu).toBe(false);
		setLocalModelContextPreference(16384);setLocalModelCachePreference('q8_0');
		const before=getLocalModelLoadPreferences();
		setLocalModelGpuPriorityPreference(true);
		expect(getLocalModelLoadPreferences()).toEqual({...before,prioritizeGpu:true});
		expect(window.dispatchEvent).toHaveBeenCalledWith(expect.objectContaining({type:RESPONSE_SPEED_CHANGED}));
		setLocalModelGpuPriorityPreference(false);
		expect(getLocalModelLoadPreferences()).toEqual(before);
	});
	it('does not interpret corrupt or legacy values as enabled', () => {
		for(const value of ['false','on','1','invalid']) {
			localStorage.setItem('llamacpp_prioritize_gpu',value);
			expect(getLocalModelLoadPreferences().prioritizeGpu).toBe(false);
		}
	});
});

describe('Independent acceleration controls', () => {
	it.each(['normal', 'de', 'mtp'] as const)('explicit reset clears saved %s', (mode) => {
		setLocalModelAccelerationMode(mode);
		setLocalModelContextPreference(8192);
		setLocalModelAccelerationMode('normal');
		expect(getLocalModelAccelerationMode()).toBe('normal');
		expect(getLocalModelLoadPreferences().context).toBe(8192);
	});
	it('defaults speed to normal', () => {
		expect(getLocalModelAccelerationMode()).toBe('normal');
	});
	it('switches speed modes atomically without changing context or cache', () => {
		setLocalModelContextPreference(8192);
		setLocalModelCachePreference('q8_0');
		const observed: unknown[] = [];
		vi.mocked(window.dispatchEvent).mockImplementation(() => {
			observed.push(getLocalModelLoadPreferences());
			return true;
		});
		for (const mode of ['de', 'mtp', 'de', 'normal', 'mtp', 'normal'] as const) {
			setLocalModelAccelerationMode(mode);
			expect(getLocalModelAccelerationMode()).toBe(mode);
			expect(getLocalModelLoadPreferences()).toMatchObject({
				context: 8192, cache: 'q8_0',
				speculative: mode === 'de' ? 'high' : 'off',
				tokenPrediction: mode === 'mtp' ? 'on' : 'off'
			});
		}
		expect(observed).toHaveLength(6);
	});
	it('migrates legacy low to DE and keeps legacy MTP priority', () => {
		localStorage.setItem('llamacpp_speculative_decoding', 'low');
		expect(getLocalModelLoadPreferences().speculative).toBe('high');
		expect(getLocalModelAccelerationMode()).toBe('de');
		localStorage.setItem('neveai.responseSpeed', 'fast');
		expect(getLocalModelAccelerationMode()).toBe('mtp');
	});
	it.each([null, 'ask', 'auto', 'invalid'])('uses automatic context for %s', (value) => {
		if (value !== null) localStorage.setItem('llamacpp_load_context', value);
		expect(getLocalModelLoadPreferences().context).toBe('auto');
	});
	it('keeps manual context choices and can reset to auto', () => {
		setLocalModelContextPreference(32768);
		expect(getLocalModelLoadPreferences().context).toBe(32768);
		setLocalModelContextPreference('auto');
		expect(getLocalModelLoadPreferences().context).toBe('auto');
	});
	it.each([null, 'ask', 'invalid', 'yes'])('enables vision by default for %s', (value) => {
		if (value !== null) localStorage.setItem('llamacpp_load_vision', value);
		expect(getLocalModelLoadPreferences().vision).toBe('yes');
	});
	it('preserves disabled vision and supports only yes/no', () => {
		setLocalModelVisionPreference('no');
		expect(getLocalModelLoadPreferences().vision).toBe('no');
		setLocalModelVisionPreference('yes');
		expect(getLocalModelLoadPreferences().vision).toBe('yes');
	});
	it('uses enabled vision without browser storage', () => {
		vi.stubGlobal('localStorage', undefined);
		expect(getLocalModelLoadPreferences().vision).toBe('yes');
	});
	it('preserves the explicit default prediction setting while changing load controls', () => {
		setLocalModelTokenPredictionPreference('default');
		setLocalModelContextPreference(8192);
		setLocalModelVisionPreference('yes');
		setLocalModelCachePreference('q8_0');
		expect(getLocalModelLoadPreferences().tokenPrediction).toBe('default');
		setLocalModelTokenPredictionPreference('on');
		expect(getLocalModelLoadPreferences().tokenPrediction).toBe('on');
		setLocalModelTokenPredictionPreference('off');
		expect(getLocalModelLoadPreferences().tokenPrediction).toBe('off');
		setLocalModelTokenPredictionPreference('default');
		expect(getLocalModelLoadPreferences().tokenPrediction).toBe('default');
	});
	it('defaults prediction and speculative acceleration to inactive', () => {
		expect(getLocalModelLoadPreferences()).toMatchObject({
			tokenPrediction: 'off',
			speculative: 'default'
		});
	});
	it('prediction switches speculation off and prevents reactivation', () => {
		setLocalModelSpeculativePreference('high');
		setResponseSpeed('fast');
		setLocalModelSpeculativePreference('high');
		expect(getLocalModelLoadPreferences()).toMatchObject({
			tokenPrediction: 'on',
			speculative: 'off'
		});
		expect(localStorage.getItem('llamacpp_speculative_decoding')).toBe('off');
		setResponseSpeed('normal');
		expect(getLocalModelLoadPreferences().speculative).toBe('off');
		setLocalModelSpeculativePreference('high');
		expect(getLocalModelLoadPreferences().speculative).toBe('high');
	});
	it('masks conflicting legacy state on read', () => {
		localStorage.setItem('neveai.responseSpeed', 'fast');
		localStorage.setItem('llamacpp_speculative_decoding', 'high');
		expect(getLocalModelLoadPreferences().speculative).toBe('off');
	});
	it('load controls do not own speculation', () => {
		setLocalModelSpeculativePreference('high');
		setLocalModelContextPreference(8192);
		setLocalModelCachePreference('f16');
		localStorage.setItem(
			'llamacpp_load_preference_user_snapshot',
			'{"speculative":"high","tokenPrediction":"on"}'
		);
		expect(getLocalModelLoadPreferences()).toMatchObject({
			speculative: 'high',
			tokenPrediction: 'off'
		});
		setLocalModelSpeculativePreference('off');
		expect(getLocalModelLoadPreferences().context).toBe(8192);
	});
});
