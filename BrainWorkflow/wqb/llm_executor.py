"""Provider-neutral checkpoint worker boundary; Codex is the current adapter.

Adapters receive the same authenticated checkpoint input and write the same
validated JSON output and metered usage receipt. They may use the task-owned
read-only resource broker, never the simulation/submission API. Only explicitly
registered local worker modules can be selected by a live research task. A
new adapter requires implementation and contract tests, not a new workflow.
"""
from dataclasses import dataclass
import sys


PLANNING_TOKEN_FIELDS = ('input_tokens', 'cached_input_tokens', 'output_tokens')
SCOUT_REASONING_EFFORTS = frozenset({'low','medium'})
EXTERNAL_RESEARCH_INPUTS = frozenset({'planning_contrast','planning_hypothesis',
    'planning_required_fields','planning_field_focus'})


@dataclass(frozen=True)
class LLMAdapter:
    name: str
    worker_module: str

    def argv(self):
        from wqb.desktop_application import packaged_worker_command
        return packaged_worker_command([sys.executable,'-m',self.worker_module,'{input}','{output}'])


_ADAPTERS = {'codex': LLMAdapter('codex','wqb.codex_ai_worker')}


def registered(name):
    return isinstance(name,str) and name in _ADAPTERS


def adapter_names():
    return frozenset(_ADAPTERS)


def worker_modules():
    return frozenset(adapter.worker_module for adapter in _ADAPTERS.values())


def require_adapter(config):
    name=config.get('ai_executor')
    if not registered(name):
        raise ValueError('Research requires a registered read-only metered LLM adapter')
    return _ADAPTERS[name]


def assert_autonomous_research(config):
    if EXTERNAL_RESEARCH_INPUTS.intersection(config):
        raise ValueError('Autonomous research requires the configured model to originate hypotheses, fields and expressions; external research inputs are not accepted')

def scout_reasoning_effort(config):
    """A frozen, bounded Scout setting; no implicit increase in reasoning cost."""
    value=config.get('scout_reasoning_effort','low')
    if not isinstance(value,str) or value not in SCOUT_REASONING_EFFORTS:
        raise ValueError('scout_reasoning_effort must be low or medium')
    return value
