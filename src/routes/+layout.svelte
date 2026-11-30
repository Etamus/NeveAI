<script>
	// socket.io-client (~75KB) is loaded lazily inside setupSocket() to avoid blocking the auth screen
	import PyodideWorker from '$lib/workers/pyodide.worker?worker';
	import { Toaster, toast } from 'svelte-sonner';
	import { get } from 'svelte/store';
	import { interfaceNotificationsEnabled, toastCategoryEnabled } from '$lib/utils/toastPreferences';
	import { captureLiveReply, clearLiveReplies } from '$lib/utils/liveChatReplies';
	import { liveTokenUsage } from '$lib/utils/liveTokenUsage';

	// Disable all non-error toast notifications (success, info, warning, message)
	// Errors remain enabled unless the user explicitly disables that category.
	toast.success = () => {};
	toast.info = () => {};
	toast.warning = () => {};
	toast.message = () => {};
	const originalErrorToast = toast.error;
	toast.error = (...args) => toastCategoryEnabled(get(settings), 'errors') ? originalErrorToast(...args) : '';
	$: if (!toastCategoryEnabled($settings, 'errors')) toast.dismiss();

	import { onMount, tick, setContext, onDestroy } from 'svelte';
	import { notifyDesktopReady } from '$lib/utils/desktopWindow';
	import { installTitleTooltips } from '$lib/utils/titleTooltips';
	onMount(() => installTitleTooltips(document));
	import { applyModelAvailability, invalidateModelAvailability, refreshModelAvailability } from '$lib/stores/modelAvailability';
	import { emitLocalModelRuntimeEvent } from '$lib/apis/llamacpp';
	import {
		config,
		user,
		settings,
		theme,
		NEVEAI_NAME,
		NEVEAI_VERSION,
		NEVEAI_DEPLOYMENT_ID,
		mobile,
		socket,
		chatId,
		chats,
		currentChatPage,
		tags,
		temporaryChatEnabled,
		isLastActiveTab,
		isApp,
		appInfo,
		toolServers,
		playingNotificationSound,
		terminalServers,
		showControls,
		showFileNavPath,
		showFileNavDir,
		pyodideWorker
	} from '$lib/stores';
	import { getFileContentById } from '$lib/apis/files';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { beforeNavigate } from '$app/navigation';
	import { browser, dev } from '$app/environment';
	import { updated } from '$app/state';

	import i18n, { initI18n } from '$lib/i18n';

	import '../tailwind.css';
	import '../app.css';
	import 'tippy.js/dist/tippy.css';

	import { executeToolServer, getBackendConfig, getVersion } from '$lib/apis';
	import { getNoAuthSession, getSessionUser, userSignOut } from '$lib/apis/auths';
	import { getAllTags, getChatList } from '$lib/apis/chats';

	import { NEVEAI_BASE_URL } from '$lib/constants';
	import { displayFileHandler } from '$lib/utils';
	import { setTextScale } from '$lib/utils/text-scale';

	import NotificationToast from '$lib/components/NotificationToast.svelte';
	import AppSidebar from '$lib/components/app/AppSidebar.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { getUserSettings } from '$lib/apis/users';

	const unregisterServiceWorkers = async () => {
		if ('serviceWorker' in navigator) {
			try {
				const registrations = await navigator.serviceWorker.getRegistrations();
				await Promise.all(registrations.map((r) => r.unregister()));
				return true;
			} catch (error) {
				console.error('Error unregistering service workers:', error);
				return false;
			}
		}
		return false;
	};

	const setupFrontendConsole = () => {
		if (!browser || dev) return;
		try {
			if (localStorage.getItem('NEVEAI_DEBUG') === '1') return;
		} catch {
			// Keep logs silent when storage is unavailable in the app shell.
		}
		console.log = () => {};
		console.debug = () => {};
		console.warn = () => {};
	};

	setupFrontendConsole();

	// handle frontend updates (https://svelte.dev/docs/kit/configuration#version)
	beforeNavigate(async ({ willUnload, to }) => {
		if (updated.current && !willUnload && to?.url) {
			await unregisterServiceWorkers();
			location.href = to.url.href;
		}
	});

	setContext('i18n', i18n);

	const bc = new BroadcastChannel('active-tab-channel');

	let loaded = false;
	let tokenTimer = null;

	let showRefresh = false;

	let heartbeatInterval = null;

	const BREAKPOINT = 768;

	const preloadAppVersion = async () => {
		const res = await getVersion(localStorage.token ?? '').catch(() => null);
		const deploymentId = res?.deployment_id ?? null;
		const version = res?.version ?? null;

		if (deploymentId !== null) {
			NEVEAI_DEPLOYMENT_ID.set(deploymentId);
		}

		if (version !== null) {
			NEVEAI_VERSION.set(version);
		}
	};

	const setupSocket = async (enableWebsocket) => {
		const { io } = await import('socket.io-client');
		const _socket = io(`${NEVEAI_BASE_URL}` || undefined, {
			reconnection: true,
			reconnectionDelay: 1000,
			reconnectionDelayMax: 5000,
			randomizationFactor: 0.5,
			path: '/ws/socket.io',
			transports: enableWebsocket ? ['websocket'] : ['polling', 'websocket'],
			auth: { token: localStorage.token }
		});
		await socket.set(_socket);
		_socket.on('model:availability', applyModelAvailability);
		_socket.on('model:runtime', emitLocalModelRuntimeEvent);
		void refreshModelAvailability();

		_socket.on('connect_error', (err) => {
			console.log('connect_error', err);
		});

		_socket.on('connect', async () => {
			void refreshModelAvailability();
			console.log('connected', _socket.id);
			const res = await getVersion(localStorage.token);

			const deploymentId = res?.deployment_id ?? null;
			const version = res?.version ?? null;

			/* Version-mismatch reload desabilitado para NeveAI (evita loop com HMR)
			if (version !== null || deploymentId !== null) {
				if (
					($NEVEAI_VERSION !== null && version !== $NEVEAI_VERSION) ||
					($NEVEAI_DEPLOYMENT_ID !== null && deploymentId !== $NEVEAI_DEPLOYMENT_ID)
				) {
					await unregisterServiceWorkers();
					location.href = location.href;
					return;
				}
			}
			*/

			// Send heartbeat every 30 seconds
			heartbeatInterval = setInterval(() => {
				if (_socket.connected) {
					console.log('Sending heartbeat');
					_socket.emit('heartbeat', {});
				}
			}, 30000);

			if (deploymentId !== null) {
				NEVEAI_DEPLOYMENT_ID.set(deploymentId);
			}

			if (version !== null) {
				NEVEAI_VERSION.set(version);
			}

			console.log('version', version);

			if (localStorage.getItem('token')) {
				// Emit user-join event with auth token
				_socket.emit('user-join', { auth: { token: localStorage.token } });
			} else {
				console.warn('No token found in localStorage, user-join event not emitted');
			}
		});

		_socket.on('reconnect_attempt', (attempt) => {
			console.log('reconnect_attempt', attempt);
		});

		_socket.on('reconnect_failed', () => {
			console.log('reconnect_failed');
		});

		_socket.on('disconnect', (reason, details) => {
			liveTokenUsage.clear();
			invalidateModelAvailability();
			console.log(`Socket ${_socket.id} disconnected due to ${reason}`);

			if (heartbeatInterval) {
				clearInterval(heartbeatInterval);
				heartbeatInterval = null;
			}

			if (details) {
				console.log('Additional details:', details);
			}
		});
	};

	/**
	 * Get or create the persistent Pyodide worker.
	 * The worker persists across executions so the virtual FS (IDBFS) is preserved.
	 */
	const getOrCreateWorker = () => {
		let worker = $pyodideWorker;
		if (!worker) {
			worker = new PyodideWorker();
			pyodideWorker.set(worker);
		}
		return worker;
	};

	const executePythonAsWorker = async (id, code, cb, files = []) => {
		let result = null;
		let stdout = null;
		let stderr = null;

		let executing = true;
		let packages = [
			/\bimport\s+requests\b|\bfrom\s+requests\b/.test(code) ? 'requests' : null,
			/\bimport\s+bs4\b|\bfrom\s+bs4\b/.test(code) ? 'beautifulsoup4' : null,
			/\bimport\s+numpy\b|\bfrom\s+numpy\b/.test(code) ? 'numpy' : null,
			/\bimport\s+pandas\b|\bfrom\s+pandas\b/.test(code) ? 'pandas' : null,
			/\bimport\s+matplotlib\b|\bfrom\s+matplotlib\b/.test(code) ? 'matplotlib' : null,
			/\bimport\s+seaborn\b|\bfrom\s+seaborn\b/.test(code) ? 'seaborn' : null,
			/\bimport\s+sklearn\b|\bfrom\s+sklearn\b/.test(code) ? 'scikit-learn' : null,
			/\bimport\s+scipy\b|\bfrom\s+scipy\b/.test(code) ? 'scipy' : null,
			/\bimport\s+re\b|\bfrom\s+re\b/.test(code) ? 'regex' : null,
			/\bimport\s+seaborn\b|\bfrom\s+seaborn\b/.test(code) ? 'seaborn' : null,
			/\bimport\s+sympy\b|\bfrom\s+sympy\b/.test(code) ? 'sympy' : null,
			/\bimport\s+tiktoken\b|\bfrom\s+tiktoken\b/.test(code) ? 'tiktoken' : null,
			/\bimport\s+pytz\b|\bfrom\s+pytz\b/.test(code) ? 'pytz' : null
		].filter(Boolean);

		const worker = getOrCreateWorker();

		// Fetch file content from the server and prepare for the worker
		let filePayloads = [];
		if (files && files.length > 0) {
			for (const file of files) {
				try {
					const fileId = file?.id;
					const fileName = file?.filename || file?.name || 'file';
					if (fileId) {
						const content = await getFileContentById(fileId);
						if (content) {
							filePayloads.push({ name: fileName, data: content });
						}
					}
				} catch (e) {
					console.error('Failed to fetch file for Pyodide:', e);
				}
			}
		}

		worker.postMessage({
			type: 'execute',
			id: id,
			code: code,
			packages: packages,
			files: filePayloads.length > 0 ? filePayloads : undefined
		});

		// Timeout for this specific execution (not the worker itself)
		let timeoutId = setTimeout(() => {
			if (executing) {
				executing = false;
				stderr = 'Execution Time Limit Exceeded';

				// Terminate and recreate the worker on timeout
				worker.terminate();
				pyodideWorker.set(null);

				if (cb) {
					cb(
						JSON.parse(
							JSON.stringify(
								{
									stdout: stdout,
									stderr: stderr,
									result: result
								},
								(_key, value) => (typeof value === 'bigint' ? value.toString() : value)
							)
						)
					);
				}
			}
		}, 60000);

		// Use addEventListener so multiple concurrent executions don't clobber each other
		const onMessage = (event) => {
			const { id: eventId, ...data } = event.data;
			// Only handle responses for this execution ID
			if (eventId !== id) return;
			// Ignore FS responses (they use a type field)
			if (data.type && data.type.startsWith('fs:')) return;

			console.log('pyodideWorker.onmessage', event);
			clearTimeout(timeoutId);
			worker.removeEventListener('message', onMessage);
			worker.removeEventListener('error', onError);

			data['stdout'] && (stdout = data['stdout']);
			data['stderr'] && (stderr = data['stderr']);
			data['result'] && (result = data['result']);

			if (cb) {
				cb(
					JSON.parse(
						JSON.stringify(
							{
								stdout: stdout,
								stderr: stderr,
								result: result
							},
							(_key, value) => (typeof value === 'bigint' ? value.toString() : value)
						)
					)
				);
			}

			executing = false;
		};

		const onError = (event) => {
			console.log('pyodideWorker.onerror', event);
			clearTimeout(timeoutId);
			worker.removeEventListener('message', onMessage);
			worker.removeEventListener('error', onError);

			if (cb) {
				cb(
					JSON.parse(
						JSON.stringify(
							{
								stdout: stdout,
								stderr: stderr,
								result: result
							},
							(_key, value) => (typeof value === 'bigint' ? value.toString() : value)
						)
					)
				);
			}
			executing = false;
		};

		worker.addEventListener('message', onMessage);
		worker.addEventListener('error', onError);
	};

	const resolveToolServer = (serverUrl) => {
		let toolServer = $settings?.toolServers?.find((server) => server.url === serverUrl);
		if (!toolServer) {
			const terminalServer = ($settings?.terminalServers ?? []).find(
				(server) => server.url === serverUrl
			);
			if (terminalServer) {
				toolServer = {
					url: terminalServer.url,
					auth_type: terminalServer.auth_type ?? 'bearer',
					key: terminalServer.key ?? '',
					path: terminalServer.path ?? '/openapi.json'
				};
			}
		}

		let toolServerData =
			$toolServers?.find((server) => server.url === serverUrl) ??
			$terminalServers?.find((server) => server.url === serverUrl);

		let token = null;
		if (toolServer) {
			const auth_type = toolServer?.auth_type ?? 'bearer';
			if (auth_type === 'bearer') token = toolServer?.key;
			else if (auth_type === 'session') token = localStorage.token;
		}

		return { toolServer, toolServerData, token };
	};

	const executeTool = async (data, cb) => {
		const { toolServer, toolServerData, token } = resolveToolServer(data.server?.url);

		console.log('executeTool', data, toolServer);

		if (toolServer) {
			const res = await executeToolServer(
				token,
				toolServer.url,
				data?.name,
				data?.params,
				toolServerData
			);

			console.log('executeToolServer', res);

			if (data?.name === 'display_file' && data?.params?.path) {
				if (res?.exists !== false) {
					displayFileHandler(data.params.path, { showControls, showFileNavPath });
				}
			}

			if (['write_file'].includes(data?.name) && data?.params?.path) {
				showFileNavDir.set(res?.path ?? data.params.path);
			}

			if (cb) {
				cb(structuredClone(res));
			}
		} else {
			if (cb) {
				cb({ error: 'Tool Server Not Found' });
			}
		}
	};

	const chatEventHandler = async (event, cb) => {
		captureLiveReply(event);
		const chat = $page.url.pathname.includes(`/c/${event.chat_id}`);

		// Skip events from temporary chats that are not the current chat.
		// This prevents notifications from being sent to other tabs/devices
		// for privacy, since temporary chats are not meant to be persisted or visible elsewhere.
		const isTemporaryChat = event.chat_id?.startsWith('local:');
		liveTokenUsage.capture(event, !isTemporaryChat || event.chat_id === $chatId);
		if (isTemporaryChat && event.chat_id !== $chatId) {
			return;
		}

		let isFocused = document.visibilityState !== 'visible';
		if (window.electronAPI) {
			const res = await window.electronAPI.send({
				type: 'window:isFocused'
			});
			if (res) {
				isFocused = res.isFocused;
			}
		}

		await tick();
		const type = event?.data?.type ?? null;
		const data = event?.data?.data ?? null;

		if ((event.chat_id !== $chatId && !$temporaryChatEnabled) || isFocused) {
			if (type === 'chat:completion') {
				if (data?.done) {
					if ($settings?.notificationSoundAlways ?? false) {
						playingNotificationSound.set(true);

						const audio = new Audio(`/audio/notification.mp3`);
						audio.play().finally(() => {
							// Ensure the global state is reset after the sound finishes
							playingNotificationSound.set(false);
						});
					}
				}
			} else if (type === 'chat:title') {
				currentChatPage.set(1);
				await chats.set(await getChatList(localStorage.token, $currentChatPage));
			} else if (type === 'chat:tags') {
				tags.set(await getAllTags(localStorage.token));
			}
		} else if (data?.session_id === $socket.id) {
			if (type === 'execute:python') {
				console.log('execute:python', data);
				executePythonAsWorker(data.id, data.code, cb, data.files || []);
			} else if (type === 'execute:tool') {
				console.log('execute:tool', data);
				executeTool(data, cb);
			} else if (type === 'request:chat:completion') {
				// Direct connections disabled (NeveAI uses server-side llamacpp)
				console.log('request:chat:completion (no-op, direct connections disabled)', data);
			} else {
				console.log('chatEventHandler', event);
			}
		}
	};

	const TOKEN_EXPIRY_BUFFER = 60; // seconds
	const checkTokenExpiry = async () => {
		if ($config?.features?.auth === false) {
			return;
		}

		const exp = $user?.expires_at; // token expiry time in unix timestamp
		const now = Math.floor(Date.now() / 1000); // current time in unix timestamp

		if (!exp) {
			// If no expiry time is set, do nothing
			return;
		}

		if (now >= exp - TOKEN_EXPIRY_BUFFER) {
			const res = await userSignOut();
			user.set(null);
			localStorage.removeItem('token');

			location.href = res?.redirect_url ?? '/';
		}
	};

	onMount(async () => {
		preloadAppVersion();

		const emptyWindowTitle = '\u200b\u200c';
		const clearBrowserWindowChrome = () => {
			if (document.title !== emptyWindowTitle) {
				document.title = emptyWindowTitle;
			}
		};
		clearBrowserWindowChrome();
		const browserWindowChromeObserver = new MutationObserver(clearBrowserWindowChrome);
		browserWindowChromeObserver.observe(document.head, {
			childList: true,
			characterData: true,
			subtree: true
		});

		let touchstartY = 0;

		function isNavOrDescendant(el) {
			const nav = document.querySelector('nav'); // change selector if needed
			return nav && (el === nav || nav.contains(el));
		}

		const touchstartHandler = (e) => {
			if (!isNavOrDescendant(e.target)) return;
			touchstartY = e.touches[0].clientY;
		};

		const touchmoveHandler = (e) => {
			if (!isNavOrDescendant(e.target)) return;
			const touchY = e.touches[0].clientY;
			const touchDiff = touchY - touchstartY;
			if (touchDiff > 50 && window.scrollY === 0) {
				showRefresh = true;
				e.preventDefault();
			}
		};

		const touchendHandler = (e) => {
			if (!isNavOrDescendant(e.target)) return;
			if (showRefresh) {
				showRefresh = false;
				location.reload();
			}
		};

		document.addEventListener('touchstart', touchstartHandler);
		document.addEventListener('touchmove', touchmoveHandler, { passive: false });
		document.addEventListener('touchend', touchendHandler);

		if (typeof window !== 'undefined') {
			if (window.applyTheme) {
				window.applyTheme();
			}
		}

		if (window?.electronAPI) {
			const info = await window.electronAPI.send({
				type: 'app:info'
			});

			if (info) {
				isApp.set(true);
				appInfo.set(info);

			}
		}

		// Listen for messages on the BroadcastChannel
		bc.onmessage = (event) => {
			if (event.data === 'active') {
				isLastActiveTab.set(false); // Another tab became active
			}
		};

		// Set yourself as the last active tab when this tab is focused
		const handleVisibilityChange = () => {
			if (document.visibilityState === 'visible') {
				isLastActiveTab.set(true); // This tab is now the active tab
				bc.postMessage('active'); // Notify other tabs that this tab is active

				// Check token expiry when the tab becomes active
				checkTokenExpiry();
			}
		};

		// Add event listener for visibility state changes
		document.addEventListener('visibilitychange', handleVisibilityChange);

		// Call visibility change handler initially to set state on load
		handleVisibilityChange();

		theme.set(localStorage.theme);

		mobile.set(window.innerWidth < BREAKPOINT);

		const onResize = () => {
			if (window.innerWidth < BREAKPOINT) {
				mobile.set(true);
			} else {
				mobile.set(false);
			}
		};
		window.addEventListener('resize', onResize);

		user.subscribe(async (value) => {
			if (value) {
				$socket?.off('events', chatEventHandler);
				$socket?.on('events', chatEventHandler);

				const userSettings = await getUserSettings(localStorage.token);
				if (userSettings) {
					settings.set(userSettings.ui);
				} else {
					settings.set(JSON.parse(localStorage.getItem('settings') ?? '{}'));
				}
				setTextScale($settings?.textScale ?? 1.15);

				if ($config?.features?.auth !== false) {
					if (tokenTimer) {
						clearInterval(tokenTimer);
					}
					// Token JWT lasts 24h+, checking once per minute is plenty
					tokenTimer = setInterval(checkTokenExpiry, 60000);
				}
			} else {
				$socket?.off('events', chatEventHandler);
				clearLiveReplies();
				liveTokenUsage.clear();
			}
		});

		try {
		let backendConfig = null;
		try {
			backendConfig = await getBackendConfig();
		} catch (error) {
			console.error('Error loading backend config:', error);
		}
		// Portuguese is the default; a supported language saved locally takes precedence.
		initI18n();

		if (backendConfig) {
			// Save Backend Status to Store
			await config.set(backendConfig);
			await NEVEAI_NAME.set(backendConfig.name);

			if ($config) {
				const enableWebsocket = $config.features?.enable_websocket ?? true;

				if ($config.features?.auth === false) {
					let sessionUser = null;

					if (localStorage.token) {
						sessionUser = await getSessionUser(localStorage.token).catch((error) => {
							console.warn('Sessao local sem auth invalida; criando uma nova sessao.', error);
							return null;
						});
					}

					if (!sessionUser) {
						localStorage.removeItem('token');
						sessionUser = await getNoAuthSession().catch((error) => {
							console.error('Error creating no-auth session:', error);
							return null;
						});
					}

					if (!sessionUser) {
						await goto('/error');
						return;
					}

					if (sessionUser.token) {
						localStorage.token = sessionUser.token;
					}

					await setupSocket(enableWebsocket);
					await user.set(sessionUser);
				} else if (localStorage.token) {
					// Run socket setup and session user fetch in parallel
					const [, sessionUser] = await Promise.all([
						setupSocket(enableWebsocket),
						getSessionUser(localStorage.token).catch((error) => {
							console.warn('Sessão local inválida; redirecionando para autenticação.', error);
							return null;
						})
					]);

					if (sessionUser) {
						await user.set(sessionUser);
					} else {
						localStorage.removeItem('token');
						await goto('/error');
					}
				} else {
					await setupSocket(enableWebsocket);
					await goto('/error');
				}
			}
		} else {
			// Redirect to /error when Backend Not Detected
			await goto(`/error`);
		}

		} catch (err) {
			console.error('Startup error:', err);
		} finally {
			await tick();
			loaded = true;
			await tick();
			await notifyDesktopReady();
		}

		return () => {
			browserWindowChromeObserver.disconnect();
			window.removeEventListener('resize', onResize);
			document.removeEventListener('touchstart', touchstartHandler);
			document.removeEventListener('touchmove', touchmoveHandler);
			document.removeEventListener('touchend', touchendHandler);
			document.removeEventListener('visibilitychange', handleVisibilityChange);
		};
	});

	onDestroy(() => {
		bc.close();
	});
