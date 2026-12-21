/**
 * API client for local GGUF models via llama-cpp-python.
 */
import { NEVEAI_BASE_URL } from '$lib/constants';

export interface HFModel { id: string; downloads: number; likes: number; gated?: boolean; }
export type CatalogOrder = 'name' | 'recent' | 'downloads';
export type CatalogStats = Record<string, {downloads:number; created:string | null}>;
export const getNeveModelStats = (token:string, signal?:AbortSignal):Promise<CatalogStats> => hfRequest('curated-stats', token, signal);
export interface HFModelFile { path: string; size: number; parts?: number; local_filename: string; installed: boolean; component?: 'dspark'; }
async function hfRequest(path: string, token: string, signal?: AbortSignal, body?: object) {
	const response = await fetch(`${NEVEAI_BASE_URL}/llamacpp/huggingface/${path}`, {
		method: body ? 'POST' : 'GET', signal,
		headers: { Accept: 'application/json', ...(body && { 'Content-Type': 'application/json' }), ...(token && { authorization: `Bearer ${token}` }) },
		...(body && { body: JSON.stringify(body) })
	});
	const data = await response.json();
	if (!response.ok) throw new Error(data.detail || 'Hugging Face unavailable');
	return data;
}
export const searchHFModels = (token: string, query = '', cursor = '', signal?: AbortSignal, sort:CatalogOrder = 'downloads'): Promise<{ models: HFModel[]; next_cursor: string | null }> =>
	hfRequest(`search?${new URLSearchParams({ query, sort, ...(cursor && { cursor }) })}`, token, signal);
export const getHFModelFiles = (token: string, repo: string, signal?: AbortSignal): Promise<{ models: HFModelFile[]; encoders: HFModelFile[]; truncated?: boolean }> =>
	hfRequest(`files?${new URLSearchParams({ repo })}`, token, signal);
export const downloadHFModel = (token: string, repo: string, filename: string, encoder?: string) =>
	hfRequest('download', token, undefined, { repo, filename, ...(encoder && { encoder }) });

