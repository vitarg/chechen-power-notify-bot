const methods = new Set([
  "answerCallbackQuery",
  "editMessageReplyMarkup",
  "editMessageText",
  "getChat",
  "getChatMemberCount",
  "getChatMenuButton",
  "getMe",
  "getUpdates",
  "getWebhookInfo",
  "sendMessage",
  "setChatMenuButton",
  "setMyCommands",
]);
const encoder = new TextEncoder();
const responseHeaders = { "content-type": "application/json", "cache-control": "no-store" };

function error(status, description) {
  return Response.json({ ok: false, description }, { status, headers: responseHeaders });
}

export default {
  async fetch(request, env) {
    const authorization = encoder.encode(request.headers.get("authorization") ?? "");
    const expected = encoder.encode(`Bearer ${env.RELAY_KEY}`);
    if (!env.RELAY_KEY || authorization.length !== expected.length
        || !crypto.subtle.timingSafeEqual(authorization, expected)) {
      return error(401, "Unauthorized");
    }

    const method = new URL(request.url).pathname.slice(1);
    if (request.method !== "POST" || !methods.has(method)) {
      return error(404, "Unknown method");
    }
    if (!/^[0-9]+:[A-Za-z0-9_-]+$/.test(env.TELEGRAM_BOT_TOKEN ?? "")) {
      return error(503, "Telegram bot is not configured");
    }

    try {
      const noParameters = method === "getMe" || method === "getWebhookInfo";
      const contentType = request.headers.get("content-type");
      const upstream = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
        method: noParameters ? "GET" : "POST",
        headers: !noParameters && contentType ? { "content-type": contentType } : undefined,
        body: noParameters ? undefined : await request.text(),
        redirect: "manual",
        signal: AbortSignal.timeout(40000),
      });
      if (!upstream.headers.get("content-type")?.startsWith("application/json")) {
        return error(502, "Unexpected response from Telegram");
      }
      return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
    } catch {
      return error(502, "Telegram is unavailable");
    }
  },
};
