export type LearningView = 'overview' | 'changes' | 'lessons' | 'model';
export const LEARNING_VIEWS: { value: LearningView; label: string }[] = [
  { value: 'overview', label: 'Overview' },
  { value: 'changes', label: 'Changes' },
  { value: 'lessons', label: 'Lessons' },
  { value: 'model', label: 'Personal model' },
];