export const importLocalModel = async (token: string, file: File) => {
	const response = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models/import?${new URLSearchParams({ filename: file.name })}`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/octet-stream', ...(token && { authorization: `Bearer ${token}` }) },
		body: file
	});
	const result = await response.json();
	if (!response.ok) throw new Error(result.detail || 'Failed to import model');
	return result;
};

export type LocalModelRuntimeAction = 'load' | 'unload';
export type LocalModelRuntimePhase = 'start' | 'success' | 'error';

export interface LocalModelRuntimeEventDetail {
	operationId: string;
	action: LocalModelRuntimeAction;
	phase: LocalModelRuntimePhase;
	timestamp: number;
	filename?: string;
	modelId?: string;
	displayName?: string;
	contextWindow?: number;
	result?: any;
	error?: string;
}

export const LOCAL_MODEL_RUNTIME_EVENT = 'neveai:local-model-runtime';
export const MODEL_SWITCH_BUSY = 'Wait for the current generation to finish before loading another model.';

let latestLocalModelRuntimeEvent: LocalModelRuntimeEventDetail | null = null;

const createLocalModelOperationId = () =>
	typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
		? crypto.randomUUID()
		: `${Date.now()}-${Math.random().toString(36).slice(2)}`;

export const emitLocalModelRuntimeEvent = (
	detail: Omit<LocalModelRuntimeEventDetail, 'timestamp'>
) => {
	latestLocalModelRuntimeEvent = { ...detail, timestamp: Date.now() };
	if (typeof window !== 'undefined') {
		window.dispatchEvent(
			new CustomEvent<LocalModelRuntimeEventDetail>(LOCAL_MODEL_RUNTIME_EVENT, {
				detail: latestLocalModelRuntimeEvent
			})
		);
	}
};

export const getLatestLocalModelRuntimeEvent = () => latestLocalModelRuntimeEvent;

export interface LocalModel {
	display_name?: string;
	has_engram?: boolean;
	engram_filename?: string | null;
	engram_mode?: import('$lib/utils/llamacppLoadPreferences').EngramMode | null;
	engram_effective_mode?: import('$lib/utils/llamacppLoadPreferences').EngramMode | null;
	id: string;
	filename: string;
	file_size: number;
	file_size_human: string;
	is_loaded: boolean;
	loaded_at: number | null;
	n_gpu_layers: number | null;
	process_rss_bytes?: number | null;
	n_ctx: number | null;
	context_auto?: boolean;
	mmproj_filename: string | null;
	cache_type: string | null;
	speculative_decoding: string | null;
	token_prediction: string | null;
	speculative_method?: 'off' | 'ngram' | 'mtp' | 'dspark' | null;
}

export interface LocalVramGpu {
	index: number;
	name: string;
	total: number;
	used: number;
	free: number;
	total_human: string;
	used_human: string;
	free_human: string;
}

export interface LocalVramInfo {
	storage?: { available: boolean; total: number; used: number; free: number };
	ram?: { available: boolean; source: string; total: number; used: number; free: number };
	available: boolean;
	source?: string;
	total: number;
	used: number;
	free: number;
	total_human: string;
	used_human: string;
	free_human: string;
	gpus: LocalVramGpu[];
	error?: string;
}

export interface LlamaCppStatus {
	automatic_context?: boolean;
	cpu_only_runtime?: boolean;
	server_binary_exists: boolean;
	server_binary_path: string;
	models_dir: string;
	mmproj_dir: string;
	models_count: number;
	mmproj_count: number;
}

export const normalizeLlamaCppErrorMessage = (
	error: any,
	fallback = 'Falha ao atualizar'
): string => {
	const message = typeof error === 'string' ? error : error?.message || fallback;
	const text = `${message || fallback}`.trim();
	const lower = text.toLowerCase();

	if (lower.startsWith('dspark')) return text.split('\n', 1)[0];

	if (
		lower.startsWith('este modelo não tem suporte a mtp') ||
		lower.includes('predição de tokens') ||
		lower.includes('predicao de tokens') ||
		lower.includes('failed to measure mtp context memory') ||
		lower.includes('creating mtp draft context') ||
		lower.includes('context type mtp') ||
		lower.includes('draft-mtp')
	) {
		return 'Este modelo não tem suporte a MTP. Defina outra decodificação e tente novamente.';
	}
	if (
		lower.includes('exceed_context_size_error') ||
		lower.includes('exceeds the available context size') ||
		(lower.includes('n_prompt_tokens') && lower.includes('n_ctx'))
	) {
		return 'A solicitação excede a quantidade de tokens disponíveis. Aumente e tente novamente.';
	}
	if (
		lower === 'failed to fetch' ||
		lower.includes('failed to fetch') ||
		lower.includes('load failed') ||
		lower.includes('networkerror')
	) {
		return 'Falha ao atualizar';
	}
	if (lower.includes('getaddrinfo failed') || lower.includes('errno 11001')) {
		return 'Falha de conexão';
	}
	if (lower.includes('failed to load model')) {
		return 'Falha ao carregar modelo';
	}
	if (lower.includes('failed to unload model')) {
		return 'Falha ao descarregar modelo';
	}
	if (lower.includes('model file not found')) {
		return 'Arquivo do modelo não encontrado';
	}
	if (lower.includes('mmproj file not found')) {
		return 'Arquivo mmproj não encontrado';
	}
	if (lower.includes('only .gguf files are supported')) {
		return 'Somente arquivos .gguf são suportados';
	}
	if (lower.includes('model not loaded')) {
		return 'Modelo não carregado';
	}

	return text || fallback;
};

export const getLocalModels = async (token: string = ''): Promise<LocalModel[]> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});

	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao buscar modelos locais' }));
		throw new Error(err.detail || 'Falha ao buscar modelos locais');
	}

	const data = await res.json();
	return data.models ?? [];
};

export const getLoadedLocalModels = async (token: string = ''): Promise<LocalModel[]> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models/loaded`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});

	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao buscar modelos carregados' }));
		throw new Error(err.detail || 'Falha ao buscar modelos carregados');
	}

	const data = await res.json();
	return data.models ?? [];
};

export const getLocalVramInfo = async (token: string = ''): Promise<LocalVramInfo> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/vram`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});

	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao buscar VRAM' }));
		throw new Error(err.detail || 'Falha ao buscar VRAM');
	}

	return res.json();
};

export async function getCatalogRevision(since: string, signal: AbortSignal): Promise<string | null> {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models/revision?since=${encodeURIComponent(since)}`, { signal, cache: 'no-store' });
	if (res.status === 404 || res.status === 405) return null;
	if (!res.ok) throw new Error('Catalog revision unavailable');
	const { revision } = await res.json();
	if (typeof revision !== 'string' || !revision) throw new Error('Invalid catalog revision');
	return revision;
}

