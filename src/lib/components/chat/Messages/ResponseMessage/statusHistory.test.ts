import { render } from 'svelte/server';
import { readable } from 'svelte/store';
import { expect, it } from 'vitest';
import StatusHistory from './StatusHistory.svelte';

it.each(['artifact_edit', 'project_agent'])('renders %s only in the read-only steps group', action => {
	const { body } = render(StatusHistory, {
		context: new Map([['i18n', readable({ t: (key: string) => key })]]),
		props: { statusHistory: [
			{ action: 'file_generation', description: 'Preparing attachment', done: true },
			{ action, step: 1, description: 'Checking source', done: true }
		] }
	});
	expect(body).toContain('role="group" aria-label="Steps"');
	expect(body.match(/Checking source/g)).toHaveLength(1);
	expect(body).toContain('Preparing attachment');
	expect(body).not.toContain('aria-label="Terminal"');
	expect(body).not.toContain('Toggle status history');
});
