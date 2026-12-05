"""Model adapters. Each has ``model_id``, ``params()`` and
``chat(system, messages, tools) -> LLMReply``."""
from .base import LLMError, LLMReply, ToolCall
from .cache import CachedLLM, CacheMiss
from .openai_compat import OpenAICompatLLM, sarvam
from .rule_model import RuleModel
from .scripted import ScriptedLLM

__all__ = ["LLMError", "LLMReply", "ToolCall", "CachedLLM", "CacheMiss", "OpenAICompatLLM",
           "sarvam", "RuleModel", "ScriptedLLM"]
