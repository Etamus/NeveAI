<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { DropdownMenu } from 'bits-ui';
	import { toast } from 'svelte-sonner';
	import CheckCircle from '$lib/components/icons/CheckCircle.svelte';
	import Trash from '$lib/components/icons/Trash.svelte';
	import Upload from '$lib/components/icons/Upload.svelte';
	import type { I18nStore } from '$lib/i18n';
	import Modal from '$lib/components/common/Modal.svelte';
	import OrbitingSpheres from '$lib/components/common/OrbitingSpheres.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import VoiceMode from '$lib/components/icons/VoiceMode.svelte';
	import captureModule from '$lib/workers/haruCapture.js?url';

	export let show = true;
	const i18n = getContext<I18nStore>('i18n');
	let phase: 'connecting' | 'active' | 'ended' | 'error' = 'connecting';
	let status = 'Preparing Neve...';
	const languagePreference = 'neveai.voice.language';
	const languages = [
		{ value: 'pt', label: 'Portuguese' },
		{ value: 'en', label: 'English' }
	] as const;
	let language: 'pt' | 'en' = 'pt';
	const roundControlClass = 'grid size-11 shrink-0 place-items-center rounded-full bg-gray-100 hover:bg-gray-200 disabled:opacity-50 dark:bg-gray-800 dark:hover:bg-gray-700';
	const headerControlClass = 'grid size-8 shrink-0 place-items-center rounded-lg p-0 text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800';
	let muted = false;
	let disposed = false;
	let microphoneReady = false;
	let audio: AudioContext;
	let chime: AudioBufferSourceNode | undefined;
	let mic: MediaStream;
	let source: MediaStreamAudioSourceNode;
	let capture: AudioNode;
	let worklet: AudioWorkletNode | undefined;
	let captureWatchdog: ReturnType<typeof setTimeout> | undefined;
	let recoverCapture: (() => void) | undefined;
	let socket: WebSocket;
	let playbackRate = 24000;
	let playbackEnd = 0;
	let sentSeconds = 0;
	let heardSeconds = 0;
	let outputMeter: AnalyserNode;
	const outputSamples = new Float32Array(1024);
	let waveform: number[] | null = null;
	let waveformFrame = 0;
	let waveformUntil = 0;
	let lastPaint = 0;
	const playing = new Set<AudioBufferSourceNode>();
	const voiceProfileUrl = '/api/v1/audio/voice/profile';
	const profileRequest = new AbortController();
	let importInput: HTMLInputElement;
	let customVoice = false;
	let profileOperation: 'POST' | 'DELETE' | undefined;
	let reconfiguring = false;
	let profileNotice = '';
	let stopAck: (() => void) | undefined;

	async function voiceProfile(method = 'GET', file?: File) {
		const headers = localStorage.token ? { Authorization: `Bearer ${localStorage.token}` } : undefined;
		const body = file ? new FormData() : undefined;
		if (file) body?.append('file', file);
		const response = await fetch(voiceProfileUrl, { method, headers, body, signal: profileRequest.signal });
		const result = await response.json();
		if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not update the voice.');
		if (!disposed && (method !== 'GET' || !profileOperation)) customVoice = result.custom === true;
	}

	async function restartConversation(update: () => Promise<void>) {
		if (reconfiguring || phase === 'connecting') return;
		reconfiguring = true;
		profileNotice = '';
		const resume = phase === 'active' && socket.readyState === WebSocket.OPEN;
		let stopped = false;
		try {
			if (resume) {
				phase = 'connecting';
				status = 'Preparing Neve...';
				releaseGraph();
				await stopRuntime();
				stopped = true;
			}
			await update();
		} catch (error) {
			if (!disposed) {
				profileNotice = error instanceof Error ? error.message : 'Could not update the voice.';
				if (resume && !stopped) fail('Could not start or continue voice mode.');
			}
		} finally {
			if (stopped && !disposed && socket.readyState === WebSocket.OPEN) beginConversation();
			reconfiguring = false;
		}
	}

	async function changeVoice(method: 'POST' | 'DELETE', file?: File) {
		if (reconfiguring || phase === 'connecting') return;
		profileOperation = method;
		try {
			await restartConversation(() => voiceProfile(method, file));
		} finally {
			profileOperation = undefined;
			if (importInput) importInput.value = '';
		}
	}

	function changeLanguage(value: string) {
		if ((value !== 'pt' && value !== 'en') || language === value) return;
		void restartConversation(async () => {
			language = value;
			localStorage.setItem(languagePreference, value);
		});
	}

	function stopRuntime() {
		return new Promise<void>((resolve, reject) => {
			const timeout = setTimeout(() => {
				stopAck = undefined;
				reject(new Error('Could not update the voice.'));
			}, 8000);
			stopAck = () => {
				clearTimeout(timeout);
				stopAck = undefined;
				resolve();
			};
			socket.send('stop');
		}).then(() => {
			if (disposed || socket.readyState !== WebSocket.OPEN || phase !== 'connecting') {
				throw new Error('Could not update the voice.');
			}
		});
	}

	function beginConversation() {
		clearTimeout(captureWatchdog);
		playbackEnd = 0;
		waveformUntil = 0;
		sentSeconds = 0;
		heardSeconds = 0;
		socket.send(JSON.stringify({
			sample_rate: audio.sampleRate, language
		}));
	}

	function releaseGraph() {
		clearTimeout(captureWatchdog);
		recoverCapture = undefined;
		cancelAnimationFrame(waveformFrame);
		waveformFrame = 0;
		waveform = null;
		if (worklet) {
			worklet.port.onmessage = null;
			worklet.onprocessorerror = null;
			worklet = undefined;
		} else if (capture) {
			(capture as ScriptProcessorNode).onaudioprocess = null;
		}
		capture?.disconnect();
		source?.disconnect();
		outputMeter?.disconnect();
		for (const node of playing) node.stop();
		playing.clear();
	}

	function playChime(opening: boolean) {
		chime?.stop();
		const rate = 24000;
		const buffer = audio.createBuffer(1, rate / 4, rate);
		const samples = buffer.getChannelData(0);
		const notes = opening ? [440, 659.25] : [659.25, 440];
		for (const [index, pitch] of notes.entries()) {
			const offset = index * 1800;
			for (let i = 0; i < 4200; i++) {
				const time = i / rate;
				const level = time < 0.02 ? 0.065 * time / 0.02 : 0.065 * Math.exp(-33 * (time - 0.02));
				samples[offset + i] += Math.sin(time * 2 * Math.PI * pitch) * level *
					Math.min(1, (4200 - i) / 120);
			}
		}
		const node = audio.createBufferSource();
		chime = node;
		node.buffer = buffer;
		node.connect(audio.destination);
		return new Promise<void>((resolve) => {
			const finish = () => {
				clearTimeout(timeout);
				node.onended = null;
				node.disconnect();
				if (chime === node) chime = undefined;
				// The audio device can still have samples queued after the source ends.
				const drain = ((audio.baseLatency || 0) + (audio.outputLatency || 0)) * 1000;
				setTimeout(resolve, Math.min(100, Math.max(20, drain)));
			};
			const timeout = setTimeout(finish, 500);
			node.onended = finish;
			node.start(audio.currentTime + (opening ? 0.045 : 0.01));
		});
	}

	function cleanup(withChime = false) {
		if (socket && socket.readyState < WebSocket.CLOSING) socket.close();
		stopAck?.();
		releaseGraph();
		mic?.getTracks().forEach(track => track.stop());
		if (audio && audio.state !== 'closed') {
			const closeAudio = () => void audio.close().catch(() => {});
			if (withChime && audio.state === 'running') {
				void playChime(false).finally(closeAudio);
			} else closeAudio();
		}
	}

	function fail(message: string) {
		if (disposed || phase === 'error') return;
		status = message;
		phase = 'error';
		cleanup();
	}

	function paintWaveform(now: number) {
		waveformFrame = 0;
		if (audio.currentTime > waveformUntil || phase !== 'active') {
			waveform = null;
			return;
		}
		if (now - lastPaint >= 30) {
			lastPaint = now;
			outputMeter.getFloatTimeDomainData(outputSamples);
			const levels = [];
			let total = 0;
			const width = Math.floor(outputSamples.length / 5);
			for (let bar = 0; bar < 5; bar++) {
				let energy = 0;
				for (let i = bar * width; i < (bar + 1) * width; i++) energy += outputSamples[i] ** 2;
				const rms = Math.sqrt(energy / width);
				total += rms;
				const scale = Math.min(1.55, 0.5 + 29 * rms);
				levels.push(scale);
			}
			waveform = total > 0.0015 ? levels : null;
		}
		waveformFrame = requestAnimationFrame(paintWaveform);
	}

	function play(frame: ArrayBuffer) {
		if (frame.byteLength % 2 || !frame.byteLength || phase !== 'active') return;
		const samples = new DataView(frame);
		const buffer = audio.createBuffer(1, frame.byteLength / 2, playbackRate);
		const channel = buffer.getChannelData(0);
		let peak = 0;
		for (let i = 0; i < channel.length; i++) {
			channel[i] = samples.getInt16(i * 2, true) / 32768;
			peak = Math.max(peak, Math.abs(channel[i]));
		}
		heardSeconds += buffer.duration;
		if (playbackEnd > audio.currentTime + 0.9) return fail('Voice playback fell behind.');
		const node = audio.createBufferSource();
		node.buffer = buffer;
		node.connect(outputMeter);
		playing.add(node);
		node.onended = () => { playing.delete(node); node.disconnect(); };
		if (playbackEnd < audio.currentTime) playbackEnd = audio.currentTime + 0.055;
		node.start(playbackEnd);
		playbackEnd += buffer.duration;
		if (peak >= 0.001) {
			waveformUntil = playbackEnd + 0.04;
			if (!waveformFrame) waveformFrame = requestAnimationFrame(paintWaveform);
		}
	}

	function attachCapture(workletReady: boolean) {
		outputMeter = audio.createAnalyser();
		outputMeter.fftSize = outputSamples.length;
		outputMeter.connect(audio.destination);
		source = audio.createMediaStreamSource(mic);
		const send = (frame: ArrayBuffer) => {
			if (socket?.readyState !== WebSocket.OPEN || phase !== 'active') return;
			clearTimeout(captureWatchdog);
			if (sentSeconds - heardSeconds > 1.5 || socket.bufferedAmount > audio.sampleRate * 2) {
				fail('Voice playback fell behind.');
				return;
			}
			sentSeconds += frame.byteLength / (2 * audio.sampleRate);
			socket.send(frame);
		};
		const attachFallback = () => {
			clearTimeout(captureWatchdog);
			recoverCapture = undefined;
			const fallback = audio.createScriptProcessor(2048, 1, 1);
			fallback.onaudioprocess = ({ inputBuffer, outputBuffer }) => {
				outputBuffer.getChannelData(0).fill(0);
				const samples = inputBuffer.getChannelData(0);
				const frame = new ArrayBuffer(samples.length * 2);
				const pcm = new DataView(frame);
				if (!muted) for (let i = 0; i < samples.length; i++) {
					const value = Math.max(-1, Math.min(1, samples[i]));
					pcm.setInt16(2 * i, value * (value < 0 ? 32768 : 32767), true);
				}
				send(frame);
			};
			fallback.connect(audio.destination);
			capture = fallback;
			source.connect(capture);
		};
		if (!workletReady) {
			attachFallback();
			return;
		}
		try {
			const node = new AudioWorkletNode(audio, 'haru-capture', { numberOfOutputs: 0, channelCount: 1 });
			worklet = node;
			node.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => send(data);
			node.port.postMessage(muted);
			capture = node;
			recoverCapture = () => {
				if (disposed || worklet !== node) return;
				node.port.onmessage = null;
				node.onprocessorerror = null;
				node.disconnect();
				source.disconnect(node);
				worklet = undefined;
				try { attachFallback(); }
				catch { fail('Microphone access was not available.'); }
			};
			node.onprocessorerror = recoverCapture;
			source.connect(node);
		} catch {
			worklet?.disconnect();
			worklet = undefined;
			attachFallback();
		}
	}

	async function start() {
		let stream: MediaStream | undefined;
		try {
			stream = await navigator.mediaDevices?.getUserMedia?.({
				audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true }
			});
		} catch {
			// The microphone can be absent, unavailable, or blocked by permissions.
		}
		const hasMicrophone = stream?.getAudioTracks().some(track => track.readyState === 'live');
		if (disposed || !stream || !hasMicrophone) {
			stream?.getTracks().forEach(track => track.stop());
			if (!disposed) {
				toast.error($i18n.t('Microphone access was not available.'));
				show = false;
			}
			return;
		}

		mic = stream;
		for (const track of mic.getAudioTracks()) {
			track.addEventListener('ended', () => fail('Microphone access was not available.'), {once: true});
		}
		microphoneReady = true;
		void voiceProfile().catch(() => {});
		try {
			audio = new AudioContext({ latencyHint: 'interactive' });
			await audio.resume();
			if (disposed) return;
			await playChime(true);
			if (disposed) return;
			let workletReady = false;
			if (audio.audioWorklet && window.AudioWorkletNode) {
				let timeout: ReturnType<typeof setTimeout> | undefined;
				try {
					workletReady = await Promise.race([
						audio.audioWorklet.addModule(captureModule).then(() => true),
						new Promise<false>(resolve => { timeout = setTimeout(() => resolve(false), 1500); })
					]);
				} catch {
					// Some devices cannot start the worklet; fall back to short PCM buffers.
				} finally {
					clearTimeout(timeout);
				}
			}
			if (disposed) return;
			const url = new URL('/api/v1/audio/voice', window.location.href);
			url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
			socket = new WebSocket(url);
			socket.binaryType = 'arraybuffer';
			socket.onopen = beginConversation;
			socket.onclose = () => { if (phase !== 'ended') fail('Could not start or continue voice mode.'); };
			socket.onmessage = ({ data }) => {
				if (disposed) return;
				if (data instanceof ArrayBuffer) { play(data); return; }
				const event = JSON.parse(data);
				if (event.type === 'stopped') { stopAck?.(); return; }
				if (event.type === 'error') fail(event.message);
				if (event.type === 'end') { phase = 'ended'; status = 'Voice session ended.'; cleanup(); }
				if (event.type === 'started') {
					playbackRate = event.sample_rate;
					try { attachCapture(workletReady); }
					catch { fail('Microphone access was not available.'); return; }
					phase = 'active';
					status = 'Go ahead...';
					if (recoverCapture) {
						clearTimeout(captureWatchdog);
						captureWatchdog = setTimeout(() => recoverCapture?.(), 900);
					}
				}
			};
		} catch {
			fail('Could not start or continue voice mode.');
		}
	}

	function toggleMute() {
		muted = !muted;
		worklet?.port.postMessage(muted);
	}

	onMount(() => {
		language = localStorage.getItem(languagePreference) === 'en' ? 'en' : 'pt';
		void start();
		return () => { disposed = true; profileRequest.abort(); cleanup(true); };
	});
