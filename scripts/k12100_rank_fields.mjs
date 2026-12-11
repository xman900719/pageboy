





const OWN_RANK_KEY_RE =
  /^(classrank|graderank|schoolrank|regionrank|examrank|classstudentnum|gradestudentnum|schoolstudentnum|regionstudentnum|examnum|actualexamnum|classrankrate|graderankrate|schoolrankrate|regionrankrate|examrankrate)$/i

export function extractOwnRankFields(value, depth = 0, out = {}) {
  if (depth > 4 || !value || typeof value !== 'object' || Array.isArray(value)) return out
  for (const [key, raw] of Object.entries(value)) {
    if (OWN_RANK_KEY_RE.test(String(key).trim()) && (typeof raw === 'string' || typeof raw === 'number')) {
      if (out[`${key}__conflict`]) continue
      const previous = out[key]
      if (previous === undefined || String(previous) === String(raw)) {
        out[key] = raw
      } else {
        out[`${key}__conflict`] = true
        delete out[key]
      }
    }
  }
  for (const nested of Object.values(value)) {
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      extractOwnRankFields(nested, depth + 1, out)
    }
  }
  return out
}

export function withoutRankConflicts(fields) {
  const clean = { ...fields }
  for (const key of Object.keys(clean)) {
    if (key.endsWith('__conflict')) {
      delete clean[key.slice(0, -'__conflict'.length)]
      delete clean[key]
    }
  }
  return clean
}


const EXAM_IDENTITY_KEY_RE =
  /^(schoolname|school_name|gradename|grade|examtypename|examtype|academicyear|academic_year|termname|term|seriestitle|series_title|examid)$/i





export function extractExamIdentityFields(value, depth = 0, out = {}) {
  if (depth > 4 || !value || typeof value !== 'object' || Array.isArray(value)) return out
  for (const [key, raw] of Object.entries(value)) {
    if (EXAM_IDENTITY_KEY_RE.test(String(key).trim()) && (typeof raw === 'string' || typeof raw === 'number')) {
      if (out[`${key}__conflict`]) continue
      const previous = out[key]
      if (previous === undefined || String(previous) === String(raw)) {
        out[key] = raw
      } else {
        out[`${key}__conflict`] = true
        delete out[key]
      }
    }
  }
  for (const nested of Object.values(value)) {
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      extractExamIdentityFields(nested, depth + 1, out)
    }
  }
  return out
}

export function withoutIdentityConflicts(fields) {
  const clean = { ...fields }
  for (const key of Object.keys(clean)) {
    if (key.endsWith('__conflict')) {
      delete clean[key]
      delete clean[key.slice(0, -'__conflict'.length)]
    }
  }
  return clean
}

const STUDENT_REF_KEY_RE =
  /^(student_?id|stud_?id|student_?code|stud_?code|student_?no|stud_?no|stucode|stuno)$/i





export function extractStudentIdentityRefs(value, depth = 0, out = new Set()) {
  if (depth > 4 || !value || typeof value !== 'object' || Array.isArray(value)) return out
  for (const [key, raw] of Object.entries(value)) {
    if (STUDENT_REF_KEY_RE.test(String(key).trim())) {
      const text = String(raw ?? '').trim()
      if (text) out.add(text)
    }
  }
  for (const nested of Object.values(value)) {
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      extractStudentIdentityRefs(nested, depth + 1, out)
    }
  }
  return out
}
