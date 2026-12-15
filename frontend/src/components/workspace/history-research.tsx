"use client";

import { ArrowUpIcon, ExternalLinkIcon, PlusIcon } from "lucide-react";
import { nanoid } from "nanoid";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { MessageResponse } from "@/components/ai-elements/message";
import { Button } from "@/components/ui/button";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { Textarea } from "@/components/ui/textarea";

const modes = {
  evidence: {
    label: "循证问答",
    example: "《民国财政史》中，北洋政府有哪些主要财政收入来源？",
  },
  comparison: {
    label: "财政比较",
    example: "比较北洋政府两个年度的财政收入，说明时间、币制和统计口径。",
  },
  research: {
    label: "专题研究",
    example: "结合两份以上史料，梳理民国时期盐税制度的变化。",
  },
} as const;

type Mode = keyof typeof modes;
type Citation = { id: string; title: string; url: string };
type Turn = {
  id: string;
  question: string;
  answer: string;
  citations: Citation[];
};
type ChatEvent =
  | { type: "session"; session: string }
  | { type: "answer"; text: string; append: boolean; reset?: boolean }
  | { type: "references"; citations: Citation[] }
  | { type: "tool"; label: string }
  | { type: "error"; message: string }
  | { type: "done" };

async function* readChatEvents(body: ReadableStream<Uint8Array>) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true });
      let separator = buffer.indexOf("\n\n");
      while (separator !== -1) {
        const frame = buffer.slice(0, separator);
        buffer = buffer.slice(separator + 2);
        if (frame.startsWith("data: ")) {
          yield JSON.parse(frame.slice(6)) as ChatEvent;
        }
        separator = buffer.indexOf("\n\n");
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

function withCitations(answer: string, citations: Citation[]) {
  const byId = new Map(citations.map((citation) => [citation.id, citation]));
  return answer.replace(/\[\[([a-z]\d+)\]\]/g, (marker: string, id: string) => {
    const cited = byId.get(id);
    return cited ? `[${id}](<${cited.url}>)` : marker;
  });
}

export function HistoryResearch() {
  const [mode, setMode] = useState<Mode>("evidence");
  const [prompt, setPrompt] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const session = useRef<string>(undefined);
  const request = useRef<AbortController>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const followAnswer = useRef(true);

  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (followAnswer.current) bottom.current?.scrollIntoView({ block: "end" });
  }, [turns, status]);

  function newSession() {
    session.current = undefined;
    setTurns([]);
    setPrompt("");
    setError("");
    input.current?.focus();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = prompt.trim();
    if (!message || request.current) return;

    const controller = new AbortController();
    request.current = controller;
    const turnId = nanoid();
    followAnswer.current = true;
    setTurns((current) => [
      ...current,
      { id: turnId, question: message, answer: "", citations: [] },
    ]);
    setPrompt("");
    setError("");
    setBusy(true);
    setStatus("正在连接 Nexent…");

    function updateTurn(update: (turn: Turn) => Turn) {
      setTurns((current) =>
        current.map((turn) => (turn.id === turnId ? update(turn) : turn)),
      );
    }

    try {
      const response = await fetch("/api/history-research", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode, message, session: session.current }),
        signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        const payload = (await response.json().catch(() => null)) as {
          detail?: string;
        } | null;
        throw new Error(payload?.detail ?? "暂时无法获得回复，请重试。");
      }

      let done = false;
      for await (const chunk of readChatEvents(response.body)) {
        switch (chunk.type) {
          case "session":
            session.current = chunk.session;
            setStatus("正在处理问题…");
            break;
          case "answer":
            updateTurn((turn) => ({
              ...turn,
              answer: chunk.append
                ? turn.answer + chunk.text
                : chunk.text || (chunk.reset ? "" : turn.answer),
            }));
            setStatus("正在生成回答…");
            break;
          case "references":
            updateTurn((turn) => ({
              ...turn,
              citations: Array.from(
                new Map(
                  [...turn.citations, ...chunk.citations].map((citation) => [
                    citation.id,
                    citation,
                  ]),
                ).values(),
              ),
            }));
            break;
          case "tool":
            setStatus(chunk.label + "…");
            break;
          case "error":
            throw new Error(chunk.message);
          case "done":
            done = true;
            break;
        }
      }
      if (!done) throw new Error("回复连接中断，请重试。");
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(
          cause instanceof Error ? cause.message : "研究请求失败，请重试。",
        );
        setPrompt(message);
      }
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) {
        setBusy(false);
        setStatus("");
      }
    }
  }

  return (
    <section
      className="flex h-dvh min-h-0 min-w-0 flex-col"
      aria-labelledby="history-research-title"
    >
      <header className="border-border mx-auto flex w-full max-w-4xl items-center justify-between gap-3 border-b px-4 py-4 sm:px-8 sm:py-6">
        <div className="flex min-w-0 items-center gap-2">
          <SidebarTrigger className="md:hidden" />
          <h1
            id="history-research-title"
            className="text-primary font-serif text-2xl font-semibold sm:text-3xl"
          >
            财政史研究
          </h1>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={newSession}
        >
          <PlusIcon aria-hidden />
          新会话
        </Button>
      </header>
      <div
        ref={transcript}
        className="min-h-0 flex-1 overflow-y-auto"
        onScroll={() => {
          const region = transcript.current;
          if (region)
            followAnswer.current =
              region.scrollHeight - region.scrollTop - region.clientHeight <
              100;
        }}
      >
        <div
          className="mx-auto flex w-full max-w-4xl flex-col gap-8 px-4 py-6 sm:px-8"
          aria-busy={busy}
        >
          {turns.length === 0 && (
            <div className="py-3">
              <p className="mb-3 text-sm font-medium">试试这个问题</p>
              <button
                type="button"
                className="bg-card hover:bg-secondary focus-visible:ring-ring border-border text-primary rounded-lg border px-4 py-3 text-left text-sm focus-visible:ring-2"
                onClick={() => {
                  setPrompt(modes[mode].example);
                  input.current?.focus();
                }}
              >
                {modes[mode].example}
              </button>
            </div>
          )}
          {turns.map((turn) => (
            <article key={turn.id} className="flex min-w-0 flex-col gap-3">
              <p className="bg-secondary max-w-[90%] self-end rounded-xl px-4 py-3 text-sm break-words whitespace-pre-wrap">
                {turn.question}
              </p>
              {turn.answer && (
                <MessageResponse className="max-w-full text-[0.9375rem] leading-7 break-words">
                  {withCitations(turn.answer, turn.citations)}
                </MessageResponse>
              )}
              {turn.citations.length > 0 && (
                <details className="border-border bg-card rounded-lg border px-4 py-3 text-sm">
                  <summary className="text-primary cursor-pointer font-medium">
                    可核对的原文 · {turn.citations.length} 条
                  </summary>
                  <ul className="mt-3 space-y-2">
                    {turn.citations.map((citation) => (
                      <li key={citation.id}>
                        <a
                          className="text-primary inline-flex max-w-full items-baseline gap-1 underline underline-offset-4"
                          href={citation.url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          <span className="break-words">
                            {citation.id} · {citation.title}
                          </span>
                          <ExternalLinkIcon
                            className="size-3 shrink-0"
                            aria-hidden
                          />
                        </a>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </article>
          ))}
          {status && (
            <p className="text-muted-foreground text-sm" role="status">
              {status}
            </p>
          )}
          <div ref={bottom} />
        </div>
      </div>
      <form
        className="border-border mx-auto w-full max-w-4xl border-t px-4 pt-3 pb-4 sm:px-8 sm:pb-6"
        onSubmit={submit}
      >
        <fieldset disabled={busy} className="mb-3 flex flex-wrap gap-2">
          <legend className="sr-only">研究模式</legend>
          {(Object.keys(modes) as Mode[]).map((value) => (
            <Button
              key={value}
              type="button"
              size="sm"
              variant={mode === value ? "default" : "outline"}
              aria-pressed={mode === value}
              onClick={() => setMode(value)}
            >
              {modes[value].label}
            </Button>
          ))}
        </fieldset>
        <label htmlFor="history-research-prompt" className="sr-only">
          输入财政史问题
        </label>
        <div className="flex min-w-0 items-end gap-2">
          <Textarea
            id="history-research-prompt"
            ref={input}
            className="bg-card min-h-16 resize-y"
            placeholder="输入财政史问题"
            value={prompt}
            maxLength={6000}
            onChange={(event) => setPrompt(event.target.value)}
          />
          <Button type="submit" disabled={busy || !prompt.trim()}>
            <ArrowUpIcon aria-hidden />
            发送
          </Button>
        </div>
        {error && (
          <p className="text-destructive mt-2 text-sm" role="alert">
            {error}
          </p>
        )}
      </form>
    </section>
  );
}
