<script lang="ts">
	import { getContext, onMount } from 'svelte';

	import { toast } from 'svelte-sonner';
	import { FingerprintPattern } from '@lucide/svelte';

	import type { I18nStore } from '$lib/i18n';
	import Modal from '$lib/components/common/Modal.svelte';

	import Tooltip from '$lib/components/common/Tooltip.svelte';

	import HaruOrb from './HaruOrb.svelte';
	import captureModule from '$lib/workers/haruCapture.js?url';

	export let show = true;
	const i18n = getContext<I18nStore>('i18n');
	let phase: 'connecting' | 'active' | 'ended' | 'error' = 'connecting';
	let status = 'Preparing Neve...';
	const roundControlClass = 'voice-button grid shrink-0 place-items-center rounded-full bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-white/10 dark:text-gray-200 dark:hover:bg-white/15';
	let elapsed = 0;
	const formatTime = (s: number) => [Math.floor(s/60), s%60].map(n=>String(n).padStart(2,'0')).join(':');
	let micLevels = [0,0,0,0,0];
	let outputLevel = 0;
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
		elapsed = 0;
		heardSeconds = 0;
		socket.send(JSON.stringify({
			sample_rate: audio.sampleRate, language: $i18n.language?.toLowerCase().startsWith('en') ? 'en' : 'pt'
		}));
	}

	function releaseGraph() {
		clearTimeout(captureWatchdog);
		recoverCapture = undefined;
		micLevels = [0,0,0,0,0];
		cancelAnimationFrame(waveformFrame);
		waveformFrame = 0;
		outputLevel = 0;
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
			outputLevel = 0;
			return;
		}
		if (now - lastPaint >= 30) {
			lastPaint = now;
			outputMeter.getFloatTimeDomainData(outputSamples);
			let energy = 0;
			for (const sample of outputSamples) energy += sample * sample;
			outputLevel = Math.min(1, 6 * Math.sqrt(energy / outputSamples.length));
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
			elapsed = Math.floor(sentSeconds);
			if (!muted) {
				// Each column is one capture interval, so syllables travel across the meter.
				const pcm = new Int16Array(frame);
				let energy = 0;
				for (let i = 0; i < pcm.length; i += 4) energy += (pcm[i] / 32768) ** 2;
				const rms = Math.sqrt(energy / Math.max(1, Math.ceil(pcm.length / 4)));
				const db = 20 * Math.log10(Math.max(.00001, rms));
				const amplitude = Math.min(1, Math.max(0, (db + 50) / 36));
				micLevels = [...micLevels.slice(1), amplitude];
			}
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
					status = 'Go ahead';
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
		if (muted) micLevels = [0,0,0,0,0];
		worklet?.port.postMessage(muted);
	}

	onMount(() => {
		void start();
		return () => { disposed = true; profileRequest.abort(); cleanup(true); };
	});
</script>