</script>

<svelte:head>
	<title>&#8203;&#8204;</title>

	<meta name="apple-mobile-web-app-title" content={$NEVEAI_NAME} />
	<meta name="description" content={$NEVEAI_NAME} />
</svelte:head>

{#if showRefresh}
	<div class=" py-5">
		<Spinner className="size-5" />
	</div>
{/if}

{#if loaded}
	{#if $isApp}
		<div class="flex flex-row h-screen">
			<AppSidebar />

			<div class="w-full flex-1 max-w-[calc(100%-4.5rem)]">
				<slot />
			</div>
		</div>
	{:else}
		<slot />
	{/if}
{/if}

{#if interfaceNotificationsEnabled($settings)}
<Toaster
	theme={$theme.includes('dark')
		? 'dark'
		: $theme === 'system'
			? window.matchMedia('(prefers-color-scheme: dark)').matches
				? 'dark'
				: 'light'
			: 'light'}
	position="top-right"
	closeButton
	expand
/>
{/if}

<style>
	/* Only the visible notification surfaces should intercept pointer input. */
	:global([data-neve-toast]),
	:global([data-sonner-toaster]) { pointer-events: none; }
	:global([data-sonner-toast][data-visible='true']:not([data-removed='true'])) { pointer-events: auto; }
	:global([data-sonner-toast]::before),
	:global([data-sonner-toast]::after) { pointer-events: none; }

	:global(body:has(#model-settings-content) [data-sonner-toaster]),
	:global(body:has(#model-settings-content) [data-neve-toast]),
	:global(body:has([data-neve-chat-more-menu][data-state='open']) [data-sonner-toaster]),
	:global(body:has([data-neve-chat-more-menu][data-state='open']) [data-neve-toast]) {
		z-index: 30;
	}

	:global([data-sonner-toaster][data-y-position='top'][data-x-position='right']) {
		top: calc(max(var(--offset), env(safe-area-inset-top)) + 20px + var(--neve-update-toast-offset, 0px) + var(--neve-download-toast-offset, 0px) + var(--neve-model-runtime-toast-offset, 0px));
	}

	:global([data-sonner-toaster] [data-sonner-toast][data-styled='true']) {
		width: 20.75rem;
		max-width: calc(100vw - 2rem);
		margin-left: -4px;
		padding-right: 44px;
		border-radius: 12px;
		background: #fff;
		border-color: var(--color-gray-200);
		color: var(--color-gray-900);
		font-family: 'Segoe UI', 'Vazirmatn', ui-sans-serif, system-ui, sans-serif;
		font-size: 14px;
	}

	:global([data-sonner-toaster][data-theme='dark'] [data-sonner-toast][data-styled='true']) {
		background: var(--color-gray-900);
		border-color: var(--color-gray-800);
		color: var(--color-gray-100);
	}

	:global([data-sonner-toast][data-styled='true'] [data-icon]) {
		color: var(--color-gray-500);
	}

	:global([data-sonner-toaster][data-theme='dark'] [data-sonner-toast][data-styled='true'] [data-icon]) {
		color: var(--color-gray-400);
	}

	:global([data-sonner-toaster] [data-sonner-toast][data-styled='true'] [data-close-button]:not(:hover)) {
		background: transparent !important;
		box-shadow: none;
	}
	:global([data-sonner-toast][data-styled='true'] [data-close-button]) {
		left: auto;
		right: 8px;
		top: 50%;
		width: 24px;
		height: 24px;
		transform: translateY(-50%);
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--color-gray-500);
	}

	:global([data-sonner-toast][data-styled='true'] [data-close-button] svg) {
		width: 16px;
		height: 16px;
		stroke-width: 2;
	}

	:global([data-sonner-toast][data-styled='true'] [data-close-button]:hover) {
		background: var(--color-gray-100);
		color: var(--color-gray-900);
	}

	:global([data-sonner-toaster][data-theme='dark'] [data-sonner-toast][data-styled='true'] [data-close-button]) {
		color: var(--color-gray-400);
	}

	:global([data-sonner-toaster][data-theme='dark'] [data-sonner-toast][data-styled='true'] [data-close-button]:hover) {
		background: var(--color-gray-800);
		color: #fff;
	}

	@media (max-width: 767px) {
		:global([data-neve-toast]) { right: 12px; left: auto; }
		:global([data-neve-toast-kind='update']) { top: calc(56px + env(safe-area-inset-top, 0px)); }
		:global([data-neve-toast-kind='download']) { top: calc(56px + env(safe-area-inset-top, 0px) + var(--neve-update-toast-offset, 0px)); }
		:global([data-neve-toast-kind='runtime']) { top: calc(56px + env(safe-area-inset-top, 0px) + var(--neve-update-toast-offset, 0px) + var(--neve-download-toast-offset, 0px)); }
		:global([data-neve-toast] > div) {
			width: min(288px, calc(100vw - 24px));
			max-width: calc(100vw - 24px);
			transform: none;
			translate: none;
			padding: 10px 12px;
		}
		:global([data-sonner-toaster][data-y-position='top'][data-x-position='right']) {
			top: calc(56px + env(safe-area-inset-top, 0px) + var(--neve-update-toast-offset, 0px) + var(--neve-download-toast-offset, 0px) + var(--neve-model-runtime-toast-offset, 0px));
			right: 12px;
			left: auto;
			width: min(288px, calc(100vw - 24px));
			--width: min(288px, calc(100vw - 24px));
		}

		:global([data-sonner-toaster] [data-sonner-toast][data-styled='true']) {
			width: 100%;
			max-width: 100%;
			margin-left: 0;
		}
	}
</style>
