"""Per-provider transport settings for report generation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Literal, TypedDict

from backend.config import Settings
from backend.core.report_models import (
    DEFAULT_REPORT_OUTPUT_TOKENS,
    REPORT_MODELS,
    EffortControl,
    ReportModel,
    catalog_output_tokens,
    parallel_context_divisor,
)

# How the provider is asked for a JSON object: Responses-style `text.format`,
# Chat-Completions-style `response_format`, or only through the system prompt
# (the parser tolerates Markdown fences and surrounding text).
JsonFormat = Literal["text_format", "response_format"] | None

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})


class _GenerationLimits(TypedDict):
    max_output_tokens: int
    read_timeout_seconds: int
    stream: bool
    parallel_context_divisor: int


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    label: str
    base_url: str
    model: str
    reasoning_effort: str | None
    api_key: Callable[[], str]
    api_key_env: str
    api_key_required: bool
    json_format: JsonFormat
    send_store: bool
    max_context_chars: int
    max_output_tokens: int
    read_timeout_seconds: int
    stream: bool = False
    # Sampling temperature sent with the request; None leaves the provider's default.
    temperature: float | None = None
    response_schema: dict[str, Any] | None = None
    # How a report request carries the user-selected effort; classifiers keep "none".
    effort_control: EffortControl = "none"
    # With parallel batches a request may use this fraction of the context (see the catalog).
    parallel_context_divisor: int = 1


# The catalog entry of the model the settings select, if it is one of the report choices.
def _catalog_choice(settings: Settings) -> ReportModel | None:
    selected = {
        "xai": settings.xai_model,
        "deepseek": settings.deepseek_model,
        "huggingface": settings.hf_model,
        "vllm": settings.vllm_model,
        "colibri": settings.colibri_model,
        "llamacpp": settings.llamacpp_model,
    }.get(settings.ai_provider)
    return next(
        (
            choice
            for choice, spec in REPORT_MODELS.items()
            if spec.provider == settings.ai_provider and spec.model == selected
        ),
        None,
    )


# Generic constructor settings; report choices are resolved by the shared model catalog.
def provider_config(settings: Settings) -> ProviderConfig:
    choice = _catalog_choice(settings)
    catalog_timeout = REPORT_MODELS[choice].read_timeout_seconds if choice is not None else None
    common: _GenerationLimits = {
        "max_output_tokens": catalog_output_tokens(choice)
        if choice is not None
        else DEFAULT_REPORT_OUTPUT_TOKENS,
        "read_timeout_seconds": catalog_timeout or settings.ai_read_timeout_seconds,
        "stream": settings.ai_stream,
        "parallel_context_divisor": parallel_context_divisor(choice) if choice is not None else 1,
    }
    if settings.ai_provider == "xai":
        return ProviderConfig(
            name="xai",
            label="xAI",
            base_url=settings.xai_api_base,
            model=settings.xai_model,
            reasoning_effort=None,
            api_key=settings.api_key,
            api_key_env="X_API_KEY",
            api_key_required=True,
            json_format="text_format",
            send_store=True,
            max_context_chars=0,
            effort_control="responses_effort",
            **common,
        )
    # DeepSeek's own API documents `text.format` and `reasoning.effort`, and
    # ignores `store` (api-docs.deepseek.com/guides/responses_api).
    if settings.ai_provider == "deepseek":
        return ProviderConfig(
            name="deepseek",
            label="DeepSeek",
            base_url=settings.deepseek_api_base,
            model=settings.deepseek_model,
            reasoning_effort=None,
            api_key=settings.deepseek_api_key,
            api_key_env="DEEPSEEK_API_KEY",
            api_key_required=True,
            json_format="text_format",
            send_store=False,
            max_context_chars=0,
            effort_control="responses_effort",
            **common,
        )
    # json_format stays None for the two providers below until Phase 0 of
    # architecture/ai-provider-switch-plan.md confirms which field they honor.
    if settings.ai_provider == "huggingface":
        return ProviderConfig(
            name="huggingface",
            label="Hugging Face",
            base_url=settings.hf_api_base,
            model=settings.hf_model,
            reasoning_effort=None,
            api_key=settings.hf_token,
            api_key_env="HF_TOKEN",
            api_key_required=True,
            json_format=None,
            send_store=False,
            max_context_chars=0,
            effort_control="responses_effort",
            **common,
        )
    # The local vLLM server. Its report client (VllmReportClient in client.py) sends Chat
    # Completions, the vLLM API that caps the thinking; the grammar is requested per report.
    if settings.ai_provider == "vllm":
        vllm_spec = REPORT_MODELS[choice] if choice is not None else None
        return ProviderConfig(
            name="vllm",
            label="vLLM",
            base_url=settings.vllm_api_base,
            model=settings.vllm_model,
            reasoning_effort=None,
            api_key=lambda: "",
            api_key_env="VLLM_API_KEY",
            api_key_required=False,
            json_format=None,
            send_store=False,
            max_context_chars=0,
            effort_control=vllm_spec.effort_control if vllm_spec else "responses_effort",
            temperature=vllm_spec.temperature if vllm_spec else None,
            **common,
        )
    # Colibri on the Windows host: Chat Completions only (ColibriReportClient in client.py), no
    # JSON-schema field, and no key on this machine.
    if settings.ai_provider == "colibri":
        return ProviderConfig(
            name="colibri",
            label="Colibri",
            base_url=settings.colibri_api_base,
            model=settings.colibri_model,
            reasoning_effort=None,
            api_key=lambda: "",
            api_key_env="COLIBRI_API_KEY",
            api_key_required=False,
            json_format=None,
            send_store=False,
            max_context_chars=0,
            effort_control="responses_effort",
            **common,
        )
    # llama.cpp's llama-server on the Windows host: Chat Completions (LlamaCppReportClient), no key
    # on this machine.
    return ProviderConfig(
        name="llamacpp",
        label="llama.cpp",
        base_url=settings.llamacpp_api_base,
        model=settings.llamacpp_model,
        reasoning_effort=None,
        api_key=lambda: "",
        api_key_env="LLAMACPP_API_KEY",
        api_key_required=False,
        json_format=None,
        send_store=False,
        max_context_chars=0,
        effort_control="responses_effort",
        **common,
    )
