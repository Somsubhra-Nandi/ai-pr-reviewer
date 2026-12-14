import os
import logging
from dataclasses import dataclass

logger = logging.getLogger("config")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        logger.warning(f"{name} is not a number, using default {default}")
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        logger.warning(f"{name} is not an integer, using default {default}")
        return default


@dataclass(frozen=True)
class UsageSettings:
    """Prices and caps for the Gemini call. All values come from env vars (see .env.example)."""
    model_name: str
    input_price_per_1m: float   # USD per 1M prompt tokens
    output_price_per_1m: float  # USD per 1M output tokens (incl. thinking tokens)
    max_input_tokens: int       # MAX_INPUT_TOKENS_PER_REQUEST
    max_output_tokens: int      # MAX_OUTPUT_TOKENS (sent to Gemini as generation_config)
    max_cost_usd: float         # MAX_COST_PER_REQUEST_USD


def load_usage_settings() -> UsageSettings:
    return UsageSettings(
        model_name=os.getenv("GEMINI_MODEL", "gemini-flash-latest"),
        input_price_per_1m=_env_float("GEMINI_INPUT_PRICE_PER_1M", 0.30),
        output_price_per_1m=_env_float("GEMINI_OUTPUT_PRICE_PER_1M", 2.50),
        max_input_tokens=_env_int("MAX_INPUT_TOKENS_PER_REQUEST", 100_000),
        max_output_tokens=_env_int("MAX_OUTPUT_TOKENS", 8192),
        max_cost_usd=_env_float("MAX_COST_PER_REQUEST_USD", 0.05),
    )
