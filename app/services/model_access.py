"""Read-only permission checks for Copilot, OpenAI API, and Codex CLI."""

import asyncio
import re
import shutil
import time
from typing import Any

import httpx

from app.core.config import Settings
from app.core.model_policy import CODEX_MODEL, COPILOT_MODEL, COPILOT_ROUTES
from app.utils.child_environment import provider_environment

# Providers that recently reported a hard quota/usage limit. Access probes can validate
# credentials and model policy, but they cannot reliably predict provider generation quota.
_exhausted_providers: dict[str, tuple[str, float]] = {}
_EXHAUSTION_TTL_SECONDS = 60.0


def mark_provider_exhausted(provider: str, reason: str) -> None:
    _exhausted_providers[provider] = (reason[:500], time.monotonic() + _EXHAUSTION_TTL_SECONDS)


def clear_provider_exhausted(provider: str) -> None:
    _exhausted_providers.pop(provider, None)


def _apply_runtime_exhaustion(result: dict[str, Any]) -> dict[str, Any]:
    aliases = {"openai": "openai-api", "gemini": "gemini-api", "codex": "codex-cli"}
    model = result.get("model", "")
    provider = aliases.get(model, model)
    exhaustion = _exhausted_providers.get(provider)
    if exhaustion is None:
        return result
    reason, expires = exhaustion
    if time.monotonic() >= expires:
        clear_provider_exhausted(provider)
        return result
    result = dict(result)
    result["available"] = False
    result["can_use"] = False
    result["reason"] = reason
    return result


async def inspect_model_access(settings: Settings, requested_model: str) -> dict[str, Any]:
    """Return access details without consuming a generation request."""
    if requested_model == "auto-fallback":
        providers = await asyncio.gather(
            *(
                inspect_model_access(settings, model)
                for model in ("organization-default", "openai", "gemini", "codex")
            )
        )
        can_use = any(provider["can_use"] for provider in providers)
        result = _access_result(
            requested_model,
            "Automatic fallback",
            can_use,
            "Copilot → OpenAI API → Gemini API → Codex CLI",
            "At least one provider is ready; unavailable providers will be skipped."
            if can_use
            else "No fallback provider is currently available.",
        )
        result["providers"] = providers
        return result
    name = {"openai": "OpenAI API", "gemini": "Gemini API", "codex": "Codex CLI"}.get(
        requested_model, "GitHub Copilot"
    )
    try:
        if requested_model == "openai":
            check = _inspect_openai(settings)
        elif requested_model == "gemini":
            check = _inspect_gemini(settings)
        elif requested_model == "codex":
            check = _inspect_codex(settings)
        else:
            check = _inspect_copilot(settings, requested_model)
        return _apply_runtime_exhaustion(await asyncio.wait_for(check, timeout=30))
    except Exception as error:
        return _access_result(
            requested_model,
            name,
            False,
            "check-failed",
            f"{name} access check failed: {failure_reason(settings, error)}",
        )


async def available_model_options(settings: Settings) -> list[dict[str, Any]]:
    """List usable routes and authenticated Copilot Auto with unverified access."""

    async def copilot_options() -> list[dict[str, Any]]:
        try:
            return await asyncio.wait_for(_inspect_copilot_inventory(settings), timeout=30)
        except Exception:
            # A failed inventory check must never expose unverified model choices.
            return []

    copilot, openai, gemini, codex = await asyncio.gather(
        copilot_options(),
        inspect_model_access(settings, "openai"),
        inspect_model_access(settings, "gemini"),
        inspect_model_access(settings, "codex"),
    )
    ready = [result for result in [openai, gemini, codex, *copilot] if result["can_use"]]
    visible = [
        result for result in copilot if result.get("visible_in_ui") and not result["can_use"]
    ]
    if not ready:
        return visible
    automatic = _access_result(
        "auto-fallback",
        "Automatic · available providers",
        True,
        "available",
        "Uses the available provider routes with automatic fallback.",
    )
    return [automatic, *ready, *visible]


