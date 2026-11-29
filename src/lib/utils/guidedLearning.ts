// Kept only to recognize responses saved by the previous standalone tutor.
export const legacyLearningId = 'neve-learning/omniedu-pro-9b';

export const normalizeLearningRequestFeatures = (features: Record<string, any>) =>
	features.guided_learning === true ? { ...features, file_generation: false } : features;