{#snippet endControl()}
	<Tooltip content={$i18n.t('End voice mode')}>
		<button type="button" aria-label={$i18n.t('End voice mode')}
			class="voice-button grid shrink-0 place-items-center rounded-full bg-red-500/10 text-red-500 hover:bg-red-500/20"
			on:click={() => show = false}>
			<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
				stroke-width="1.9" stroke-linecap="round" aria-hidden="true">
				<path d="m4 4 16 16M20 4 4 20" />
			</svg>
		</button>
	</Tooltip>
{/snippet}

{#snippet muteControl()}
	<Tooltip content={$i18n.t(muted ? 'Unmute microphone' : 'Mute microphone')}>
		<button type="button" aria-label={$i18n.t(muted ? 'Unmute microphone' : 'Mute microphone')}
			aria-pressed={muted} class={roundControlClass} on:click={toggleMute}>
			<svg class="size-[1.35rem]" viewBox="2 1 20 22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
				<rect x="9" y="3" width="6" height="12" rx="3" />
				<path d="M5 11v1a7 7 0 0 0 14 0v-1M12 19v3" />
				{#if muted}<path d="M3 3l18 18" />{/if}
			</svg>
		</button>
	</Tooltip>
{/snippet}

{#if microphoneReady}
<Modal bind:show size="w-[35rem]" className="bg-white dark:bg-gray-900 rounded-xl border-black/[0.08]! dark:border-white/[0.075]!" animated={false}>
	<section class="call" aria-label={$i18n.t('Voice mode')}>
		<header class="call-header" class:invisible={phase !== 'active' || !!profileOperation}>
			<span class="timer bg-black/5 text-gray-700 dark:bg-white/5 dark:text-gray-200" role="timer">{formatTime(elapsed)} / 15:00</span>
			<div class="profile text-gray-500 dark:text-gray-400">
				<span class="inline-flex items-center gap-1.5">{#if customVoice}
							<!-- People by Giovana, CC BY: https://www.svgrepo.com/svg/521200/people -->
							<svg class="block size-4 shrink-0" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path fill-rule="evenodd" d="M3 18C3 15.3945 4.66081 13.1768 6.98156 12.348C7.61232 12.1227 8.29183 12 9 12C9.70817 12 10.3877 12.1227 11.0184 12.348C11.3611 12.4703 11.6893 12.623 12 12.8027C12.3107 12.623 12.6389 12.4703 12.9816 12.348C13.6123 12.1227 14.2918 12 15 12C15.7082 12 16.3877 12.1227 17.0184 12.348C19.3392 13.1768 21 15.3945 21 18V21H15.75V19.5H19.5V18C19.5 15.5147 17.4853 13.5 15 13.5C14.4029 13.5 13.833 13.6163 13.3116 13.8275C14.3568 14.9073 15 16.3785 15 18V21H3V18ZM9 11.25C8.31104 11.25 7.66548 11.0642 7.11068 10.74C5.9977 10.0896 5.25 8.88211 5.25 7.5C5.25 5.42893 6.92893 3.75 9 3.75C10.2267 3.75 11.3158 4.33901 12 5.24963C12.6842 4.33901 13.7733 3.75 15 3.75C17.0711 3.75 18.75 5.42893 18.75 7.5C18.75 8.88211 18.0023 10.0896 16.8893 10.74C16.3345 11.0642 15.689 11.25 15 11.25C14.311 11.25 13.6655 11.0642 13.1107 10.74C12.6776 10.4869 12.2999 10.1495 12 9.75036C11.7001 10.1496 11.3224 10.4869 10.8893 10.74C10.3345 11.0642 9.68896 11.25 9 11.25ZM13.5 18V19.5H4.5V18C4.5 15.5147 6.51472 13.5 9 13.5C11.4853 13.5 13.5 15.5147 13.5 18ZM11.25 7.5C11.25 8.74264 10.2426 9.75 9 9.75C7.75736 9.75 6.75 8.74264 6.75 7.5C6.75 6.25736 7.75736 5.25 9 5.25C10.2426 5.25 11.25 6.25736 11.25 7.5ZM15 5.25C13.7574 5.25 12.75 6.25736 12.75 7.5C12.75 8.74264 13.7574 9.75 15 9.75C16.2426 9.75 17.25 8.74264 17.25 7.5C17.25 6.25736 16.2426 5.25 15 5.25Z"/></svg>
							{$i18n.t('voice-profile-cloned')}
						{:else}
							<!-- Speaker 2, CC0: https://www.svgrepo.com/svg/506329/speaker-2 -->
							<svg class="block size-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 6C20.5 7.5 21 10 21 12C21 14 20.5 16.5 19 18M16 8.99998C16.5 9.49998 17 10.5 17 12C17 13.5 16.5 14.5 16 15M3 10.5V13.5C3 14.6046 3.5 15.5 5.5 16C7.5 16.5 9 21 12 21C14 21 14 3 12 3C9 3 7.5 7.5 5.5 8C3.5 8.5 3 9.39543 3 10.5Z"/></svg>
							{$i18n.t('voice-profile-default')}
						{/if}</span>
			</div>
		</header>
		<div class="orb-stage"><HaruOrb level={outputLevel} /></div>
		<footer class="controls">
			<div class="actions">
				{@render endControl()}
				<input bind:this={importInput} type="file" accept=".wav,.mp3,.flac,.ogg" hidden
					on:change={event => { const f=event.currentTarget.files?.[0]; if (f) void changeVoice('POST', f); }} />
				{#if phase !== 'connecting' && !profileOperation}
					<Tooltip content={$i18n.t(customVoice ? 'Reset voice' : 'Clone voice')}>
						<button type="button" aria-label={$i18n.t(customVoice ? 'Reset voice' : 'Clone voice')} class={roundControlClass}
							on:click={() => customVoice ? changeVoice('DELETE') : importInput.click()}>
							{#if customVoice}
								<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
									<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M9 11v5M12 9v9M15 11v5"/>
								</svg>
							{:else}
								<FingerprintPattern class="size-5" aria-hidden="true" />
							{/if}
						</button>
					</Tooltip>
				{/if}
			</div>
			<div class="feedback" class:preparing={phase === 'connecting'}>
				<div class="dots" class:connecting={phase === 'connecting'} aria-hidden="true">
					{#each micLevels as level, i}<i style:--i={i} style:--mic={level}></i>{/each}
				</div>
				<p role="status">{$i18n.t(profileOperation === 'POST' ? 'Cloning voice...' : phase === 'active' && muted ? 'Muted.' : status)}</p>
			</div>
			<div class="mic">{#if phase === 'connecting' || phase === 'active'}{@render muteControl()}{/if}</div>
		</footer>
		{#if profileNotice}<p role="alert" class="notice text-red-500">{$i18n.t(profileNotice)}</p>{/if}
	</section>
</Modal>
{/if}

<style>
	.call { position:relative; height:min(30rem,calc(100dvh - 2rem)); border-radius:inherit; overflow:hidden;
		display:grid; grid-template-rows:auto minmax(0,1fr) auto; }
	.call-header { display:grid; justify-items:center; align-content:start; gap:.35rem; padding-top:.85rem; }
	.timer { padding:.35rem .72rem; border-radius:99px; font-size:.875rem; font-variant-numeric:tabular-nums; }
	.profile { position:relative; top:3px; display:flex; align-items:center; height:1.5rem; font-size:.8125rem; }
	.orb-stage { grid-row:2; min-height:0; pointer-events:none; display:flex; align-items:center; justify-content:center; padding-bottom:34px; }
	.controls { --button-inset:13px; grid-row:3; display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.2fr) minmax(0,1fr); align-items:end;
		padding:0 1.35rem 1.1rem; gap:.5rem; }
	.actions,.mic { display:flex; align-items:center; gap:.45rem; position:relative; bottom:var(--button-inset); }
	.actions { inset-inline-start:var(--button-inset); }
	.mic { inset-inline-end:var(--button-inset); justify-content:flex-end; }
	.call :global(.voice-button) { width:3.45rem; height:3.45rem; border:.13rem solid transparent; background-clip:padding-box; }
	.call :global(.voice-button svg) { transform:scale(.92); }
	.feedback { color:inherit; display:grid; align-content:end; justify-items:center; gap:.28rem; min-height:2.6rem; text-align:center; transform:translateY(-20px); }
	.feedback p { font-size:.875rem; opacity:.75; line-height:1.3; overflow-wrap:anywhere; }
	.dots { display:flex; height:1.3rem; align-items:center; gap:3px; }
	.dots i { width:4px; height:calc(4px + var(--mic)*16px); background:currentColor; border-radius:2px; transition:height 65ms ease-out; }
	.connecting i { animation:connect 1.15s ease-in-out infinite; animation-delay:calc(var(--i)*.14s); }
	@keyframes connect { 0%,72%,100% {opacity:.22} 30% {opacity:1} }
	.notice { position:absolute; bottom:5.5rem; inset-inline:5%; text-align:center; font-size:.8125rem; }
	@media(max-width:540px) {
		.controls { padding:0 .8rem 1rem; grid-template-columns:minmax(0,1fr) auto minmax(0,1fr); gap:.25rem; }
		.actions { gap:.25rem; } .call :global(.voice-button) { width:2.4rem;height:2.4rem; }
		.feedback { justify-self:center; }
		.feedback.preparing p { width:max-content; max-width:65vw; }
	}
	@media(prefers-reduced-motion:reduce) { .connecting i { animation:none; opacity:.6; } }
	@media(max-width:350px) { .controls { --button-inset:8px; padding-inline:.35rem; } .actions { gap:.15rem; } }
</style>
