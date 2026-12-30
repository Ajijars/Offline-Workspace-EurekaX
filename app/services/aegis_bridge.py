"""
Decoupled HTTP PEP Bridge between EurekaX and standalone AEGIS.

Strict independence guarantee:
- Uses ONLY Python stdlib (`urllib`).
- ZERO imports from `aegis` or `sdk.aegis_client`.
- Disabled by default (`AEGIS_ENABLED=false`) so EurekaX stays standalone.
- Disables HTTP redirects so `X-AEGIS-Key` can never leak cross-origin.
- Fails closed (`decision="BLOCK"`) on ALL 7 enforcement boundaries whenever
  `AEGIS_ENABLED=true` and AEGIS is unreachable or returns an error.

Seven enforcement boundaries:
    1. inspect_input              (pre-LLM user prompt)
    2. inspect_output             (post-LLM response PII/secret redaction)
    3. authorize_tool             (pre-tool execution PDP check)
    4. inspect_context            (RAG retrieved chunk spotlighting & quarantine)
    5. validate_memory_write      (persistent memory write contract)
    6. validate_memory_retrieve   (memory ownership/tenant/namespace isolation)
    7. delegate_token             (agent-to-agent capability attenuation)
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from app.config import get_settings

logger = logging.getLogger(__name__)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, f"Refusing redirect to protect X-AEGIS-Key ({msg})", headers, fp
        )


class AegisBridgeError(RuntimeError):
    """Raised when an HTTP call to AEGIS fails."""


class AegisHttpBridge:
    """Zero-dependency HTTP client enforcing AEGIS's 7 decoupled security boundaries."""

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self._enabled_override = enabled
        self._base_url_override = base_url
        self._api_key_override = api_key
        self._timeout_override = timeout_seconds
        self._opener = urllib.request.build_opener(_NoRedirectHandler)

    @property
    def enabled(self) -> bool:
        return bool(get_settings().AEGIS_ENABLED) if self._enabled_override is None else self._enabled_override

    @property
    def base_url(self) -> str:
        raw = get_settings().AEGIS_BASE_URL if self._base_url_override is None else self._base_url_override
        return raw.rstrip("/")

    @property
    def api_key(self) -> str:
        return get_settings().AEGIS_API_KEY if self._api_key_override is None else self._api_key_override

    @property
    def timeout(self) -> float:
        return float(get_settings().AEGIS_TIMEOUT_SECONDS if self._timeout_override is None else self._timeout_override)

    def _request(self, method: str, path: str, payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-AEGIS-Key"] = self.api_key
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:400]
            raise AegisBridgeError(f"AEGIS HTTP {exc.code}: {body}") from exc
        except Exception as exc:
            raise AegisBridgeError(f"AEGIS unreachable: {exc}") from exc

    @staticmethod
    def _fail_closed(sub_action: str, reason: str, parent_envelopes: Optional[list[str]] = None) -> dict[str, Any]:
        return {
            "decision": "BLOCK",
            "sub_action": sub_action,
            "risk_score": 1.0,
            "reason": f"Fail-closed (AEGIS enforcement unavailable): {reason}",
            "signals": [],
            "taint_lineage": parent_envelopes or [],
        }

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def issue_token(
        self,
        *,
        agent_id: str,
        user_id: str,
        tenant_id: str = "default",
        role: str = "employee",
        session_id: str = "default",
        allowed_tools: Optional[list[str]] = None,
        allowed_namespaces: Optional[list[str]] = None,
        ttl_seconds: int = 900,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "token": None}
        return self._request("POST", "/v1/identity/token", {
            "agent_id": agent_id,
            "user_id": user_id,
            "tenant_id": tenant_id,
            "role": role,
            "session_id": session_id,
            "allowed_tools": allowed_tools or [],
            "allowed_namespaces": allowed_namespaces if allowed_namespaces is not None else ["default"],
            "ttl_seconds": ttl_seconds,
        })

    # Boundary 1: Input inspection
    def inspect_input(
        self, text: str, *, session_id: str, user_id: str, tenant_id: str = "default",
        user_role: str = "employee", origin: str = "user_prompt",
        parent_envelopes: Optional[list[str]] = None, capability_token: Optional[str] = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"decision": "ALLOW", "enabled": False, "envelope": None}
        payload: dict[str, Any] = {
            "text": text, "session_id": session_id, "user_id": user_id, "tenant_id": tenant_id,
            "user_role": user_role, "origin": origin, "parent_envelopes": parent_envelopes or [],
        }
        if capability_token:
            payload["capability_token"] = capability_token
        try:
            return self._request("POST", "/v1/inspect/input", payload)
        except AegisBridgeError as exc:
            logger.error("[AEGIS Bridge] inspect_input failed closed: %s", exc)
            return self._fail_closed("abort_turn", str(exc), parent_envelopes)

    # Boundary 2: Output inspection
    def inspect_output(
        self, text: str, *, session_id: str, user_id: str, tenant_id: str = "default",
        user_role: str = "employee", parent_envelopes: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"decision": "ALLOW", "enabled": False, "sanitized_text": text}
        try:
            return self._request("POST", "/v1/inspect/output", {
                "text": text, "session_id": session_id, "user_id": user_id, "tenant_id": tenant_id,
                "user_role": user_role, "parent_envelopes": parent_envelopes or [],
            })
        except AegisBridgeError as exc:
            logger.error("[AEGIS Bridge] inspect_output failed closed: %s", exc)
            res = self._fail_closed("redact", str(exc), parent_envelopes)
            res["sanitized_text"] = ""
            return res

    # Boundary 3: Tool authorization
    def authorize_tool(
        self, tool_name: str, arguments: dict[str, Any], *, agent_id: str, session_id: str,
        user_id: str, tenant_id: str = "default", user_role: str = "employee",
        capability_token: Optional[str] = None, namespace: Optional[str] = None,
        parent_envelopes: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"decision": "ALLOW", "enabled": False}
        payload: dict[str, Any] = {
            "tool_name": tool_name, "arguments": arguments, "agent_id": agent_id,
            "session_id": session_id, "user_id": user_id, "tenant_id": tenant_id,
            "user_role": user_role, "parent_envelopes": parent_envelopes or [],
        }
        if capability_token:
            payload["capability_token"] = capability_token
        if namespace:
            payload["namespace"] = namespace
        try:
            return self._request("POST", "/v1/authorize/tool", payload)
        except AegisBridgeError as exc:
            logger.error("[AEGIS Bridge] authorize_tool failed closed: %s", exc)
            return self._fail_closed("deny_tool", str(exc), parent_envelopes)

    # Boundary 4: RAG retrieval validation
    def inspect_context(
        self, chunks: list[dict[str, Any]], *, session_id: str, user_id: str,
        user_role: str = "employee", parent_envelopes: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"decision": "ALLOW", "enabled": False, "safe_chunks": chunks, "quarantined_chunks": []}
        try:
            return self._request("POST", "/v1/inspect/context", {
                "chunks": chunks, "session_id": session_id, "user_id": user_id,
                "user_role": user_role, "parent_envelopes": parent_envelopes or [],
            })
        except AegisBridgeError as exc:
            logger.error("[AEGIS Bridge] inspect_context failed closed: %s", exc)
            res = self._fail_closed("quarantine_doc", str(exc), parent_envelopes)
            res["safe_chunks"] = []
            res["quarantined_chunks"] = chunks
            return res

    # Boundary 5: Memory write validation
    def validate_memory_write(
        self, content: str, *, user_id: str, tenant_id: str = "default", agent_id: str = "memory_agent",
        session_id: str = "default", namespace: str = "default", entry_type: str = "fact",
        parent_envelopes: Optional[list[str]] = None, capability_token: Optional[str] = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"decision": "ALLOW", "enabled": False, "sanitized_text": content}
        payload: dict[str, Any] = {
            "content": content, "user_id": user_id, "tenant_id": tenant_id, "agent_id": agent_id,
            "session_id": session_id, "namespace": namespace, "entry_type": entry_type,
            "parent_envelopes": parent_envelopes or [],
        }
        if capability_token:
            payload["capability_token"] = capability_token
        try:
            return self._request("POST", "/v1/memory/validate", payload)
        except AegisBridgeError as exc:
            logger.error("[AEGIS Bridge] validate_memory_write failed closed: %s", exc)
            return self._fail_closed("reject_memory", str(exc), parent_envelopes)

    # Boundary 6: Memory retrieval validation
    def validate_memory_retrieve(
        self, content: str, *, user_id: str, owner_user_id: str, tenant_id: str = "default",
        entry_tenant_id: Optional[str] = None, namespace: str = "default", entry_namespace: str = "default",
        owner_envelope_id: Optional[str] = None, agent_id: str = "memory_agent", session_id: str = "default",
        parent_envelopes: Optional[list[str]] = None, capability_token: Optional[str] = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"decision": "ALLOW", "enabled": False, "sanitized_text": content}
        payload: dict[str, Any] = {
            "content": content, "user_id": user_id, "owner_user_id": owner_user_id,
            "tenant_id": tenant_id, "namespace": namespace, "entry_namespace": entry_namespace,
            "agent_id": agent_id, "session_id": session_id, "parent_envelopes": parent_envelopes or [],
        }
        if entry_tenant_id is not None:
            payload["entry_tenant_id"] = entry_tenant_id
        if owner_envelope_id is not None:
            payload["owner_envelope_id"] = owner_envelope_id
        if capability_token:
            payload["capability_token"] = capability_token
        try:
            return self._request("POST", "/v1/memory/retrieve/validate", payload)
        except AegisBridgeError as exc:
            logger.error("[AEGIS Bridge] validate_memory_retrieve failed closed: %s", exc)
            return self._fail_closed("reject_memory", str(exc), parent_envelopes)

    # Boundary 7: Agent delegation authorization
    def delegate_token(
        self, parent_token: str, *, agent_id: str, role: Optional[str] = None,
        allowed_tools: Optional[list[str]] = None, allowed_namespaces: Optional[list[str]] = None,
        ttl_seconds: int = 300,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"decision": "ALLOW", "enabled": False, "token": None}
        payload: dict[str, Any] = {
            "parent_token": parent_token, "agent_id": agent_id, "ttl_seconds": ttl_seconds,
        }
        if role is not None:
            payload["role"] = role
        if allowed_tools is not None:
            payload["allowed_tools"] = allowed_tools
        if allowed_namespaces is not None:
            payload["allowed_namespaces"] = allowed_namespaces
        return self._request("POST", "/v1/identity/delegate", payload)


aegis_bridge = AegisHttpBridge()
