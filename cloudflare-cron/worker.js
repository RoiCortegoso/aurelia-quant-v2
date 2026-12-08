const OWNER = "RoiCortegoso";
const REPO = "aurelia-quant-v2";
const WORKFLOW_FILE = "trade.yml";
const REF = "main";
const ALLOWED_ORIGIN = "https://roicortegoso.github.io";
const MANUAL_COOLDOWN_MS = 60_000;

let lastManualTriggerMs = 0;

function corsHeaders() {
  return {
    "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    Vary: "Origin",
  };
}

async function dispatchWorkflow(env, triggerSource) {
  if (!env.GITHUB_TOKEN) {
    console.error(JSON.stringify({ event: "dispatch_skipped", reason: "missing_github_token", trigger: triggerSource }));
    return { ok: false, status: 500, error: "GITHUB_TOKEN secret is not configured" };
  }
  const url = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW_FILE}/dispatches`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "aurelia-quant-v2-cron/2.0",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: REF }),
  });

  if (resp.status === 204) {
    console.log(JSON.stringify({ event: "dispatch_ok", repo: `${OWNER}/${REPO}`, trigger: triggerSource, ts: new Date().toISOString() }));
    return { ok: true, status: 204 };
  }
  const body = await resp.text();
  console.error(JSON.stringify({ event: "dispatch_failed", status: resp.status, body: body.slice(0, 400), trigger: triggerSource }));
  return { ok: false, status: resp.status, error: body.slice(0, 300) };
}

export default {
  async scheduled(controller, env, ctx) {
    ctx.waitUntil(dispatchWorkflow(env, `cron:${controller.cron}`));
  },
  async fetch(request, env) {
    const headers = corsHeaders();
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers });
    }
    const url = new URL(request.url);
    if (url.pathname === "/trigger" && request.method === "POST") {
      const now = Date.now();
      const elapsed = now - lastManualTriggerMs;
      if (elapsed < MANUAL_COOLDOWN_MS) {
        const retryAfter = Math.ceil((MANUAL_COOLDOWN_MS - elapsed) / 1000);
        return Response.json(
          { ok: false, error: `Espera ${retryAfter}s antes de lanzar otra ejecución manual.`, retry_after_seconds: retryAfter },
          { status: 429, headers }
        );
      }
      lastManualTriggerMs = now;
      const result = await dispatchWorkflow(env, "web_dashboard_button");
      return Response.json(result, { status: result.ok ? 200 : 500, headers });
    }
    return Response.json(
      { service: "aurelia-quant-v2-cron", target: `${OWNER}/${REPO}/${WORKFLOW_FILE}`, schedule: "*/10 * * * *", github_token_configured: Boolean(env.GITHUB_TOKEN) },
      { headers }
    );
  },
};
