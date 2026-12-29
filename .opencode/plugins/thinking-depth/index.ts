// spec 020: 思考の上限（reasoning_budget_tokens）を、LLMの呼び出しごとに決める。
// モデル名に #auto が付いた会話だけで働く。ほかの会話は何も変えない。使い方は qwen4-runbook.md。
// 深さの指定（reasoning_effort）は会話の先頭に入るので、途中では変えない。
import { appendFileSync, mkdirSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, join } from "node:path"

const DEEP = 12272 // カードの最初と、失敗の直後
const NORMAL = 4096
const STUCK = 2048 // 上限まで考えてもファイルを変えない状態が STUCK_AFTER 回続いたとき
const STUCK_AFTER = 2
const WRITERS = ["edit", "write", "patch", "apply_patch"]

type State = { budget: number; reason: string; capped: number }

// 最後の返答のあとに届いた道具の結果。最後が道具の結果でなければ空
function latestResults(messages: any[]) {
  const results: any[] = []
  for (let i = messages.length - 1; i >= 0 && messages[i].role === "tool"; i--)
    results.push(...messages[i].content.filter((part: any) => part.type === "tool-result"))
  return results
}

// context-mode は失敗しても普通の結果として返すので、本文の先頭で見分ける
const CTX_FAILED = /^(exit [1-9]\d*( ·| \(command \d+\)|\s*$)|Timed out after |Killed by signal |Invalid argument)/

function failed(part: any) {
  if (part.result?.type?.startsWith("error")) return true
  const value = part.result?.value
  const texts = (Array.isArray(value) ? value.map((item: any) => item.text ?? "") : [String(value ?? "")]) as string[]
  // 終了コード1で出力なしは、grep で一致がないときなど。失敗とは数えない
  if (/(^|_)ctx_(execute|batch)$/.test(part.name)) {
    const first = texts.join("\n").trimStart().split("\n")[0]
    return CTX_FAILED.test(first) && !/^exit 1 · 0 B/.test(first)
  }
  if (part.name !== "shell") return false
  // OpenCode は失敗したコマンドの結果の最後に "Exit code: N" を付ける
  const code = /(^|\n)Exit code: ([1-9]\d*)\s*$/.exec(texts.at(-1) ?? "")?.[2]
  return code !== undefined && !(code === "1" && texts[0] === "(no output)")
}

function decide(messages: any[], capped: number): State {
  const results = latestResults(messages)
  if (results.length === 0) return { budget: DEEP, reason: "start", capped: 0 }
  if (results.some((part) => WRITERS.includes(part.name) && !failed(part))) capped = 0
  if (capped >= STUCK_AFTER) return { budget: STUCK, reason: "stuck", capped }
  if (results.some(failed)) return { budget: DEEP, reason: "failure", capped }
  return { budget: NORMAL, reason: "normal", capped }
}

export default {
  id: "thinking-depth",
  async setup(ctx: any) {
    const log = ctx.options?.log ?? join(homedir(), "qwen4-logs", "thinking-depth.jsonl")
    const states = new Map<string, State>()

    await ctx.session.hook("context", (event: any) => {
      if (event.model.variant !== "auto") return
      const state = decide(event.messages, states.get(event.sessionID)?.capped ?? 0)
      states.set(event.sessionID, state)
      event.options.reasoning_budget_tokens = state.budget
    })

    // 返答はそのまま流し、長さだけを数える
    await ctx.session.hook("http.response", (event: any) => {
      const state = states.get(event.sessionID)
      if (event.kind !== "primary" || event.model.variant !== "auto" || !state || !event.response.body) return
      const begin = Date.now()
      const decoder = new TextDecoder()
      let rest = ""
      let thinking = 0
      let usage: any
      const read = (line: string) => {
        // OpenCode はこの行で読み終えるので、流れの終わりは待たずに数える
        if (line.trim() === "data: [DONE]") return finish()
        if (!line.startsWith("data: {")) return
        try {
          const chunk = JSON.parse(line.slice(6))
          const delta = chunk.choices?.[0]?.delta
          thinking += (delta?.reasoning_content ?? delta?.reasoning ?? "").length
          usage = chunk.usage ?? usage
        } catch {} // 計測の失敗で会話を止めない
      }
      const finish = () => {
        // 思考のトークン数が届かないサーバーでは、思考がある返答全体の長さで代える
        const tokens =
          usage?.completion_tokens_details?.reasoning_tokens ?? (thinking > 0 ? usage?.completion_tokens : 0) ?? 0
        const capped = tokens >= state.budget * 0.98
        state.capped = capped ? state.capped + 1 : 0
        const row = {
          time: new Date().toISOString(), session: event.sessionID, reason: state.reason, budget: state.budget,
          capped, thinking_chars: thinking, thinking_tokens: usage?.completion_tokens_details?.reasoning_tokens ?? null,
          output_tokens: usage?.completion_tokens ?? null, seconds: (Date.now() - begin) / 1000,
        }
        try {
          mkdirSync(dirname(log), { recursive: true })
          appendFileSync(log, JSON.stringify(row) + "\n")
        } catch {} // 記録できなくても会話は続ける
      }
      const counter = new TransformStream<Uint8Array, Uint8Array>({
        transform(bytes, controller) {
          const lines = (rest + decoder.decode(bytes, { stream: true })).split("\n")
          rest = lines.pop() ?? ""
          lines.forEach(read)
          controller.enqueue(bytes)
        },
      })
      const { status, statusText, headers } = event.response
      event.response = new Response(event.response.body.pipeThrough(counter), { status, statusText, headers })
    })
  },
}
