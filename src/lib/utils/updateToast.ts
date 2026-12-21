export function releaseExcerpt(notes: string) {
	const lines = notes.replace(/<!--[\s\S]*?-->/g, '').split(/\r?\n/)
		.map(line => line.trim()).filter(line => !/^#{1,6}\s|^!\[/.test(line))
		.map(line => line.replace(/<[^>]+>/g, '').replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
			.replace(/https?:\/\/\S+/g, '').replace(/^[-+*•\s]+/, '').replace(/[*~`]/g, '').trim());
	return lines.find(line => line.length > 3 && !line.endsWith(':'))?.slice(0, 240) ?? '';
}

import { interfaceNotificationsEnabled } from './toastPreferences';
type UpdateNotificationSettings =
	{ showUpdateToast?: boolean; enableInterfaceNotifications?: boolean } | null | undefined;

export const getUpdateToastSummary = (version: string) => {
	const targets = version
		.split(' • ')
		.map((target) => target.trim())
		.filter(Boolean);
	return { primary: targets[0] ?? '', additional: Math.max(0, targets.length - 1) };
};

export const updateNotificationsEnabled = (settings: UpdateNotificationSettings) =>
	interfaceNotificationsEnabled(settings) && settings?.showUpdateToast !== false;

// Keep pending updates separate from notification visibility and manual dismissal.
export const createUpdateToastManager = () => {
	let enabled = true;
	let dismissed = false;
	let pendingVersion = '';

	return {
		setSettings(settings: UpdateNotificationSettings) {
			const nextEnabled = updateNotificationsEnabled(settings);
			if (nextEnabled && !enabled) dismissed = false;
			enabled = nextEnabled;
		},
		setVersion(version: string) {
			pendingVersion = version;
		},
		dismiss() {
			dismissed = true;
		},
		visibleVersion(contextVisible: boolean) {
			return enabled && !dismissed && contextVisible ? pendingVersion : '';
		}
	};
};