def failure_reason(settings: Settings, error: Exception) -> str:
    """Preserve provider diagnostics without returning credentials to the browser."""
    detail = str(error).strip() or type(error).__name__
    if isinstance(error, TimeoutError):
        detail = "Access check timed out."
    for secret in (
        settings.copilot_github_token,
        settings.openai_api_key_value,
        settings.gemini_api_key_value,
        settings.api_auth_token.get_secret_value(),
        settings.metrics_token.get_secret_value(),
        settings.app_password.get_secret_value(),
        settings.session_secret.get_secret_value(),
        settings.jira_api_token,
    ):
        if secret:
            detail = detail.replace(secret, "[redacted]")
    detail = re.sub(r"(?i)Bearer\s+[^\s\"']+", "Bearer [redacted]", detail)
    detail = re.sub(r"(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]+", "[redacted]", detail)
    return detail[:1500]


async def _inspect_openai(settings: Settings) -> dict[str, Any]:
    model = settings.openai_model
    if not settings.openai_api_key_value:
        return _access_result(
            "openai",
            f"OpenAI API · {model}",
            False,
            "not-configured",
            "OPENAI_API_KEY is not configured. ChatGPT billing does not include API usage.",
        )
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{settings.openai_base_url.rstrip('/')}/models/{model}",
                headers={"Authorization": f"Bearer {settings.openai_api_key_value}"},
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        try:
            payload = error.response.json()
            provider_error = payload.get("error", {})
            message = provider_error.get("message", "") if isinstance(provider_error, dict) else ""
        except (ValueError, AttributeError):
            message = ""
        detail = failure_reason(settings, RuntimeError(message or error.response.reason_phrase))
        reason = f"Model access failed (HTTP {status}): {detail}"
        return _access_result("openai", f"OpenAI API · {model}", False, "denied", reason)
    return _access_result(
        "openai",
        f"OpenAI API · {model}",
        True,
        "enabled",
        "The API key can access this model. Remaining spend is managed in the API dashboard.",
    )


async def _inspect_gemini(settings: Settings) -> dict[str, Any]:
    name = f"Gemini API · {settings.gemini_model}"
    if not settings.gemini_api_key_value:
        return _access_result(
            "gemini", name, False, "not-configured", "GEMINI_API_KEY is not configured."
        )
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{settings.gemini_base_url.rstrip('/')}/models/{settings.gemini_model}",
                headers={"x-goog-api-key": settings.gemini_api_key_value},
            )
            response.raise_for_status()
        supported = "generateContent" in response.json().get("supportedGenerationMethods", [])
    except httpx.HTTPStatusError as error:
        return _access_result(
            "gemini",
            name,
            False,
            "denied",
            f"Model access failed (HTTP {error.response.status_code}).",
        )
    return _access_result(
        "gemini",
        name,
        supported,
        "enabled" if supported else "unsupported",
        "Model metadata is accessible. Generation quota is not verified by this check."
        if supported
        else "This model does not support content generation.",
    )


async def _inspect_codex(settings: Settings) -> dict[str, Any]:
    executable = shutil.which(settings.codex_executable)
    model = CODEX_MODEL
    if executable is None:
        return _access_result(
            "codex", "Codex CLI", False, "not-installed", "Codex CLI is not on the server PATH."
        )
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            "login",
            "status",
            env=provider_environment("CODEX_HOME", "CODEX_API_KEY", "OPENAI_API_KEY"),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=10)
    except TimeoutError:
        if process.returncode is None:
            process.kill()
        await process.communicate()
        raise
    detail = (stdout + stderr).decode("utf-8", errors="replace").strip()
    signed_in = process.returncode == 0 and "logged in" in detail.casefold()
    reason = (
        "Codex CLI is signed in. GPT-6 Astra access and generation quota "
        "are not verified by login status."
        if signed_in
        else (
            f"Codex login status failed (exit {process.returncode}): "
            + failure_reason(settings, RuntimeError(detail or "No diagnostic output."))
        )
    )
    return _access_result(
        "codex",
        f"Codex CLI · {model}",
        signed_in,
        "signed-in" if signed_in else "signed-out",
        reason,
    )


async def _inspect_copilot(settings: Settings, requested_model: str) -> dict[str, Any]:
    if requested_model not in COPILOT_ROUTES:
        return _access_result(
            requested_model,
            "GitHub Copilot",
            False,
            "policy-denied",
            "Copilot requires claude-haiku-4.5 by application policy.",
        )
    inventory = await _inspect_copilot_inventory(settings)
    if requested_model == "auto":
        auto = next((item for item in inventory if item["model"] == "auto"), None)
        if auto is not None:
            return auto
    selected = next(item for item in inventory if item["model"] == COPILOT_MODEL)
    return {**selected, "model": requested_model}


