"""Engineering Intelligence CLI: configure org/policy context before domain intelligence."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ei import config, review
from ei.api import ApiError, Client
from ei.diff import anchor_key
from ei.gitutil import git_email, git_remote, workspace_fingerprint
from ei.output import (
    EXIT_API,
    EXIT_AUTH,
    EXIT_CONFLICT,
    EXIT_CONTEXT_REQUIRED,
    EXIT_FORBIDDEN,
    EXIT_USAGE,
    emit,
    fail,
)


def add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--api", help="Override API base URL")
    p.add_argument("--json", action="store_true", dest="as_json")
    p.add_argument("--path", type=Path, default=Path.cwd())


def _client(repo: Path, *, require_context: bool = False) -> tuple[Client, dict[str, Any], dict[str, Any]]:
    cfg = config.get_config()
    base_url = str(cfg["api_base_url"])
    ctx = config.load_json(config.repo_context_path(repo))
    email = ctx.get("git_email") or cfg.get("email") or git_email(repo)
    token = config.get_token(api_url=base_url, email=email) or config.get_token(api_url=base_url)
    if require_context and not (ctx.get("organization") and ctx.get("policy_context")):
        fail("CLI context not configured. Run `ei init` first.", EXIT_CONTEXT_REQUIRED)
    if require_context and not token:
        fail("Not authenticated. Run `ei auth login` or `ei init`.", EXIT_AUTH)
    return Client(base_url, token), cfg, ctx


def _handle_error(exc: ApiError) -> None:
    body = exc.body
    if isinstance(body, dict) and body.get("error_code") == "CLI_CONTEXT_REQUIRED":
        fail(f"{body.get('detail')} remediation={body.get('remediation', [])}", EXIT_CONTEXT_REQUIRED)
    if exc.status_code == 401:
        fail(str(exc), EXIT_AUTH)
    if exc.status_code == 403:
        fail(str(exc), EXIT_FORBIDDEN)
    if exc.status_code == 409:
        fail(str(exc), EXIT_CONFLICT)
    fail(str(exc), EXIT_API)


def cmd_auth_login(args: argparse.Namespace) -> None:
    cfg = config.set_config(api_base_url=args.api) if args.api else config.get_config()
    resolved_email = args.email or git_email(Path.cwd())
    if not resolved_email:
        fail("Git email not found; pass --email or set `git config user.email`.", EXIT_USAGE)
    client = Client(str(cfg["api_base_url"]))
    try:
        result = client.request(
            "POST",
            "/v1/cli/auth/demo",
            json={
                "email": resolved_email,
                "organization_key": args.org,
                "role": args.role,
                "project_key": args.project,
                "business_unit_key": args.bu,
            },
        )
    except ApiError as exc:
        _handle_error(exc)
        return
    config.set_config(email=resolved_email, organization_key=result["organization"]["key"])
    config.store_token(result["session_token"], api_url=str(cfg["api_base_url"]), email=resolved_email)
    emit({"status": "AUTHORIZED", "organization": result["organization"], "roles": result["roles"], "expires_at": result["expires_at"]}, as_json=args.as_json)


def cmd_auth_logout(args: argparse.Namespace) -> None:
    cfg = config.get_config()
    config.clear_token(api_url=str(cfg["api_base_url"]), email=cfg.get("email"))
    emit({"status": "LOGGED_OUT"}, as_json=args.as_json)


def cmd_auth_status(args: argparse.Namespace) -> None:
    cfg = config.get_config()
    email = cfg.get("email") or git_email(Path.cwd())
    token = config.get_token(api_url=str(cfg["api_base_url"]), email=email)
    emit({"authenticated": bool(token), "api_base_url": cfg["api_base_url"], "email": email}, as_json=args.as_json)


def cmd_init(args: argparse.Namespace) -> None:
    cfg = config.set_config(api_base_url=args.api) if args.api else config.get_config()
    resolved_email = args.email or git_email(args.path)
    if not resolved_email:
        fail("Git email not found; pass --email or set `git config user.email`.", EXIT_USAGE)
    remote = git_remote(args.path)
    fp = workspace_fingerprint(args.path)
    client = Client(str(cfg["api_base_url"]))
    try:
        discovered = client.request(
            "POST",
            "/v1/cli/bootstrap/discover",
            json={"email": resolved_email, "repo_remote": remote, "workspace_fingerprint": fp},
        )
        if discovered.get("discovery_status") != "ORG_DISCOVERED":
            fail(f"Org discovery failed: {discovered.get('message', discovered.get('discovery_status'))}", EXIT_CONTEXT_REQUIRED)
        org_key = args.org or discovered["organization"]["key"]
        login = client.request(
            "POST",
            "/v1/cli/auth/demo",
            json={
                "email": resolved_email,
                "organization_key": org_key,
                "role": args.role,
                "business_unit_key": args.bu,
                "project_key": args.project,
            },
        )
        config.set_config(email=resolved_email, organization_key=org_key)
        config.store_token(login["session_token"], api_url=str(cfg["api_base_url"]), email=resolved_email)
        authed = Client(str(cfg["api_base_url"]), login["session_token"])
        options = authed.request("GET", "/v1/cli/context/options")
        selected = authed.request(
            "POST",
            "/v1/cli/context/select",
            json={
                "organization_key": org_key,
                "business_unit_key": args.bu or (options["business_units"][0]["key"] if options["business_units"] else None),
                "project_key": args.project or (options["projects"][0]["key"] if options["projects"] else None),
                "environment_key": args.env or (options["environments"][0]["key"] if options["environments"] else None),
                "repository_key": args.repo or (options["repositories"][0]["key"] if options["repositories"] else None),
                "terraform_root_key": args.root or (options["terraform_roots"][0]["id"] if options["terraform_roots"] else None),
                "workspace_fingerprint": fp,
                "policy_selection": {},
            },
        )
    except ApiError as exc:
        _handle_error(exc)
        return
    context = {
        "version": 1,
        "organization": {"key": org_key, "name": discovered["organization"]["name"]},
        "business_unit": {"key": selected["context"]["business_unit_key"]},
        "project": {"key": selected["context"]["project_key"]},
        "environment": {"key": selected["context"]["environment_key"]},
        "repository": {"key": selected["context"]["repository_key"]},
        "terraform_root": {"id": selected["context"]["terraform_root_id"]},
        "workspace_fingerprint": fp,
        "git_email": resolved_email,
        "repo_remote": remote,
        "policy_context": selected["effective_policy"],
        "role": args.role,
    }
    config.save_json(config.repo_context_path(args.path), context)
    emit({"status": "CONFIGURED", "organization": context["organization"], "policy_context": context["policy_context"], "missing": selected["missing"]}, as_json=args.as_json)


def cmd_context_show(args: argparse.Namespace) -> None:
    ctx = config.load_json(config.repo_context_path(args.path))
    if not ctx:
        fail("No cached context. Run `ei init`.", EXIT_CONTEXT_REQUIRED)
    emit(ctx, as_json=args.as_json)


def cmd_context_sync(args: argparse.Namespace) -> None:
    client, _, ctx = _client(args.path, require_context=True)
    try:
        result = client.request("GET", "/v1/cli/context")
    except ApiError as exc:
        _handle_error(exc)
        return
    ctx["policy_context"] = result.get("selected_policy_refs", ctx.get("policy_context"))
    config.save_json(config.repo_context_path(args.path), ctx)
    emit(result, as_json=args.as_json)


def cmd_context_clear(args: argparse.Namespace) -> None:
    p = config.repo_context_path(args.path)
    if p.exists():
        p.unlink()
    emit({"status": "CLEARED"}, as_json=args.as_json)


def cmd_policy_catalog(args: argparse.Namespace) -> None:
    client, _, ctx = _client(args.path, require_context=True)
    try:
        result = client.request(
            "GET",
            "/v1/cli/policies/catalog",
            params={
                "organization_key": ctx["organization"]["key"],
                "scope_type": "PROJECT",
                "scope_key": (ctx.get("project") or {}).get("key"),
            },
        )
    except ApiError as exc:
        _handle_error(exc)
        return
    emit(result, as_json=args.as_json)


def cmd_policy_documents(args: argparse.Namespace) -> None:
    """Read-only view of uploaded org policy documents (uploads/approvals stay in console)."""
    client, _, _ = _client(args.path, require_context=True)
    params: dict[str, Any] = {}
    if args.scope_type:
        params["scope_type"] = args.scope_type.upper()
    if args.scope_id:
        params["scope_id"] = args.scope_id
    if args.policy_key:
        params["policy_key"] = args.policy_key
    try:
        result = client.request("GET", "/v1/policy-documents", params=params)
    except ApiError as exc:
        _handle_error(exc)
        return
    emit(result, as_json=args.as_json)


def cmd_policy_select(args: argparse.Namespace) -> None:
    client, _, ctx = _client(args.path, require_context=True)
    scope_type = {"org": "ORG", "bu": "BUSINESS_UNIT", "project": "PROJECT"}.get(args.scope.lower())
    if not scope_type:
        fail("--scope must be org, bu or project", EXIT_USAGE)
    scope_key = (
        ctx["organization"]["key"]
        if scope_type == "ORG"
        else (ctx.get("business_unit") or {}).get("key")
        if scope_type == "BUSINESS_UNIT"
        else (ctx.get("project") or {}).get("key")
    )
    if not scope_key:
        fail("Selected scope is not configured in context.", EXIT_CONTEXT_REQUIRED)
    try:
        if args.assign:
            result = client.request(
                "PUT",
                "/v1/cli/policy-assignments",
                json={
                    "organization_key": ctx["organization"]["key"],
                    "scope_type": scope_type,
                    "scope_key": scope_key,
                    "policy_key": args.policy,
                    "version": args.version,
                    "reason": args.reason,
                },
            )
        else:
            field = {"ORG": "org", "BUSINESS_UNIT": "business_unit", "PROJECT": "project"}[scope_type]
            result = client.request(
                "POST",
                "/v1/cli/context/select",
                json={
                    "organization_key": ctx["organization"]["key"],
                    "business_unit_key": (ctx.get("business_unit") or {}).get("key"),
                    "project_key": (ctx.get("project") or {}).get("key"),
                    "environment_key": (ctx.get("environment") or {}).get("key"),
                    "repository_key": (ctx.get("repository") or {}).get("key"),
                    "terraform_root_key": (ctx.get("terraform_root") or {}).get("id"),
                    "workspace_fingerprint": ctx.get("workspace_fingerprint"),
                    "policy_selection": {field: {"policy_key": args.policy, "version": args.version}},
                },
            )
            ctx["policy_context"] = result["effective_policy"]
            config.save_json(config.repo_context_path(args.path), ctx)
    except ApiError as exc:
        _handle_error(exc)
        return
    emit(result, as_json=args.as_json)


def cmd_scan_create(args: argparse.Namespace) -> None:
    client, _, ctx = _client(args.path, require_context=True)
    fp = workspace_fingerprint(args.path)
    try:
        result = client.request(
            "POST",
            "/v1/analyses",
            json={
                "organization_id": ctx["organization"]["key"],
                "project_id": (ctx.get("project") or {}).get("key"),
                "environment_id": (ctx.get("environment") or {}).get("key"),
                "repository_id": (ctx.get("repository") or {}).get("key"),
                "analysis_mode": "SOURCE_STATIC",
                "snapshot_root": str(args.path),
                "idempotency_key": fp,
            },
        )
        analysis_id = result.get("analysis_id") or result.get("id")
        if args.wait and analysis_id:
            result = client.request("POST", f"/v1/analyses/{analysis_id}/run")
    except ApiError as exc:
        _handle_error(exc)
        return
    emit(result, as_json=args.as_json)


def cmd_scan_status(args: argparse.Namespace) -> None:
    client, _, _ = _client(args.path, require_context=True)
    try:
        emit(client.request("GET", f"/v1/analyses/{args.analysis_id}"), as_json=args.as_json)
    except ApiError as exc:
        _handle_error(exc)


def cmd_anchors_pull(args: argparse.Namespace) -> None:
    client, cfg, ctx = _client(args.path, require_context=True)
    fp = args.fingerprint or ctx.get("workspace_fingerprint") or workspace_fingerprint(args.path)
    params: dict[str, Any] = {"workspace_fingerprint": fp}
    if args.preferred_only:
        params["preferred_only"] = "true"
    try:
        result = client.request("GET", "/v1/anchors", params=params)
    except ApiError as exc:
        _handle_error(exc)
        return
    if args.format == "vscode":
        target = args.output or (args.path / ".ei" / "anchors.json")
        config.save_json(target, result)
        # Merge into workspace settings so the VS Code extension picks up the exact context.
        # Session tokens are deliberately NOT written here; set engineeringIntelligence.token
        # in VS Code user settings for JWT/enterprise mode.
        vscode_settings_path = args.path / ".vscode" / "settings.json"
        settings = config.load_json(vscode_settings_path)
        settings.update(
            {
                "engineeringIntelligence.endpoint": cfg["api_base_url"],
                "engineeringIntelligence.organizationId": ctx["organization"]["key"],
                "engineeringIntelligence.projectId": (ctx.get("project") or {}).get("key"),
                "engineeringIntelligence.actor": ctx.get("git_email") or ctx["organization"]["key"],
                "engineeringIntelligence.role": ctx.get("role", "ANALYST"),
                "engineeringIntelligence.workspaceFingerprint": fp,
                "engineeringIntelligence.inlineDiff.enabled": True,
            }
        )
        config.save_json(vscode_settings_path, settings)
        emit({"status": "WROTE", "anchors": str(target), "vscode_settings": str(vscode_settings_path), "count": result.get("count", len(result.get("anchors", [])))}, as_json=args.as_json)
    else:
        emit(result, as_json=args.as_json)


def cmd_doctor(args: argparse.Namespace) -> None:
    cfg = config.get_config()
    email = git_email(args.path)
    ctx = config.load_json(config.repo_context_path(args.path))
    token = config.get_token(api_url=str(cfg["api_base_url"]), email=email or cfg.get("email"))
    emit(
        {
            "git_email": email,
            "git_remote": git_remote(args.path),
            "api_base_url": cfg["api_base_url"],
            "authenticated": bool(token),
            "context_configured": bool(ctx.get("organization") and ctx.get("policy_context")),
            "workspace_fingerprint": workspace_fingerprint(args.path),
        },
        as_json=args.as_json,
    )


def _review_load(args: argparse.Namespace) -> tuple[Client, dict[str, Any], str, list[dict[str, Any]], dict[str, str]]:
    client, _, ctx = _client(args.path, require_context=True)
    fp = getattr(args, "fingerprint", None) or ctx.get("workspace_fingerprint") or workspace_fingerprint(args.path)
    params: dict[str, Any] = {"workspace_fingerprint": fp}
    if getattr(args, "preferred_only", False):
        params["preferred_only"] = "true"
    try:
        resp = client.request("GET", "/v1/anchors", params=params)
    except ApiError as exc:
        _handle_error(exc)
        raise SystemExit(EXIT_API) from exc
    anchors = review.ordered_anchors(
        resp.get("anchors", []),
        preferred_only=getattr(args, "preferred_only", False),
        file_path=getattr(args, "file", None),
    )
    return client, ctx, fp, anchors, review.load_decisions(args.path, fp)


def _resolve_selector(selector: str, anchors: list[dict[str, Any]]) -> dict[str, Any]:
    if selector.isdigit():
        idx = int(selector) - 1
        if 0 <= idx < len(anchors):
            return anchors[idx]
        fail(f"Anchor index out of range: {selector}", EXIT_USAGE)
    for anchor in anchors:
        if anchor_key(anchor) == selector:
            return anchor
    for anchor in anchors:
        if selector in (
            anchor.get("requirement_id"),
            f"{anchor.get('file_path')}:{anchor.get('line_start')}",
            anchor.get("option_id"),
        ):
            return anchor
    fail(f"Anchor not found: {selector}. Run `ei review status` to list selectors.", EXIT_USAGE)
    raise AssertionError("unreachable")


def _review_mode(args: argparse.Namespace) -> tuple[str, Path | None, Path | None]:
    patch = getattr(args, "patch", None)
    buffer = getattr(args, "buffer", None)
    if patch and buffer:
        fail("Use either --patch or --buffer, not both.", EXIT_USAGE)
    if patch:
        return "patch", Path(patch), None
    if buffer:
        return "buffer", None, Path(buffer)
    return "worktree", None, None


def _review_accept(args: argparse.Namespace, anchors: list[dict[str, Any]]) -> dict[str, Any]:
    mode, patch_path, buffer_dir = _review_mode(args)
    if not review.confirm_destructive(anchors, assume_yes=getattr(args, "yes", False)):
        fail("Cancelled by user.", EXIT_USAGE)
    return review.apply_anchor_edits(
        args.path,
        anchors,
        mode=mode,
        dry_run=getattr(args, "dry_run", False),
        patch_path=patch_path,
        buffer_dir=buffer_dir,
    )


def cmd_review_show(args: argparse.Namespace) -> None:
    _, _, fp, anchors, decisions = _review_load(args)
    selected = [_resolve_selector(args.selector, anchors)] if getattr(args, "selector", None) else anchors
    counts = review.status_counts(anchors, decisions)
    if args.as_json:
        emit(
            {
                "fingerprint": fp,
                "status": counts,
                "decisions": decisions,
                "anchors": [a for a in selected if getattr(args, "all", False) or anchor_key(a) not in decisions],
            },
            as_json=True,
        )
        return
    print(f"EI review · fingerprint {fp} · {counts['pending']} pending · {counts['accepted']} accepted · {counts['rejected']} rejected")
    shown = 0
    for anchor in selected:
        key = anchor_key(anchor)
        state = decisions.get(key)
        if state and not getattr(args, "all", False):
            continue
        shown += 1
        rel = normalize_path_local(str(anchor.get("file_path", "")))
        target = (args.path / rel).resolve()
        root = args.path.resolve()
        lines = review.document_lines(target.read_text(encoding="utf-8")) if target.is_file() and root in target.parents else []
        if state:
            print(f"  [{state.upper()}]")
        for line in review.render_anchor(
            anchor, lines, color=not getattr(args, "no_color", False), style=getattr(args, "style", "inline")
        ):
            print(line)
        print()
    if shown == 0:
        print("No pending suggestions. Use --all to show decided anchors, or `ei review clear` to reset.")


def normalize_path_local(path: str) -> str:
    from ei.diff import normalize_path

    return normalize_path(path)


def cmd_review_accept(args: argparse.Namespace) -> None:
    _, _, fp, anchors, decisions = _review_load(args)
    anchor = _resolve_selector(args.selector, anchors)
    key = anchor_key(anchor)
    if decisions.get(key) == "accepted":
        emit({"status": "ALREADY_ACCEPTED", "anchor": key, "fingerprint": fp}, as_json=args.as_json)
        return
    result = _review_accept(args, [anchor])
    if result["applied"] and not getattr(args, "dry_run", False):
        decisions[key] = "accepted"
        review.save_decisions(args.path, fp, decisions)
    result["status"] = review.status_counts(anchors, decisions)
    if not args.as_json:
        notice = "Applied to working tree only (no git add/commit/push, no approval or terraform apply)." if result["mode"] == "worktree" and not result["dry_run"] else f"Mode: {result['mode']}" + (" (dry run)" if result["dry_run"] else "")
        for item in result["applied"]:
            print(f"EI: accepted {item['anchor']} at {item['file']}:{item['lines']}")
        for skip in result["skipped"]:
            print(f"EI warning: skipped {skip['anchor']}: {skip['reason']}")
        print(f"EI: {notice}")
        print(f"EI: {result['status']['pending']} pending · {result['status']['accepted']} accepted · {result['status']['rejected']} rejected")
    else:
        emit(result, as_json=True)


def cmd_review_reject(args: argparse.Namespace) -> None:
    _, _, fp, anchors, decisions = _review_load(args)
    anchor = _resolve_selector(args.selector, anchors)
    decisions[anchor_key(anchor)] = "rejected"
    review.save_decisions(args.path, fp, decisions)
    emit(
        {"status": "REJECTED", "anchor": anchor_key(anchor), "fingerprint": fp, "status_counts": review.status_counts(anchors, decisions)},
        as_json=args.as_json,
    )


def cmd_review_accept_all(args: argparse.Namespace) -> None:
    _, _, fp, anchors, decisions = _review_load(args)
    pending = [a for a in anchors if anchor_key(a) not in decisions]
    if not pending:
        emit({"status": "NO_PENDING", "fingerprint": fp, "status_counts": review.status_counts(anchors, decisions)}, as_json=args.as_json)
        return
    result = _review_accept(args, pending)
    if not getattr(args, "dry_run", False):
        for item in result["applied"]:
            decisions[item["anchor"]] = "accepted"
        review.save_decisions(args.path, fp, decisions)
    result["status"] = review.status_counts(anchors, decisions)
    if not args.as_json:
        print(f"EI: accepted {len(result['applied'])} of {len(pending)} suggestion(s).")
        for skip in result["skipped"]:
            print(f"EI warning: skipped {skip['anchor']}: {skip['reason']}")
        print("EI: working tree only (no git add/commit/push, no approval or terraform apply)." if result["mode"] == "worktree" and not result["dry_run"] else f"EI: mode {result['mode']}")
    else:
        emit(result, as_json=True)


def cmd_review_reject_all(args: argparse.Namespace) -> None:
    _, _, fp, anchors, decisions = _review_load(args)
    pending = [a for a in anchors if anchor_key(a) not in decisions]
    for anchor in pending:
        decisions[anchor_key(anchor)] = "rejected"
    review.save_decisions(args.path, fp, decisions)
    emit({"status": "REJECTED_ALL", "count": len(pending), "fingerprint": fp, "status_counts": review.status_counts(anchors, decisions)}, as_json=args.as_json)


def cmd_review_status(args: argparse.Namespace) -> None:
    _, _, fp, anchors, decisions = _review_load(args)
    emit({"fingerprint": fp, "anchors": [{"index": i + 1, "key": anchor_key(a), "requirement_id": a.get("requirement_id"), "file": a.get("file_path"), "line_start": a.get("line_start"), "decision": decisions.get(anchor_key(a), "pending")} for i, a in enumerate(anchors)], "status": review.status_counts(anchors, decisions)}, as_json=args.as_json)


def cmd_review_clear(args: argparse.Namespace) -> None:
    review.clear_decisions(args.path)
    emit({"status": "CLEARED", "decisions_file": str(review.decisions_path(args.path))}, as_json=args.as_json)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ei", description="Engineering Intelligence enterprise CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    auth = sub.add_parser("auth", help="Authentication")
    auth_sub = auth.add_subparsers(dest="auth_command", required=True)
    p = auth_sub.add_parser("login", help="Authenticate CLI session (demo mode)")
    p.add_argument("--email"); p.add_argument("--org"); p.add_argument("--bu"); p.add_argument("--project"); p.add_argument("--role", default="ORG_ADMIN")
    add_common(p); p.set_defaults(func=cmd_auth_login)
    p = auth_sub.add_parser("logout", help="Clear stored session token")
    add_common(p); p.set_defaults(func=cmd_auth_logout)
    p = auth_sub.add_parser("status", help="Show authentication status")
    add_common(p); p.set_defaults(func=cmd_auth_status)

    p = sub.add_parser("init", help="Discover org by Git email domain and configure policy context")
    p.add_argument("--email"); p.add_argument("--org"); p.add_argument("--bu"); p.add_argument("--project"); p.add_argument("--env"); p.add_argument("--repo"); p.add_argument("--root"); p.add_argument("--role", default="ORG_ADMIN")
    add_common(p); p.set_defaults(func=cmd_init)

    ctxp = sub.add_parser("context", help="Configured org/BU/project context")
    ctx_sub = ctxp.add_subparsers(dest="context_command", required=True)
    p = ctx_sub.add_parser("show"); add_common(p); p.set_defaults(func=cmd_context_show)
    p = ctx_sub.add_parser("sync"); add_common(p); p.set_defaults(func=cmd_context_sync)
    p = ctx_sub.add_parser("clear"); add_common(p); p.set_defaults(func=cmd_context_clear)

    pol = sub.add_parser("policy", help="Policy catalog and version selection")
    pol_sub = pol.add_subparsers(dest="policy_command", required=True)
    p = pol_sub.add_parser("catalog"); add_common(p); p.set_defaults(func=cmd_policy_catalog)
    docs = pol_sub.add_parser("documents", help="Read-only policy document catalog")
    docs_sub = docs.add_subparsers(dest="documents_command", required=True)
    p = docs_sub.add_parser("list", help="List uploaded PDF/DOCX policy documents in the org")
    p.add_argument("--scope-type", choices=["ORG", "BUSINESS_UNIT", "PROJECT", "ENVIRONMENT"])
    p.add_argument("--scope-id")
    p.add_argument("--policy-key")
    add_common(p); p.set_defaults(func=cmd_policy_documents)
    p = pol_sub.add_parser("select")
    p.add_argument("--scope", required=True, help="org|bu|project")
    p.add_argument("--policy", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--assign", action="store_true", help="Persist authoritative assignment (role-scoped)")
    p.add_argument("--reason")
    add_common(p); p.set_defaults(func=cmd_policy_select)

    scan = sub.add_parser("scan", help="Analyses")
    scan_sub = scan.add_subparsers(dest="scan_command", required=True)
    p = scan_sub.add_parser("create"); p.add_argument("--wait", action="store_true"); add_common(p); p.set_defaults(func=cmd_scan_create)
    p = scan_sub.add_parser("status"); p.add_argument("analysis_id"); add_common(p); p.set_defaults(func=cmd_scan_status)

    anchors = sub.add_parser("anchors", help="IDE/repo anchors")
    anchors_sub = anchors.add_subparsers(dest="anchors_command", required=True)
    p = anchors_sub.add_parser("pull")
    p.add_argument("--format", default="json", choices=("json", "vscode"))
    p.add_argument("--output", type=Path)
    p.add_argument("--preferred-only", action="store_true", help="Request only preferred options")
    p.add_argument("--fingerprint", help="Override workspace fingerprint (default: cached context)")
    add_common(p); p.set_defaults(func=cmd_anchors_pull)

    review_p = sub.add_parser("review", help="Inline red/green review and per-anchor Accept/Reject (terminal)")
    def add_review_common(rp: argparse.ArgumentParser) -> None:
        rp.add_argument("--file", help="Filter by Terraform file path")
        rp.add_argument("--preferred-only", action="store_true", help="Only preferred options")
        rp.add_argument("--fingerprint", help="Override workspace fingerprint (default: cached context)")
        add_common(rp)

    add_review_common(review_p)
    review_p.set_defaults(func=cmd_review_show)
    rev_sub = review_p.add_subparsers(dest="review_command")

    p = rev_sub.add_parser("show", help="Render red/green inline diff for anchors")
    p.add_argument("selector", nargs="?", help="Anchor key, 1-based index, requirement ID or file:line")
    p.add_argument("--all", action="store_true", help="Include accepted/rejected anchors")
    p.add_argument("--style", default="inline", choices=("inline", "unified", "ghost"))
    p.add_argument("--no-color", action="store_true", help="Plain [RED]/[GREEN] output")
    add_review_common(p); p.set_defaults(func=cmd_review_show)

    def add_accept_flags(rp: argparse.ArgumentParser) -> None:
        rp.add_argument("--dry-run", action="store_true", help="Plan edits without writing")
        rp.add_argument("--yes", action="store_true", help="Skip destructive confirmation")
        rp.add_argument("--patch", type=Path, help="Write a .patch file instead of editing")
        rp.add_argument("--buffer", type=Path, help="Write edited copies into a directory instead of editing")

    p = rev_sub.add_parser("accept", help="Accept one anchor into the working tree (or --patch/--buffer)")
    p.add_argument("selector", help="Anchor key, 1-based index, requirement ID or file:line")
    add_accept_flags(p); add_review_common(p); p.set_defaults(func=cmd_review_accept)

    p = rev_sub.add_parser("reject", help="Reject one anchor for this fingerprint")
    p.add_argument("selector", help="Anchor key, 1-based index, requirement ID or file:line")
    add_review_common(p); p.set_defaults(func=cmd_review_reject)

    p = rev_sub.add_parser("accept-all", help="Accept all pending suggestions in the selected file(s)")
    add_accept_flags(p); add_review_common(p); p.set_defaults(func=cmd_review_accept_all)

    p = rev_sub.add_parser("reject-all", help="Reject all pending suggestions in the selected file(s)")
    add_review_common(p); p.set_defaults(func=cmd_review_reject_all)

    p = rev_sub.add_parser("status", help="List anchor selectors and pending/accepted/rejected counts")
    add_review_common(p); p.set_defaults(func=cmd_review_status)

    p = rev_sub.add_parser("clear", help="Clear accepted/rejected decisions for this workspace")
    add_common(p); p.set_defaults(func=cmd_review_clear)

    p = sub.add_parser("doctor", help="Check Git email, auth, context and API readiness")
    add_common(p); p.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if getattr(args, "api", None):
        config.set_config(api_base_url=args.api)
    args.func(args)


if __name__ == "__main__":
    main()
