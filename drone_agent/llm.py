"""Chat-model factory. Picks a provider from environment variables.

DRONE_AGENT_LLM = auto | openai | google | ollama | none   (default: auto)
auto -> OpenAI if OPENAI_API_KEY is set, else Google if GOOGLE_API_KEY is set, else none.
"""
from __future__ import annotations

import os


def get_chat_model(provider: str | None = None):
    """Return a LangChain chat model, or None to use the offline analyst."""
    provider = (provider or os.getenv("DRONE_AGENT_LLM", "auto")).lower()
    if provider == "auto":
        provider = "openai" if os.getenv("OPENAI_API_KEY") else "google" if os.getenv("GOOGLE_API_KEY") else "none"
    if provider == "none":
        return None
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"), temperature=0)
    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI  # pip install langchain-google-genai

        return ChatGoogleGenerativeAI(model=os.getenv("GOOGLE_MODEL", "gemini-2.0-flash"), temperature=0)
    if provider == "ollama":
        from langchain_ollama import ChatOllama  # pip install langchain-ollama

        return ChatOllama(model=os.getenv("OLLAMA_MODEL", "llama3.1"), temperature=0)
    raise ValueError(f"Unknown DRONE_AGENT_LLM provider: {provider}")
