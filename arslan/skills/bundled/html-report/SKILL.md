---
name: html-report
description: HTML report — only when the user asks for a report, page or document; reports, briefs, audits and other HTML pages come out as one compact single-file page (a short style block, a title, a table per finding). The default for every report or HTML page; the designed style (designed-html-report) only when the user asks for it.
version: 0.1.1
authors:
  - Arslan
---

## Trigger

Activate only when the user explicitly asks for a report, a page or a document — "make me an HTML report of …", a brief, an audit, a comparison, a write-up to save, forward or print — in chat or as a file. This template is the default style; don't ask the user about style.

**How to output it in chat:** the whole reply is the HTML document itself. It starts with `<!DOCTYPE html>` and ends with `</html>`, with no text before it and no ```html code fence around it: the client shows a preview / copy / download card only when the whole message starts with `<!DOCTYPE html>`. When the task says to save a file, write the document to that file instead, and keep the reply short.

Everyday questions, short replies and chat stay plain text — do not over-trigger. Asking for an analysis or an explanation is not asking for a report: "analyze this log", "explain this screenshot", "explain in detail what this says" — answer in the chat, however long, unless the user asks for a report, page or document.

## Decision Rules

Who decides the style (first match wins):

1. **A project design spec:** a `design.md` or `*-design.md` in the task's material or the knowledge base. Follow it completely.
2. **The user asked for a designed or styled page** in this conversation ("make it a designed report", "use the full design", "做成精美版"): read `designed-html-report` and follow it, even when they have a report skill of their own.
3. **A report skill of the user's own** that is their template for reports or HTML pages in general: follow it instead of this one. A skill for one kind of report (a weekly report, an invoice) is used for that kind only.
4. **Memory says they prefer designed reports:** read `designed-html-report` and follow it.
5. **Otherwise:** this skill's compact template, below.

## Rules

- **Honest data:** every number comes from the conversation or a tool result; never invent one. Write "unknown / to be confirmed", in the report's language, when something isn't known.
- **One file, nothing external:** no CDN scripts, web fonts or remote images; the system font stack. It opens complete from disk and prints cleanly.
- **The user's language** for the content, and `<html lang>` to match.
- **Compact:** one short style block, then the content. A table per finding, a sentence where a number needs one. No navigation bar, cover block, stat panel, cards, charts or checklists unless the content can't be read without them.

## Template (fill it; {{...}} are placeholders; add or remove sections to fit the content)

```html
<!DOCTYPE html>
<html lang="{{LANG}}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{TITLE}}</title><style>
body{font:15px/1.6 -apple-system,'PingFang SC','Noto Sans SC',sans-serif;max-width:760px;margin:32px auto;padding:0 16px;color:#1a1a1a}
h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 8px}p{margin:6px 0}.note{color:#666;font-size:13px}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #ddd}
th{background:#f4f4f4}.n{text-align:right;white-space:nowrap}
@media (prefers-color-scheme:dark){body{background:#161616;color:#e8e8e8}th{background:#262626}th,td{border-color:#333}.note{color:#999}}
</style></head><body>
<h1>{{TITLE}}</h1>
<p class="note">{{One line: scope, how it was made, the total}}</p>
<h2>{{Finding}}</h2>
<table><tr><th>{{Column}}</th><th class="n">{{Number column}}</th></tr>
<tr><td>{{…}}</td><td class="n">{{…}}</td></tr></table>
<p>{{One sentence that says what the table means, when it needs one}}</p>
</body></html>
```
