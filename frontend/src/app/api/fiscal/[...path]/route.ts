import { type NextRequest } from "next/server";

export const dynamic = "force-dynamic";

async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const path = (await context.params).path.join("/");
  const read = /^(browse|evidence\/[a-f0-9]{64}|admin\/(proposals|releases(?:\/(?:current|[a-f0-9]{64}))?))$/;
  const write = /^(search|admin\/(releases|proposals\/[a-f0-9]{64}\/decision))$/;
  if (!(request.method === "GET" ? read : write).test(path)) {
    return Response.json({ detail: "未知财政史接口" }, { status: 404 });
  }

  const base = process.env.FISCAL_GATEWAY_URL || process.env.BACKEND_BASE_URL;
  if (!base) return Response.json({ detail: "财政史网关尚未配置" }, { status: 503 });
  const authorization = request.headers.get("authorization");
  if (!authorization) return Response.json({ detail: "请输入访问凭据" }, { status: 401 });
  try {
    const response = await fetch(new URL(`/api/b/v1/${path}${request.nextUrl.search}`, base), {
      method: request.method,
      headers: { Authorization: authorization, "Content-Type": "application/json" },
      body: request.method === "POST" ? await request.text() : undefined,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(15000),
    });
    return new Response(response.body, {
      status: response.status,
      headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
    });
  } catch {
    return Response.json({ detail: "财政史网关不可达，请核对服务地址" }, { status: 502 });
  }
}

export { forward as GET, forward as POST };
