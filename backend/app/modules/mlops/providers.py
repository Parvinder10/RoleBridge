import json
import math
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.network import validate_external_http_url
from app.models.mlops import ModelInvocationLog
from app.modules.workflows.governance import (
    DeterministicWorkflowReasoner,
    StructuredReasoner,
    StructuredReasonerOutput,
    sanitize_untrusted_text,
    validate_reasoner_output,
)


@dataclass
class ProviderSpec:
    provider_key: str
    model_name: str
    model_version: str
    configured: bool
    timeout_seconds: float
    max_retries: int
    input_cost_per_1k_usd: float | None = None
    output_cost_per_1k_usd: float | None = None


class HttpJsonReasonerProvider:
    """OpenAI-compatible JSON completion provider with strict timeout and retries."""

    def __init__(
        self,
        *,
        provider_key: str = "http_json_compat",
        endpoint_url: str,
        api_key_env: str,
        model_name: str,
        model_version: str = "1.0.0",
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider_key = provider_key
        self.endpoint_url = endpoint_url.strip()
        self.api_key_env = api_key_env.strip()
        self.model_name = model_name
        self.model_version = model_version
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.transport = transport

    def summarize_comparison(
        self,
        *,
        job_title: str,
        candidates_payload: list[dict[str, Any]],
    ) -> StructuredReasonerOutput:
        if not self.endpoint_url:
            raise RuntimeError("External LLM endpoint URL is not configured.")
        validate_external_http_url(
            self.endpoint_url,
            require_https=(get_settings().app_env == "production" and self.transport is None),
            allow_private=(self.transport is not None),
        )
        api_key = os.environ.get(self.api_key_env, "").strip() if self.api_key_env else ""
        if not api_key and self.transport is None:
            raise RuntimeError(
                f"Required API key environment variable '{self.api_key_env or 'UNSET'}' is empty."
            )

        body = {
            "model": self.model_name,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Summarize structured candidate evidence without protected attributes "
                        "and cite only provided evidence IDs."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"job_title": job_title, "candidates": candidates_payload},
                        sort_keys=True,
                    ),
                },
            ],
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        attempt = 0
        last_exc: Exception | None = None
        while attempt <= self.max_retries:
            attempt += 1
            try:
                with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
                    resp = client.post(self.endpoint_url, json=body, headers=headers)
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_exc = RuntimeError(f"HTTP {resp.status_code} from model provider")
                    if attempt <= self.max_retries:
                        time.sleep(0.02 * attempt)
                        continue
                    raise last_exc
                resp.raise_for_status()
                raw = resp.json()
                # Accept either OpenAI chat response or direct StructuredReasonerOutput JSON
                if isinstance(raw, dict) and "choices" in raw:
                    msg = raw["choices"][0]["message"]["content"]
                    parsed = json.loads(msg) if isinstance(msg, str) else msg
                else:
                    parsed = raw
                if isinstance(parsed, dict):
                    parsed.setdefault("model_name", self.model_name)
                    parsed.setdefault("model_version", self.model_version)
                return StructuredReasonerOutput.model_validate(parsed)
            except (httpx.TimeoutException, httpx.RequestError, ValueError, KeyError) as exc:
                last_exc = exc
                if attempt <= self.max_retries:
                    time.sleep(0.02 * attempt)
                    continue
                raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
        raise RuntimeError(str(last_exc or "Provider invocation failed"))


def estimate_token_count(obj: Any) -> int:
    text = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True, default=str)
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def list_provider_specs() -> list[ProviderSpec]:
    s = get_settings()
    specs = [
        ProviderSpec(
            provider_key="deterministic_local",
            model_name="deterministic_evidence_synthesizer",
            model_version="1.0.0",
            configured=True,
            timeout_seconds=s.llm_timeout_seconds,
            max_retries=s.llm_max_retries,
            input_cost_per_1k_usd=None,
            output_cost_per_1k_usd=None,
        ),
        ProviderSpec(
            provider_key="hashing_384",
            model_name=s.embedding_model,
            model_version=s.embedding_model_version,
            configured=True,
            timeout_seconds=1.0,
            max_retries=0,
            input_cost_per_1k_usd=None,
            output_cost_per_1k_usd=None,
        ),
    ]
    ext_key = s.llm_api_key_env.strip()
    ext_configured = bool(
        s.llm_endpoint_url.strip() and ext_key and os.environ.get(ext_key, "").strip()
    )
    specs.append(
        ProviderSpec(
            provider_key="http_json_compat",
            model_name=s.llm_model_name if s.llm_provider == "http_json_compat" else "unconfigured",
            model_version=s.llm_model_version,
            configured=ext_configured,
            timeout_seconds=s.llm_timeout_seconds,
            max_retries=s.llm_max_retries,
            input_cost_per_1k_usd=s.llm_input_cost_per_1k_usd,
            output_cost_per_1k_usd=s.llm_output_cost_per_1k_usd,
        )
    )
    return specs


