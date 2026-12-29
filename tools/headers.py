"""Checks the security headers and cookie flags of a web page."""

from __future__ import annotations

import httpx

from core.executor import strip_control
from core.toolkit import Context, OwnTool, ToolError

Finding = tuple[bool | None, str, str]  # verdict, subject, detail


def inspect(headers: httpx.Headers, https: bool) -> list[Finding]:
    findings: list[Finding] = []
    csp = headers.get("content-security-policy", "")
    wanted = [
        "content-security-policy",
        "x-content-type-options",
        "x-frame-options",
        "referrer-policy",
        "permissions-policy",
    ]
    if https:  # Browsers ignore HSTS on plain HTTP.
        wanted.insert(0, "strict-transport-security")
    for name in wanted:
        value = headers.get(name, "")
        if name == "x-frame-options" and not value and "frame-ancestors" in csp:
            value = "CSP frame-ancestors"  # The modern replacement.
        findings.append((bool(value), name, value))
    for name in ("server", "x-powered-by", "x-aspnet-version"):
        if headers.get(name):
            findings.append((None, name, headers[name]))
    for cookie in headers.get_list("set-cookie"):
        first, *attributes = cookie.split(";")
        present = {attribute.split("=")[0].strip().lower() for attribute in attributes}
        required = ["httponly", "samesite", *(["secure"] if https else [])]
        missing = [flag for flag in required if flag not in present]
        # Only the name: the value may be a session secret.
        subject = "cookie " + first.split("=")[0].strip()
        findings.append((not missing, subject, "- " + ", ".join(missing) if missing else ""))
    return findings


def run(ctx: Context, args: list[str]) -> None:
    if len(args) != 1:
        raise ToolError("tool.usage", usage=f"wyl tool headers {TOOL.usage}")
    url = args[0] if "://" in args[0] else f"http://{args[0]}"
    try:
        # Lab targets often use self-signed certificates; 'wyl tool tls' judges those.
        with httpx.Client(verify=False, follow_redirects=True, timeout=10) as client:
            with client.stream("GET", url) as response:  # Headers only, no body.
                pass
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise ToolError("tool.unreachable", host=url, detail=exc) from exc

    ctx.console.print(f"{response.url} → HTTP {response.status_code}", markup=False)
    table = ctx.table(ctx.t("tool.verdict"), ctx.t("tool.check"), ctx.t("tool.detail"))
    for verdict, subject, detail in inspect(response.headers, response.url.scheme == "https"):
        detail = strip_control(detail)[:200] or ("" if verdict else ctx.t("tool.absent"))
        table.add_row(ctx.mark(verdict), ctx.literal(subject), ctx.literal(detail))
    ctx.console.print(table)


TOOL = OwnTool("headers", "<url>", "Check HTTP security headers and cookie flags", run)
