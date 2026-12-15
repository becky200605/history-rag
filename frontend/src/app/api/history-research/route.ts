import type { NextRequest } from "next/server";
import { z } from "zod";

import { env } from "@/env";
import { auth } from "@/server/better-auth";

export const dynamic = "force-dynamic";

const chatInput = z.object({
  message: z.string().trim().min(1).max(6000),
  mode: z.enum(["evidence", "comparison", "research"]),
  session: z.string().max(84).optional(),
});

function failure(detail: string, status: number) {
  return Response.json({ detail }, { status });
}

export async function POST(request: NextRequest) {
  if (env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true") {
    return failure("当前站点未启用财政史研究入口。", 404);
  }
  const session = await auth.api.getSession({ headers: request.headers });
  if (!session) return failure("请先登录。", 401);

  const secret = process.env.HISTORY_NEXENT_PROXY_TOKEN?.trim();
  if (!secret) return failure("财政史研究入口尚未配置。", 503);
  const input = chatInput.safeParse(await request.json().catch(() => null));
  if (!input.success) return failure("请输入有效的问题。", 400);

  const backend =
    process.env.BACKEND_BASE_URL ??
    env.NEXT_PUBLIC_BACKEND_BASE_URL ??
    "http://127.0.0.1:8001";
  try {
    const upstream = await fetch(new URL("/internal/nexent/chat", backend), {
      method: "POST",
      headers: {
        Authorization: `Bearer ${secret}`,
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({ ...input.data, user_id: session.user.id }),
      cache: "no-store",
      redirect: "error",
      signal: request.signal,
    });

    if (!upstream.ok) {
      if (upstream.status === 400)
        return failure("会话无法继续，请新建会话。", 400);
      if (upstream.status === 409)
        return failure("该会话仍在运行，请稍后重试。", 409);
      if (upstream.status === 429)
        return failure("请求过多，请稍后重试。", 429);
      if (upstream.status === 503)
        return failure("财政史研究入口尚未配置。", 503);
      return failure("暂时无法启动研究任务，请稍后重试。", 502);
    }
    if (
      !upstream.body ||
      !upstream.headers.get("content-type")?.startsWith("text/event-stream")
    ) {
      return failure("研究服务暂时未返回有效回复。", 502);
    }
    return new Response(upstream.body, {
      headers: {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-store",
        "X-Accel-Buffering": "no",
      },
    });
  } catch {
    return failure("暂时无法连接研究服务，请稍后重试。", 502);
  }
}
