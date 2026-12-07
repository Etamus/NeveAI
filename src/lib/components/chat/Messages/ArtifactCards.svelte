<script lang="ts">
	import { messageArtifacts, artifactDisplayName, artifactFormat } from '$lib/utils/artifactResults';
	import { downloadArtifact, openArtifactPreview } from '$lib/utils/artifactPreview';
	import CodeBracket from '$lib/components/icons/CodeBracket.svelte';
	import { explicitEditFilename, previewEditTarget, stageArtifactCard } from '$lib/utils/artifactEditRequest';
	import GeneratedResultCard from '$lib/components/common/GeneratedResultCard.svelte';
	export let message: any;
	export let history: any;
	$: artifacts = message.done && !message.error ? messageArtifacts(history, message) : [];
</script>

{#if artifacts.length}
	<div class="mt-3 mb-5 flex w-full flex-col gap-2" data-artifact-results>
		{#each artifacts as artifact (artifact.id)}
			<GeneratedResultCard artifact={true} name={artifactDisplayName(artifact)} format={artifactFormat(artifact)} open={() => openArtifactPreview(artifact, history)} download={() => downloadArtifact(artifact)}
				editId={artifact.id} editTarget={explicitEditFilename(previewEditTarget(artifact, message.id).name) ? () => stageArtifactCard({messageId:message.id, artifactId:artifact.id}) : undefined}>
				<CodeBracket className="size-4.5" />
			</GeneratedResultCard>
		{/each}
	</div>
{/if}
