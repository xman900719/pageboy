







import { defineComponent, h, computed } from 'vue'
import katex from 'katex'
import 'katex/dist/katex.min.css'


export type RichSegment =
  | { type: 'text'; value: string }
  | { type: 'math'; value: string; display: boolean }




export function splitMathSegments(text: string): RichSegment[] {

  if ((text.match(/\$/g)?.length ?? 0) % 2 !== 0) {
    return text === '' ? [] : [{ type: 'text', value: text }]
  }

  const segments: RichSegment[] = []
  let buffer = ''
  let i = 0
  while (i < text.length) {
    if (text[i] === '$') {
      const display = text[i + 1] === '$'
      const openLength = display ? 2 : 1
      const close = text.indexOf(display ? '$$' : '$', i + openLength)
      const latex = close === -1 ? '' : text.slice(i + openLength, close)
      if (latex !== '') {
        if (buffer !== '') {
          segments.push({ type: 'text', value: buffer })
          buffer = ''
        }
        segments.push({ type: 'math', value: latex, display })
        i = close + openLength
        continue
      }
    }
    buffer += text[i]
    i += 1
  }
  if (buffer !== '') segments.push({ type: 'text', value: buffer })
  return segments
}




export const RichText = defineComponent({
  name: 'RichText',
  props: {
    text: {
      type: String,
      required: true,
    },
  },
  setup(props) {
    const segments = computed(() => splitMathSegments(props.text))

    return () => {
      const segs = segments.value

      if (segs.length === 1 && segs[0].type === 'text') {
        return segs[0].value
      }
      return segs.map((segment, index) => {
        if (segment.type === 'text') {
          return h('span', { key: index, class: 'rt-text' }, segment.value)
        }
        return h('span', {
          key: index,
          class: segment.display ? 'rt-math rt-math-display' : 'rt-math rt-math-inline',

          innerHTML: katex.renderToString(segment.value, {
            throwOnError: false,
            displayMode: segment.display,
          }),
        })
      })
    }
  },
})
