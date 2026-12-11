"""The onboarding page: it asks for an identity check, waits, then shows the pass once."""

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Welcome to Northwind Outfitters</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:34rem;margin:3rem auto;padding:0 1rem;color:#1f1e1c}
button{font:inherit;padding:.6rem 1rem;border-radius:.4rem;border:1px solid #52514e;background:#fcfcfb;cursor:pointer}
code{font-size:1.6rem;letter-spacing:.15em}</style></head>
<body><h1>Welcome</h1>
<p id="say">First, show your identity check from your wallet (Microsoft Authenticator).</p>
<p><button id="go">Start</button></p><p id="link"></p>
<script>
const token = new URLSearchParams(location.search).get("token");
const say = t => document.getElementById("say").textContent = t;
async function post(step) { const r = await fetch(`onboard/${step}?token=${encodeURIComponent(token)}`, {method: "POST"}); return r.ok ? r.json() : null; }
document.getElementById("go").onclick = async () => {
  const req = await post("start"); if (!req) { say("This link isn't valid any more. Ask HR for a new one."); return; }
  document.getElementById("link").innerHTML = `<a href="${req.url}">Open in your wallet</a>`;
  say("Waiting for your identity check...");
  const timer = setInterval(async () => {
    const s = await post("poll"); if (!s) return;
    if (s.status === "mismatch") { clearInterval(timer); say("Your ID didn't match HR's record. HR has been told and will be in touch."); }
    if (s.status === "pass") { clearInterval(timer); document.body.innerHTML = `<h1>You're in</h1><p>Sign in as <b>${s.upn}</b> with this one-time pass, within the hour, and set up passwordless sign-in:</p><p><code>${s.pass}</code></p><p>It's shown only once.</p>`; }
    if (s.status === "done") { clearInterval(timer); say("Your pass was already shown. If you lost it, ask IT."); }
  }, 3000);
};
</script></body></html>
"""