export const getLlamaCppStatus = async (token: string = '', signal?: AbortSignal): Promise<LlamaCppStatus> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/status`, {
		signal,
		method: 'GET',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});

	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao buscar status do llama.cpp' }));
		throw new Error(err.detail || 'Falha ao buscar status do llama.cpp');
	}

	return res.json();
};

export const getMmProjFiles = async (token: string = ''): Promise<string[]> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models/mmproj`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});

	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao buscar arquivos mmproj' }));
		throw new Error(err.detail || 'Falha ao buscar arquivos mmproj');
	}

	const data = await res.json();
	return data.mmproj_files ?? [];
};

export const loadLocalModel = async (
	token: string = '',
	filename: string,
	n_gpu_layers: number = -1,
	n_ctx: number = 4096,
	mmproj_filename?: string | null,
	cache_type: string = 'f16',
	speculative_decoding: string = 'default',
	token_prediction: string = 'off',
	display_name?: string,
	engram_mode?: import('$lib/utils/llamacppLoadPreferences').EngramMode
): Promise<any> => {
	if (n_ctx === 0) {
		const status = await getLlamaCppStatus(token);
		if (!status.automatic_context) {
			throw new Error('Reinicie a interface para ativar o contexto automático atualizado.');
		}
	}
	const operationId = createLocalModelOperationId();
	emitLocalModelRuntimeEvent({ operationId, action: 'load', phase: 'start', filename, displayName: display_name, contextWindow: n_ctx });

	try {
		const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models/load`, {
			method: 'POST',
			headers: {
				Accept: 'application/json',
				'Content-Type': 'application/json',
				...(token && { authorization: `Bearer ${token}` })
			},
			body: JSON.stringify({
				filename,
				n_gpu_layers,
				n_ctx,
				mmproj_filename: mmproj_filename ?? null,
				engram_mode,
				cache_type,
				speculative_decoding,
				token_prediction
			})
		});

		if (!res.ok) {
			const err = await res.json().catch(() => ({ detail: 'Falha ao carregar modelo' }));
			throw new Error(err.detail || 'Falha ao carregar modelo');
		}

		const result = await res.json();
		emitLocalModelRuntimeEvent({
			operationId,
			action: 'load',
			phase: 'success',
			filename,
			displayName: display_name,
			modelId: result?.id,
			result
		});
		return result;
	} catch (error: any) {
		emitLocalModelRuntimeEvent({
			operationId,
			action: 'load',
			phase: 'error',
			filename,
			displayName: display_name,
			error: error?.message || 'Falha ao carregar modelo'
		});
		throw error;
	}
};

export const deleteLocalModel = async (token: string, filename: string, preserveEncoders = false, component?: 'dspark'): Promise<any> => {
	const response = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models/delete`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', ...(token && { authorization: `Bearer ${token}` }) },
		body: JSON.stringify({ filename, preserve_encoders: preserveEncoders, ...(component === 'dspark' && { dspark: true }) })
	});
	if (!response.ok) {
		const error = await response.json().catch(() => ({}));
		throw new Error(error.detail || 'Falha ao excluir modelo');
	}
	return response.json();
};

export const unloadLocalModel = async (token: string = '', model_id: string, display_name?: string): Promise<any> => {
	const operationId = createLocalModelOperationId();
	emitLocalModelRuntimeEvent({
		operationId,
		action: 'unload',
		phase: 'start',
		modelId: model_id,
		displayName: display_name
	});

	try {
		const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/models/unload`, {
			method: 'POST',
			headers: {
				Accept: 'application/json',
				'Content-Type': 'application/json',
				...(token && { authorization: `Bearer ${token}` })
			},
			body: JSON.stringify({ model_id })
		});

		if (!res.ok) {
			const err = await res.json().catch(() => ({ detail: 'Falha ao descarregar modelo' }));
			const detail = `${err.detail || ''}`.toLowerCase();
			if (res.status === 404 && detail.includes('model not loaded')) {
				const result = { id: model_id, status: 'unloaded' };
				emitLocalModelRuntimeEvent({
					operationId,
					action: 'unload',
					phase: 'success',
					modelId: model_id,
					displayName: display_name,
					result
				});
				return result;
			}
			throw new Error(err.detail || 'Falha ao descarregar modelo');
		}

		const result = await res.json();
		emitLocalModelRuntimeEvent({
			operationId,
			action: 'unload',
			phase: 'success',
			modelId: model_id,
			displayName: display_name,
			result
		});
		return result;
	} catch (error: any) {
		emitLocalModelRuntimeEvent({
			operationId,
			action: 'unload',
			phase: 'error',
			modelId: model_id,
			displayName: display_name,
			error: error?.message || 'Falha ao descarregar modelo'
		});
		throw error;
	}
};

// ---------------------------------------------------------------------------
// Neve Hugging Face catalog / downloads
// ---------------------------------------------------------------------------

export interface NeveCatalogModel {
	id: string;
	name: string;
	repo: string;
	installed: boolean;
	description?: string;
	size_label?: string;
	profile_image_url?: string;
	hardware_label?: string;
	hardware_kind?: 'gpu' | 'cpu';
}

export interface NeveDownloadState {
	task_id: string;
	model_id?: string;
	name?: string;
	status: string;
	progress?: number;
	current_file?: string;
	filename?: string;
	repo_id?: string;
	encoder?: string;
	main_filename?: string;
	file_index?: number;
	file_total?: number;
	downloaded?: number;
	total?: number;
	message?: string;
	error?: string;
	resume_available?: boolean;
	resumed?: boolean;
	verified?: boolean;
	checksum?: string;
}

export const getNeveCatalog = async (token: string = ''): Promise<NeveCatalogModel[]> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/catalog`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});
	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao buscar catálogo' }));
		throw new Error(err.detail || 'Falha ao buscar catálogo');
	}
	const data = await res.json();
	return data.models ?? [];
};

