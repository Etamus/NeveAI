import {
	artifactCode,
	artifactSelection,
	artifactContents,
	showArtifacts,
	showControls,
	showEmbeds
} from '$lib/stores';
import {
	getConversationArtifacts,
	extractArtifactResults,
	messageArtifacts,
	artifactOwnerId, ownsGeneratedPreview,
	type ArtifactResult
} from './artifactResults';
import { downloadChatFile } from '$lib/utils/chatFileSave';
import { exportArtifact } from './artifacts/export';
import { isProjectAgentTurn } from './chatIntegration';
import { get } from 'svelte/store';

export function openArtifactPreview(artifact: ArtifactResult, history: any) {
	const message = history?.messages?.[artifactOwnerId(artifact)];
	if (message?.role !== 'assistant' || isProjectAgentTurn(history.messages[message.parentId], message)) return;
	if (artifact.generatedFile && !ownsGeneratedPreview(message, artifact)) return;
	const entries = getConversationArtifacts(history, get(artifactContents) ?? []).filter(item => !artifact.generatedFile || item.id !== artifact.id);
	if (!entries.some((entry) => entry.id === artifact.id)) entries.push(artifact);
	artifactSelection.set(artifact.id);
	artifactContents.set(entries);
	artifactCode.set(artifact.content);
	showEmbeds.set(false);
	showControls.set(true);
	showArtifacts.set(true);
}

export function previewArtifactCode(code: string, messageId: string, history: any, language = 'html') {
	const message = history?.messages?.[messageId];
	if (message?.role !== 'assistant' || isProjectAgentTurn(history.messages[message.parentId], message)) return;
	const entries = messageArtifacts(history, message);
	const existing = entries.find(entry => entry.content.includes(code) || entry.rawHtml?.includes(code) ||
		entry.files?.some(file => file.content.includes(code)));
	const type = /^\s*<svg\b/i.test(code) ? 'svg' : language;
	const artifact =
		existing ?? extractArtifactResults(`\`\`\`${type}\n${code}\n\`\`\``, messageId)[0];
	if (artifact) {
		openArtifactPreview(artifact, history);
		artifactCode.set(code);
	}
}

export function downloadArtifact(artifact: ArtifactResult) {
	return downloadChatFile(artifact.filename, async () => {
		const content = artifact.generatedFile ? artifact.generatedFile.path
			? artifact.files?.find(file => file.path === artifact.generatedFile.path)?.content ?? artifact.content
			: artifact.content : artifact.type === 'svg' ? artifact.content : await exportArtifact(artifact);
		return new Blob([content], {type: artifact.generatedFile?.mime ?? (artifact.type === 'svg' ? 'image/svg+xml;charset=utf-8' : 'text/html;charset=utf-8')});
	});
}
