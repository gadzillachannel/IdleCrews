# SPDX-License-Identifier: GPL-3.0-or-later
"""Pluggable agent adapters."""

from idlecrews.adapters.antigravity import AntigravityAdapter
from idlecrews.adapters.base import AgentAdapter
from idlecrews.adapters.claude_code import ClaudeCodeAdapter
from idlecrews.adapters.codex_cli import CodexCliAdapter
from idlecrews.adapters.demo import DemoAdapter
from idlecrews.adapters.local_ai import LocalAIAdapter
from idlecrews.adapters.webhook import WebhookAdapter

__all__ = [
    "AgentAdapter",
    "AntigravityAdapter",
    "ClaudeCodeAdapter",
    "CodexCliAdapter",
    "DemoAdapter",
    "LocalAIAdapter",
    "WebhookAdapter",
]
