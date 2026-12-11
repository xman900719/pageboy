export type Subject = 'math' | 'chinese' | 'english' | 'physics'

export type LearningSubject = Subject | 'ethics'
export type SchoolSubject = LearningSubject

export type SchoolArchiveSubject = SchoolSubject | 'all'
export type Kind = 'single_choice' | 'short_answer' | 'subjective'
export type Purpose = 'training' | 'evaluation'
export type GapType = 'INSUFFICIENT_EVIDENCE' | 'KNOWLEDGE_GAP' | 'NO_CONFIRMED_GAP'

export const SUBJECTS: Subject[] = ['math', 'chinese', 'english', 'physics']
export const SUBJECT_LABELS: Record<Subject, string> = { math: '数学', chinese: '语文', english: '英语', physics: '物理' }
export const SCHOOL_SUBJECTS: SchoolSubject[] = ['math', 'chinese', 'english', 'physics', 'ethics']
export const SCHOOL_SUBJECT_LABELS: Record<SchoolSubject, string> = {
  ...SUBJECT_LABELS,
  ethics: '道法',
}