export const startNeveDownload = async (token: string = '', model_id: string): Promise<string> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/download`, {
		method: 'POST',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		},
		body: JSON.stringify({ model_id })
	});
	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao iniciar download' }));
		throw new Error(err.detail || 'Falha ao iniciar download');
	}
	const data = await res.json();
	return data.task_id as string;
};

export const getActiveNeveDownload = async (token: string = ''): Promise<NeveDownloadState | null> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/download/active`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});
	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao buscar download ativo' }));
		throw new Error(err.detail || 'Falha ao buscar download ativo');
	}
	const data = await res.json();
	return data.task ?? null;
};

export const cancelNeveDownload = async (
	token: string = '',
	task_id: string
): Promise<NeveDownloadState> => {
	const res = await fetch(`${NEVEAI_BASE_URL}/llamacpp/download/cancel/${task_id}`, {
		method: 'POST',
		headers: {
			Accept: 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		}
	});
	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: 'Falha ao cancelar download' }));
		throw new Error(err.detail || 'Falha ao cancelar download');
	}
	const data = await res.json();
	return data.task;
};

export const streamNeveDownload = (
	task_id: string,
	onUpdate: (state: NeveDownloadState) => void,
	onDone: (state: NeveDownloadState) => void,
	onError: (err: any) => void,
	onCancel?: (state: NeveDownloadState) => void,
	onPause?: (state: NeveDownloadState) => void
): EventSource => {
	const url = `${NEVEAI_BASE_URL}/llamacpp/download/status/${task_id}`;
	const es = new EventSource(url);
	es.onmessage = (e) => {
		try {
			const state = JSON.parse(e.data) as NeveDownloadState;
			onUpdate(state);
			if (['completed', 'error', 'cancelled', 'paused'].includes(state.status)) {
				es.close();
				if (state.status === 'completed') {
					onDone(state);
				} else if (state.status === 'cancelled') {
					onCancel?.(state);
				} else if (state.status === 'paused') {
					onPause?.(state);
				} else {
					const retryMessage = 'Clique em Baixar novamente para continuar de onde parou.';
					const rawError = state.error || '';
					const isConnectionError = /getaddrinfo failed|errno 11001|failed to fetch|networkerror|load failed/i.test(
						rawError
					);
					if (state.resume_available && isConnectionError) {
						onError(new Error(retryMessage));
					} else if (state.resume_available) {
						const message = normalizeLlamaCppErrorMessage(rawError, 'Falha no download');
						onError(new Error(`${message}. ${retryMessage}`));
					} else {
						onError(new Error(normalizeLlamaCppErrorMessage(rawError, 'Falha no download')));
					}
				}
			}
		} catch (err) {
			onError(err);
			es.close();
		}
	};
	es.onerror = (err) => {
		es.close();
		onError(err);
	};
	return es;
};

export const pauseNeveDownload = async (token: string, taskId: string): Promise<NeveDownloadState> => {
	const response = await fetch(`${NEVEAI_BASE_URL}/llamacpp/download/pause/${taskId}`, {
		method: 'POST', headers: { ...(token && { authorization: `Bearer ${token}` }) }
	});
	if (!response.ok) throw new Error('Nao foi possivel pausar o download.');
	return (await response.json()).task;
};

export const getPausedNeveDownloads = async (token: string): Promise<NeveDownloadState[]> => {
	const response = await fetch(`${NEVEAI_BASE_URL}/llamacpp/download/paused`, { headers: { ...(token && { authorization: `Bearer ${token}` }) } });
	if (!response.ok) return [];
	return (await response.json()).tasks ?? [];
};