</script>

{#snippet languageIcon()}
	<svg class="block size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"
		stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
		<path d="m5 8 6 6M4 14l6-6 2-3M2 5h12M7 2v3m15 17-5-10-5 10m2-4h6" />
	</svg>
{/snippet}

{#snippet endControl()}
	<Tooltip content={$i18n.t('End voice mode')}>
		<button type="button" aria-label={$i18n.t('End voice mode')}
			class="grid size-11 shrink-0 place-items-center rounded-full bg-red-600 text-white hover:bg-red-700"
			on:click={() => show = false}>
			<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
				stroke-width="1.9" stroke-linecap="round" aria-hidden="true">
				<path d="m7 7 10 10M17 7 7 17" />
			</svg>
		</button>
	</Tooltip>
{/snippet}

{#snippet muteControl()}
	<Tooltip content={$i18n.t(muted ? 'Unmute microphone' : 'Mute microphone')}>
		<button type="button" aria-label={$i18n.t(muted ? 'Unmute microphone' : 'Mute microphone')}
			aria-pressed={muted} class={roundControlClass} on:click={toggleMute}>
			<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
				<rect x="9" y="3" width="6" height="12" rx="3" />
				<path d="M5 11v1a7 7 0 0 0 14 0v-1M12 19v3" />
				{#if muted}<path d="M3 3l18 18" />{/if}
			</svg>
		</button>
	</Tooltip>
{/snippet}

{#if microphoneReady}
<Modal bind:show size="w-[27.5rem]" animated={false}>
	<div class="flex flex-col items-center gap-6 px-3 pb-12 pt-2">
		<h2 class="sr-only">{$i18n.t('Voice mode')}</h2>
		<div class="flex min-h-10 w-full items-center justify-between gap-2">
			<div class="size-8 shrink-0">
				{#if phase !== 'connecting' && !profileOperation}
					<DropdownMenu.Root portal={null} preventScroll={false}>
						<DropdownMenu.Trigger aria-label={$i18n.t('Voice language')} class={headerControlClass}>
							{@render languageIcon()}
						</DropdownMenu.Trigger>
						<DropdownMenu.Content align="start" side="bottom" sideOffset={6} strategy="fixed"
							class="z-[10002] min-w-36 rounded-md border border-gray-100 bg-white p-1 text-sm text-gray-700 shadow-md dark:border-gray-800 dark:bg-gray-850 dark:text-gray-200">
							<DropdownMenu.RadioGroup value={language} onValueChange={changeLanguage}>
								{#each languages as option (option.value)}
									<DropdownMenu.RadioItem value={option.value}
										class="flex cursor-pointer items-center justify-between gap-3 rounded-sm px-3 py-1.5 outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800">
										{$i18n.t(option.label)}
										<span class="size-3.5 shrink-0">{#if language === option.value}<CheckCircle className="size-3.5" />{/if}</span>
									</DropdownMenu.RadioItem>
								{/each}
							</DropdownMenu.RadioGroup>
						</DropdownMenu.Content>
					</DropdownMenu.Root>
				{/if}
			</div>
			<div class="flex shrink-0 items-center gap-1">
				<input bind:this={importInput} type="file" accept=".wav,.mp3,.flac,.ogg" hidden
					on:change={(event) => {
						const file = event.currentTarget.files?.[0];
						if (file) void changeVoice('POST', file);
					}} />
				{#if customVoice && phase !== 'connecting'}
					<Tooltip content={$i18n.t('Remove voice')}>
						<button type="button" aria-label={$i18n.t('Remove voice')} disabled={!!profileOperation || phase === 'connecting'}
							class="grid size-8 place-items-center rounded-md text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800"
							on:click={() => changeVoice('DELETE')}><Trash className="size-4" /></button>
					</Tooltip>
				{/if}
				{#if phase === 'connecting' || profileOperation === 'POST'}
					<span class="size-8 shrink-0" aria-hidden="true"></span>
				{:else}
				<Tooltip content={$i18n.t(customVoice ? 'Replace voice' : 'Import voice')}>
					<button type="button" aria-label={$i18n.t(customVoice ? 'Replace voice' : 'Import voice')} disabled={!!profileOperation || phase === 'connecting'}
						class={headerControlClass}
						on:click={() => importInput.click()}>
						{#if profileOperation}<OrbitingSpheres className="size-5" />{:else}<Upload className="block size-5" />{/if}
					</button>
				</Tooltip>
				{/if}
			</div>
		</div>
		<div data-haru-waveform class="-mt-1.5 mb-4 grid size-26 place-items-center rounded-full bg-gray-100 dark:bg-gray-800">
			{#if phase === 'connecting'}<OrbitingSpheres />{:else}<VoiceMode className="size-[3.5rem]" levels={waveform} />{/if}
		</div>
		{#if profileNotice}
			<p role="alert" class="max-w-full text-center text-xs text-red-500">{$i18n.t(profileNotice)}</p>
		{/if}
		<div class="grid w-full max-w-[18.5rem] grid-cols-[3.5rem_minmax(0,1fr)_3.5rem] grid-rows-[minmax(1.75rem,auto)_2.75rem] items-center gap-x-1"
			class:gap-y-4={phase === 'error' && status === 'Voice mode gives priority to chat and media generation.'}>
			<div class="row-start-2 {phase !== 'active' ? 'col-start-2 justify-self-center' : 'col-start-1 justify-self-start'}" class:translate-y-1={phase === 'connecting' || profileOperation === 'POST'}>
				{@render endControl()}
			</div>
			<div class="flex min-w-0 flex-col items-center justify-center text-center {phase !== 'active' ? 'col-span-3 col-start-1 row-start-1' : 'col-start-2 row-start-2 gap-2 max-[375px]:gap-0.5'}">
				{#if phase === 'active'}
					<span class="inline-flex w-max items-center gap-1.5 text-xs text-gray-500 dark:text-gray-400">
						{#if customVoice}
							<!-- People by Giovana, CC BY: https://www.svgrepo.com/svg/521200/people -->
							<svg class="block size-4 shrink-0" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path fill-rule="evenodd" d="M3 18C3 15.3945 4.66081 13.1768 6.98156 12.348C7.61232 12.1227 8.29183 12 9 12C9.70817 12 10.3877 12.1227 11.0184 12.348C11.3611 12.4703 11.6893 12.623 12 12.8027C12.3107 12.623 12.6389 12.4703 12.9816 12.348C13.6123 12.1227 14.2918 12 15 12C15.7082 12 16.3877 12.1227 17.0184 12.348C19.3392 13.1768 21 15.3945 21 18V21H15.75V19.5H19.5V18C19.5 15.5147 17.4853 13.5 15 13.5C14.4029 13.5 13.833 13.6163 13.3116 13.8275C14.3568 14.9073 15 16.3785 15 18V21H3V18ZM9 11.25C8.31104 11.25 7.66548 11.0642 7.11068 10.74C5.9977 10.0896 5.25 8.88211 5.25 7.5C5.25 5.42893 6.92893 3.75 9 3.75C10.2267 3.75 11.3158 4.33901 12 5.24963C12.6842 4.33901 13.7733 3.75 15 3.75C17.0711 3.75 18.75 5.42893 18.75 7.5C18.75 8.88211 18.0023 10.0896 16.8893 10.74C16.3345 11.0642 15.689 11.25 15 11.25C14.311 11.25 13.6655 11.0642 13.1107 10.74C12.6776 10.4869 12.2999 10.1495 12 9.75036C11.7001 10.1496 11.3224 10.4869 10.8893 10.74C10.3345 11.0642 9.68896 11.25 9 11.25ZM13.5 18V19.5H4.5V18C4.5 15.5147 6.51472 13.5 9 13.5C11.4853 13.5 13.5 15.5147 13.5 18ZM11.25 7.5C11.25 8.74264 10.2426 9.75 9 9.75C7.75736 9.75 6.75 8.74264 6.75 7.5C6.75 6.25736 7.75736 5.25 9 5.25C10.2426 5.25 11.25 6.25736 11.25 7.5ZM15 5.25C13.7574 5.25 12.75 6.25736 12.75 7.5C12.75 8.74264 13.7574 9.75 15 9.75C16.2426 9.75 17.25 8.74264 17.25 7.5C17.25 6.25736 16.2426 5.25 15 5.25Z"/></svg>
							{$i18n.t('voice-profile-cloned')}
						{:else}
							<!-- Speaker 2, CC0: https://www.svgrepo.com/svg/506329/speaker-2 -->
							<svg class="block size-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 6C20.5 7.5 21 10 21 12C21 14 20.5 16.5 19 18M16 8.99998C16.5 9.49998 17 10.5 17 12C17 13.5 16.5 14.5 16 15M3 10.5V13.5C3 14.6046 3.5 15.5 5.5 16C7.5 16.5 9 21 12 21C14 21 14 3 12 3C9 3 7.5 7.5 5.5 8C3.5 8.5 3 9.39543 3 10.5Z"/></svg>
							{$i18n.t('voice-profile-default')}
						{/if}
					</span>
				{/if}
					<p role="status" class="max-w-60 break-words {phase === 'active' && profileOperation !== 'POST' ? 'text-[0.9375rem]' : 'text-sm'} text-gray-600 dark:text-gray-300"
					class:-translate-y-2={phase === 'connecting' || phase === 'ended'}>{$i18n.t(profileOperation === 'POST' ? 'Cloning voice...' : phase === 'active' && muted ? 'Muted.' : status)}</p>
			</div>
			{#if phase === 'active'}
				<div class="col-start-3 row-start-2 justify-self-end">
					{@render muteControl()}
				</div>
			{/if}
		</div>
	</div>
</Modal>
{/if}