def build_reasoner_for_provider(
    provider_key: str | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, StructuredReasoner]:
    s = get_settings()
    selected = provider_key or s.llm_provider
    if selected == "deterministic_local" or not selected:
        return "deterministic_local", DeterministicWorkflowReasoner()
    if selected == "http_json_compat":
        return (
            "http_json_compat",
            HttpJsonReasonerProvider(
                endpoint_url=s.llm_endpoint_url,
                api_key_env=s.llm_api_key_env,
                model_name=s.llm_model_name,
                model_version=s.llm_model_version,
                timeout_seconds=s.llm_timeout_seconds,
                max_retries=s.llm_max_retries,
                transport=transport,
            ),
        )
    raise ValueError(f"Unsupported model provider '{selected}'.")


class ModelRouter:
    """Routes model calls with structured validation, fallback isolation, and PII-free telemetry."""

    def __init__(
        self,
        *,
        provider_key: str = "deterministic_local",
        primary_reasoner: StructuredReasoner | None = None,
    ) -> None:
        self.provider_key = provider_key
        if primary_reasoner is not None:
            self.primary_reasoner = primary_reasoner
        else:
            p_key, r = build_reasoner_for_provider(provider_key)
            self.provider_key = p_key
            self.primary_reasoner = r
        self.fallback_reasoner = DeterministicWorkflowReasoner()

    @classmethod
    def from_settings(cls) -> "ModelRouter":
        p_key, r = build_reasoner_for_provider()
        return cls(provider_key=p_key, primary_reasoner=r)

    def _compute_cost(self, prompt_tokens: int, completion_tokens: int) -> float | None:
        s = get_settings()
        if s.llm_input_cost_per_1k_usd is None or s.llm_output_cost_per_1k_usd is None:
            return None
        cost = (prompt_tokens / 1000.0) * s.llm_input_cost_per_1k_usd + (
            completion_tokens / 1000.0
        ) * s.llm_output_cost_per_1k_usd
        return round(cost, 6)

    def invoke_comparison(
        self,
        db: Session | None,
        *,
        tenant_key: str = "default",
        operation_type: str = "reasoner_comparison",
        workflow_id: uuid.UUID | None = None,
        job_title: str,
        candidates_payload: list[dict[str, Any]],
        allowed_evidence_ids_by_candidate: dict[str, set[str]],
    ) -> tuple[StructuredReasonerOutput, list[str], dict[str, Any]]:
        t0 = time.perf_counter()
        prompt_tokens = estimate_token_count({"job_title": job_title, "cands": candidates_payload})
        warnings: list[str] = []
        fallback_used = False
        schema_valid = True
        status_val = "SUCCEEDED"
        error_code: str | None = None
        error_message: str | None = None

        used_provider = self.provider_key
        try:
            raw_out = self.primary_reasoner.summarize_comparison(
                job_title=job_title,
                candidates_payload=candidates_payload,
            )
            validated, w_list = validate_reasoner_output(
                raw_out,
                allowed_evidence_ids_by_candidate=allowed_evidence_ids_by_candidate,
            )
            warnings.extend(w_list)
        except Exception as exc:
            fallback_used = True
            schema_valid = False
            status_val = "FALLBACK_USED"
            error_code = type(exc).__name__[:64]
            safe_msg, _ = sanitize_untrusted_text(str(exc), max_len=250)
            error_message = safe_msg
            used_provider = "deterministic_local"
            fb_raw = self.fallback_reasoner.summarize_comparison(
                job_title=job_title,
                candidates_payload=candidates_payload,
            )
            validated, w_list = validate_reasoner_output(
                fb_raw,
                allowed_evidence_ids_by_candidate=allowed_evidence_ids_by_candidate,
            )
            warnings.append(
                f"Primary reasoner failed ({type(exc).__name__}); used deterministic fallback."
            )
            warnings.extend(w_list)

        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        completion_tokens = estimate_token_count(validated.model_dump())
        est_cost = (
            None
            if used_provider == "deterministic_local"
            else self._compute_cost(prompt_tokens, completion_tokens)
        )

        telemetry = {
            "provider_key": used_provider,
            "model_name": validated.model_name,
            "model_version": validated.model_version,
            "status": status_val,
            "fallback_used": fallback_used,
            "structured_output_valid": schema_valid,
            "latency_ms": latency_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "estimated_cost_usd": est_cost,
        }

        if db is not None:
            log = ModelInvocationLog(
                id=uuid.uuid4(),
                tenant_key=tenant_key,
                operation_type=operation_type,
                provider_key=used_provider,
                model_name=validated.model_name,
                model_version=validated.model_version,
                status=status_val,
                fallback_used=fallback_used,
                structured_output_valid=schema_valid,
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                estimated_cost_usd=est_cost,
                error_code=error_code,
                error_message=error_message,
                workflow_id=workflow_id,
                metadata_json={
                    "candidate_count": len(candidates_payload),
                    "warning_count": len(warnings),
                },
            )
            db.add(log)
            db.flush()

        return validated, warnings, telemetry
