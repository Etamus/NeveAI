import { NEVEAI_API_BASE_URL } from '$lib/constants';

import { splitStream } from '$lib/utils';

export const getGeneratedFiles = async (
	token: string, kind = 'all', query = '', skip = 0, signal?: AbortSignal, limit = 50
) => {
	const params = new URLSearchParams({ kind, query, skip: String(skip), limit: String(limit) });
	const response = await fetch(`${NEVEAI_API_BASE_URL}/files/generated?${params}`, {
		cache: 'no-cache', headers: { authorization: `Bearer ${token}` }, signal
	});
	if (!response.ok) throw (await response.json().catch(() => null))?.detail ?? String(response.status);
	return response.json();
};

export const getFileProcessStatus = async (token: string, id: string) => {
	const queryParams = new URLSearchParams({ stream: 'true' });
	const res = await fetch(
		`${NEVEAI_API_BASE_URL}/files/${id}/process/status?${queryParams.toString()}`,
		{
			method: 'GET',
			headers: {
				Accept: 'text/event-stream',
				authorization: `Bearer ${token}`
			}
		}
	);

	if (!res.ok) {
		const detail = await res.json().catch(() => null);
		throw detail?.detail ?? `Falha ao processar o arquivo (${res.status})`;
	}

	return res;
};

export const uploadFile = async (
	token: string,
	file: File,
	metadata?: object | null,
	process?: boolean | null,
	onProgress?: (percent: number) => void
) => {
	const data = new FormData();
	data.append('file', file);
	if (metadata) {
		data.append('metadata', JSON.stringify(metadata));
	}

	const searchParams = new URLSearchParams();
	if (process !== undefined && process !== null) {
		searchParams.append('process', String(process));
	}

	let error = null;

	const url = `${NEVEAI_API_BASE_URL}/files/?${searchParams.toString()}`;
	const headers = new Headers({ Accept: 'application/json', authorization: `Bearer ${token}` });
	const res = await fetch(url, { method: 'POST', headers, body: data })
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			error = err.detail || err.message;
			console.error(err);
			return null;
		});

	if (error) {
		throw error;
	}

	if (res && process !== false) {
		onProgress?.(0);
		const status = await getFileProcessStatus(token, res.id);

		if (status && status.ok) {
			const reader = status.body
				.pipeThrough(new TextDecoderStream())
				.pipeThrough(splitStream('\n'))
				.getReader();

			let finished = false;
			while (true) {
				const { value, done } = await reader.read();
				if (done) {
					break;
				}

				const line = value.trim();
				if (!line.startsWith('data:') || line === 'data: [DONE]') continue;
				const data = JSON.parse(line.slice(5));
				if (data.status === 'failed' || data.status === 'not_found' || data.error) {
					throw new Error(data.error || 'Attachment preparation failed');
				}
				if (Number.isFinite(data.progress)) onProgress?.(data.progress);
				if (data.status === 'completed') { finished = true; onProgress?.(100); }
				res.data = { ...res.data, ...data };

			}
			if (!finished) throw new Error('Attachment preparation did not finish');
		}
	}

	return res;
};

export const searchFiles = async (
	token: string,
	filename: string = '*',
	skip: number = 0,
	limit: number = 50
) => {
	let error = null;

	const searchParams = new URLSearchParams();
	searchParams.append('filename', filename);
	searchParams.append('skip', String(skip));
	searchParams.append('limit', String(limit));

	const res = await fetch(`${NEVEAI_API_BASE_URL}/files/search?${searchParams.toString()}`, {
		method: 'GET',
		cache: 'no-store',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			error = err.detail;
			console.error(err);
			return [];
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getFileById = async (token: string, id: string) => {
	let error = null;

	const res = await fetch(`${NEVEAI_API_BASE_URL}/files/${id}`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.then((json) => {
			return json;
		})
		.catch((err) => {
			error = err.detail;
			console.error(err);
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getFileContentById = async (id: string, signal?: AbortSignal) => {
	let error = null;

	const res = await fetch(`${NEVEAI_API_BASE_URL}/files/${encodeURIComponent(id)}/content`, {
		method: 'GET',
		headers: localStorage.token ? { authorization: `Bearer ${localStorage.token}` } : {},
		credentials: 'include',
		signal
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return await res.arrayBuffer();
		})
		.catch((err) => {
			if (signal?.aborted) throw err;
			error = err.detail;
			console.error(err);

			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const deleteFileById = async (token: string, id: string) => {
	let error = null;

	const res = await fetch(`${NEVEAI_API_BASE_URL}/files/${id}`, {
		method: 'DELETE',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.then((json) => {
			return json;
		})
		.catch((err) => {
			error = err.detail;
			console.error(err);
			return null;
		});

	if (error) {
		throw error;
	}

	if (res !== null && typeof window !== 'undefined') window.dispatchEvent(new Event('neve:files-changed'));
	return res;
};

export const deleteAllFiles = async (token: string) => {
	let error = null;

	const res = await fetch(`${NEVEAI_API_BASE_URL}/files/all`, {
		method: 'DELETE',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.then((json) => {
			return json;
		})
		.catch((err) => {
			error = err.detail;
			console.error(err);
			return null;
		});

	if (error) {
		throw error;
	}

	if (res !== null && typeof window !== 'undefined') window.dispatchEvent(new Event('neve:files-changed'));
	return res;
};