async def _inspect_copilot_inventory(settings: Settings) -> list[dict[str, Any]]:
    from copilot import CopilotClient
    from copilot.generated.rpc import AccountGetQuotaRequest

    client_options: dict[str, Any] = {
        "env": provider_environment("GH_CONFIG_DIR"),
        "working_directory": str(settings.copilot_working_directory),
        "use_logged_in_user": not bool(settings.copilot_github_token),
        "mode": "copilot-cli",
    }
    if settings.copilot_github_token:
        client_options["github_token"] = settings.copilot_github_token

    async with CopilotClient(**client_options) as client:
        models = await client.list_models()
        quota_result = await client.rpc.account.get_quota(
            AccountGetQuotaRequest(git_hub_token=settings.copilot_github_token or None)
        )
        auto_only = bool(models) and all(model.id == "auto" for model in models)
        authenticated = (await client.get_auth_status()).isAuthenticated if auto_only else False

    inventory = [
        _copilot_access_result(models, quota_result, model)
        for model in ("organization-default", COPILOT_MODEL)
    ]
    if auto_only and authenticated:
        option = _access_result(
            "auto",
            "GitHub Copilot · Auto",
            False,
            "unverified",
            "Signed in. Copilot reports only Auto; access to the required Claude Haiku 4.5 "
            "model is unverified. Generation remains blocked until that access is confirmed.",
        )
        option["visible_in_ui"] = True
        inventory.append(option)
    return inventory


def _copilot_access_result(models: Any, quota_result: Any, requested_model: str) -> dict[str, Any]:
    selectable = [
        model
        for model in models
        if model.policy is None or model.policy.state.casefold() != "disabled"
    ]
    selected = next((model for model in models if model.id == COPILOT_MODEL), None)
    available = (
        requested_model in COPILOT_ROUTES and selected is not None and selected in selectable
    )
    policy = "available" if available else "unavailable"
    if available and selected is not None and selected.policy is not None:
        policy = selected.policy.state
    elif available and selected is not None:
        policy = "enabled"

    snapshots = quota_result.quota_snapshots
    quota = snapshots.get("premium_interactions") or snapshots.get("chat")
    quota_details: dict[str, Any] | None = None
    quota_allows_use = True
    if quota is not None:
        quota_allows_use = bool(
            quota.is_unlimited_entitlement
            or quota.remaining_percentage > 0
            or quota.usage_allowed_with_exhausted_quota
            or quota.overage_allowed_with_exhausted_quota
        )
        quota_details = {
            "entitlement_requests": quota.entitlement_requests,
            "used_requests": quota.used_requests,
            "remaining_percentage": quota.remaining_percentage,
            "reset_date": quota.reset_date,
            "is_unlimited": quota.is_unlimited_entitlement,
            "usage_allowed_when_exhausted": quota.usage_allowed_with_exhausted_quota,
            "overage_allowed": quota.overage_allowed_with_exhausted_quota,
        }

    multiplier = None
    display_name = "GitHub Copilot · Claude Haiku 4.5"
    if selected is not None:
        display_name = f"GitHub Copilot · {selected.name}"
        if selected.billing is not None:
            multiplier = selected.billing.multiplier

    can_use = available and quota_allows_use
    if not available:
        reason = "This Copilot model is unavailable or disabled by organization policy."
    elif not quota_allows_use:
        reason = (
            "Copilot quota does not permit usage: "
            f"{quota_details['used_requests']} of {quota_details['entitlement_requests']} "
            f"requests used, {quota_details['remaining_percentage']}% remaining; "
            "usage after exhaustion and overage are both disabled."
            if quota_details is not None
            else "Copilot quota does not permit usage."
        )
    else:
        reason = "The Copilot model is available and the current quota permits usage."

    result = _access_result(requested_model, display_name, can_use, policy, reason)
    result.update(
        {"available": available, "billing_multiplier": multiplier, "quota": quota_details}
    )
    return result


def _access_result(
    model: str, display_name: str, can_use: bool, policy: str, reason: str
) -> dict[str, Any]:
    return {
        "model": model,
        "display_name": display_name,
        "available": can_use,
        "policy": policy,
        "billing_multiplier": None,
        "quota": None,
        "can_use": can_use,
        "reason": reason,
    }
