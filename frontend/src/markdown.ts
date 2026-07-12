import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js'

// 配置 markdown-it：开启换行、链接识别，代码块用 highlight.js 高亮
const md = new MarkdownIt({
  linkify: true,
  breaks: true,
  highlight(code: string, lang: string): string {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return hljs.highlight(code, { language: lang }).value
      } catch {
        /* 忽略高亮失败，走默认转义 */
      }
    }
    return md.utils.escapeHtml(code)
  },
})

export function renderMarkdown(text: string): string {
  return md.render(text)
}
